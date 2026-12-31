//! REALITY: a TLS 1.3 client that the server knows by a mark in its first message.
//!
//! To everybody else the server shows the real site whose name it goes by. The mark is made with the server's public key
//! from the link, and the certificate that comes back is signed with the secret both sides share, not by an authority.
//! Ordinary TLS libraries do not let one put the mark in, hence a client of its own; the primitives are `ring`,
//! `x25519-dalek` and `ml-kem`. The protocol is as in https://github.com/XTLS/REALITY, and the first message looks like
//! Chrome's: servers since 2026 refuse those that do not offer the post-quantum key exchange, as Chrome does.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, ready};
use std::time::{SystemTime, UNIX_EPOCH};

use ml_kem::kem::{Decapsulate, KeyExport};
use ml_kem::ml_kem_768::DecapsulationKey;
use ring::rand::{SecureRandom, SystemRandom};
use ring::{aead, digest, hkdf, hmac, signature};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, ReadBuf};
use tokio::net::TcpStream;
use x25519_dalek::{PublicKey, StaticSecret};

use crate::link::Trouble;
use crate::pipe::{Inbox, Outbox, Record, Shell, hurry};

/// The version of Xray to show: a server may refuse the ones that are too old.
const VERSION: [u8; 3] = [26, 1, 0];
const X25519: u16 = 0x001d;
/// X25519 together with ML-KEM-768: broken only if both are.
const HYBRID: u16 = 0x11ec;
/// What a server answers to an ML-KEM-768 key, before its half of X25519.
const SEALED: usize = 1088;
const HANDSHAKE: u8 = 22;
const ALERT: u8 = 21;
const DATA: u8 = 23;
const CHANGE_CIPHER: u8 = 20;
/// The most plain bytes in one record.
const PLAIN_MOST: usize = 16_384;

/// The server as the link names it.
pub struct Server {
    pub name: String,
    pub key: [u8; 32],
    pub short_id: [u8; 8],
}

struct Suite {
    code: u16,
    seal: &'static aead::Algorithm,
    expand: hkdf::Algorithm,
}

static SUITES: [Suite; 3] = [
    Suite { code: 0x1301, seal: &aead::AES_128_GCM, expand: hkdf::HKDF_SHA256 },
    Suite { code: 0x1302, seal: &aead::AES_256_GCM, expand: hkdf::HKDF_SHA384 },
    Suite { code: 0x1303, seal: &aead::CHACHA20_POLY1305, expand: hkdf::HKDF_SHA256 },
];

impl Suite {
    fn hash(&self) -> &'static digest::Algorithm {
        self.expand.hmac_algorithm().digest_algorithm()
    }

    fn secret(&self, of: &hkdf::Prk, label: &str, context: &[u8]) -> Vec<u8> {
        expand(of, label, context, self.hash().output_len())
    }

    fn prk(&self, secret: &[u8]) -> hkdf::Prk {
        hkdf::Prk::new_less_safe(self.expand, secret)
    }
}

struct Length(usize);

impl hkdf::KeyType for Length {
    fn len(&self) -> usize {
        self.0
    }
}

/// HKDF-Expand-Label of TLS 1.3 (RFC 8446, 7.1).
fn expand(of: &hkdf::Prk, label: &str, context: &[u8], length: usize) -> Vec<u8> {
    let mut info = Vec::with_capacity(10 + label.len() + context.len());
    info.extend((length as u16).to_be_bytes());
    info.push(6 + label.len() as u8);
    info.extend(b"tls13 ");
    info.extend(label.as_bytes());
    info.push(context.len() as u8);
    info.extend(context);
    let mut out = vec![0; length];
    of.expand(&[&info], Length(length)).and_then(|material| material.fill(&mut out)).expect("a short key");
    out
}

/// One direction of the connection: its key and the number of the record.
struct Half {
    suite: &'static Suite,
    secret: Vec<u8>,
    key: aead::LessSafeKey,
    iv: [u8; 12],
    number: u64,
}

