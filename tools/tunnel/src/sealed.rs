//! VLESS Encryption: `encryption=mlkem768x25519plus.…` in the link. https://github.com/XTLS/Xray-core/pull/5067
//!
//! The data is encrypted for the server itself, so that whoever stands in front of it — a web server, a CDN — sees only
//! noise. The server's public key is in the link; for each connection both sides make new keys as well, X25519 and
//! ML-KEM-768, and forget them after it.

use std::io;
use std::pin::Pin;
use std::task::{Context, Poll, ready};

use aes::Aes256;
use ctr::Ctr128BE;
use ctr::cipher::{KeyIvInit, StreamCipher};
use ml_kem::kem::{Decapsulate, KeyExport};
use ml_kem::ml_kem_768::{DecapsulationKey, EncapsulationKey};
use ring::aead;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, ReadBuf};
use x25519_dalek::{PublicKey, StaticSecret};

use crate::link::Trouble;
use crate::pipe::{Inbox, Outbox, Pipe, Shell, hurry};
use crate::web::{dice, from_base64, random};

type Noise = Ctr128BE<Aes256>;

const TAG: usize = 16;
/// An encrypted length: two bytes and a tag.
const LENGTH: usize = 2 + TAG;
/// What the server answers to an ML-KEM-768 key.
const CIPHERTEXT: usize = 1088;
/// The most plain bytes in a record.
const PLAIN_MOST: usize = 8192;

/// How much the first bytes look like noise.
#[derive(Clone, Copy, PartialEq, PartialOrd)]
enum Look {
    /// The public keys are as they are, and records look like TLS ones.
    Native,
    /// The public keys are noise.
    Keys,
    /// The headers of records are noise too.
    Everything,
}

pub struct Settings {
    look: Look,
    servers: Vec<Vec<u8>>,
}

impl Settings {
    /// `mlkem768x25519plus.native|xorpub|random.0rtt|1rtt.[padding.…]key[.key…]`
    pub fn parse(text: &str) -> Result<Option<Self>, Trouble> {
        if matches!(text, "" | "none") {
            return Ok(None);
        }
        let parts: Vec<&str> = text.split('.').collect();
        let [first, look, _, rest @ ..] = parts.as_slice() else {
            return Err(Trouble::new("link", "encryption"));
        };
        let look = match (*first, *look) {
            ("mlkem768x25519plus", "native") => Look::Native,
            ("mlkem768x25519plus", "xorpub") => Look::Keys,
            ("mlkem768x25519plus", "random") => Look::Everything,
            _ => return Err(Trouble::new("kind", format!("encryption={first}.{look}"))),
        };
        // What is shorter than a key is about padding; ours is as by default.
        let servers: Option<Vec<Vec<u8>>> =
            rest.iter().filter(|part| part.len() >= 20).map(|part| from_base64(part)).collect();
        match servers {
            Some(servers) if !servers.is_empty() && servers.iter().all(|key| matches!(key.len(), 32 | 1184)) => {
                Ok(Some(Self { look, servers }))
            }
            _ => Err(Trouble::new("link", "encryption")),
        }
    }
}

fn derive(context: &[u8], from: &[u8]) -> [u8; 32] {
    // SAFETY: the context is only hashed, and Xray gives any bytes here; `blake3` takes it as `&str` to remind that it
    // should be a constant, and does nothing with it but `as_bytes`.
    let context = unsafe { std::str::from_utf8_unchecked(context) };
    blake3::derive_key(context, from)
}

fn noise(key: &[u8], iv: &[u8; 16]) -> Noise {
    Noise::new(&derive(b"VLESS", key).into(), iv.into())
}

/// A key that counts what it has encrypted.
struct Seal {
    key: aead::LessSafeKey,
    number: u128,
}

impl Seal {
    fn new(context: &[u8], key: &[u8]) -> Self {
        let key = aead::UnboundKey::new(&aead::CHACHA20_POLY1305, &derive(context, key)).expect("32 bytes");
        Self { key: aead::LessSafeKey::new(key), number: 0 }
    }

    fn nonce(&mut self) -> aead::Nonce {
        self.number += 1;
        aead::Nonce::try_assume_unique_for_key(&self.number.to_be_bytes()[4..]).expect("twelve bytes")
    }

    fn seal(&mut self, about: &[u8], plain: &[u8]) -> Vec<u8> {
        let mut body = plain.to_vec();
        let nonce = self.nonce();
        self.key.seal_in_place_append_tag(nonce, aead::Aad::from(about), &mut body).expect("a short record");
        body
    }

