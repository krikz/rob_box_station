//! NaiveProxy: an ordinary HTTPS proxy with a password. https://github.com/klzgrad/naiveproxy
//!
//! The server that knows how pads the first messages both ways: a two-byte length, a byte of padding length, the data,
//! the padding. It says so with a `Padding` header in its answer; an ordinary proxy does not, and gets plain data.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, ready};

use tokio::io::{AsyncRead, AsyncWrite, AsyncWriteExt, ReadBuf};

use crate::link::{Link, Trouble};
use crate::pipe::{Inbox, Outbox, Pipe, dial, hurry};
use crate::tls::{self, Trust};
use crate::web::{base64, dice, head, random};

/// So many messages are padded in each direction.
const PADDED: usize = 8;
const BLOCK_MOST: usize = 16_384;

pub async fn open(link: &Link, trust: &Trust, to: &(String, u16)) -> Result<Box<dyn Pipe>, Trouble> {
    let tcp = dial(link).await?;
    let mut shell = tls::connect(tcp, link.sni(), trust, &["http/1.1"]).await?;
    let request = format!(
        "CONNECT {0}:{1} HTTP/1.1\r\nHost: {0}:{1}\r\nProxy-Authorization: Basic {2}\r\nPadding: {3}\r\n\r\n",
        to.0,
        to.1,
        base64(link.user.as_bytes()),
        padding(),
    );
    // Everything is said right by now: whoever breaks off here does not know us.
    let answer = hurry("password", async {
        shell.write_all(request.as_bytes()).await?;
        shell.flush().await?;
        head(&mut shell).await
    })
    .await?;
    let status = answer.lines().next().unwrap_or_default();
    match status.split(' ').nth(1) {
        Some("200") => {}
        // A server that hides answers a stranger as a web server would: there is no such page.
        Some("401" | "403" | "404" | "405" | "407") => return Err(Trouble::new("password", status)),
        _ => return Err(Trouble::new("web", status)),
    }
    let padded = answer.lines().any(|line| line.to_ascii_lowercase().starts_with("padding:"));
    if !padded {
        return Ok(Box::new(shell));
    }
    Ok(Box::new(Padded::new(shell)))
}

/// The header that hides the length of the request: letters that HTTP/2 does not make shorter.
fn padding() -> String {
    let mut bytes = [0; 16];
    random(&mut bytes);
    let first = bytes.iter().map(|byte| char::from(b"!#$()+<>?@[]^`{}"[usize::from(byte & 15)]));
    first.chain(std::iter::repeat_n('~', dice(14, 45))).collect()
}

struct Padded<S> {
    inner: S,
    outbox: Outbox,
    inbox: Inbox,
    written: usize,
    read: usize,
    header: Vec<u8>,
    data: usize,
    padding: usize,
}

impl<S: Pipe> Padded<S> {
    fn new(inner: S) -> Self {
        let (outbox, inbox) = (Outbox::default(), Inbox::default());
        Self { inner, outbox, inbox, written: 0, read: 0, header: Vec::new(), data: 0, padding: 0 }
    }
}

impl<S: Pipe> AsyncRead for Padded<S> {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            if !this.inbox.is_empty() {
                this.inbox.give(into);
                return Poll::Ready(Ok(()));
            }
            if this.read == PADDED {
                return Pin::new(&mut this.inner).poll_read(cx, into);
            }
            let most = match (this.data, this.padding) {
                (0, 0) => 3 - this.header.len(),
                (0, padding) => padding,
                (data, _) => data.min(4096),
            };
            let mut chunk = [0; 4096];
            let mut came = ReadBuf::new(&mut chunk[..most]);
            ready!(Pin::new(&mut this.inner).poll_read(cx, &mut came))?;
            let came = came.filled();
            if came.is_empty() {
                return Poll::Ready(Ok(()));
            }
            match (this.data, this.padding) {
                (0, 0) => {
                    this.header.extend_from_slice(came);
                    let [d1, d2, padding] = this.header[..] else { continue };
                    this.data = u16::from_be_bytes([d1, d2]).into();
                    this.padding = padding.into();
                }
                (0, _) => this.padding -= came.len(),
                _ => {
                    this.inbox.fill().extend_from_slice(came);
                    this.data -= came.len();
                }
            }
            if this.data == 0 && this.padding == 0 {
                this.header.clear();
                this.read += 1;
            }
        }
    }
}

impl<S: Pipe> AsyncWrite for Padded<S> {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        if this.written == PADDED {
            return Pin::new(&mut this.inner).poll_write(cx, data);
        }
        this.written += 1;
        let size = data.len().min(BLOCK_MOST);
        let padding = dice(0, 255);
        let mut block = (size as u16).to_be_bytes().to_vec();
        block.push(padding as u8);
        block.extend_from_slice(&data[..size]);
        block.resize(block.len() + padding, 0);
        this.outbox.put(&block);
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

    #[tokio::test]
    async fn two_ends_understand_each_other_past_the_padded_messages() {
        let (here, there) = tokio::io::duplex(1 << 20);
        let mut ours = Padded::new(here);
        let mut theirs = Padded::new(there);
        for number in 0..2 * PADDED as u8 {
            ours.write_all(&[number; 300]).await.unwrap();
            ours.flush().await.unwrap();
            let mut came = [0; 300];
            theirs.read_exact(&mut came).await.unwrap();
            assert_eq!(came, [number; 300]);
        }
        assert_eq!((ours.written, theirs.read), (PADDED, PADDED));
    }

    #[test]
    fn the_padding_header_is_as_naive_makes_it() {
        let header = padding();
        assert!((30..62).contains(&header.len()), "{header}");
        assert!(header.ends_with("~~~~"));
    }
}
