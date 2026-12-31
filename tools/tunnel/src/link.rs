//! A tunnel link, as people get it from their server: `vless://…`, `naive+https://…`, `hysteria2://…`.

use std::collections::HashMap;
use std::fmt;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Vless,
    Naive,
    Hysteria2,
}

/// What the link says. Nothing is guessed: a parameter that is not there is an empty string.
#[derive(Clone, Debug)]
pub struct Link {
    pub kind: Kind,
    /// Before the `@`, decoded: a VLESS id, `user:password`, a Hysteria password.
    pub user: String,
    pub host: String,
    pub port: u16,
    parameters: HashMap<String, String>,
}

/// Why the link cannot be used: one word for the page, then details for the journal.
#[derive(Debug)]
pub struct Trouble {
    pub word: &'static str,
    pub detail: String,
}

impl Trouble {
    pub fn new(word: &'static str, detail: impl fmt::Display) -> Self {
        Self { word, detail: detail.to_string() }
    }
}

impl fmt::Display for Trouble {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(out, "{}: {}", self.word, self.detail)
    }
}

impl std::error::Error for Trouble {}

impl Link {
    pub fn parse(text: &str) -> Result<Self, Trouble> {
        let bad = |what: &str| Trouble::new("link", what);
        let (scheme, rest) = text.trim().split_once("://").ok_or_else(|| bad("no scheme"))?;
        let (kind, usual_port) = match scheme.to_ascii_lowercase().as_str() {
            "vless" => (Kind::Vless, 443),
            "naive+https" | "naive" => (Kind::Naive, 443),
            "hysteria2" | "hy2" => (Kind::Hysteria2, 443),
            other => return Err(Trouble::new("kind", other)),
        };
        let rest = rest.split('#').next().unwrap_or_default();
        let (place, query) = rest.split_once('?').unwrap_or((rest, ""));
        let place = place.split('/').next().unwrap_or_default();
        let (user, address) = place.rsplit_once('@').ok_or_else(|| bad("no user"))?;
        let (host, port) = split_address(address, usual_port).ok_or_else(|| bad("address"))?;
        if user.is_empty() || host.is_empty() {
            return Err(bad("empty user or address"));
        }
        let parameters = query
            .split('&')
            .filter_map(|pair| pair.split_once('='))
            .map(|(name, value)| (name.to_ascii_lowercase(), unquote(value)))
            .collect();
        Ok(Self { kind, user: unquote(user), host, port, parameters })
    }

    pub fn get(&self, name: &str) -> &str {
        self.parameters.get(name).map_or("", String::as_str)
    }

    /// Any of the names, the first that is given: different programs write the same thing differently.
    pub fn any(&self, names: &[&str]) -> &str {
        names.iter().map(|name| self.get(name)).find(|value| !value.is_empty()).unwrap_or("")
    }

    /// The name to ask the server for in TLS.
    pub fn sni(&self) -> &str {
        match self.any(&["sni", "peer", "host"]) {
            "" => &self.host,
            name => name,
        }
    }

    /// The server's own certificate is signed by nobody, and its owner says that is all right.
    pub fn insecure(&self) -> bool {
        matches!(self.any(&["insecure", "allowinsecure"]), "1" | "true")
    }
}

/// `host:port`, `[2001:db8::1]:443` or only the host. Hysteria servers write several ports, `443,20000-50000`: the first
/// one serves everybody.
fn split_address(text: &str, usual_port: u16) -> Option<(String, u16)> {
    let (host, port) = match text.strip_prefix('[') {
        Some(rest) => {
            let (host, tail) = rest.split_once(']')?;
            (host, tail.strip_prefix(':'))
        }
        None => match text.rsplit_once(':') {
            Some((host, port)) => (host, Some(port)),
            None => (text, None),
        },
    };
    let port = match port {
        Some(port) => port.split([',', '-']).next()?.parse().ok()?,
        None => usual_port,
    };
    Some((host.to_string(), port))
}

pub fn unquote(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut plain = Vec::with_capacity(bytes.len());
    let mut place = 0;
    while place < bytes.len() {
        let hex = (bytes[place] == b'%').then(|| text.get(place + 1..place + 3)).flatten();
        if let Some(byte) = hex.and_then(|hex| u8::from_str_radix(hex, 16).ok()) {
            plain.push(byte);
            place += 3;
        } else {
            plain.push(bytes[place]);
            place += 1;
        }
    }
    String::from_utf8_lossy(&plain).into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_reality_link_is_read_as_it_is_shared() {
        let link = Link::parse(
            "vless://b831381d-6324-4d53-ad4f-8cda48b30811@203.0.113.7:8443?type=tcp&security=reality&sni=www.example.com\
             &fp=chrome&pbk=Zm9v&sid=0a1b&flow=xtls-rprx-vision#My%20server",
        )
        .unwrap();
        assert_eq!((link.kind, link.host.as_str(), link.port), (Kind::Vless, "203.0.113.7", 8443));
        assert_eq!(link.user, "b831381d-6324-4d53-ad4f-8cda48b30811");
        assert_eq!((link.sni(), link.get("pbk"), link.get("flow")), ("www.example.com", "Zm9v", "xtls-rprx-vision"));
        assert_eq!(link.get("path"), "");
    }

    #[test]
    fn passwords_and_paths_are_unquoted() {
        let link = Link::parse("naive+https://me:p%40ss%25@proxy.example.com").unwrap();
        assert_eq!((link.user.as_str(), link.port), ("me:p@ss%", 443));
        let link = Link::parse("vless://id@h.example:80?type=ws&path=%2Fway%3Fed%3D2048&host=cdn.example").unwrap();
        assert_eq!((link.get("path"), link.sni()), ("/way?ed=2048", "cdn.example"));
    }

    #[test]
    fn hysteria_ports_and_addresses() {
        let link = Link::parse("hy2://pass@[2001:db8::1]:443,20000-50000/?insecure=1&obfs=salamander").unwrap();
        assert_eq!((link.kind, link.host.as_str(), link.port), (Kind::Hysteria2, "2001:db8::1", 443));
        assert!(link.insecure());
    }

    #[test]
    fn what_is_not_a_link_is_refused_in_a_word() {
        for (text, word) in [
            ("10.1.1.9:8443", "link"),
            ("trojan://x@h:1", "kind"),
            ("vless://h.example:443", "link"),
            ("vless://id@h.example:port", "link"),
            ("vless://@h.example:443", "link"),
        ] {
            assert_eq!(Link::parse(text).unwrap_err().word, word, "{text}");
        }
    }
}