    fn open<'a>(&mut self, about: &[u8], body: &'a mut [u8]) -> io::Result<&'a [u8]> {
        let nonce = self.nonce();
        self.open_with(nonce, about, body)
    }

    fn open_with<'a>(&self, nonce: aead::Nonce, about: &[u8], body: &'a mut [u8]) -> io::Result<&'a [u8]> {
        let plain = self.key.open_in_place(nonce, aead::Aad::from(about), body);
        plain.map(|plain| &*plain).map_err(|_| wrong("the server has another key"))
    }
}

fn wrong(what: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, what)
}

fn length(plain: &[u8]) -> usize {
    usize::from(u16::from_be_bytes([plain[0], plain[1]]))
}

pub struct Sealed<S> {
    inner: S,
    write: Seal,
    read: Seal,
    write_noise: Option<Noise>,
    read_noise: Option<Noise>,
    /// The first that comes is padding of this length.
    padding: usize,
    record: Vec<u8>,
    inbox: Inbox,
    outbox: Outbox,
    bare: bool,
}

pub async fn open<S: Pipe>(mut inner: S, settings: &Settings) -> Result<Sealed<S>, Trouble> {
    let done = hurry("password", shake(&mut inner, settings)).await?;
    let (write, read, write_noise, read_noise, padding) = done;
    let (record, inbox, outbox) = (Vec::new(), Inbox::default(), Outbox::default());
    Ok(Sealed { inner, write, read, write_noise, read_noise, padding, record, inbox, outbox, bare: false })
}

type Shaken = (Seal, Seal, Option<Noise>, Option<Noise>, usize);

async fn shake<S: Pipe>(inner: &mut S, settings: &Settings) -> io::Result<Shaken> {
    let mut iv = [0; 16];
    random(&mut iv);
    let mut first = iv.to_vec();
    let mut known = Vec::new();
    let mut last: Option<Noise> = None;
    for (place, server) in settings.servers.iter().enumerate() {
        // The key both sides know from the link and from what we send now.
        let mut ours: Vec<u8>;
        if let Ok(server) = <[u8; 32]>::try_from(server.as_slice()) {
            let mut secret = [0; 32];
            random(&mut secret);
            let secret = StaticSecret::from(secret);
            ours = PublicKey::from(&secret).as_bytes().to_vec();
            known = secret.diffie_hellman(&PublicKey::from(server)).to_bytes().to_vec();
        } else {
            let mut seed = [0; 32];
            random(&mut seed);
            let server = server.as_slice().try_into().map_err(|_| wrong("a key of a wrong length"))?;
            let server = EncapsulationKey::new(server).map_err(|_| wrong("a wrong key"))?;
            let (ciphertext, shared) = server.encapsulate_deterministic(&seed.into());
            ours = ciphertext.to_vec();
            known = shared.to_vec();
        }
        if settings.look >= Look::Keys {
            noise(server, &iv).apply_keystream(&mut ours);
        }
        if let Some(last) = &mut last {
            last.apply_keystream(&mut ours[..32]);
        }
        first.extend(ours);
        if let Some(next) = settings.servers.get(place + 1) {
            let mut hidden = noise(&known, &iv);
            let mut hash = *blake3::hash(next).as_bytes();
            hidden.apply_keystream(&mut hash);
            first.extend(hash);
            last = Some(hidden);
        }
    }

    let mut early = Seal::new(&iv, &known);
    let (mut classic, mut modern) = ([0; 32], [0; 64]);
    random(&mut classic);
    random(&mut modern);
    let (classic, modern) = (StaticSecret::from(classic), DecapsulationKey::from_seed(modern.into()));
    let ours = [modern.encapsulation_key().to_bytes().as_slice(), PublicKey::from(&classic).as_bytes()].concat();
    first.extend(early.seal(b"", &((ours.len() + TAG) as u16).to_be_bytes()));
    first.extend(early.seal(b"", &ours));
    let padding = dice(111, 1111);
    first.extend(early.seal(b"", &((padding - LENGTH) as u16).to_be_bytes()));
    first.extend(early.seal(b"", &vec![0; padding - LENGTH - TAG]));
    inner.write_all(&first).await?;
    inner.flush().await?;

    let mut answer = vec![0; CIPHERTEXT + 32 + TAG];
    inner.read_exact(&mut answer).await?;
    let theirs = early.open_with(aead::Nonce::assume_unique_for_key([255; 12]), b"", &mut answer)?;
    let (ciphertext, public) = theirs.split_at(CIPHERTEXT);
    let public: [u8; 32] = public.try_into().map_err(|_| wrong("a short key"))?;
    let shared = modern.decapsulate_slice(ciphertext).map_err(|_| wrong("a short answer"))?;
    let united = [shared.as_slice(), &classic.diffie_hellman(&PublicKey::from(public)).to_bytes(), &known].concat();
    let (write, mut read) = (Seal::new(&ours, &united), Seal::new(theirs, &united));

    // A ticket, with which one could start faster next time: here every connection makes new keys.
    let mut ticket = vec![0; 16 + TAG];
    inner.read_exact(&mut ticket).await?;
    let ticket: [u8; 16] = read.open(b"", &mut ticket)?.try_into().map_err(|_| wrong("a short ticket"))?;
    let mut size = vec![0; LENGTH];
    inner.read_exact(&mut size).await?;
    let padding = length(read.open(b"", &mut size)?);
    let noisy = settings.look == Look::Everything;
    Ok((write, read, noisy.then(|| noise(&united, &iv)), noisy.then(|| noise(&united, &ticket)), padding))
}

