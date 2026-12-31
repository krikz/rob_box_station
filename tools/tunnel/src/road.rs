//! Several ways to one place. The one that worked last time goes first; it is slow or closed — the next one sets off too,
//! and whoever brings the first answer wins.
//!
//! What counts is an answer from the place itself and not from the server in between: a server may let one in and lead
//! nowhere. So the first words of the talk, the greeting of TLS, are kept and said over again on each way.

use std::collections::VecDeque;
use std::io::{self, Write};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::task::JoinSet;

use crate::hysteria::Session;
use crate::link::{Kind, Link, Trouble};
use crate::pipe::Pipe;
use crate::tls::Trust;
use crate::{naive, vless};

/// How long one way is alone before the next one sets off.
const HEAD_START: Duration = Duration::from_millis(1200);
/// How long one way may take, from the first packet to the first word of an answer.
const PATIENCE: Duration = Duration::from_secs(10);
/// How many are on their way at once: each one takes memory.
const ABREAST: usize = 4;
/// How much of one connection is held in memory in each direction.
const HELD: usize = 16 * 1024;

struct Way {
    link: Link,
    trust: Trust,
    session: Session,
}

type Won = (Box<dyn Pipe>, Vec<u8>);

impl Way {
    async fn open(&self, to: &(String, u16)) -> Result<Box<dyn Pipe>, Trouble> {
        match self.link.kind {
            Kind::Vless => vless::open(&self.link, &self.trust, to).await,
            Kind::Naive => naive::open(&self.link, &self.trust, to).await,
            Kind::Hysteria2 => self.session.open(&self.link, &self.trust, to).await,
        }
    }

    /// Says the first words → the connection and what was answered.
    async fn ask(&self, to: &(String, u16), words: &[u8]) -> Result<Won, Trouble> {
        let asked = async {
            let mut there = self.open(to).await?;
            let mut answer = vec![0; HELD];
            let size = async {
                there.write_all(words).await?;
                there.flush().await?;
                there.read(&mut answer).await
            };
            match size.await {
                Ok(0) => Err(Trouble::new("nowhere", "the server closed the connection")),
                Ok(size) => {
                    answer.truncate(size);
                    Ok((there, answer))
                }
                Err(error) => Err(Trouble::new("nowhere", error)),
            }
        };
        let done = tokio::time::timeout(PATIENCE, asked).await;
        done.unwrap_or_else(|_| Err(Trouble::new("silent", "no answer from the other end")))
    }
}

/// The best way first. Each has its place in the list we were given.
type Ways = Vec<(usize, Arc<Way>)>;

pub struct Road {
    to: (String, u16),
    authorities: String,
    /// The ways, and which list by count they are from: whoever set off by an old one has nothing to say about the new.
    list: Mutex<(u32, Ways)>,
    /// The last thing said: the same is not repeated for every connection.
    said: Mutex<String>,
}

impl Road {
    pub fn new(to: (String, u16), authorities: String) -> Self {
        Self { to, authorities, list: Mutex::default(), said: Mutex::default() }
    }

