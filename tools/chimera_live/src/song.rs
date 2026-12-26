//! A song as JSON → phrases for the voices.
//!
//! ```json
//! {"bpm": 96, "body": "female", "notes": [[67, 1], [0, 1], [69, 2]], "lyrics": "ла ла"}
//! ```
//! `notes` are `[midi, beats]`; midi 0 is a rest, and a rest of 0 beats is a breath without a pause.
//! The words come in one of three ways:
//!  - `lyrics`: one syllable per sounding note, exactly (what a score gives);
//!  - `syllables`: the same, as the engine's own IPA syllables;
//!  - `lines`: free words. Each line goes on one phrase of the melody (between rests), the melody
//!    starts over when there are more lines, and a line that is too long or too short is laid on
//!    the notes as a singer would: long notes split, short ones join the vowel before.
//!
//! Several voices: `{"bpm": 96, "parts": [{"body": "male", ...}, {"body": "child", "at": 8, ...}]}`,
//! `at` in beats. A part with `beat` instead of `notes` is a beatboxer: engine beat notation,
//! looped for `beats` beats.

use crate::diction::{clear, clear_vowel, hold, noises};
use crate::english::english;
use crate::voices::{Body, Phrase, Sound, length};
use chimera::phonetics::Syllable;
use chimera::phonetics::beatbox::parse_beat;
use chimera::phonetics::mandarin::MandarinLexicon;
use chimera::phonetics::russian;
use chimera::phonetics::sing::{SongOptions, SungNote, midi_to_hz, plan_song};
use chimera::phonetics::syllables::{Lang, lyrics_in};
use chimera::voice::human_voice::SourcePatch;
use serde::Deserialize;

/// The planner's time for a phrase's first beat: room for its consonants (s).
const LEAD: f64 = 0.3;
/// A voice starts this long before its first movement (s) and rings this long after its last one.
const RISE: f64 = 0.03;
const TAIL: f64 = 0.2;
/// A run of notes longer than this is split where a word ends, so one phrase doesn't hold up the
/// start of the whole song (s).
const LONG_RUN: f64 = 7.0;
/// Notes shorter than this don't split into two syllables (s).
const SHORTEST: f64 = 0.16;
/// The longest piece the program takes (s).
const LONGEST: f64 = 300.0;

#[derive(Deserialize)]
struct Song {
    bpm: f64,
    #[serde(default)]
    parts: Vec<Part>,
}

fn one() -> f64 {
    1.0
}

