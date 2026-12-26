//! CHIMERA sings and speaks to stdout while it computes.
//!
//! ```text
//! chimera-live sing            < song.json   > voice.s16le
//! chimera-live say [body]      < text        > voice.s16le
//! ```
//! `body` is male, female or child. Options: `--rate 16000` (samples a second), `--threads 4` (as
//! many as the machine has cores, unless said otherwise).
//! The sound is mono, signed 16-bit little-endian; the first byte means "start playing now", and
//! the rest arrives in time.
//!
//! stderr answers at once whether the order can be done: `{"seconds": 14.90}`, the length of the
//! piece, before any of it is computed — or a refusal, one sentence and exit code 2. A second line
//! at the end reports how the work went.

mod diction;
mod english;
mod song;
mod speech;
mod stream;
mod voices;

use std::io::{self, Read, Write};
use std::process::ExitCode;
use voices::{Body, Phrase, length};

const USAGE: &str = "chimera-live sing | say [male|female|child]  [--rate 16000] [--threads 4]";

#[derive(Debug, PartialEq)]
struct Order {
    words: Vec<String>,
    rate: f64,
    threads: usize,
}

fn cores() -> usize {
    std::thread::available_parallelism().map_or(1, usize::from)
}

fn order(args: impl IntoIterator<Item = String>) -> Result<Order, String> {
    let mut order = Order { words: Vec::new(), rate: 16000.0, threads: cores() };
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        let mut number = |from: usize, to: usize| {
            let value = args.next().and_then(|v| v.parse::<usize>().ok()).filter(|v| (from..=to).contains(v));
            value.ok_or(format!("{arg}: нужно целое число {from}–{to}"))
        };
        match arg.as_str() {
            "--rate" => order.rate = number(16000, 48000)? as f64,
            "--threads" => order.threads = number(1, 64)?,
            _ => order.words.push(arg),
        }
    }
    Ok(order)
}

fn phrases(words: &[String], input: &str, rate: f64) -> Result<Vec<Phrase>, String> {
    match words.iter().map(String::as_str).collect::<Vec<_>>()[..] {
        ["sing"] => song::phrases(input, rate),
        ["say"] => speech::phrases(input, Body::Male, rate),
        ["say", body] => speech::phrases(input, Body::parse(body)?, rate),
        _ => Err(USAGE.into()),
    }
}

fn run() -> Result<(), String> {
    let order = order(std::env::args().skip(1))?;
    let mut input = String::new();
    io::stdin().read_to_string(&mut input).map_err(|e| format!("вход не читается: {e}"))?;
    chimera::init();
    let phrases = phrases(&order.words, &input, order.rate)?;
    let _ = writeln!(io::stderr(), "{{\"seconds\": {:.2}}}", length(&phrases) as f64 / order.rate);
    let mut out = io::stdout().lock();
    let summary = match stream::stream(phrases, order.rate, order.threads, &mut out) {
        Ok(summary) => summary,
        // the player was stopped: nobody is listening
        Err(e) if e.kind() == io::ErrorKind::BrokenPipe => return Ok(()),
        Err(e) => return Err(format!("звук не выводится: {e}")),
    };
    let stream::Summary { seconds, first_byte, elapsed, cost, late } = summary;
    let report = format!("{{\"seconds\": {seconds:.2}, \"first_byte\": {first_byte:.2}, \"elapsed\": {elapsed:.2}, \"cost\": {cost:.3}, \"late\": {late:.3}}}");
    let _ = writeln!(io::stderr(), "{report}");
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            let _ = writeln!(io::stderr(), "{e}");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ask(line: &str) -> Result<Order, String> {
        order(line.split(' ').map(str::to_string))
    }

    #[test]
    fn options_may_stand_anywhere() {
        let want = Order { words: vec!["say".into(), "child".into()], rate: 48000.0, threads: 2 };
        assert_eq!(ask("say --threads 2 child --rate 48000").unwrap(), want);
        assert_eq!(ask("sing").unwrap(), Order { words: vec!["sing".into()], rate: 16000.0, threads: cores() });
    }

    #[test]
    fn a_wrong_order_says_what_is_wrong() {
        assert!(ask("sing --threads 0").unwrap_err().contains("--threads"));
        assert!(ask("sing --rate 8000").unwrap_err().contains("--rate"));
        assert_eq!(phrases(&["dance".into()], "", 16000.0).unwrap_err(), USAGE);
        assert!(phrases(&["say".into(), "ogre".into()], "привет", 16000.0).unwrap_err().contains("ogre"));
    }
}