impl Half {
    fn new(suite: &'static Suite, secret: Vec<u8>) -> Self {
        let prk = suite.prk(&secret);
        let key = aead::UnboundKey::new(suite.seal, &expand(&prk, "key", b"", suite.seal.key_len()));
        let iv = expand(&prk, "iv", b"", 12).try_into().expect("twelve bytes");
        Self { suite, secret, key: aead::LessSafeKey::new(key.expect("a key of its length")), iv, number: 0 }
    }

    fn nonce(&mut self) -> aead::Nonce {
        let mut nonce = self.iv;
        for (byte, number) in nonce[4..].iter_mut().zip(self.number.to_be_bytes()) {
            *byte ^= number;
        }
        self.number += 1;
        aead::Nonce::assume_unique_for_key(nonce)
    }

    /// Data and what it is → a record ready to be sent.
    fn seal(&mut self, kind: u8, data: &[u8]) -> Vec<u8> {
        let size = (data.len() + 1 + self.suite.seal.tag_len()) as u16;
        let header = [DATA, 3, 3, (size >> 8) as u8, size as u8];
        let mut body = Vec::with_capacity(usize::from(size));
        body.extend_from_slice(data);
        body.push(kind);
        let nonce = self.nonce();
        self.key.seal_in_place_append_tag(nonce, aead::Aad::from(header), &mut body).expect("a short record");
        [&header, body.as_slice()].concat()
    }

    /// A record → what it was and the data. Zeros after the data are padding.
    fn open(&mut self, record: &mut [u8]) -> io::Result<(u8, usize)> {
        let (header, body) = record.split_at_mut(5);
        let header: [u8; 5] = (&*header).try_into().expect("five bytes");
        let nonce = self.nonce();
        let plain = self
            .key
            .open_in_place(nonce, aead::Aad::from(header), body)
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "a record that is not for us"))?;
        let end = plain.iter().rposition(|byte| *byte != 0);
        let end = end.ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "an empty record"))?;
        Ok((plain[end], end))
    }

    fn renew(&mut self) {
        let next = self.suite.secret(&self.suite.prk(&self.secret), "traffic upd", b"");
        *self = Self::new(self.suite, next);
    }
}

/// Makes a list with its length in front: one, two or three bytes of it.
fn sized(width: usize, body: &[u8]) -> Vec<u8> {
    [&(body.len() as u32).to_be_bytes()[4 - width..], body].concat()
}

fn extension(code: u16, body: &[u8]) -> Vec<u8> {
    [&code.to_be_bytes()[..], &sized(2, body)].concat()
}

fn fill(random: &SystemRandom, bytes: &mut [u8]) {
    random.fill(bytes).expect("the system gives random bytes");
}

/// Our keys for this connection only.
struct Keys {
    classic: StaticSecret,
    modern: DecapsulationKey,
}

impl Keys {
    fn new(random: &SystemRandom) -> Self {
        let (mut classic, mut modern) = ([0; 32], [0; 64]);
        fill(random, &mut classic);
        fill(random, &mut modern);
        Self { classic: classic.into(), modern: DecapsulationKey::from_seed(modern.into()) }
    }

    fn with(&self, theirs: [u8; 32]) -> [u8; 32] {
        self.classic.diffie_hellman(&PublicKey::from(theirs)).to_bytes()
    }

    /// The server's half of the exchange → the common secret.
    fn agree(&self, group: u16, share: &[u8]) -> Option<Vec<u8>> {
        match group {
            X25519 => Some(self.with(share.try_into().ok()?).to_vec()),
            HYBRID => {
                let (sealed, classic) = share.split_at_checked(SEALED)?;
                let modern = self.modern.decapsulate_slice(sealed).ok()?;
                Some([modern.as_slice(), &self.with(classic.try_into().ok()?)].concat())
            }
            _ => None,
        }
    }
}

