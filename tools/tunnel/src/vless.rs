//! VLESS: who we are and where to, in a few bytes, and then only the data. https://xtls.github.io/en/development/
//!
//! It hides nothing by itself; what hides it is TLS or REALITY around. XTLS Vision, the flow most servers ask for, pads
//! the first messages, so that their lengths do not give away a TLS connection inside another one, and then lets the
//! server send what is already encrypted without encrypting it once more.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, ready};

use ring::digest;
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};

use crate::link::{Kind, Link, Trouble};
use crate::pipe::{Inbox, Outbox, Pipe, Shell, dial};
use crate::reality::{self, Server};
use crate::sealed::{self, Settings};
use crate::tls::{self, Trust};
use crate::web::{dice, from_base64};
use crate::{h2, ws};

const VISION: &str = "xtls-rprx-vision";

/// What a link asks for, once it is clear that we can do it.
struct Plan {
    user: [u8; 16],
    sealed: Option<Settings>,
    vision: bool,
    way: Way,
}

/// How the data goes over the connection.
#[derive(Clone, Copy, PartialEq)]
enum Way {
    Straight,
    WebSocket,
    Http2,
}

fn plan(link: &Link) -> Result<Plan, Trouble> {
    let user = user(&link.user)?;
    let sealed = Settings::parse(link.get("encryption"))?;
    let vision = match link.get("flow") {
        "" | "none" => false,
        VISION | "xtls-rprx-vision-udp443" => true,
        other => return Err(Trouble::new("kind", format!("flow={other}"))),
    };
    let way = match link.get("type") {
        "" | "tcp" | "raw" if matches!(link.get("headertype"), "" | "none") => Way::Straight,
        "ws" | "websocket" => Way::WebSocket,
        "xhttp" | "splithttp" if matches!(link.get("mode"), "" | "auto" | "stream-one") => Way::Http2,
        other => return Err(Trouble::new("kind", format!("type={other} {}", link.get("mode")))),
    };
    match link.get("security") {
        "reality" => drop(server(link)?),
        "" | "none" | "tls" => {}
        other => return Err(Trouble::new("kind", format!("security={other}"))),
    }
    if vision && sealed.is_none() && (matches!(link.get("security"), "" | "none") || way != Way::Straight) {
        return Err(Trouble::new("link", "Vision needs encryption right under it"));
    }
    Ok(Plan { user, sealed, vision, way })
}

/// Whether we can do what the link asks for. Links of other kinds have nothing to ask.
pub fn fits(link: &Link) -> Result<(), Trouble> {
    if link.kind == Kind::Vless { plan(link).map(drop) } else { Ok(()) }
}

pub async fn open(link: &Link, trust: &Trust, to: &(String, u16)) -> Result<Box<dyn Pipe>, Trouble> {
    let Plan { user, sealed, vision, way } = plan(link)?;
    let tcp = dial(link).await?;
    let mut shell: Box<dyn Shell> = match link.get("security") {
        "tls" => Box::new(tls::connect(tcp, link.sni(), trust, &protocols(link, way)).await?),
        "reality" => Box::new(reality::connect(tcp, &server(link)?).await?),
        _ => Box::new(tcp),
    };
    shell = match way {
        Way::Straight => shell,
        Way::WebSocket => Box::new(ws::open(shell, link).await?),
        Way::Http2 => Box::new(h2::open(shell, link).await?),
    };
    if let Some(settings) = &sealed {
        shell = Box::new(sealed::open(shell, settings).await?);
    }
    let request = request(&user, vision, to);
    if vision { Ok(Box::new(Vision::new(shell, request, user))) } else { Ok(Box::new(Vless::new(shell, request))) }
}

/// What to say in TLS that we shall speak. Those who go straight say the same as a browser.
fn protocols(link: &Link, way: Way) -> Vec<&str> {
    match (way, link.get("alpn")) {
        (Way::WebSocket, _) => vec!["http/1.1"],
        (Way::Http2, _) => vec!["h2"],
        (Way::Straight, "") => vec!["h2", "http/1.1"],
        (Way::Straight, names) => names.split(',').collect(),
    }
}

