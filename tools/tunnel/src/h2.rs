//! XHTTP as a way through: one HTTP/2 request whose body never ends, and an answer like that (`mode=stream-one`).
//! https://github.com/XTLS/Xray-core/discussions/4113
//!
//! Only what one request needs of HTTP/2 (RFC 9113) is here: a connection, a stream, and the windows, so that the server
//! does not send more than there is room for.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, Waker, ready};

use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};

use crate::link::{Link, Trouble};
use crate::pipe::{Inbox, Outbox, Pipe, Shell, hurry};
use crate::web::{AGENT, dice, digits, host, prefixed};

const DATA: u8 = 0;
const HEADERS: u8 = 1;
const RESET: u8 = 3;
const SETTINGS: u8 = 4;
const PING: u8 = 6;
const AWAY: u8 = 7;
const WINDOW: u8 = 8;
const CONTINUATION: u8 = 9;
/// Flags: the last frame of the stream, or an answer to settings and pings; the last of the headers; padded; with a priority.
const END: u8 = 1;
const WHOLE: u8 = 4;
const PADDED: u8 = 8;
const PRIORITY: u8 = 32;
/// The most the server may send before we have read it.
const ROOM: u32 = 1 << 20;
/// The window both sides have before they agree on another.
const FIRST_WINDOW: i64 = 65_535;
const FRAME_MOST: usize = 16_384;

pub struct H2<S> {
    inner: S,
    outbox: Outbox,
    inbox: Inbox,
    /// The frame being read: nine bytes about it, then all the rest.
    frame: Vec<u8>,
    status: Option<Vec<u8>>,
    /// How much may be sent: over the whole connection and in our stream, and what the server gives a stream at first.
    connection: i64,
    stream: i64,
    initial: i64,
    /// Read, but the server does not know it yet.
    read: u32,
    /// Who waits for the window to open.
    waiting: Option<Waker>,
    ended: bool,
}

pub async fn open<S: Pipe>(inner: S, link: &Link) -> Result<H2<S>, Trouble> {
    let mut h2 = H2 {
        inner,
        outbox: Outbox::default(),
        inbox: Inbox::default(),
        frame: Vec::new(),
        status: None,
        connection: FIRST_WINDOW,
        stream: FIRST_WINDOW,
        initial: FIRST_WINDOW,
        read: 0,
        waiting: None,
        ended: false,
    };
    h2.outbox.put(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n");
    // No table for headers, nothing uninvited, and how much room there is.
    let settings = [&[0, 1, 0, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0, 4][..], &ROOM.to_be_bytes()].concat();
    h2.put(SETTINGS, 0, 0, &settings);
    h2.put(WINDOW, 0, 0, &(ROOM - FIRST_WINDOW as u32).to_be_bytes());
    h2.put(HEADERS, WHOLE, 1, &request(host(link), link.get("path")));
    hurry("web", std::future::poll_fn(|cx| h2.outbox.poll_empty(cx, &mut h2.inner))).await?;
    Ok(h2)
}

/// The headers of the request. The server checks two of them: the path, and that `Referer` is padded.
fn request(host: &str, path: &str) -> Vec<u8> {
    let (path, query) = path.split_once('?').unwrap_or((path, ""));
    let slash = if path.starts_with('/') { "" } else { "/" };
    let end = if path.ends_with('/') || path.is_empty() { "" } else { "/" };
    let path = format!("{slash}{path}{end}");
    let mark = if query.is_empty() { "" } else { "?" };
    let referer = format!("https://{host}{path}?x_padding={}", "X".repeat(dice(100, 1000)));
    // POST, https, and the names of the next two are in the table that every HTTP/2 has (RFC 7541, appendix A).
    let mut out = vec![0x83, 0x87, 0x01];
    out.extend(prefixed(host.as_bytes()));
    out.push(0x04);
    out.extend(prefixed(format!("{path}{mark}{query}").as_bytes()));
    for (name, value) in [("user-agent", AGENT), ("content-type", "application/grpc"), ("referer", &referer)] {
        out.push(0);
        out.extend(prefixed(name.as_bytes()));
        out.extend(prefixed(value.as_bytes()));
    }
    out
}

/// The status of the answer, the first of its headers.
fn status(mut fields: &[u8]) -> Option<Vec<u8>> {
    const KNOWN: [&[u8]; 7] = [b"200", b"204", b"206", b"304", b"400", b"404", b"500"];
    // The size of the table of headers, which we have asked to be zero.
    while fields.first()? & 0xe0 == 0x20 {
        fields = &fields[1..];
    }
    match fields.first()? {
        known @ 0x88..=0x8e => Some(KNOWN[usize::from(known - 0x88)].to_vec()),
        0x08 | 0x18 | 0x48 => digits(&fields[1..]),
        _ => None,
    }
}

fn wrong(what: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, what.into())
}

