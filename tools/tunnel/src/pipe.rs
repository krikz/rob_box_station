//! What every way ends with: a two-way stream of bytes. And one whole-record reader, which XTLS Vision needs.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, ready};
use std::time::Duration;

use socket2::{SockRef, TcpKeepalive};
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};
use tokio::net::TcpStream;

use crate::link::{Link, Trouble};

pub trait Pipe: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send + ?Sized> Pipe for T {}

/// Something the data goes through on its way.
pub trait Shell: Pipe {
    /// From the next record on, the bytes come as they are, without encryption. Only what encrypts is ever asked.
    fn read_bare(&mut self) {}
}

impl Shell for TcpStream {}

impl Shell for Box<dyn Shell> {
    fn read_bare(&mut self) {
        (**self).read_bare();
    }
}

/// How long the server may keep silent while the connection is being made.
pub const SILENCE: Duration = Duration::from_secs(8);
/// How long an open connection may give no sign of life. A car leaves the reach of a mast without a goodbye, and nobody
/// behind the door would know: the door itself answers at once.
const GONE: Duration = Duration::from_secs(15);

pub async fn dial(link: &Link) -> Result<TcpStream, Trouble> {
    let place = (link.host.as_str(), link.port);
    match tokio::time::timeout(SILENCE, TcpStream::connect(place)).await {
        Ok(Ok(tcp)) => {
            let _ = tcp.set_nodelay(true);
            let line = SockRef::from(&tcp);
            let _ = line.set_tcp_user_timeout(Some(GONE));
            let _ = line.set_tcp_keepalive(&TcpKeepalive::new().with_time(GONE).with_interval(GONE / 5));
            Ok(tcp)
        }
        Ok(Err(error)) => Err(Trouble::new("silent", error)),
        Err(_) => Err(Trouble::new("silent", "no answer to connect")),
    }
}

/// Waits for `work` no longer than [`SILENCE`]; what it fails with means `word`.
pub async fn hurry<T, E: std::fmt::Display>(
    word: &'static str,
    work: impl Future<Output = Result<T, E>>,
) -> Result<T, Trouble> {
    match tokio::time::timeout(SILENCE, work).await {
        Ok(done) => done.map_err(|error| Trouble::new(word, error)),
        Err(_) => Err(Trouble::new("silent", "the server stopped answering")),
    }
}

/// Bytes on their way out: the first ones may have left already.
#[derive(Default)]
pub struct Outbox {
    held: Vec<u8>,
    sent: usize,
}

impl Outbox {
    pub fn put(&mut self, bytes: &[u8]) {
        self.held.extend_from_slice(bytes);
    }

    /// Everything has to leave before anything new is taken: then what is held stays small.
    pub fn poll_empty<S: AsyncWrite + Unpin>(&mut self, cx: &mut Context<'_>, into: &mut S) -> Poll<io::Result<()>> {
        while self.sent < self.held.len() {
            match ready!(Pin::new(&mut *into).poll_write(cx, &self.held[self.sent..]))? {
                0 => return Poll::Ready(Err(io::ErrorKind::WriteZero.into())),
                sent => self.sent += sent,
            }
        }
        self.held.clear();
        self.sent = 0;
        Poll::Ready(Ok(()))
    }
}

impl io::Write for Outbox {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.put(bytes);
        Ok(bytes.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Bytes that came and are not read yet.
#[derive(Default)]
pub struct Inbox {
    held: Vec<u8>,
    taken: usize,
}

impl Inbox {
    pub fn is_empty(&self) -> bool {
        self.taken == self.held.len()
    }

    /// The place to add to. What was read is forgotten.
    pub fn fill(&mut self) -> &mut Vec<u8> {
        if self.is_empty() {
            self.held.clear();
            self.taken = 0;
        }
        &mut self.held
    }

    pub fn give(&mut self, into: &mut ReadBuf<'_>) {
        let size = into.remaining().min(self.held.len() - self.taken);
        into.put_slice(&self.held[self.taken..self.taken + size]);
        self.taken += size;
    }
}

/// The longest TLS record: 16 KB of data and what encryption adds.
const RECORD_MOST: usize = 16_384 + 256;

/// One TLS record at a time from TCP, never a byte more.
#[derive(Default)]
pub struct Record {
    held: Vec<u8>,
}

impl Record {
    /// The whole record, with its header of five bytes; `None` — the other side has closed the connection.
    pub fn poll_next<S: AsyncRead + Unpin>(
        &mut self,
        cx: &mut Context<'_>,
        from: &mut S,
    ) -> Poll<io::Result<Option<Vec<u8>>>> {
        loop {
            let have = self.held.len();
            let need = match have {
                0..5 => 5,
                _ => 5 + usize::from(u16::from_be_bytes([self.held[3], self.held[4]])),
            };
            if need > 5 + RECORD_MOST {
                return Poll::Ready(Err(io::Error::new(io::ErrorKind::InvalidData, "not a TLS record")));
            }
            if have >= 5 && have == need {
                return Poll::Ready(Ok(Some(std::mem::take(&mut self.held))));
            }
            self.held.resize(need, 0);
            let mut into = ReadBuf::new(&mut self.held[have..]);
            let polled = Pin::new(&mut *from).poll_read(cx, &mut into);
            let came = into.filled().len();
            self.held.truncate(have + came);
            ready!(polled)?;
            if came == 0 {
                return Poll::Ready(match have {
                    0 => Ok(None),
                    _ => Err(io::ErrorKind::UnexpectedEof.into()),
                });
            }
        }
    }
}
