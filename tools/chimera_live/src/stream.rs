//! Many phrases, a few cores, one stream.
//!
//! Workers take phrases in the order they sound and send samples as they come. The writer adds them
//! up and passes on whatever no unfinished phrase can still change. Several voices at once can
//! take a small computer longer than they sound, so the writer holds the beginning back for as
//! long as the rest needs to keep up: the first byte out means "start playing now".

use crate::voices::{Phrase, length};
use std::collections::VecDeque;
use std::io::{self, Write};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc;
use std::time::Instant;

/// Samples a worker sends at a time (64 ms at 16 kHz).
const CHUNK: usize = 1024;
/// The forecast needs this much rendered sound before its speed means anything (s).
const WARM_UP: f64 = 0.25;
/// Spare time on top of the forecast: at least this (s), and this share of what is left to compute.
const SPARE: f64 = 0.25;
const SPARE_SHARE: f64 = 0.1;
/// The mix never goes above this.
const CEILING: f32 = 0.9;

pub struct Summary {
    /// length of the piece (s)
    pub seconds: f64,
    /// when the first byte went out (s after the start)
    pub first_byte: f64,
    /// when the last one did
    pub elapsed: f64,
    /// how long one worker computes a second of one voice (s)
    pub cost: f64,
    /// how far the mix fell behind a player that started at the first byte (s; 0: never)
    pub late: f64,
}

struct News {
    phrase: usize,
    samples: Vec<f32>,
    spent: f64,
}

/// When playback may start (s on the renderer's clock) so that no sample is late, if each worker
/// goes on rendering `speed` samples a second; before `now`, if there is time to spare. `got` is
/// how much of each phrase is ready at `now`; `phrases` are in the order the workers take them.
fn start_at(phrases: &[Phrase], got: &[usize], fs: f64, threads: usize, speed: f64, now: f64) -> (f64, f64) {
    let mut free = vec![now; threads.max(1)];
    let mut start = f64::NEG_INFINITY;
    let mut finish = now;
    for (phrase, &got) in phrases.iter().zip(got) {
        if got >= phrase.len {
            continue;
        }
        let worker = (0..free.len()).min_by(|a, b| free[*a].total_cmp(&free[*b])).unwrap_or(0);
        let begins = free[worker];
        let ends = begins + (phrase.len - got) as f64 / speed;
        free[worker] = ends;
        finish = finish.max(ends);
        // rendering is steady inside a phrase, so if its two ends are on time, all of it is
        start = start.max(begins - (phrase.start + got) as f64 / fs).max(ends - phrase.end() as f64 / fs);
    }
    (start, finish)
}

/// Up to which sample the mix is final.
fn settled(phrases: &[Phrase], got: &[usize], total: usize) -> usize {
    phrases.iter().zip(got).filter(|(phrase, got)| **got < phrase.len).map(|(phrase, got)| phrase.start + got).min().unwrap_or(total)
}

/// Keeps a loud chord under the ceiling: the gain drops at once, holds for a glottal period and
/// comes back slowly (the engine's own output limiter, for the sum of its voices).
struct Limiter {
    envelope: f32,
    hold: usize,
    hold_for: usize,
    release: f32,
}

impl Limiter {
    fn new(fs: f64) -> Limiter {
        Limiter { envelope: 0.0, hold: 0, hold_for: (0.025 * fs) as usize, release: (-1.0 / (0.2 * fs)).exp() as f32 }
    }

    fn next(&mut self, x: f32) -> f32 {
        let level = x.abs();
        if level >= self.envelope {
            self.envelope = level;
            self.hold = self.hold_for;
        } else if self.hold > 0 {
            self.hold -= 1;
        } else {
            self.envelope *= self.release;
        }
        if self.envelope > CEILING { x * CEILING / self.envelope } else { x }
    }
}

