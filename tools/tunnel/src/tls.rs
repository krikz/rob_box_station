//! Ordinary TLS for the servers that have a certificate: `rustls`, and the list of authorities the speaker already has.

use std::future::poll_fn;
use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll, ready};

use ring::digest;
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::{CryptoProvider, ring as provider, verify_tls12_signature, verify_tls13_signature};
use rustls::pki_types::pem::PemObject;
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{ClientConfig, ClientConnection, DigitallySignedStruct, RootCertStore, SignatureScheme};
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};
use tokio::net::TcpStream;

use crate::link::{Link, Trouble};
use crate::pipe::{Outbox, Record, Shell, hurry};

/// Whom to believe that the server is the server.
#[derive(Clone, Debug)]
pub enum Trust {
    /// The authorities from this file, as browsers do.
    Authorities(PathBuf),
    /// Only the certificate with this SHA-256: `pinSHA256` in the link.
    Pinned(Vec<u8>),
    /// Anybody: the owner wrote `insecure=1`.
    Anybody,
}

impl Trust {
    pub fn of(link: &Link, authorities: &str) -> Result<Self, Trouble> {
        let pin: String = link.get("pinsha256").chars().filter(char::is_ascii_hexdigit).collect();
        if !pin.is_empty() {
            let bytes =
                (0..pin.len() / 2).filter_map(|place| u8::from_str_radix(&pin[2 * place..2 * place + 2], 16).ok());
            return match bytes.collect::<Vec<u8>>() {
                pin if pin.len() == 32 => Ok(Self::Pinned(pin)),
                _ => Err(Trouble::new("link", "pinSHA256")),
            };
        }
        Ok(if link.insecure() { Self::Anybody } else { Self::Authorities(authorities.into()) })
    }
}

pub fn settings(trust: &Trust, protocols: &[&str]) -> Result<ClientConfig, Trouble> {
    // Called old because it has no post-quantum keys. The library that has them is three times as big.
    #[allow(deprecated)]
    let crypto = Arc::new(provider::default_provider());
    let builder = ClientConfig::builder_with_provider(crypto.clone())
        .with_safe_default_protocol_versions()
        .map_err(|error| Trouble::new("tls", error))?;
    let mut settings = match trust {
        Trust::Authorities(path) => {
            let mut roots = RootCertStore::empty();
            let file = CertificateDer::pem_file_iter(path).map_err(|error| Trouble::new("authorities", error))?;
            roots.add_parsable_certificates(file.flatten());
            if roots.is_empty() {
                return Err(Trouble::new("authorities", path.display()));
            }
            builder.with_root_certificates(roots).with_no_client_auth()
        }
        Trust::Pinned(_) | Trust::Anybody => {
            let pin = if let Trust::Pinned(pin) = trust { Some(pin.clone()) } else { None };
            let lenient = Arc::new(Lenient { crypto, pin });
            builder.dangerous().with_custom_certificate_verifier(lenient).with_no_client_auth()
        }
    };
    settings.alpn_protocols = protocols.iter().map(|name| name.as_bytes().to_vec()).collect();
    Ok(settings)
}

/// Checks that the server holds the key of its certificate, and the certificate only against the pin, if there is one.
#[derive(Debug)]
struct Lenient {
    crypto: Arc<CryptoProvider>,
    pin: Option<Vec<u8>>,
}

impl ServerCertVerifier for Lenient {
    fn verify_server_cert(
        &self,
        certificate: &CertificateDer<'_>,
        _: &[CertificateDer<'_>],
        _: &ServerName<'_>,
        _: &[u8],
        _: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        match &self.pin {
            Some(pin) if digest::digest(&digest::SHA256, certificate).as_ref() != pin.as_slice() => {
                Err(rustls::Error::General("not the pinned certificate".into()))
            }
            _ => Ok(ServerCertVerified::assertion()),
        }
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        certificate: &CertificateDer<'_>,
        signed: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls12_signature(message, certificate, signed, &self.crypto.signature_verification_algorithms)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        certificate: &CertificateDer<'_>,
        signed: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(message, certificate, signed, &self.crypto.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.crypto.signature_verification_algorithms.supported_schemes()
    }
}

/// A TLS connection that takes one whole record at a time from the wire: what lies past it is still there when TLS ends.
pub struct Tls {
    tcp: TcpStream,
    session: ClientConnection,
    record: Record,
    outbox: Outbox,
    bare: bool,
}

pub async fn connect(tcp: TcpStream, name: &str, trust: &Trust, protocols: &[&str]) -> Result<Tls, Trouble> {
    let name = ServerName::try_from(name.to_string()).map_err(|error| Trouble::new("link", error))?;
    let session = ClientConnection::new(Arc::new(settings(trust, protocols)?), name);
    let session = session.map_err(|error| Trouble::new("tls", error))?;
    let mut tls = Tls { tcp, session, record: Record::default(), outbox: Outbox::default(), bare: false };
    hurry("tls", poll_fn(|cx| tls.poll_shake(cx))).await?;
    Ok(tls)
}

impl Tls {
    fn poll_shake(&mut self, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        loop {
            ready!(self.poll_sent(cx))?;
            if !self.session.is_handshaking() {
                return Poll::Ready(Ok(()));
            }
            match ready!(self.record.poll_next(cx, &mut self.tcp))? {
                Some(record) => self.take(&record)?,
                None => return Poll::Ready(Err(io::ErrorKind::UnexpectedEof.into())),
            }
        }
    }

    /// Everything TLS wants to say has left.
    fn poll_sent(&mut self, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        while self.session.wants_write() {
            self.session.write_tls(&mut self.outbox)?;
        }
        self.outbox.poll_empty(cx, &mut self.tcp)
    }

    fn take(&mut self, mut record: &[u8]) -> io::Result<()> {
        while !record.is_empty() {
            self.session.read_tls(&mut record)?;
            self.session.process_new_packets().map_err(|error| io::Error::new(io::ErrorKind::InvalidData, error))?;
        }
        Ok(())
    }
}

impl Shell for Tls {
    fn read_bare(&mut self) {
        self.bare = true;
    }
}

impl AsyncRead for Tls {
    fn poll_read(self: Pin<&mut Self>, cx: &mut Context<'_>, into: &mut ReadBuf<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        loop {
            match this.session.reader().read(into.initialize_unfilled()) {
                Ok(size) => {
                    into.advance(size);
                    return Poll::Ready(Ok(()));
                }
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => {}
                Err(error) => return Poll::Ready(Err(error)),
            }
            if this.bare {
                return Pin::new(&mut this.tcp).poll_read(cx, into);
            }
            match ready!(this.record.poll_next(cx, &mut this.tcp))? {
                Some(record) => this.take(&record)?,
                None => return Poll::Ready(Ok(())),
            }
        }
    }
}

impl AsyncWrite for Tls {
    fn poll_write(self: Pin<&mut Self>, cx: &mut Context<'_>, data: &[u8]) -> Poll<io::Result<usize>> {
        let this = self.get_mut();
        ready!(this.poll_sent(cx))?;
        let size = this.session.writer().write(data)?;
        // What does not leave at once leaves with the next write or flush.
        if let Poll::Ready(sent) = this.poll_sent(cx) {
            sent?;
        }
        Poll::Ready(Ok(size))
    }

    fn poll_flush(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        ready!(this.poll_sent(cx))?;
        Pin::new(&mut this.tcp).poll_flush(cx)
    }

    fn poll_shutdown(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let this = self.get_mut();
        ready!(this.poll_sent(cx))?;
        Pin::new(&mut this.tcp).poll_shutdown(cx)
    }
}