fn server(link: &Link) -> Result<Server, Trouble> {
    let key = from_base64(link.any(&["pbk", "publickey", "password"]));
    let short = link.any(&["sid", "shortid"]);
    let mut short_id = [0; 8];
    if short.len() > 16 || short.len() % 2 == 1 {
        return Err(Trouble::new("link", "sid"));
    }
    for (place, byte) in short_id.iter_mut().enumerate().take(short.len() / 2) {
        let hex = short.get(2 * place..2 * place + 2).and_then(|hex| u8::from_str_radix(hex, 16).ok());
        *byte = hex.ok_or_else(|| Trouble::new("link", "sid"))?;
    }
    let key = key.and_then(|key| key.try_into().ok()).ok_or_else(|| Trouble::new("link", "pbk"))?;
    Ok(Server { name: link.sni().to_string(), key, short_id })
}

/// The id is a UUID; anything else, up to thirty letters, servers turn into one in the same way.
fn user(text: &str) -> Result<[u8; 16], Trouble> {
    let hex: String = text.chars().filter(|letter| *letter != '-').collect();
    if hex.len() == 32 && hex.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        let number = u128::from_str_radix(&hex, 16).map_err(|error| Trouble::new("link", error))?;
        return Ok(number.to_be_bytes());
    }
    if text.len() > 30 {
        return Err(Trouble::new("link", "the id is not a UUID"));
    }
    let named = [&[0; 16][..], text.as_bytes()].concat();
    let hash = digest::digest(&digest::SHA1_FOR_LEGACY_USE_ONLY, &named);
    let mut id: [u8; 16] = hash.as_ref()[..16].try_into().expect("sixteen bytes");
    id[6] = id[6] & 0x0f | 0x50;
    id[8] = id[8] & 0x3f | 0x80;
    Ok(id)
}

/// Where to, as VLESS writes it.
fn request(user: &[u8; 16], flow: bool, to: &(String, u16)) -> Vec<u8> {
    let mut out = vec![0];
    out.extend(user);
    if flow {
        // A protobuf message of one field: the name of the flow.
        out.extend([2 + VISION.len() as u8, 0x0a, VISION.len() as u8]);
        out.extend(VISION.as_bytes());
    } else {
        out.push(0);
    }
    out.push(1);
    out.extend(to.1.to_be_bytes());
    out.extend([2, to.0.len() as u8]);
    out.extend(to.0.as_bytes());
    out
}

/// The server's answer begins with its version and the length of what it adds.
#[derive(Default)]
struct Answer {
    seen: usize,
    skip: usize,
}

impl Answer {
    /// The part of `data` that is after the answer's own header.
    fn strip<'a>(&mut self, mut data: &'a [u8]) -> &'a [u8] {
        while let Some((first, rest)) = data.split_first().filter(|_| self.seen < 2 + self.skip) {
            if self.seen == 1 {
                self.skip = usize::from(*first);
            }
            self.seen += 1;
            data = rest;
        }
        data
    }

    fn over(&self) -> bool {
        self.seen >= 2 + self.skip && self.seen >= 2
    }
}

/// VLESS without a flow: the request goes ahead of the first data, the header of the answer is taken off.
struct Vless<S> {
    inner: S,
    request: Vec<u8>,
    outbox: Outbox,
    answer: Answer,
}

impl<S: Pipe> Vless<S> {
    fn new(inner: S, request: Vec<u8>) -> Self {
        Self { inner, request, outbox: Outbox::default(), answer: Answer::default() }
    }
}

impl<S: Pipe> AsyncRead for Vless<S> {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        while !this.answer.over() {
            let mut byte = [0];
            let mut one = ReadBuf::new(&mut byte);
            ready!(Pin::new(&mut this.inner).poll_read(cx, &mut one))?;
            if one.filled().is_empty() {
                return Poll::Ready(Ok(()));
            }
            this.answer.strip(&byte);
        }
        Pin::new(&mut this.inner).poll_read(cx, into)
    }
}