fn vibrato() -> f64 {
    35.0
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Part {
    #[serde(default, rename = "bpm")]
    _bpm: Option<f64>,
    #[serde(default)]
    body: Body,
    #[serde(default)]
    notes: Vec<[f64; 2]>,
    #[serde(default)]
    lyrics: Option<String>,
    #[serde(default)]
    syllables: Option<Vec<Syllable>>,
    #[serde(default)]
    lines: Vec<String>,
    /// how Latin script is read: "en" or "tr"
    #[serde(default)]
    lang: Lang,
    /// semitones added to every note
    #[serde(default)]
    transpose: f64,
    /// beats before the part begins
    #[serde(default)]
    at: f64,
    #[serde(default = "one")]
    gain: f64,
    /// vibrato on held notes (cents)
    #[serde(default = "vibrato")]
    vibrato: f64,
    #[serde(default)]
    beat: Option<String>,
    #[serde(default)]
    beats: f64,
}

/// Notes sung in one breath, and the beat they begin at.
#[derive(Clone, Debug, Default, PartialEq)]
struct Run {
    at: f64,
    notes: Vec<[f64; 2]>,
}

/// The melody's phrases, and how many beats it takes with its rests.
fn runs(notes: &[[f64; 2]]) -> (Vec<Run>, f64) {
    let mut out: Vec<Run> = Vec::new();
    let mut at = 0.0;
    let mut open = false;
    for note in notes {
        if note[0] > 0.0 {
            if !open {
                out.push(Run { at, notes: Vec::new() });
                open = true;
            }
            if let Some(run) = out.last_mut() {
                run.notes.push(*note);
            }
        } else {
            open = false;
        }
        at += note[1];
    }
    (out, at)
}

fn syllables(text: &str, lang: Lang) -> Vec<Syllable> {
    let mut words = lyrics_in(text, english(), &MandarinLexicon::new(), lang);
    for word in words.chunk_by_mut(|before, _| !before.word_end) {
        // the text of a word is not always split between its notes: «Чижик ~» is all on the first one
        if word.iter().any(|syllable| russian::contains_russian(&syllable.text)) {
            for syllable in word {
                for consonants in [&mut syllable.onset, &mut syllable.coda] {
                    clear(consonants);
                    hold(consonants);
                }
                clear_vowel(&mut syllable.nucleus);
            }
        }
    }
    words
}

/// Carries the vowel before onto a further note.
fn held(before: &Syllable) -> Syllable {
    Syllable { text: "-".into(), nucleus: before.nucleus.clone(), melisma: Some(true), word_end: before.word_end, ..Default::default() }
}

/// Lay a line's syllables on a phrase's notes. Too many syllables: the longest note splits in two
/// (the last one, which a singer holds, only when it is far longer than the rest). Too few: a
/// repeated note joins the one before, then the shortest notes carry the vowel on.
fn lay(run: &Run, words: &[Syllable], beat: f64) -> Result<Vec<SungNote>, String> {
    let mut notes = run.notes.clone();
    while notes.len() < words.len() {
        let last = notes.len() - 1;
        let weight = |i: usize| if i == last { notes[i][1] / 2.0 } else { notes[i][1] };
        // the first of equals: a rhythm splits its strong beats
        let longest = (0..notes.len()).fold(0, |best, i| if weight(i) > weight(best) + 1e-9 { i } else { best });
        let half = notes[longest][1] / 2.0;
        if half * beat < SHORTEST {
            return Err(format!("строка не помещается: {} слогов на фразу из {} нот — «{}»", words.len(), run.notes.len(), written(words)));
        }
        notes[longest][1] = half;
        notes.insert(longest + 1, notes[longest]);
    }
    let mut carried = vec![false; notes.len()];
    while notes.len() - carried.iter().filter(|c| **c).count() > words.len() {
        if let Some(i) = (1..notes.len()).find(|&i| notes[i][0] == notes[i - 1][0] && !carried[i]) {
            notes[i - 1][1] += notes[i][1];
            notes.remove(i);
            carried.remove(i);
            continue;
        }
        let free = (1..notes.len()).filter(|&i| !carried[i]);
        // the last of equals: the words begin where the tune does
        let Some(shortest) = free.reduce(|best, i| if notes[i][1] <= notes[best][1] + 1e-9 { i } else { best }) else { break };
        carried[shortest] = true;
    }
    let mut out: Vec<SungNote> = Vec::with_capacity(notes.len());
    let mut words = words.iter();
    for (note, carried) in notes.iter().zip(carried) {
        let syl = match out.last() {
            Some(before) if carried => held(&before.syl),
            _ => words.next().cloned().unwrap_or_default(),
        };
        out.push(SungNote { midi: note[0], beats: note[1], syl });
    }
    Ok(out)
}

fn written(words: &[Syllable]) -> String {
    words.iter().map(|s| if s.word_end { format!("{} ", s.text) } else { s.text.clone() }).collect::<String>().trim().to_string()
}

/// Cut the words into as many lines as the melody has phrases, at word ends, by how many notes
/// each phrase has.
fn share(words: &[Syllable], runs: &[Run]) -> Vec<Vec<Syllable>> {
    let notes: usize = runs.iter().map(|r| r.notes.len()).sum();
    let mut lines = Vec::new();
    let (mut from, mut sung) = (0, 0);
    for run in runs {
        sung += run.notes.len();
        let aim = (words.len() * sung).div_ceil(notes.max(1));
        let ends = (from + 1..=words.len()).filter(|&i| words[i - 1].word_end || i == words.len());
        let Some(to) = ends.min_by_key(|&i| i.abs_diff(aim)) else { break };
        lines.push(words[from..to].to_vec());
        from = to;
    }
    if let Some(last) = lines.last_mut() {
        last.extend_from_slice(&words[from..]);
    }
    lines
}

/// Free words on a melody: the phrases to sing, each with the beat it begins at.
fn sung_lines(part: &Part, beat: f64) -> Result<Vec<(f64, Vec<SungNote>)>, String> {
    let (melody, length) = runs(&part.notes);
    if melody.is_empty() {
        return Err("в мелодии нет нот".into());
    }
    if part.lines.iter().any(|line| line.contains(|c: char| c.is_ascii_digit())) {
        return Err("числа нужно писать словами".into());
    }
    let mut lines: Vec<Vec<Syllable>> = part.lines.iter().map(|line| syllables(line, part.lang)).filter(|line| !line.is_empty()).collect();
    if lines.is_empty() {
        return Err("нет слов: в строках нет ни одного слога".into());
    }
    if lines.len() < melody.len() {
        lines = share(&lines.concat(), &melody);
    }
    let mut out = Vec::new();
    for (i, line) in lines.iter().enumerate() {
        let run = &melody[i % melody.len()];
        let at = run.at + (i / melody.len()) as f64 * length;
        out.push((at, lay(run, line, beat)?));
    }
    Ok(out)
}

/// One syllable per sounding note, as written.
fn sung_score(part: &Part) -> Result<Vec<(f64, Vec<SungNote>)>, String> {
    let words = match (&part.syllables, &part.lyrics) {
        (Some(ready), _) => ready.clone(),
        (None, Some(text)) => syllables(text, part.lang),
        (None, None) => return Err("нет слов: нужны lyrics, syllables или lines".into()),
    };
    let (melody, _) = runs(&part.notes);
    let sounding: usize = melody.iter().map(|run| run.notes.len()).sum();
    if words.len() != sounding {
        return Err(format!("слогов {}, нот {sounding}: {}", words.len(), written(&words)));
    }
    let mut words = words.into_iter();
    Ok(melody.iter().map(|run| (run.at, run.notes.iter().zip(&mut words).map(|(note, syl)| SungNote { midi: note[0], beats: note[1], syl }).collect())).collect())
}

/// Cut a phrase where its words take a breath, and a very long one at the word end nearest its
/// middle.
fn breaths(at: f64, notes: Vec<SungNote>, beat: f64) -> Vec<(f64, Vec<SungNote>)> {
    let mut out: Vec<(f64, Vec<SungNote>)> = Vec::new();
    let mut now = at;
    let mut fresh = true;
    for note in notes {
        let (beats, ends) = (note.beats, note.syl.phrase_end);
        if fresh {
            out.push((now, Vec::new()));
        }
        if let Some((_, open)) = out.last_mut() {
            open.push(note);
        }
        now += beats;
        fresh = ends;
    }
    out.into_iter().flat_map(|(at, notes)| halves(at, notes, beat)).collect()
}

fn halves(at: f64, mut notes: Vec<SungNote>, beat: f64) -> Vec<(f64, Vec<SungNote>)> {
    let length: f64 = notes.iter().map(|n| n.beats).sum();
    if length * beat <= LONG_RUN {
        return vec![(at, notes)];
    }
    let mut best: Option<(f64, usize, f64)> = None;
    let mut now = 0.0;
    for i in 0..notes.len() - 1 {
        now += notes[i].beats;
        let carried_on = notes[i + 1].syl.melisma == Some(true);
        let off = (now - length / 2.0).abs();
        if notes[i].syl.word_end && !carried_on && best.is_none_or(|(least, _, _)| off < least) {
            best = Some((off, i + 1, now));
        }
    }
    let Some((_, cut, beats)) = best else { return vec![(at, notes)] };
    let rest = notes.split_off(cut);
    let mut out = halves(at, notes, beat);
    out.extend(halves(at + beats, rest, beat));
    out
}

/// Every phrase of every part. `fs` is the output rate.
pub fn phrases(json: &str, fs: f64) -> Result<Vec<Phrase>, String> {
    let song: Song = serde_json::from_str(json).map_err(|e| format!("песня не читается: {e}"))?;
    if !(20.0..=400.0).contains(&song.bpm) {
        return Err(format!("темп {} вне 20–400", song.bpm));
    }
    let parts = if song.parts.is_empty() { vec![serde_json::from_str::<Part>(json).map_err(|e| format!("песня не читается: {e}"))?] } else { song.parts };
    let beat = 60.0 / song.bpm;
    // voices add up as their powers do; one alone may use the whole range
    let level = 1.2 / (parts.len() as f64).sqrt();
    let mut out = Vec::new();
    for (number, part) in parts.iter().enumerate() {
        let named = |e: String| if parts.len() > 1 { format!("голос {}: {e}", number + 1) } else { e };
        part_phrases(part, song.bpm, beat, level * part.gain, fs, &mut out).map_err(named)?;
    }
    if out.is_empty() {
        return Err("в песне нет ни одной ноты".into());
    }
    let longest = length(&out) as f64 / fs;
    if longest > LONGEST {
        return Err(format!("песня на {longest:.0} с, предел {LONGEST:.0} с"));
    }
    Ok(out)
}

fn part_phrases(part: &Part, bpm: f64, beat: f64, gain: f64, fs: f64, out: &mut Vec<Phrase>) -> Result<(), String> {
    if part.notes.iter().any(|n| !(n[0] + part.transpose <= 108.0 && (0.0..=64.0).contains(&n[1]))) {
        return Err("нота вне голоса: высота до 108, длина 0–64 доли".into());
    }
    if let Some(text) = &part.beat {
        let steps = parse_beat(text);
        if steps.iter().all(Option::is_none) || part.beats <= 0.0 {
            return Err("битбоксу нужны beat с ударами и beats — сколько долей".into());
        }
        out.push(Phrase {
            body: part.body,
            sound: Sound::Beat { steps, bpm, swing: 0.0 },
            // the sequencer's first hit comes HORIZON after its start, a phrase's first beat LEAD after
            start: ((part.at * beat + LEAD - chimera::control::beat_player::BeatPlayer::HORIZON) * fs) as usize,
            len: ((part.beats * beat + 0.3) * fs) as usize,
            gain: gain as f32,
            noises: Vec::new(),
        });
        return Ok(());
    }
    let sung = if part.lines.is_empty() { sung_score(part)? } else { sung_lines(part, beat)? };
    for (at, notes) in sung.into_iter().flat_map(|(at, notes)| breaths(at, notes, beat)) {
        let notes: Vec<SungNote> = notes.into_iter().map(|n| SungNote { midi: n.midi + part.transpose, ..n }).collect();
        let mut plan = plan_song(&notes, &SongOptions { body: part.body.mix(), bpm, t0: LEAD, vibrato: part.vibrato });
        let first = plan.gestures.iter().map(|g| g.t0).fold(LEAD, f64::min);
        let skip = (first - RISE).max(0.0);
        for gesture in plan.gestures.iter_mut() {
            gesture.t0 -= skip;
            gesture.t1 -= skip;
        }
        let in_phrase = |t: f64| ((t - skip) * fs) as f32;
        out.push(Phrase {
            body: part.body,
            noises: noises(&plan).into_iter().map(|(from, to)| (in_phrase(from), in_phrase(to))).collect(),
            sound: Sound::Voice {
                source: SourcePatch { f0: Some(midi_to_hz(notes[0].midi)), voiced: Some(true), pressure: Some(9.0), tension: Some(0.55), ..Default::default() },
                gestures: plan.gestures,
            },
            start: (((part.at + at) * beat + skip) * fs) as usize,
            len: ((plan.end - skip + TAIL) * fs) as usize,
            gain: gain as f32,
        });
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const FS: f64 = 16000.0;

    fn words(text: &str) -> Vec<Syllable> {
        syllables(text, Lang::En)
    }

    fn run(beats: &[f64]) -> Run {
        Run { at: 0.0, notes: beats.iter().enumerate().map(|(i, b)| [60.0 + i as f64, *b]).collect() }
    }

    fn sung(notes: &[SungNote]) -> Vec<(String, f64)> {
        notes.iter().map(|n| (n.syl.text.clone(), n.beats)).collect()
    }

    #[test]
    fn rests_cut_the_melody_and_keep_the_time() {
        let (cut, length) = runs(&[[60.0, 1.0], [62.0, 1.0], [0.0, 2.0], [64.0, 1.0], [0.0, 0.0], [65.0, 3.0]]);
        assert_eq!(cut.iter().map(|r| (r.at, r.notes.len())).collect::<Vec<_>>(), [(0.0, 2), (4.0, 1), (5.0, 1)]);
        assert_eq!(length, 8.0);
        assert_eq!(cut[0].notes, [[60.0, 1.0], [62.0, 1.0]]);
    }

    #[test]
    fn russian_words_become_one_syllable_per_vowel() {
        assert_eq!(words("Во поле берёза стояла").len(), 9);
        assert!(words("Игорёк")[2].word_end);
    }

    #[test]
    fn russian_is_sung_for_russian_ears_and_the_rest_as_it_was() {
        let sounds = |text: &str| {
            let voiced = |syllable: &Syllable| crate::diction::written(syllable.onset.iter().chain([&syllable.nucleus]).chain(&syllable.coda));
            words(text).iter().map(voiced).collect::<Vec<String>>().join(" ")
        };
        assert_eq!(sounds("Есть и ситцы, и парча"), "jestʲ i sʲi ttsɪ i paɾ tʃʲa");
        // a word with a hyphen keeps all of its text on the first syllable of each part
        assert_eq!(sounds("Чижик-пыжик"), "tʃʲi ʐɪk pɪ ʐɪk");
        assert_eq!(sounds("take two"), "tʰeɪkʰ tʰu");
    }

    #[test]
    fn as_many_syllables_as_notes_go_one_to_one() {
        let notes = lay(&run(&[1.0, 1.0, 2.0]), &words("мама ты"), 0.5).unwrap();
        assert_eq!(sung(&notes), [("ма".into(), 1.0), ("ма".into(), 1.0), ("ты".into(), 2.0)]);
    }

    #[test]
    fn a_long_line_splits_the_longest_notes() {
        let notes = lay(&run(&[1.0, 2.0, 1.0]), &words("мама мыла"), 0.5).unwrap();
        assert_eq!(notes.iter().map(|n| (n.midi, n.beats)).collect::<Vec<_>>(), [(60.0, 1.0), (61.0, 1.0), (61.0, 1.0), (62.0, 1.0)]);
        // the held last note splits only when it is more than twice as long as the others
        let notes = lay(&run(&[1.0, 1.0, 2.0]), &words("мама мыла"), 0.5).unwrap();
        assert_eq!(notes.iter().map(|n| n.beats).collect::<Vec<_>>(), [0.5, 0.5, 1.0, 2.0]);
    }

    #[test]
    fn a_short_line_carries_its_vowels() {
        let notes = lay(&run(&[1.0, 0.5, 0.5, 2.0]), &words("лето"), 0.5).unwrap();
        assert_eq!(notes.len(), 4);
        assert_eq!(notes.iter().map(|n| n.syl.melisma == Some(true)).collect::<Vec<_>>(), [false, true, true, false]);
        // a repeated note is one longer note, not the same vowel twice
        let same = Run { at: 0.0, notes: vec![[60.0, 1.0], [60.0, 1.0], [64.0, 1.0]] };
        assert_eq!(sung(&lay(&same, &words("лето"), 0.5).unwrap()), [("ле".into(), 2.0), ("то".into(), 1.0)]);
    }

    #[test]
    fn voices_with_repeats_in_the_same_places_sing_the_words_together() {
        let laid = |pitches: [f64; 4]| {
            let notes = pitches.iter().map(|midi| [*midi, 1.0]).collect();
            sung(&lay(&Run { at: 0.0, notes }, &words("мама"), 0.5).unwrap())
        };
        assert_ne!(laid([60.0, 60.0, 64.0, 64.0]), laid([57.0, 57.0, 57.0, 60.0]));
        // so a choir marks the repeat its other voices do not make: 64.01 is not 64
        assert_eq!(laid([60.0, 60.0, 64.0, 64.01]), laid([57.0, 57.0, 57.01, 60.0]));
    }

    #[test]
    fn a_line_that_cannot_be_sung_in_time_says_so() {
        let e = lay(&run(&[0.5, 0.5]), &words("раз два три четыре пять шесть семь"), 0.5).unwrap_err();
        assert!(e.contains("не помещается") && e.contains("четыре"), "{e}");
    }

    #[test]
    fn more_lines_than_phrases_start_the_tune_over() {
        let part: Part = serde_json::from_str(r#"{"notes": [[60,1],[62,1],[0,2],[64,1],[65,1],[0,2]], "lines": ["мама","папа","дядя"]}"#).unwrap();
        let lines = sung_lines(&part, 0.5).unwrap();
        assert_eq!(lines.iter().map(|(at, notes)| (*at, notes[0].midi)).collect::<Vec<_>>(), [(0.0, 60.0), (4.0, 64.0), (8.0, 60.0)]);
    }

    #[test]
    fn fewer_lines_than_phrases_are_shared_between_them_at_word_ends() {
        let part: Part = serde_json::from_str(r#"{"notes": [[60,1],[62,1],[64,1],[0,1],[64,1],[65,1],[0,1]], "lines": ["мама мыла раму"]}"#).unwrap();
        let lines = sung_lines(&part, 0.5).unwrap();
        let said: Vec<String> = lines.iter().map(|(_, notes)| written(&notes.iter().map(|n| n.syl.clone()).collect::<Vec<_>>())).collect();
        assert_eq!(said, ["мама мыла", "раму"]);
    }

    #[test]
    fn a_score_must_match_its_notes_exactly() {
        let e = phrases(r#"{"bpm": 100, "notes": [[60,1],[62,1]], "lyrics": "ла"}"#, FS).unwrap_err();
        assert!(e.contains("слогов 1, нот 2"), "{e}");
    }

    #[test]
    fn commas_and_long_runs_become_phrases_of_their_own() {
        let song = r#"{"bpm": 60, "notes": [[60,2],[60,2],[60,2],[60,2]], "lyrics": "мама папа"}"#;
        assert_eq!(phrases(song, FS).unwrap().len(), 2);
        let song = r#"{"bpm": 120, "notes": [[60,1],[60,1],[60,1],[60,1]], "lyrics": "мама, папа"}"#;
        assert_eq!(phrases(song, FS).unwrap().len(), 2);
    }

    #[test]
    fn the_first_beat_of_every_part_falls_together() {
        let song = r#"{"bpm": 60, "parts": [
            {"notes": [[60,1]], "lyrics": "ла"},
            {"body": "child", "at": 2, "notes": [[72,1]], "lyrics": "а"},
            {"beat": "b . . .", "beats": 4}]}"#;
        let out = phrases(song, FS).unwrap();
        assert_eq!(out.len(), 3);
        let start = |i: usize| out[i].start as f64 / FS;
        assert!(start(0) < 0.3 && start(1) > 2.0 && start(1) < 2.3, "{} {}", start(0), start(1));
        assert!((start(2) - 0.1).abs() < 1e-3, "{}", start(2));
    }

    #[test]
    fn nonsense_is_refused_in_words() {
        for (json, want) in [
            ("[]", "не читается"),
            (r#"{"bpm": 5, "notes": [[60,1]], "lyrics": "ла"}"#, "темп"),
            (r#"{"bpm": 100, "notes": [[60,1]]}"#, "нет слов"),
            (r#"{"bpm": 100, "notes": [[0,1]], "lines": ["ла"]}"#, "нет нот"),
            (r#"{"bpm": 100, "notes": [[60,1]], "lines": ["..."]}"#, "нет слов"),
            (r#"{"bpm": 100, "notes": [[60,1]], "lines": ["мне 5"]}"#, "словами"),
            (r#"{"bpm": 100, "notes": [[60,1]], "words": "ла"}"#, "не читается"),
            (r#"{"bpm": 100, "notes": [[160,1]], "lyrics": "ла"}"#, "вне голоса"),
        ] {
            let e = phrases(json, FS).unwrap_err();
            assert!(e.contains(want), "{json}: {e}");
        }
    }
}
