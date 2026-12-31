//! Small things all kinds of HTTP share.

use std::io;

use ring::rand::{SecureRandom, SystemRandom};
use tokio::io::AsyncReadExt;

use crate::link::Link;
use crate::pipe::Pipe;

pub const AGENT: &str = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 \
                         Safari/537.36";

/// The name of the site to ask for: `host` of the link, or the one that is in TLS.
pub fn host(link: &Link) -> &str {
    match link.get("host") {
        "" => link.sni(),
        host => host,
    }
}

/// A number from `least` to `most`, and which one nobody knows beforehand.
pub fn dice(least: usize, most: usize) -> usize {
    let mut bytes = [0; 4];
    random(&mut bytes);
    least + u32::from_be_bytes(bytes) as usize % (most - least + 1)
}

pub fn random(bytes: &mut [u8]) {
    SystemRandom::new().fill(bytes).expect("the system gives random bytes");
}

pub fn base64(bytes: &[u8]) -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for three in bytes.chunks(3) {
        let held = three.iter().fold(0u32, |sum, byte| sum << 8 | u32::from(*byte)) << (8 * (3 - three.len()));
        for place in 0..4 {
            let six = (held >> (18 - 6 * place)) as usize & 63;
            out.push(if place <= three.len() { char::from(LETTERS[six]) } else { '=' });
        }
    }
    out
}

/// Base64 of either kind: links use the one whose letters may stand in an address.
pub fn from_base64(text: &str) -> Option<Vec<u8>> {
    let (mut out, mut held, mut bits) = (Vec::new(), 0u32, 0);
    for byte in text.trim_end_matches('=').bytes() {
        let six = match byte {
            b'A'..=b'Z' => byte - b'A',
            b'a'..=b'z' => byte - b'a' + 26,
            b'0'..=b'9' => byte - b'0' + 52,
            b'-' | b'+' => 62,
            b'_' | b'/' => 63,
            _ => return None,
        };
        held = held << 6 | u32::from(six);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((held >> bits) as u8);
        }
    }
    Some(out)
}

/// The head of an HTTP/1.1 answer, to the empty line and not a byte more: after it the data begins.
pub async fn head<S: Pipe>(from: &mut S) -> io::Result<String> {
    let mut held = Vec::new();
    while !held.ends_with(b"\r\n\r\n") {
        if held.len() > 16_384 {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "not a web server"));
        }
        held.push(from.read_u8().await?);
    }
    Ok(String::from_utf8_lossy(&held).into_owned())
}

/// A string as HTTP/2 and HTTP/3 write it: its length in seven bits of a byte, and more bytes if it is long
/// (RFC 7541, 5.1 and 5.2), then the letters as they are.
pub fn prefixed(text: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(text.len() + 3);
    if text.len() < 127 {
        out.push(text.len() as u8);
    } else {
        out.push(127);
        let mut rest = text.len() - 127;
        while rest >= 128 {
            out.push(rest as u8 | 128);
            rest >>= 7;
        }
        out.push(rest as u8);
    }
    out.extend_from_slice(text);
    out
}

/// Three digits of a status, written like [`prefixed`] or in the Huffman code of HTTP: there 0, 1 and 2 take five bits,
/// the others six.
pub fn digits(field: &[u8]) -> Option<Vec<u8>> {
    let size = usize::from(field.first()? & 127);
    let text = field.get(1..1 + size)?;
    if field[0] & 128 == 0 {
        return Some(text.to_vec());
    }
    let bits: Vec<u8> = text.iter().flat_map(|byte| (0..8).rev().map(move |place| byte >> place & 1)).collect();
    let number = |bits: &[u8]| bits.iter().fold(0, |sum, bit| sum << 1 | bit);
    let (mut rest, mut digits) = (bits.as_slice(), Vec::new());
    while digits.len() < 3 {
        let size = if number(rest.get(..5)?) < 3 { 5 } else { 6 };
        digits.push(match (size, number(rest.get(..size)?)) {
            (5, code) => b'0' + code,
            (_, code @ 25..=31) => b'3' + code - 25,
            _ => return None,
        });
        rest = &rest[size..];
    }
    Some(digits)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_as_everybody_writes_it() {
        for (plain, written) in [("", ""), ("a", "YQ=="), ("ab", "YWI="), ("abc", "YWJj"), ("me:p@ss", "bWU6cEBzcw==")]
        {
            assert_eq!(base64(plain.as_bytes()), written);
            assert_eq!(from_base64(written).unwrap(), plain.as_bytes());
        }
        assert_eq!(from_base64("AAEC_-8").unwrap(), [0, 1, 2, 0xff, 0xef]);
        assert_eq!(from_base64("not a key"), None);
    }

    #[test]
    fn long_strings_have_long_lengths() {
        assert_eq!(prefixed(b"abc"), [3, b'a', b'b', b'c']);
        assert_eq!(prefixed(&[7; 127])[..3], [127, 0, 7]);
        assert_eq!(prefixed(&[7; 300])[..4], [127, 173, 1, 7]);
    }

    #[test]
    fn digits_however_they_are_written() {
        assert_eq!(digits(&[3, b'2', b'3', b'3']).unwrap(), b"233");
        // 2 is 00010, 3 is 011001, and ones to the end of the byte.
        assert_eq!(digits(&[0x83, 0x13, 0x2c, 0xff]).unwrap(), b"233");
        assert_eq!(digits(&[0x83, 0xff, 0xff, 0xff]), None);
    }
}