/// The first message, with the mark in the session id; and the secret both sides now share.
fn hello(server: &Server, ours: &Keys, now: u32) -> (Vec<u8>, [u8; 32]) {
    let system = SystemRandom::new();
    let mut random = [0; 32];
    fill(&system, &mut random);
    // Values that mean nothing, the way Chrome sends them (RFC 8701): 0x0a0a, 0x1a1a … 0xfafa.
    let mut dice = [0; 64];
    fill(&system, &mut dice);
    let grease = |place: usize| [(dice[place] & 0xf0) | 0x0a; 2];
    let group = grease(1);
    let first = grease(2);
    let last = if grease(3) == first { [first[0] ^ 0x10; 2] } else { grease(3) };

    let mut suites = grease(0).to_vec();
    for code in [
        0x1301u16, 0x1302, 0x1303, 0xc02b, 0xc02f, 0xc02c, 0xc030, 0xcca9, 0xcca8, 0xc013, 0xc014, 0x009c, 0x009d,
        0x002f, 0x0035,
    ] {
        suites.extend(code.to_be_bytes());
    }
    let public = PublicKey::from(&ours.classic);
    let both = [ours.modern.encapsulation_key().to_bytes().as_slice(), public.as_bytes()].concat();
    let name = [&[0][..], &sized(2, server.name.as_bytes())].concat();
    let shares = [
        &group[..],
        &[0, 1, 0],
        &HYBRID.to_be_bytes(),
        &sized(2, &both),
        &X25519.to_be_bytes(),
        &sized(2, public.as_bytes()),
    ]
    .concat();
    let mut sealed_hello = vec![0, 0, 1, 0, 1, dice[4], 0, 32];
    sealed_hello.extend(&dice[8..40]);
    let mut payload = vec![0; 144 + 32 * usize::from(dice[5] % 4)];
    fill(&system, &mut payload);
    sealed_hello.extend(sized(2, &payload));
    let mut extensions = vec![
        extension(0x0000, &sized(2, &name)),
        extension(0x0017, b""),
        extension(0xff01, &[0]),
        extension(0x000a, &sized(2, &[&group[..], &[0x11, 0xec, 0, 29, 0, 23, 0, 24]].concat())),
        extension(0x000b, &[1, 0]),
        extension(0x0023, b""),
        extension(0x0010, &sized(2, b"\x02h2\x08http/1.1")),
        extension(0x0005, &[1, 0, 0, 0, 0]),
        extension(0x000d, &sized(2, &[4, 3, 8, 4, 4, 1, 5, 3, 8, 5, 5, 1, 8, 6, 6, 1])),
        extension(0x0012, b""),
        extension(0x0033, &sized(2, &shares)),
        extension(0x002d, &[1, 1]),
        extension(0x002b, &sized(1, &[&grease(6)[..], &[3, 4, 3, 3]].concat())),
        extension(0x001b, &[2, 0, 2]),
        extension(0x44cd, &sized(2, b"\x02h2")),
        extension(0xfe0d, &sealed_hello),
    ];
    // Chrome sends them in a new order each time.
    for place in (1..extensions.len()).rev() {
        extensions.swap(place, usize::from(dice[40 + place]) % (place + 1));
    }
    extensions.insert(0, extension(u16::from_be_bytes(first), b""));
    extensions.push(extension(u16::from_be_bytes(last), &[0]));

    let body =
        [&[3, 3][..], &random, &sized(1, &[0; 32]), &sized(2, &suites), &[1, 0], &sized(2, &extensions.concat())]
            .concat();
    let mut message = [&[1][..], &sized(3, &body)].concat();

    let mut secret = [0; 32];
    hkdf::Salt::new(hkdf::HKDF_SHA256, &random[..20])
        .extract(&ours.with(server.key))
        .expand(&[b"REALITY"], Length(32))
        .and_then(|material| material.fill(&mut secret))
        .expect("a short key");
    let mut mark = [0; 16];
    mark[..3].copy_from_slice(&VERSION);
    mark[4..8].copy_from_slice(&now.to_be_bytes());
    mark[8..].copy_from_slice(&server.short_id);
    let key = aead::LessSafeKey::new(aead::UnboundKey::new(&aead::AES_256_GCM, &secret).expect("32 bytes"));
    let nonce = aead::Nonce::try_assume_unique_for_key(&random[20..]).expect("twelve bytes");
    let tag = key.seal_in_place_separate_tag(nonce, aead::Aad::from(&message), &mut mark).expect("a short mark");
    // The session id stands at a fixed place: type, length, version, random, its own length.
    message[39..55].copy_from_slice(&mark);
    message[55..71].copy_from_slice(tag.as_ref());
    (message, secret)
}