impl<S: Pipe> AsyncWrite for Vless<S> {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        if this.request.is_empty() {
            return Pin::new(&mut this.inner).poll_write(cx, data);
        }
        let first = [&std::mem::take(&mut this.request), data].concat();
        this.outbox.put(&first);
        if let Poll::Ready(sent) = this.outbox.poll_empty(cx, &mut this.inner) {
            sent?;
        }
        Poll::Ready(Ok(data.len()))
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

/// What a padded block says about the next one: it is padded too; it is not; it is not even in TLS.
const MORE: u8 = 0;
const LAST: u8 = 1;
const BARE: u8 = 2;
/// After this many messages there is nothing left to hide.
const PADDED_MOST: usize = 8;
/// The most data in a padded block: the server keeps them in 8 KB.
const BLOCK_MOST: usize = 8192 - 21;

/// Takes padded blocks apart.
enum Unpad {
    /// Nothing has come yet: the first block begins with our id.
    Start(Vec<u8>),
    /// The header of a block: what comes next, how much data, how much padding.
    Header(Vec<u8>),
    Body {
        next: u8,
        data: usize,
        padding: usize,
    },
    Over,
}

impl Unpad {
    /// Data out of what came; `true` — from the next record on it is not in TLS any more.
    fn take(&mut self, user: &[u8; 16], mut came: &[u8], out: &mut Vec<u8>) -> bool {
        while !came.is_empty() {
            match self {
                Self::Start(held) => {
                    let size = came.len().min(16 - held.len());
                    held.extend_from_slice(&came[..size]);
                    came = &came[size..];
                    if held.len() < 16 && user.starts_with(held) {
                        continue;
                    }
                    if held.as_slice() == user {
                        *self = Self::Header(Vec::new());
                    } else {
                        // The server does not pad.
                        out.append(held);
                        *self = Self::Over;
                    }
                }
                Self::Header(held) => {
                    held.push(came[0]);
                    came = &came[1..];
                    if let [next, d1, d2, p1, p2] = held[..] {
                        let (data, padding) = (u16::from_be_bytes([d1, d2]), u16::from_be_bytes([p1, p2]));
                        *self = Self::Body { next, data: data.into(), padding: padding.into() };
                    }
                }
                Self::Body { next, data, padding } => {
                    let size = came.len().min(*data);
                    out.extend_from_slice(&came[..size]);
                    *data -= size;
                    came = &came[size..];
                    let size = came.len().min(*padding);
                    *padding -= size;
                    came = &came[size..];
                    if *data == 0 && *padding == 0 {
                        let next = *next;
                        *self = if next == MORE { Self::Header(Vec::new()) } else { Self::Over };
                        if next == BARE {
                            out.extend_from_slice(came);
                            return true;
                        }
                    }
                }
                Self::Over => {
                    out.extend_from_slice(came);
                    break;
                }
            }
        }
        false
    }
}

/// VLESS with the Vision flow.
struct Vision<S> {
    inner: S,
    user: [u8; 16],
    request: Vec<u8>,
    outbox: Outbox,
    padded: usize,
    answer: Answer,
    unpad: Unpad,
    inbox: Inbox,
}

impl<S: Shell> Vision<S> {
    fn new(inner: S, request: Vec<u8>, user: [u8; 16]) -> Self {
        Self {
            inner,
            user,
            request,
            outbox: Outbox::default(),
            padded: 0,
            answer: Answer::default(),
            unpad: Unpad::Start(Vec::new()),
            inbox: Inbox::default(),
        }
    }

    /// A block with the data and as much padding as Xray would add.
    fn block(&mut self, data: &[u8]) -> Vec<u8> {
        let encrypted = data.starts_with(&[0x17, 3, 3]);
        self.padded += 1;
        let next = if encrypted || self.padded == PADDED_MOST { LAST } else { MORE };
        let padding = if data.len() < 900 { dice(900, 1399) - data.len() } else { dice(0, 255) };
        let padding = padding.min(BLOCK_MOST - data.len());
        let mut block = std::mem::take(&mut self.request);
        if self.padded == 1 {
            block.extend(self.user);
        }
        block.push(next);
        block.extend((data.len() as u16).to_be_bytes());
        block.extend((padding as u16).to_be_bytes());
        block.extend_from_slice(data);
        block.resize(block.len() + padding, 0);
        if next == LAST {
            self.padded = PADDED_MOST;
        }
        block
    }
}

impl<S: Shell> AsyncRead for Vision<S> {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            if !this.inbox.is_empty() {
                this.inbox.give(into);
                return Poll::Ready(Ok(()));
            }
            if matches!(this.unpad, Unpad::Over) {
                return Pin::new(&mut this.inner).poll_read(cx, into);
            }
            let mut chunk = [0; 4096];
            let mut came = ReadBuf::new(&mut chunk);
            ready!(Pin::new(&mut this.inner).poll_read(cx, &mut came))?;
            if came.filled().is_empty() {
                return Poll::Ready(Ok(()));
            }
            let data = this.answer.strip(came.filled());
            if this.unpad.take(&this.user, data, this.inbox.fill()) {
                this.inner.read_bare();
            }
        }
    }
}

