//! A door on this machine to one address on the Internet, through a server that has it in sight.
//!
//! The speaker talks to Telegram through it when Telegram is not reachable directly: it connects to the door as if it were
//! Telegram itself, encrypts everything itself, and the server in between sees only the cipher.
//!
//! ```text
//! (cat links.txt; echo; cat) | tunnel api.telegram.org:443 cacert.pem
//! ```
//!
//! The links come on stdin, one a line, with an empty line after the last one; another list may follow instead of the
//! first. A line with `-` asks to pass by the server that led last: it lets in, and then the talk stands still. The links
//! are not arguments because there they would be seen by everybody who looks at the list of programs. While stdin is open
//! the program works.
//!
//! It says on stdout, a JSON line each: `{"door": 41233}` — the port; `{"ways": 37, "of": 39}` — how many of the links it
//! understands; `{"open": 340, "way": 5}` — which of them has brought an answer and in how many milliseconds; and
//! `{"trouble": "silent", "detail": "…"}` when none has. The last two — only when something has changed.

mod h2;
mod hysteria;
mod link;
mod naive;
mod pipe;
mod reality;
mod road;
mod sealed;
mod tls;
mod vless;
mod web;
mod ws;

use std::process::ExitCode;
use std::sync::Arc;

use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::net::TcpListener;

use road::{Road, say};

fn main() -> ExitCode {
    let given: Vec<String> = std::env::args().skip(1).collect();
    let place = |to: &str| to.rsplit_once(':').and_then(|(host, port)| Some((host.to_string(), port.parse().ok()?)));
    let (Some(to), [_, authorities]) = (given.first().and_then(|to| place(to)), given.as_slice()) else {
        eprintln!("usage: (cat LINKS; echo; cat) | tunnel HOST:PORT CACERT.PEM");
        return ExitCode::from(2);
    };
    let road = Arc::new(Road::new(to, authorities.clone()));
    // One thread does everything; a few more only look up names.
    let runtime = tokio::runtime::Builder::new_current_thread().enable_all().max_blocking_threads(4).build();
    let runtime = runtime.expect("a runtime");
    runtime.block_on(async {
        let door = TcpListener::bind("127.0.0.1:0").await.expect("a door on this machine");
        say(&format!(r#"{{"door": {}}}"#, door.local_addr().expect("its address").port()));
        let served = road.clone();
        tokio::spawn(async move {
            loop {
                if let Ok((here, _)) = door.accept().await {
                    let road = served.clone();
                    tokio::spawn(async move { road.serve(here).await });
                }
            }
        });
        let mut lines = BufReader::new(tokio::io::stdin()).lines();
        let mut links = Vec::new();
        // Whoever has started us is gone — and so are we.
        while let Ok(Some(line)) = lines.next_line().await {
            match line.trim() {
                "" => road.choose_from(&std::mem::take(&mut links)),
                "-" => road.pass_by(),
                link => links.push(link.to_string()),
            }
        }
    });
    runtime.shutdown_background();
    ExitCode::SUCCESS
}