impl<S: Pipe> Sealed<S> {
    /// The whole next record is in `self.record`, its header with it; `false` — the connection is over.
    fn poll_record(&mut self, cx: &mut Context<'_>) -> Poll<io::Result<bool>> {
        loop {
            let have = self.record.len();
            let need = match (self.padding, have) {
                (0, 0..5) => 5,
                (0, _) => 5 + usize::from(u16::from_be_bytes([self.record[3], self.record[4]])),
                (padding, _) => padding,
            };
            if have == need && (have > 5 || self.padding > 0) {
                return Poll::Ready(Ok(true));
            }
            self.record.resize(need, 0);
            let mut into = ReadBuf::new(&mut self.record[have..]);
            let polled = Pin::new(&mut self.inner).poll_read(cx, &mut into);
            let came = into.filled().len();
            self.record.truncate(have + came);
            ready!(polled)?;
            if came == 0 {
                return Poll::Ready(Ok(false));
            }
            if self.padding == 0 && self.record.len() == 5 {
                if let Some(noise) = &mut self.read_noise {
                    noise.apply_keystream(&mut self.record);
                }
                let size = usize::from(u16::from_be_bytes([self.record[3], self.record[4]]));
                if self.record[..3] != [23, 3, 3] || !(TAG + 1..=16_384 + 256).contains(&size) {
                    return Poll::Ready(Err(wrong("not a record")));
                }
            }
        }
    }
}

impl<S: Pipe> Shell for Sealed<S> {
    fn read_bare(&mut self) {
        self.bare = true;
    }
}

impl<S: Pipe> AsyncRead for Sealed<S> {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            if !this.inbox.is_empty() {
                this.inbox.give(into);
                return Poll::Ready(Ok(()));
            }
            if this.bare {
                return Pin::new(&mut this.inner).poll_read(cx, into);
            }
            if !ready!(this.poll_record(cx))? {
                return Poll::Ready(Ok(()));
            }
            let mut record = std::mem::take(&mut this.record);
            if this.padding > 0 {
                this.read.open(b"", &mut record)?;
                this.padding = 0;
                continue;
            }
            let (about, body) = record.split_at_mut(5);
            this.inbox.fill().extend_from_slice(this.read.open(about, body)?);
        }
    }
}

impl<S: Pipe> AsyncWrite for Sealed<S> {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.outbox.poll_empty(cx, &mut this.inner))?;
        let size = data.len().min(PLAIN_MOST);
        if size == 0 {
            return Poll::Ready(Ok(0));
        }
        let mut about = [23, 3, 3, 0, 0];
        about[3..].copy_from_slice(&((size + TAG) as u16).to_be_bytes());
        let body = this.write.seal(&about, &data[..size]);
        if let Some(noise) = &mut this.write_noise {
            noise.apply_keystream(&mut about);
        }
        this.outbox.put(&about);
        this.outbox.put(&body);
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

    #[test]
    fn what_the_link_says_about_encryption() {
        let key = "A".repeat(43);
        for (text, look) in
            [("native.0rtt", Look::Native), ("xorpub.1rtt", Look::Keys), ("random.0rtt.100-111-1111", Look::Everything)]
        {
            let settings = Settings::parse(&format!("mlkem768x25519plus.{text}.{key}")).unwrap().unwrap();
            assert!(settings.look == look, "{text}");
            assert_eq!(settings.servers, [vec![0; 32]]);
        }
        assert!(Settings::parse("none").unwrap().is_none());
        assert_eq!(Settings::parse("mlkem768x25519plus.native.0rtt.short").err().unwrap().word, "link");
        assert_eq!(Settings::parse(&format!("other.native.0rtt.{key}")).err().unwrap().word, "kind");
    }

    #[test]
    fn a_seal_counts_from_one() {
        let (mut ours, mut theirs) = (Seal::new(b"\xff\x00here", b"key"), Seal::new(b"\xff\x00here", b"key"));
        for plain in [&b"one"[..], b"two"] {
            let mut body = ours.seal(b"about", plain);
            assert_eq!(theirs.open(b"about", &mut body).unwrap(), plain);
        }
        assert_eq!(ours.number, 2);
    }
}