/// Reads one thing after another from a message.
struct Reader<'a>(&'a [u8]);

impl<'a> Reader<'a> {
    fn take(&mut self, size: usize) -> io::Result<&'a [u8]> {
        let (head, tail) = self.0.split_at_checked(size).ok_or(io::ErrorKind::UnexpectedEof)?;
        self.0 = tail;
        Ok(head)
    }

    fn number(&mut self, width: usize) -> io::Result<usize> {
        Ok(self.take(width)?.iter().fold(0, |sum, byte| sum << 8 | usize::from(*byte)))
    }

    fn sized(&mut self, width: usize) -> io::Result<&'a [u8]> {
        let size = self.number(width)?;
        self.take(size)
    }
}

fn wrong(what: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, what)
}

/// The server's first message → the cipher it chose and the secret both sides now share.
fn server_hello(message: &[u8], session: &[u8], ours: &Keys) -> io::Result<(&'static Suite, Vec<u8>)> {
    let mut body = Reader(message.get(4..).unwrap_or_default());
    body.take(2 + 32)?;
    if body.sized(1)? != session {
        return Err(wrong("an answer to somebody else"));
    }
    let code = body.number(2)?;
    body.take(1)?;
    let mut extensions = Reader(body.sized(2)?);
    let (mut modern, mut shared) = (false, None);
    while !extensions.0.is_empty() {
        let kind = extensions.number(2)?;
        let mut value = Reader(extensions.sized(2)?);
        match kind {
            0x2b => modern = value.number(2)? == 0x0304,
            0x33 => {
                let group = value.number(2)? as u16;
                shared = value.sized(2).ok().and_then(|share| ours.agree(group, share));
            }
            _ => {}
        }
    }
    let suite = SUITES.iter().find(|suite| usize::from(suite.code) == code);
    match (modern, suite, shared) {
        (true, Some(suite), Some(shared)) => Ok((suite, shared)),
        _ => Err(wrong("the site behind the server does not speak TLS 1.3 with X25519")),
    }
}

/// The certificate is the server's own: its key is signed with our common secret. Returns the key.
fn certificate_key(message: &[u8], secret: &[u8; 32]) -> io::Result<[u8; 32]> {
    let mut body = Reader(message.get(4..).unwrap_or_default());
    body.sized(1)?;
    let mut list = Reader(body.sized(3)?);
    let certificate = list.sized(3)?;
    /// How an Ed25519 key begins in a certificate (RFC 8410).
    const KEY: [u8; 12] = [0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00];
    let place = certificate.windows(KEY.len()).position(|window| window == KEY);
    let key = place.and_then(|place| certificate.get(place + KEY.len()..place + KEY.len() + 32));
    let (Some(key), Some(sign)) = (key, certificate.len().checked_sub(64).map(|start| &certificate[start..])) else {
        return Err(wrong("the real site answered instead of the server"));
    };
    hmac::verify(&hmac::Key::new(hmac::HMAC_SHA512, secret), key, sign)
        .map_err(|_| wrong("the server did not recognise the key"))?;
    Ok(key.try_into().expect("32 bytes"))
}

/// The hash of everything both sides have said so far.
struct Transcript {
    suite: &'static Suite,
    said: Vec<u8>,
}

impl Transcript {
    fn hash(&self) -> digest::Digest {
        digest::digest(self.suite.hash(), &self.said)
    }

    /// What `Finished` must hold for the side with this secret.
    fn finished(&self, secret: &[u8]) -> hmac::Tag {
        let key = self.suite.secret(&self.suite.prk(secret), "finished", b"");
        hmac::sign(&hmac::Key::new(self.suite.expand.hmac_algorithm(), &key), self.hash().as_ref())
    }
}

