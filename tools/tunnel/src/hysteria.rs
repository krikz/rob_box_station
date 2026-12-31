//! Hysteria 2: QUIC that looks like HTTP/3. https://v2.hysteria.network/docs/developers/Protocol/
//!
//! One connection serves all the doors: a password once, as an HTTP/3 request, and then a stream for each. Only what is
//! needed of HTTP/3 is written here: one request and the status of the answer.

use std::fmt;
use std::io::{self, IoSliceMut};
use std::net::{Ipv4Addr, Ipv6Addr, SocketAddr, UdpSocket};
use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll, ready};
use std::time::Duration;

use blake2::digest::consts::U32;
use blake2::{Blake2b, Digest};
use quinn::crypto::rustls::QuicClientConfig;
use quinn::udp::{RecvMeta, Transmit};
use quinn::{AsyncUdpSocket, Connection, Endpoint, EndpointConfig, Runtime, SendStream, TokioRuntime, UdpPoller};
use tokio::io::{AsyncRead, AsyncReadExt};
use tokio::sync::Mutex;

use crate::link::{Link, Trouble};
use crate::pipe::{Pipe, hurry};
use crate::tls::{self, Trust};
use crate::web::{dice, digits, prefixed, random};

/// `HyOK`: the server's own answer to the right password.
const WELCOME: &[u8] = b"233";
/// What a stream to an address begins with.
const TCP_REQUEST: u64 = 0x401;

#[derive(Default)]
pub struct Session(Mutex<Option<Held>>);

struct Held {
    connection: Connection,
    /// HTTP/3 breaks off if this one is closed.
    _control: SendStream,
}

impl Session {
    pub async fn open(&self, link: &Link, trust: &Trust, to: &(String, u16)) -> Result<Box<dyn Pipe>, Trouble> {
        let mut held = self.0.lock().await;
        // The phone has changed the network, the server has restarted: then the old connection is only an attempt.
        if let Some(old) = held.as_ref().filter(|old| old.connection.close_reason().is_none())
            && let Ok(pipe) = stream(&old.connection, to).await
        {
            return Ok(pipe);
        }
        *held = None;
        let new = connect(link, trust).await?;
        let pipe = stream(&new.connection, to).await?;
        *held = Some(new);
        Ok(pipe)
    }
}

async fn connect(link: &Link, trust: &Trust) -> Result<Held, Trouble> {
    let server = tokio::net::lookup_host((link.host.as_str(), link.port)).await;
    let server = server.map_err(|error| Trouble::new("silent", error))?.next();
    let server = server.ok_or_else(|| Trouble::new("silent", "the name has no address"))?;
    let here: SocketAddr = match server {
        SocketAddr::V4(_) => (Ipv4Addr::UNSPECIFIED, 0).into(),
        SocketAddr::V6(_) => (Ipv6Addr::UNSPECIFIED, 0).into(),
    };
    let runtime = Arc::new(TokioRuntime);
    let socket = UdpSocket::bind(here).and_then(|socket| runtime.wrap_udp_socket(socket));
    let socket = socket.map_err(|error| Trouble::new("silent", error))?;
    let socket: Arc<dyn AsyncUdpSocket> = match link.get("obfs") {
        "" | "none" => socket,
        "salamander" => Arc::new(Salamander { inner: socket, password: link.get("obfs-password").into() }),
        other => return Err(Trouble::new("kind", format!("obfs={other}"))),
    };
    let endpoint = Endpoint::new_with_abstract_socket(EndpointConfig::default(), None, socket, runtime);
    let endpoint = endpoint.map_err(|error| Trouble::new("silent", error))?;

    let settings = QuicClientConfig::try_from(tls::settings(trust, &["h3"])?);
    let mut settings = quinn::ClientConfig::new(Arc::new(settings.map_err(|error| Trouble::new("tls", error))?));
    let mut transport = quinn::TransportConfig::default();
    transport.keep_alive_interval(Some(Duration::from_secs(10)));
    transport.max_idle_timeout(Some(Duration::from_secs(30).try_into().expect("half a minute")));
    transport.stream_receive_window((1u32 << 19).into());
    transport.receive_window((1u32 << 20).into());
    settings.transport_config(Arc::new(transport));

    let connecting =
        endpoint.connect_with(settings, server, link.sni()).map_err(|error| Trouble::new("link", error))?;
    let connection = match hurry("tls", connecting).await {
        Err(trouble) if trouble.detail.contains("timed out") => return Err(Trouble::new("silent", trouble.detail)),
        done => done?,
    };
    let control = hurry("password", greet(&connection, &link.user)).await?;
    Ok(Held { connection, _control: control })
}