impl<S: Shell> AsyncWrite for Vision<S> {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        if this.padded == PADDED_MOST {
            return Pin::new(&mut this.inner).poll_write(cx, data);
        }
        let size = data.len().min(BLOCK_MOST);
        let block = this.block(&data[..size]);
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
    use super::*;

    const USER: [u8; 16] = *b"sixteen letters!";

    fn block(next: u8, data: &[u8], padding: usize) -> Vec<u8> {
        let mut out = vec![next];
        out.extend((data.len() as u16).to_be_bytes());
        out.extend((padding as u16).to_be_bytes());
        out.extend(data);
        out.resize(out.len() + padding, 7);
        out
    }

    #[test]
    fn blocks_come_apart_however_the_wire_cuts_them() {
        let wire = [&USER[..], &block(MORE, b"hello, ", 30), &block(MORE, b"", 5), &block(BARE, b"world", 9)].concat();
        for cut in 1..wire.len() {
            let (mut unpad, mut out, mut bare) = (Unpad::Start(Vec::new()), Vec::new(), false);
            for piece in wire.chunks(cut) {
                assert!(!bare, "nothing comes in TLS after the last block");
                bare = unpad.take(&USER, piece, &mut out);
            }
            assert!(bare);
            assert_eq!(out, b"hello, world");
        }
    }

    #[test]
    fn after_the_last_block_the_rest_is_data() {
        let wire = [&USER[..], &block(LAST, b"one", 4), b" two"].concat();
        let (mut unpad, mut out) = (Unpad::Start(Vec::new()), Vec::new());
        assert!(!unpad.take(&USER, &wire, &mut out));
        assert!(!unpad.take(&USER, b" three", &mut out));
        assert_eq!(out, b"one two three");
    }

    #[test]
    fn a_server_that_does_not_pad_is_read_as_it_is() {
        for wire in [&b"HTTP/1.1 200 OK"[..], b"sixty"] {
            let (mut unpad, mut out) = (Unpad::Start(Vec::new()), Vec::new());
            unpad.take(&USER, wire, &mut out);
            assert_eq!(out, wire);
        }
    }

    #[test]
    fn the_answer_loses_only_its_header() {
        let mut answer = Answer::default();
        assert_eq!(answer.strip(&[0]), b"");
        assert_eq!(answer.strip(&[2, 9]), b"");
        assert!(!answer.over());
        assert_eq!(answer.strip(&[9, 1, 2]), [1, 2]);
        assert!(answer.over());
        assert_eq!(answer.strip(&[3]), [3]);
    }

    #[test]
    fn ids_and_keys() {
        assert_eq!(user("00010203-0405-0607-0809-0a0b0c0d0e0f").unwrap(), std::array::from_fn(|place| place as u8));
        // `xray uuid -i example`
        assert_eq!(user("example").unwrap(), user("feb54431-301b-52bb-a6dd-e1e93e81bb9e").unwrap());
        assert!(user(&"long".repeat(9)).is_err());
    }

    #[test]
    fn the_request_names_the_place() {
        let to = ("api.telegram.org".to_string(), 443);
        let plain = request(&USER, false, &to);
        assert_eq!(plain, [&[0][..], &USER, &[0, 1, 1, 187, 2, 16], b"api.telegram.org"].concat());
        let vision = request(&USER, true, &to);
        assert_eq!(&vision[17..20], [18, 0x0a, 16]);
        assert_eq!(vision.len(), plain.len() + 18);
    }
}