    /// Takes a new list of links instead of the old one.
    pub fn choose_from(&self, links: &[String]) {
        let mut ways = Vec::new();
        let mut last = Trouble::new("link", "no links");
        for (place, text) in links.iter().enumerate() {
            let way = Link::parse(text).and_then(|link| {
                vless::fits(&link)?;
                Ok(Way { trust: Trust::of(&link, &self.authorities)?, link, session: Session::default() })
            });
            match way {
                Ok(way) => ways.push((place, Arc::new(way))),
                Err(trouble) => last = trouble,
            }
        }
        say(&format!(r#"{{"ways": {}, "of": {}}}"#, ways.len(), links.len()));
        if ways.is_empty() {
            self.trouble(&last);
        }
        let mut list = self.list.lock().expect("nobody panics here");
        *list = (list.0 + 1, ways);
    }

    /// The first one lets in, and then the talk stands still: let it be the last.
    pub fn pass_by(&self) {
        let ways = &mut self.list.lock().expect("nobody panics here").1;
        if !ways.is_empty() {
            ways.rotate_left(1);
        }
    }

    pub async fn serve(&self, mut here: TcpStream) {
        let _ = here.set_nodelay(true);
        let Ok(words) = first_words(&mut here).await else { return };
        let begun = Instant::now();
        let (count, ways) = self.list.lock().expect("nobody panics here").clone();
        let won = tokio::select! {
            won = self.race(count, ways, words.into()) => won,
            // Nobody waits any more. Those who kept silent are at the tail already: the next race begins with others.
            () = leaves(&here) => return,
        };
        match won {
            Ok((place, (mut there, answer))) => {
                let took = begun.elapsed().as_millis();
                if self.moved(count, place, true) {
                    self.changed(&format!("way {place}"), || format!(r#"{{"open": {took}, "way": {place}}}"#));
                }
                if here.write_all(&answer).await.is_ok() {
                    let _ = tokio::io::copy_bidirectional_with_sizes(&mut here, &mut there, HELD, HELD).await;
                }
            }
            Err(trouble) if self.list.lock().expect("nobody panics here").0 == count => self.trouble(&trouble),
            Err(_) => {}
        }
    }

    async fn race(&self, count: u32, ways: Ways, words: Arc<[u8]>) -> Result<(usize, Won), Trouble> {
        let mut waiting = VecDeque::from(ways);
        let mut running = JoinSet::new();
        let mut last = Trouble::new("link", "no links");
        loop {
            if running.len() < ABREAST
                && let Some((place, way)) = waiting.pop_front()
            {
                let (to, words) = (self.to.clone(), words.clone());
                running.spawn(async move { (place, way.ask(&to, &words).await) });
            }
            tokio::select! {
                done = running.join_next() => match done {
                    Some(Ok((place, Ok(won)))) => return Ok((place, won)),
                    Some(Ok((place, Err(trouble)))) => {
                        self.moved(count, place, false);
                        last = trouble;
                    }
                    Some(Err(_)) => {}
                    None => return Err(last),
                },
                () = tokio::time::sleep(HEAD_START), if !waiting.is_empty() && running.len() < ABREAST => {}
            }
        }
    }

    /// A way that worked goes to the head of the queue, one that did not — to its tail. Whether the list is still that one.
    fn moved(&self, count: u32, place: usize, won: bool) -> bool {
        let (now, ways) = &mut *self.list.lock().expect("nobody panics here");
        let at = ways.iter().position(|(known, _)| *now == count && *known == place);
        if let Some(at) = at {
            let way = ways.remove(at);
            ways.insert(if won { 0 } else { ways.len() }, way);
        }
        at.is_some()
    }

    fn trouble(&self, trouble: &Trouble) {
        // Some of it is said by strangers.
        let plain = |letter: char| if letter.is_control() || matches!(letter, '"' | '\\') { ' ' } else { letter };
        let detail: String = trouble.detail.chars().map(plain).collect();
        self.changed(trouble.word, || format!(r#"{{"trouble": "{}", "detail": "{detail}"}}"#, trouble.word));
    }

    fn changed(&self, what: &str, line: impl FnOnce() -> String) {
        let mut said = self.said.lock().expect("nobody panics here");
        if *said != what {
            what.clone_into(&mut said);
            say(&line());
        }
    }
}

/// A line to whoever has started us.
pub fn say(line: &str) {
    println!("{line}");
    let _ = io::stdout().flush();
}

/// Waits until the other end leaves. What it says in the meantime stays where it is.
async fn leaves(here: &TcpStream) {
    if here.peek(&mut [0]).await.is_ok_and(|size| size > 0) {
        std::future::pending::<()>().await;
    }
}

/// What the talk begins with. In TLS it is one message, and only the whole of it gets an answer.
async fn first_words(here: &mut TcpStream) -> io::Result<Vec<u8>> {
    let mut words = vec![0; HELD];
    let mut size = 0;
    loop {
        let came = here.read(&mut words[size..]).await?;
        size += came;
        let whole = match words[..size] {
            [] => return Err(io::ErrorKind::UnexpectedEof.into()),
            [0x16, _, _, high, low, ..] => 5 + usize::from(u16::from_be_bytes([high, low])),
            [0x16, ..] => 5,
            _ => 0,
        };
        if size >= whole || came == 0 || size == HELD {
            words.truncate(size);
            return Ok(words);
        }
    }
}