/// Shows the password. The answer to a wrong one is what a web site would say: no such page.
async fn greet(connection: &Connection, password: &str) -> io::Result<SendStream> {
    let mut control = connection.open_uni().await?;
    // A control stream and its first message, settings, with none.
    control.write_all(&[0, 4, 0]).await?;
    let (mut send, mut receive) = connection.open_bi().await?;
    let mut fields = vec![0, 0];
    // From the table every HTTP/3 has: POST, https, and the names of the next two fields (RFC 9204, appendix A).
    fields.extend([0xc0 | 20, 0xc0 | 23]);
    fields.push(0x50);
    fields.extend(prefixed(b"hysteria"));
    fields.push(0x51);
    fields.extend(prefixed(b"/auth"));
    for (name, value) in [("hysteria-auth", password), ("hysteria-cc-rx", "0"), ("hysteria-padding", &filler())] {
        // A name of our own: three bits for its length, and the rest of it in the next byte.
        fields.extend([0x27, name.len() as u8 - 7]);
        fields.extend(name.as_bytes());
        fields.extend(prefixed(value.as_bytes()));
    }
    send.write_all(&[&[1][..], &number(fields.len() as u64), &fields].concat()).await?;
    send.finish()?;
    loop {
        let kind = read_number(&mut receive).await?;
        let size = read_number(&mut receive).await?;
        if size > 65_536 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let mut body = vec![0; size as usize];
        receive.read_exact(&mut body).await.map_err(io::Error::other)?;
        if kind == 1 {
            return match status(&body).as_deref() {
                Some(WELCOME) => Ok(control),
                other => Err(io::Error::other(format!("HTTP {}", String::from_utf8_lossy(other.unwrap_or(b"?"))))),
            };
        }
    }
}

/// The status of an answer. It comes first, by the rules: from the table whole, or its name from there and three digits.
fn status(fields: &[u8]) -> Option<Vec<u8>> {
    /// Places of `:status` in the table, and what it is there.
    #[rustfmt::skip]
    const KNOWN: [(u8, &[u8]); 14] = [
        (24, b"103"), (25, b"200"), (26, b"304"), (27, b"404"), (28, b"503"), (63, b"100"), (64, b"204"),
        (65, b"206"), (66, b"302"), (67, b"400"), (68, b"403"), (69, b"421"), (70, b"425"), (71, b"500"),
    ];
    let line = fields.get(2..)?;
    let first = *line.first()?;
    if first & 0xc0 == 0xc0 {
        let place = match first & 63 {
            63 => 63 + line.get(1)?,
            place => place,
        };
        return KNOWN.iter().find(|(known, _)| *known == place).map(|(_, code)| code.to_vec());
    }
    if first & 0xd0 != 0x50 {
        return None;
    }
    digits(if first & 15 == 15 { line.get(2..)? } else { &line[1..] })
}

async fn stream(connection: &Connection, to: &(String, u16)) -> Result<Box<dyn Pipe>, Trouble> {
    let opened = async {
        let (mut send, mut receive) = connection.open_bi().await?;
        let (address, filler) = (format!("{}:{}", to.0, to.1), filler());
        let request = [
            &number(TCP_REQUEST)[..],
            &number(address.len() as u64),
            address.as_bytes(),
            &number(filler.len() as u64),
            filler.as_bytes(),
        ];
        send.write_all(&request.concat()).await?;
        let refused = receive.read_u8().await? != 0;
        let mut said = [Vec::new(), Vec::new()];
        for part in &mut said {
            let size = read_number(&mut receive).await?.min(65_536);
            part.resize(size as usize, 0);
            receive.read_exact(part).await.map_err(io::Error::other)?;
        }
        if refused {
            return Err(io::Error::other(String::from_utf8_lossy(&said[0]).into_owned()));
        }
        Ok((receive, send))
    };
    let (receive, send) = hurry("silent", opened).await?;
    Ok(Box::new(tokio::io::join(receive, send)))
}

/// Letters that mean nothing: with them the length of a message says nothing either.
fn filler() -> String {
    "x".repeat(dice(64, 512))
}

/// A number as QUIC writes it: the first two bits say how many bytes it takes.
fn number(value: u64) -> Vec<u8> {
    match value {
        0..64 => vec![value as u8],
        64..16_384 => (value as u16 | 0x4000).to_be_bytes().to_vec(),
        _ => (value as u32 | 0x8000_0000).to_be_bytes().to_vec(),
    }
}

async fn read_number<S: AsyncRead + Unpin>(from: &mut S) -> io::Result<u64> {
    let first = from.read_u8().await?;
    let mut value = u64::from(first & 63);
    for _ in 1..1 << (first >> 6) {
        value = value << 8 | u64::from(from.read_u8().await?);
    }
    Ok(value)
}