pub async fn connect(tcp: TcpStream, server: &Server) -> Result<Reality, Trouble> {
    hurry("reality", shake(tcp, server)).await
}

async fn shake(mut tcp: TcpStream, server: &Server) -> io::Result<Reality> {
    let ours = Keys::new(&SystemRandom::new());
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |time| time.as_secs() as u32);
    let (first, secret) = hello(server, &ours, now);
    tcp.write_all(&[&[HANDSHAKE, 3, 1][..], &sized(2, &first)].concat()).await?;

    let answer = message_in_clear(&mut tcp).await?;
    let (suite, shared) = server_hello(&answer, &first[39..71], &ours)?;
    let mut transcript = Transcript { suite, said: [first, answer].concat() };

    let size = suite.hash().output_len();
    let zeros = [0; 64];
    let nothing = digest::digest(suite.hash(), b"");
    let early = hkdf::Salt::new(suite.expand, &zeros[..size]).extract(&zeros[..size]);
    let salt = suite.secret(&early, "derived", nothing.as_ref());
    let handshake = hkdf::Salt::new(suite.expand, &salt).extract(&shared);
    let our_secret = suite.secret(&handshake, "c hs traffic", transcript.hash().as_ref());
    let their_secret = suite.secret(&handshake, "s hs traffic", transcript.hash().as_ref());
    let mut theirs = Half::new(suite, their_secret.clone());

    let (mut messages, mut key, mut proven) = (Vec::new(), None, false);
    loop {
        let message = next_message(&mut tcp, &mut theirs, &mut messages).await?;
        match message[0] {
            8 => {}
            11 => key = Some(certificate_key(&message, &secret)?),
            15 => {
                let mut body = Reader(&message[4..]);
                let (kind, sign) = (body.number(2)?, body.sized(2)?);
                let signed =
                    [&[b' '; 64][..], b"TLS 1.3, server CertificateVerify\0", transcript.hash().as_ref()].concat();
                let key = key.ok_or_else(|| wrong("a signature without a certificate"))?;
                proven = kind == 0x0807
                    && signature::UnparsedPublicKey::new(&signature::ED25519, key).verify(&signed, sign).is_ok();
            }
            20 => {
                let expected = transcript.finished(&their_secret);
                if !proven || expected.as_ref() != &message[4..] {
                    return Err(wrong("the server did not prove who it is"));
                }
                transcript.said.extend(message);
                break;
            }
            _ => return Err(wrong("an unexpected message")),
        }
        transcript.said.extend(message);
    }

    let salt = suite.secret(&handshake, "derived", nothing.as_ref());
    let main = hkdf::Salt::new(suite.expand, &salt).extract(&zeros[..size]);
    let read = Half::new(suite, suite.secret(&main, "s ap traffic", transcript.hash().as_ref()));
    let write = Half::new(suite, suite.secret(&main, "c ap traffic", transcript.hash().as_ref()));
    let finished = transcript.finished(&our_secret);
    let last = Half::new(suite, our_secret).seal(HANDSHAKE, &[&[20][..], &sized(3, finished.as_ref())].concat());
    tcp.write_all(&[&[CHANGE_CIPHER, 3, 3, 0, 1, 1][..], &last].concat()).await?;
    Ok(Reality {
        tcp,
        read,
        write,
        record: Record::default(),
        inbox: Inbox::default(),
        outbox: Outbox::default(),
        messages,
        bare: false,
        ended: false,
    })
}

/// The server's first message comes before there are keys.
async fn message_in_clear(tcp: &mut TcpStream) -> io::Result<Vec<u8>> {
    let mut message = Vec::new();
    loop {
        let record = whole_record(tcp).await?;
        match record[0] {
            HANDSHAKE => message.extend_from_slice(&record[5..]),
            ALERT => return Err(wrong("the server refused the first message")),
            _ => return Err(wrong("not a TLS server")),
        }
        if let Some(whole) = split_message(&mut message) {
            return if whole[0] == 2 { Ok(whole) } else { Err(wrong("not a TLS server")) };
        }
    }
}