/// Render `phrases` on `threads` workers and write the mix as signed 16-bit samples.
pub fn stream(mut phrases: Vec<Phrase>, fs: f64, threads: usize, out: &mut impl Write) -> io::Result<Summary> {
    phrases.sort_by_key(|phrase| phrase.start);
    let phrases = &phrases[..];
    let threads = threads.clamp(1, phrases.len().max(1));
    let total = length(phrases);
    let began = Instant::now();
    let next = AtomicUsize::new(0);
    std::thread::scope(|scope| {
        let (tx, news) = mpsc::channel::<News>();
        for _ in 0..threads {
            let tx = tx.clone();
            let next = &next;
            scope.spawn(move || {
                while let Some((index, phrase)) = Some(next.fetch_add(1, Ordering::Relaxed)).and_then(|i| phrases.get(i).map(|p| (i, p))) {
                    let mut clock = Instant::now();
                    phrase.render(fs, CHUNK, |samples| {
                        let spent = clock.elapsed().as_secs_f64();
                        clock = Instant::now();
                        tx.send(News { phrase: index, samples, spent }).is_ok()
                    });
                }
            });
        }
        drop(tx);

        let mut got = vec![0usize; phrases.len()];
        let mut mix: VecDeque<f32> = VecDeque::new();
        let mut written = 0usize;
        let mut limiter = Limiter::new(fs);
        let mut first_byte: Option<f64> = None;
        let (mut spent, mut rendered) = (0f64, 0usize);
        let mut late = 0f64;
        for piece in news {
            let at = phrases[piece.phrase].start + got[piece.phrase] - written;
            if mix.len() < at + piece.samples.len() {
                mix.resize(at + piece.samples.len(), 0.0);
            }
            for (sum, sample) in mix.range_mut(at..).zip(&piece.samples) {
                *sum += sample;
            }
            got[piece.phrase] += piece.samples.len();
            rendered += piece.samples.len();
            spent += piece.spent;

            let ready = settled(phrases, &got, total);
            let now = began.elapsed().as_secs_f64();
            if first_byte.is_none() && ready < total {
                if (rendered as f64) < WARM_UP * fs {
                    continue;
                }
                let speed = rendered as f64 / spent.max(1e-9);
                let (start, finish) = start_at(phrases, &got, fs, threads, speed, now);
                if now < start + SPARE.max(SPARE_SHARE * (finish - now)) {
                    continue;
                }
            }
            if ready <= written {
                continue;
            }
            let mut bytes = Vec::with_capacity(2 * (ready - written));
            for _ in written..ready {
                let sample = limiter.next(mix.pop_front().unwrap_or(0.0));
                bytes.extend_from_slice(&((sample * 32767.0) as i16).to_le_bytes());
            }
            let begun = *first_byte.get_or_insert(now);
            // a player that began at the first byte has been waiting for this sample since then
            late = late.max(now - begun - written as f64 / fs);
            written = ready;
            out.write_all(&bytes)?;
            out.flush()?;
        }
        Ok(Summary {
            seconds: total as f64 / fs,
            first_byte: first_byte.unwrap_or(0.0),
            elapsed: began.elapsed().as_secs_f64(),
            cost: spent * fs / rendered.max(1) as f64,
            late,
        })
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::voices::{Body, Sound};
    use chimera::voice::human_voice::SourcePatch;

    const FS: f64 = 16000.0;

    fn quiet(start: f64, seconds: f64) -> Phrase {
        let sound = Sound::Voice { source: SourcePatch::f0(110.0), gestures: Vec::new() };
        Phrase { body: Body::Male, sound, start: (start * FS) as usize, len: (seconds * FS) as usize, gain: 1.0, noises: Vec::new() }
    }

    #[test]
    fn one_slow_voice_waits_for_its_only_phrase() {
        // 4 s of sound at 1.5 s of work per second: done at 6 s, needed by 4 s after the start
        let (start, finish) = start_at(&[quiet(0.0, 4.0)], &[0], FS, 3, FS / 1.5, 0.0);
        assert!((start - 2.0).abs() < 1e-9 && (finish - 6.0).abs() < 1e-9, "{start} {finish}");
    }

    #[test]
    fn phrases_side_by_side_need_no_more_than_the_first() {
        let phrases: Vec<Phrase> = (0..6).map(|i| quiet(4.0 * i as f64, 4.0)).collect();
        let (start, _) = start_at(&phrases, &[0; 6], FS, 3, FS / 1.5, 0.0);
        assert!((start - 2.0).abs() < 1e-9, "{start}");
    }

    #[test]
    fn a_choir_on_too_few_cores_waits_for_its_last_phrase() {
        // four voices at once on two workers, each second of a voice taking a second
        let phrases: Vec<Phrase> = (0..4).map(|_| quiet(0.0, 5.0)).collect();
        let (start, finish) = start_at(&phrases, &[0; 4], FS, 2, FS, 0.0);
        assert!((start - 5.0).abs() < 1e-9 && (finish - 10.0).abs() < 1e-9, "{start} {finish}");
    }

    #[test]
    fn what_is_ready_does_not_count() {
        let half = (2.0 * FS) as usize;
        let (start, _) = start_at(&[quiet(0.0, 4.0)], &[half], FS, 1, FS / 1.5, 3.0);
        // 2 s left at 1.5 s each: done at 6 s
        assert!((start - 2.0).abs() < 1e-9, "{start}");
    }

    #[test]
    fn a_fast_voice_has_time_to_spare() {
        // half a second of work per second: 1 s of sound is ready 0.5 s after the start
        let ready = FS as usize;
        let (start, finish) = start_at(&[quiet(0.0, 4.0)], &[ready], FS, 1, 2.0 * FS, 0.5);
        assert!((start + 0.5).abs() < 1e-9 && (finish - 2.0).abs() < 1e-9, "{start} {finish}");
    }

    #[test]
    fn the_mix_is_final_up_to_the_first_unfinished_sample() {
        let phrases = [quiet(0.0, 2.0), quiet(1.0, 2.0), quiet(5.0, 1.0)];
        let s = |seconds: f64| (seconds * FS) as usize;
        assert_eq!(settled(&phrases, &[s(2.0), s(0.5), 0], s(6.0)), s(1.5));
        assert_eq!(settled(&phrases, &[s(2.0), s(2.0), 0], s(6.0)), s(5.0));
        assert_eq!(settled(&phrases, &[s(2.0), s(2.0), s(1.0)], s(6.0)), s(6.0));
    }

    #[test]
    fn the_limiter_keeps_a_chord_under_the_ceiling() {
        let mut limiter = Limiter::new(FS);
        for i in 0..4000 {
            let x = 2.0 * (i as f32 * 0.1).sin();
            assert!(limiter.next(x).abs() <= CEILING + 1e-6);
        }
        let mut limiter = Limiter::new(FS);
        assert_eq!(limiter.next(0.5), 0.5);
    }

    #[test]
    fn the_stream_is_as_long_as_the_piece_and_the_same_on_any_number_of_threads() {
        let song = r#"{"bpm": 120, "notes": [[60,1],[62,1],[0,1],[64,1],[60,1]], "lyrics": "ла ла ла ла"}"#;
        let render = |threads: usize| {
            let mut bytes = Vec::new();
            let summary = stream(crate::song::phrases(song, FS).unwrap(), FS, threads, &mut bytes).unwrap();
            assert_eq!(bytes.len(), 2 * (summary.seconds * FS).round() as usize);
            bytes
        };
        let one = render(1);
        assert_eq!(one, render(3));
        let peak = one.chunks(2).map(|b| i16::from_le_bytes([b[0], b[1]]).unsigned_abs()).max().unwrap();
        assert!(peak > 3000, "тихо: {peak}");
    }

    #[test]
    fn a_closed_pipe_ends_the_work() {
        struct Shut;
        impl Write for Shut {
            fn write(&mut self, _: &[u8]) -> io::Result<usize> {
                Err(io::ErrorKind::BrokenPipe.into())
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        let phrases = (0..8).map(|i| quiet(i as f64, 1.0)).collect();
        assert!(stream(phrases, FS, 2, &mut Shut).is_err());
    }
}