/// `obfs=salamander`: each packet goes as eight random bytes and noise made of them and the password.
struct Salamander {
    inner: Arc<dyn AsyncUdpSocket>,
    password: Vec<u8>,
}

const SALT: usize = 8;

impl Salamander {
    fn noise(&self, salt: &[u8]) -> [u8; 32] {
        Blake2b::<U32>::new().chain_update(&self.password).chain_update(salt).finalize().into()
    }

    fn hide(&self, salt: [u8; SALT], packet: &[u8]) -> Vec<u8> {
        let noise = self.noise(&salt);
        salt.into_iter().chain(packet.iter().zip(noise.iter().cycle()).map(|(byte, noise)| byte ^ noise)).collect()
    }

    /// Several packets of `stride` bytes one after another, in place → how many bytes are left.
    fn reveal(&self, held: &mut [u8], size: usize, stride: usize) -> usize {
        let (mut from, mut to) = (0, 0);
        while from < size {
            let end = size.min(from + stride.max(1));
            if end - from > SALT {
                let noise = self.noise(&held[from..from + SALT]);
                for (place, noise) in (from + SALT..end).zip(noise.iter().cycle()) {
                    held[to] = held[place] ^ noise;
                    to += 1;
                }
            }
            from = end;
        }
        to
    }
}

impl fmt::Debug for Salamander {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        out.write_str("Salamander")
    }
}

impl AsyncUdpSocket for Salamander {
    fn create_io_poller(self: Arc<Self>) -> Pin<Box<dyn UdpPoller>> {
        self.inner.clone().create_io_poller()
    }

    fn try_send(&self, transmit: &Transmit<'_>) -> io::Result<()> {
        let mut salt = [0; SALT];
        random(&mut salt);
        self.inner.try_send(&Transmit {
            destination: transmit.destination,
            ecn: transmit.ecn,
            contents: &self.hide(salt, transmit.contents),
            segment_size: None,
            src_ip: transmit.src_ip,
        })
    }

    fn poll_recv(
        &self,
        cx: &mut Context<'_>,
        into: &mut [IoSliceMut<'_>],
        about: &mut [RecvMeta],
    ) -> Poll<io::Result<usize>> {
        let count = ready!(self.inner.poll_recv(cx, into, about))?;
        for (held, about) in into.iter_mut().zip(about).take(count) {
            about.len = self.reveal(held, about.len, about.stride);
            about.stride = about.stride.saturating_sub(SALT);
        }
        Poll::Ready(Ok(count))
    }

    fn local_addr(&self) -> io::Result<SocketAddr> {
        self.inner.local_addr()
    }

    /// The system may glue several packets that came into one buffer: it has to be big enough.
    fn max_receive_segments(&self) -> usize {
        self.inner.max_receive_segments()
    }

    fn may_fragment(&self) -> bool {
        self.inner.may_fragment()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_as_quic_writes_them() {
        assert_eq!(number(37), [0x25]);
        assert_eq!(number(TCP_REQUEST), [0x44, 0x01]);
        assert_eq!(number(494_878_333), [0x9d, 0x7f, 0x3e, 0x7d]);
    }

    #[test]
    fn a_status_is_read_however_it_is_written() {
        assert_eq!(status(&[0, 0, 0xc0 | 25, 1, 2]).unwrap(), b"200");
        assert_eq!(status(&[0, 0, 0xff, 4]).unwrap(), b"400");
        assert_eq!(status(&[0, 0, 0x5f, 9, 3, b'2', b'3', b'3']).unwrap(), WELCOME);
        // 2 is 00010, 3 is 011001, and ones to the end of the byte.
        assert_eq!(status(&[0, 0, 0x5f, 9, 0x83, 0x13, 0x2c, 0xff]).unwrap(), WELCOME);
        assert_eq!(status(&[0, 0, 0x27, 1]), None);
    }

    #[tokio::test]
    async fn salamander_hides_and_reveals_glued_packets() {
        let socket = TokioRuntime.wrap_udp_socket(UdpSocket::bind("127.0.0.1:0").unwrap()).unwrap();
        let salamander = Salamander { inner: socket, password: b"cry_me_a_r1ver".to_vec() };
        let packets = [vec![1; 100], vec![2; 100], vec![3; 40]];
        let mut wire: Vec<u8> =
            packets.iter().zip(b"abc").flat_map(|(packet, salt)| salamander.hide([*salt; SALT], packet)).collect();
        assert!(!wire.windows(8).any(|window| window == [1; 8]));
        let size = wire.len();
        let left = salamander.reveal(&mut wire, size, 100 + SALT);
        assert_eq!(wire[..left], packets.concat());
    }
}
