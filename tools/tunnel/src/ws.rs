//! WebSocket as a way through: some servers stand behind an ordinary web server (RFC 6455, only what is needed here).

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, ready};

use tokio::io::{AsyncRead, AsyncWrite, AsyncWriteExt, ReadBuf};

use crate::link::{Link, Trouble};
use crate::pipe::{Inbox, Outbox, Pipe, Shell, hurry};
use crate::web::{AGENT, base64, head, host, random};

const BINARY: u8 = 2;
const CLOSE: u8 = 8;
const PING: u8 = 9;
const PONG: u8 = 10;
/// The most data in one frame of ours.
const FRAME_MOST: usize = 16_384;

pub struct Ws<S> {
    inner: S,
    outbox: Outbox,
    inbox: Inbox,
    /// The header of the frame being read and how much of its data is still to come.
    header: Vec<u8>,
    left: u64,
    ended: bool,
}

pub async fn open<S: Pipe>(mut inner: S, link: &Link) -> Result<Ws<S>, Trouble> {
    // The key is there so that a cache does not answer instead of the server.
    let mut key = [0; 16];
    random(&mut key);
    let request = format!(
        "GET {} HTTP/1.1\r\nHost: {}\r\nUser-Agent: {AGENT}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\
         Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {}\r\n\r\n",
        path(link.get("path")),
        host(link),
        base64(&key),
    );
    let status = hurry("web", async {
        inner.write_all(request.as_bytes()).await?;
        inner.flush().await?;
        head(&mut inner).await
    })
    .await?;
    match status.split(' ').nth(1) {
        Some("101") => {}
        _ => return Err(Trouble::new("web", status.lines().next().unwrap_or_default())),
    }
    let (outbox, inbox) = (Outbox::default(), Inbox::default());
    Ok(Ws { inner, outbox, inbox, header: Vec::new(), left: 0, ended: false })
}

/// `?ed=2048` in the path is for the client: how much may go before the answer. Here nothing does.
fn path(text: &str) -> String {
    let (path, query) = text.split_once('?').unwrap_or((text, ""));
    let query: Vec<&str> = query.split('&').filter(|pair| !pair.is_empty() && !pair.starts_with("ed=")).collect();
    let slash = if path.starts_with('/') { "" } else { "/" };
    let mark = if query.is_empty() { "" } else { "?" };
    format!("{slash}{path}{mark}{}", query.join("&"))
}

impl<S: Pipe> Ws<S> {
    fn frame(&mut self, kind: u8, data: &[u8]) {
        let mut head = vec![0x80 | kind];
        match data.len() {
            size @ 0..126 => head.push(0x80 | size as u8),
            size => {
                head.push(0x80 | 126);
                head.extend((size as u16).to_be_bytes());
            }
        }
        let mut mask = [0; 4];
        random(&mut mask);
        head.extend(mask);
        head.extend(data.iter().zip(mask.iter().cycle()).map(|(byte, mask)| byte ^ mask));
        self.outbox.put(&head);
    }

    /// The kind and the length, once the whole header of a frame is here.
    fn frame_head(&self) -> Option<(u8, u64)> {
        let kind = self.header.first()? & 15;
        let rest = self.header.get(2..)?;
        let size = match self.header[1] & 127 {
            126 => u64::from(u16::from_be_bytes(rest.get(..2)?.try_into().ok()?)),
            127 => u64::from_be_bytes(rest.get(..8)?.try_into().ok()?),
            size => u64::from(size),
        };
        Some((kind, size))
    }
}

impl<S: Pipe> Shell for Ws<S> {}

impl<S: Pipe> AsyncRead for Ws<S> {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            if !this.inbox.is_empty() {
                this.inbox.give(into);
                return Poll::Ready(Ok(()));
            }
            if this.ended {
                return Poll::Ready(Ok(()));
            }
            let most = if this.left > 0 { this.left.min(4096) as usize } else { 1 };
            let mut chunk = [0; 4096];
            let mut came = ReadBuf::new(&mut chunk[..most]);
            ready!(Pin::new(&mut this.inner).poll_read(cx, &mut came))?;
            let came = came.filled();
            if came.is_empty() {
                this.ended = true;
                continue;
            }
            let kind = this.header.first().map_or(0, |first| first & 15);
            if this.left > 0 {
                this.left -= came.len() as u64;
                match kind {
                    0..=BINARY => this.inbox.fill().extend_from_slice(came),
                    PING => this.frame(PONG, came),
                    _ => {}
                }
                if this.left == 0 {
                    this.header.clear();
                }
                continue;
            }
            this.header.push(came[0]);
            match this.frame_head() {
                Some((CLOSE, _)) => this.ended = true,
                Some((PING, 0)) => {
                    this.frame(PONG, b"");
                    this.header.clear();
                }
                Some((_, 0)) => this.header.clear(),
                Some((_, size)) => this.left = size,
                None => {}
            }
        }
    }
}

impl<S: Pipe> AsyncWrite for Ws<S> {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        let size = data.len().min(FRAME_MOST);
        this.frame(BINARY, &data[..size]);
        if let Poll::Ready(sent) = this.outbox.poll_empty(cx, &mut this.inner) {
            sent?;
        }
        Poll::Ready(Ok(size))
    }

    fn poll_flush(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        Pin::new(&mut this.inner).poll_flush(cx)
    }

    fn poll_shutdown(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        Pin::new(&mut this.inner).poll_shutdown(cx)
    }
}

#[cfg(test)]
mod tests {
    use tokio::io::AsyncReadExt;

    use super::*;

    #[test]
    fn the_path_loses_only_what_is_for_the_client() {
        assert_eq!(path("/way?ed=2048"), "/way");
        assert_eq!(path("way?a=1&ed=2560&b=2"), "/way?a=1&b=2");
        assert_eq!(path(""), "/");
    }

    #[tokio::test]
    async fn frames_there_and_back() {
        let (here, mut there) = tokio::io::duplex(1 << 16);
        let mut ws = Ws {
            inner: here,
            outbox: Outbox::default(),
            inbox: Inbox::default(),
            header: Vec::new(),
            left: 0,
            ended: false,
        };
        ws.write_all(b"to the server").await.unwrap();
        ws.flush().await.unwrap();
        let mut frame = [0; 19];
        there.read_exact(&mut frame).await.unwrap();
        assert_eq!(frame[..2], [0x82, 0x80 | 13]);
        let plain: Vec<u8> =
            frame[6..].iter().zip(frame[2..6].iter().cycle()).map(|(byte, mask)| byte ^ mask).collect();
        assert_eq!(plain, b"to the server");

        there.write_all(&[0x82, 3, b'o', b'n', b'e', 0x89, 2, 7, 7, 0x82, 126, 1, 0]).await.unwrap();
        there.write_all(&[b'x'; 256]).await.unwrap();
        let mut came = [0; 259];
        ws.read_exact(&mut came).await.unwrap();
        assert_eq!((&came[..3], came[3..].iter().all(|byte| *byte == b'x')), (&b"one"[..], true));
        ws.flush().await.unwrap();
        let mut pong = [0; 8];
        there.read_exact(&mut pong).await.unwrap();
        assert_eq!(pong[..2], [0x8a, 0x82]);
        there.write_all(&[0x88, 0]).await.unwrap();
        assert_eq!(ws.read(&mut came).await.unwrap(), 0);
    }
}