async fn next_message(tcp: &mut TcpStream, half: &mut Half, held: &mut Vec<u8>) -> io::Result<Vec<u8>> {
    loop {
        if let Some(whole) = split_message(held) {
            return Ok(whole);
        }
        let mut record = whole_record(tcp).await?;
        if record[0] == CHANGE_CIPHER {
            continue;
        }
        match half.open(&mut record)? {
            (HANDSHAKE, size) => held.extend_from_slice(&record[5..5 + size]),
            (ALERT, _) => return Err(wrong("the server broke off")),
            _ => return Err(wrong("data before the handshake is over")),
        }
    }
}

fn split_message(held: &mut Vec<u8>) -> Option<Vec<u8>> {
    let size = 4 + held.get(1..4)?.iter().fold(0, |sum, byte| sum << 8 | usize::from(*byte));
    (held.len() >= size).then(|| held.drain(..size).collect())
}

async fn whole_record(tcp: &mut TcpStream) -> io::Result<Vec<u8>> {
    let mut record = vec![0; 5];
    tcp.read_exact(&mut record).await?;
    let size = usize::from(u16::from_be_bytes([record[3], record[4]]));
    if size > PLAIN_MOST + 256 {
        return Err(wrong("not a TLS server"));
    }
    record.resize(5 + size, 0);
    tcp.read_exact(&mut record[5..]).await?;
    Ok(record)
}

/// The connection once both sides have recognised each other.
pub struct Reality {
    tcp: TcpStream,
    read: Half,
    write: Half,
    record: Record,
    inbox: Inbox,
    outbox: Outbox,
    /// The part of a message about the connection itself that has already come.
    messages: Vec<u8>,
    bare: bool,
    ended: bool,
}

impl Reality {
    /// Messages after the handshake: tickets, which are of no use here, and new keys.
    fn about_itself(&mut self, data: &[u8]) {
        self.messages.extend_from_slice(data);
        while let Some(message) = split_message(&mut self.messages) {
            if message[0] == 24 {
                self.read.renew();
                if message.get(4) == Some(&1) {
                    let ours = self.write.seal(HANDSHAKE, &[24, 0, 0, 1, 0]);
                    self.outbox.put(&ours);
                    self.write.renew();
                }
            }
        }
    }
}

impl Shell for Reality {
    fn read_bare(&mut self) {
        self.bare = true;
    }
}

impl AsyncRead for Reality {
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
            if this.bare {
                return Pin::new(&mut this.tcp).poll_read(cx, into);
            }
            let Some(mut record) = ready!(this.record.poll_next(cx, &mut this.tcp))? else {
                this.ended = true;
                continue;
            };
            if record[0] == CHANGE_CIPHER {
                continue;
            }
            let (kind, size) = this.read.open(&mut record)?;
            let data = &record[5..5 + size];
            match kind {
                DATA => this.inbox.fill().extend_from_slice(data),
                HANDSHAKE => this.about_itself(data),
                ALERT if data.get(1) == Some(&0) => this.ended = true,
                ALERT => return Poll::Ready(Err(io::ErrorKind::ConnectionAborted.into())),
                _ => return Poll::Ready(Err(wrong("a record of an unknown kind"))),
            }
        }
    }
}

impl AsyncWrite for Reality {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.tcp))?;
        let size = data.len().min(PLAIN_MOST);
        let record = this.write.seal(DATA, &data[..size]);
        this.outbox.put(&record);
        // What did not leave at once leaves with the next write or flush.
        if let Poll::Ready(sent) = this.outbox.poll_empty(cx, &mut this.tcp) {
            sent?;
        }
        Poll::Ready(Ok(size))
    }

    fn poll_flush(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.tcp))?;
        Pin::new(&mut this.tcp).poll_flush(cx)
    }

    fn poll_shutdown(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.tcp))?;
        Pin::new(&mut this.tcp).poll_shutdown(cx)
    }
}