impl<S: Pipe> H2<S> {
    fn put(&mut self, kind: u8, flags: u8, stream: u32, body: &[u8]) {
        self.outbox.put(&(body.len() as u32).to_be_bytes()[1..]);
        self.outbox.put(&[kind, flags]);
        self.outbox.put(&stream.to_be_bytes());
        self.outbox.put(body);
    }

    /// The whole next frame is in `self.frame`; `false` — the connection is over.
    fn poll_frame(&mut self, cx: &mut Context<'_>) -> Poll<io::Result<bool>> {
        loop {
            let have = self.frame.len();
            let need = match have {
                0..9 => 9,
                _ => 9 + u32::from_be_bytes([0, self.frame[0], self.frame[1], self.frame[2]]) as usize,
            };
            if need > 9 + FRAME_MOST {
                return Poll::Ready(Err(wrong("not HTTP/2")));
            }
            if have >= 9 && have == need {
                return Poll::Ready(Ok(true));
            }
            self.frame.resize(need, 0);
            let mut into = ReadBuf::new(&mut self.frame[have..]);
            let polled = Pin::new(&mut self.inner).poll_read(cx, &mut into);
            let came = into.filled().len();
            self.frame.truncate(have + came);
            ready!(polled)?;
            if came == 0 {
                return Poll::Ready(Ok(false));
            }
        }
    }

    fn take(&mut self) -> io::Result<()> {
        let frame = std::mem::take(&mut self.frame);
        let (kind, flags) = (frame[3], frame[4]);
        let ours = frame[5..9] == [0, 0, 0, 1];
        let mut body = &frame[9..];
        if matches!(kind, DATA | HEADERS) && flags & PADDED != 0 {
            let padding = body.split_off_first().map_or(0, |padding| usize::from(*padding));
            body = body.get(..body.len().saturating_sub(padding)).unwrap_or_default();
        }
        match kind {
            DATA if ours => {
                self.inbox.fill().extend_from_slice(body);
                // Padding takes room too.
                self.read += frame.len() as u32 - 9;
                self.ended |= flags & END != 0;
            }
            HEADERS if ours => {
                if flags & PRIORITY != 0 {
                    body = body.get(5..).unwrap_or_default();
                }
                if self.status.is_none() {
                    let status = status(body).unwrap_or_default();
                    if status != b"200" {
                        return Err(wrong(format!("HTTP {}", String::from_utf8_lossy(&status))));
                    }
                    self.status = Some(status);
                }
                self.ended |= flags & END != 0;
            }
            RESET if ours => return Err(io::ErrorKind::ConnectionReset.into()),
            AWAY => self.ended = true,
            SETTINGS if flags & END == 0 => {
                for setting in body.chunks_exact(6) {
                    if setting[..2] == [0, 4] {
                        let window = i64::from(u32::from_be_bytes([setting[2], setting[3], setting[4], setting[5]]));
                        self.stream += window - self.initial;
                        self.initial = window;
                    }
                }
                self.put(SETTINGS, END, 0, b"");
                self.wake();
            }
            PING if flags & END == 0 => self.put(PING, END, 0, body),
            WINDOW => {
                let more = body.try_into().map_or(0, |bytes| i64::from(u32::from_be_bytes(bytes) & 0x7fff_ffff));
                *if ours { &mut self.stream } else { &mut self.connection } += more;
                self.wake();
            }
            CONTINUATION => {}
            _ => {}
        }
        Ok(())
    }

    fn wake(&mut self) {
        if let Some(waker) = self.waiting.take() {
            waker.wake();
        }
    }
}

impl<S: Pipe> Shell for H2<S> {}

impl<S: Pipe> AsyncRead for H2<S> {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            if !this.inbox.is_empty() {
                this.inbox.give(into);
                if this.inbox.is_empty() && this.read > ROOM / 4 {
                    let read = std::mem::take(&mut this.read).to_be_bytes();
                    this.put(WINDOW, 0, 0, &read);
                    this.put(WINDOW, 0, 1, &read);
                    if let Poll::Ready(sent) = this.outbox.poll_empty(cx, &mut this.inner) {
                        sent?;
                    }
                }
                return Poll::Ready(Ok(()));
            }
            if this.ended || !ready!(this.poll_frame(cx))? {
                return Poll::Ready(Ok(()));
            }
            this.take()?;
            // Our answers to settings and pings go when they can.
            if let Poll::Ready(sent) = this.outbox.poll_empty(cx, &mut this.inner) {
                sent?;
            }
        }
    }
}

impl<S: Pipe> AsyncWrite for H2<S> {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        let window = this.connection.min(this.stream).max(0) as usize;
        if window == 0 {
            this.waiting = Some(cx.waker().clone());
            return Poll::Pending;
        }
        let size = data.len().min(window).min(FRAME_MOST);
        this.put(DATA, 0, 1, &data[..size]);
        this.connection -= size as i64;
        this.stream -= size as i64;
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
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    use super::*;

    #[test]
    fn a_status_is_read_however_it_is_written() {
        assert_eq!(status(&[0x88, 1, 2]).unwrap(), b"200");
        assert_eq!(status(&[0x20, 0x8d]).unwrap(), b"404");
        assert_eq!(status(&[0x48, 3, b'4', b'0', b'3']).unwrap(), b"403");
        assert_eq!(status(&[0x00, 3, b'4', b'0', b'3']), None);
    }

    #[test]
    fn the_request_has_the_path_the_server_looks_for() {
        let text = |path: &str| String::from_utf8_lossy(&request("site.test", path)).into_owned();
        assert!(text("/way").contains("\u{5}/way/"));
        assert!(text("way/?a=1").contains("\u{9}/way/?a=1"));
        assert!(text("").contains("\u{1}/"));
        assert!(text("/way").contains(&format!("https://site.test/way/?x_padding={}", "X".repeat(100))));
    }

    #[tokio::test]
    async fn windows_open_and_nothing_is_lost() {
        let (here, mut there) = tokio::io::duplex(1 << 22);
        let link = Link::parse("vless://id@h?path=/way&host=site.test").unwrap();
        let mut h2 = open(here, &link).await.unwrap();
        let frame = |kind: u8, flags: u8, stream: u8, body: &[u8]| {
            [&(body.len() as u32).to_be_bytes()[1..], &[kind, flags, 0, 0, 0, stream], body].concat()
        };
        // A small window at first, then a bigger one; the write waits for it.
        there.write_all(&frame(SETTINGS, 0, 0, &[0, 4, 0, 0, 0, 10])).await.unwrap();
        there.write_all(&frame(HEADERS, WHOLE, 1, &[0x88])).await.unwrap();
        there.write_all(&frame(DATA, PADDED, 1, &[2, b'h', b'i', 0, 0])).await.unwrap();
        let mut two = [0; 2];
        h2.read_exact(&mut two).await.unwrap();
        assert_eq!(&two, b"hi");
        assert_eq!(h2.write(b"fifteen letters").await.unwrap(), 10);
        there.write_all(&frame(WINDOW, 0, 1, &[0, 0, 0, 9])).await.unwrap();
        there.write_all(&frame(DATA, END, 1, b"!")).await.unwrap();
        let mut sent = Box::pin(async {
            let (mut read, mut write) = tokio::io::split(&mut h2);
            let mut rest = Vec::new();
            let (sent, _) = tokio::join!(write.write(b"tters"), read.read_to_end(&mut rest));
            (sent.unwrap(), rest)
        });
        assert_eq!(sent.as_mut().await, (5, b"!".to_vec()));
    }
}
