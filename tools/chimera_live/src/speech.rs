//! Text → phrases of speech.
//!
//! Russian words go through the engine's own Russian rules with their vowels unreduced (what the
//! robot speaks with: it is heard better than the phonetic reduction), Latin script through its
//! English ones. A stress mark after a vowel (U+0301) decides the stress; without one the engine
//! knows the common words and stresses the first vowel of the rest.

use crate::diction::{clear, clear_vowel};
use crate::english::english;
use crate::voices::{Body, Phrase, Sound};
use chimera::phonetics::Intonation;
use chimera::phonetics::Segment;
use chimera::phonetics::planner::{PlanOptions, plan_utterance};
use chimera::phonetics::russian;
use chimera::voice::human_voice::SourcePatch;

/// A voice starts this long before its first sound (s) and rings this long after its last one.
const LEAD: f64 = 0.05;
const TAIL: f64 = 0.3;
/// Silence after a comma and after a sentence (s).
const COMMA: f64 = 0.18;
const SENTENCE: f64 = 0.35;
/// The longest text the program takes (letters).
const LONGEST: usize = 2000;

/// Words said in one breath, and how the voice ends them.
#[derive(Debug, Default, PartialEq)]
struct Breath {
    words: Vec<String>,
    question: bool,
    pause: f64,
}

fn in_word(c: char) -> bool {
    russian::is_letter(c) || c.is_ascii_alphabetic() || matches!(c, '\u{301}' | '\u{308}' | '\u{306}' | '\'' | '’')
}

/// Where the voice breathes: at commas, dashes, brackets and the ends of sentences. A hyphen
/// inside a word belongs to it.
fn breaths(text: &str) -> Vec<Breath> {
    let letters: Vec<char> = text.chars().collect();
    let mut out: Vec<Breath> = vec![Breath::default()];
    for (i, &c) in letters.iter().enumerate() {
        let before = i.checked_sub(1).map(|p| letters[p]);
        let after = letters.get(i + 1).copied();
        let joins = c == '-' && before.is_some_and(in_word) && after.is_some_and(in_word);
        let Some(open) = out.last_mut() else { break };
        if in_word(c) || joins {
            match open.words.last_mut() {
                Some(word) if before.is_some_and(|p| in_word(p) || p == '-') => word.push(c),
                _ => open.words.push(c.to_string()),
            }
            continue;
        }
        let ends = matches!(c, '.' | '!' | '?' | '…' | '\n');
        if ends || matches!(c, ',' | ';' | ':' | '(' | ')' | '—' | '–' | '-') {
            // "?!" and "..." are one ending: it belongs to the breath before
            let last = if open.words.is_empty() { out.len().checked_sub(2) } else { Some(out.len() - 1) };
            if let Some(said) = last.and_then(|i| out.get_mut(i)) {
                said.question |= c == '?';
                said.pause = said.pause.max(if ends { SENTENCE } else { COMMA });
            }
            if out.last().is_some_and(|open| !open.words.is_empty()) {
                out.push(Breath::default());
            }
        }
    }
    out.retain(|breath| !breath.words.is_empty());
    out
}

fn segments(words: &[String]) -> Vec<Segment> {
    let mut out: Vec<Segment> = Vec::new();
    for (i, word) in words.iter().enumerate() {
        let mut sounds = if russian::contains_russian(word) {
            let mut sounds = russian::word_before(word, words.get(i + 1).map(String::as_str), false);
            clear(&mut sounds);
            sounds.iter_mut().for_each(clear_vowel);
            sounds
        } else {
            english().word(&word.replace('’', "'"), true)
        };
        if let Some(last) = sounds.last_mut() {
            last.word_end = Some(true);
        }
        out.append(&mut sounds);
    }
    out
}

/// The phrases that say `text`. `fs` is the output rate.
pub fn phrases(text: &str, body: Body, fs: f64) -> Result<Vec<Phrase>, String> {
    if text.chars().count() > LONGEST {
        return Err(format!("текст длиннее {LONGEST} знаков"));
    }
    if text.contains(|c: char| c.is_ascii_digit()) {
        return Err("числа нужно писать словами".into());
    }
    let f0 = body.speaking_f0();
    let mut out = Vec::new();
    let mut at = 0.0;
    for breath in breaths(text) {
        let sounds = segments(&breath.words);
        if sounds.is_empty() {
            continue;
        }
        let intonation = Some(if breath.question { Intonation::Question } else { Intonation::Statement });
        let plan = plan_utterance(&sounds, &PlanOptions { body: body.mix(), t0: LEAD, f0: Some(f0), intonation, ..Default::default() });
        out.push(Phrase {
            body,
            sound: Sound::Voice { source: SourcePatch::f0(f0), gestures: plan.gestures },
            start: (at * fs) as usize,
            len: ((plan.end + TAIL) * fs) as usize,
            gain: body.speaking_gain(),
            noises: Vec::new(),
        });
        at += plan.end + breath.pause - LEAD;
    }
    if out.is_empty() {
        return Err("нечего сказать: в тексте нет ни одного слова".into());
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    const FS: f64 = 16000.0;

    fn split(text: &str) -> Vec<(String, bool, f64)> {
        breaths(text).into_iter().map(|b| (b.words.join(" "), b.question, b.pause)).collect()
    }

    #[test]
    fn a_breath_ends_at_punctuation() {
        assert_eq!(
            split("Привет, я Игорёк! Как дела?.. Пока"),
            [
                ("Привет".into(), false, COMMA),
                ("я Игорёк".into(), false, SENTENCE),
                ("Как дела".into(), true, SENTENCE),
                ("Пока".into(), false, 0.0),
            ]
        );
    }

    #[test]
    fn a_dash_is_a_pause_and_a_hyphen_is_not() {
        assert_eq!(split("Химера — это по-русски"), [("Химера".into(), false, COMMA), ("это по-русски".into(), false, 0.0)]);
        assert_eq!(split("Ку-ку"), [("Ку-ку".into(), false, 0.0)]);
    }

    #[test]
    fn marks_without_words_add_nothing() {
        assert_eq!(split("... — !"), []);
        assert!(phrases("...", Body::Male, FS).unwrap_err().contains("нечего"));
    }

    #[test]
    fn a_stress_mark_stays_with_its_word() {
        assert_eq!(split("Химе́ра поёт"), [("Химе́ра поёт".into(), false, 0.0)]);
        let stressed: Vec<u8> = segments(&["Химе́ра".into()]).iter().filter_map(|s| s.stress).collect();
        assert_eq!(stressed, [0, 1, 0]);
    }

    #[test]
    fn russian_and_latin_words_live_in_one_phrase() {
        let sounds = segments(&["слушай".into(), "rock".into()]);
        assert_eq!(sounds.iter().filter(|s| s.word_end == Some(true)).count(), 2);
    }

    #[test]
    fn each_breath_is_a_phrase_and_they_follow_each_other() {
        let out = phrases("Раз, два, три.", Body::Child, FS).unwrap();
        assert_eq!(out.len(), 3);
        for pair in out.windows(2) {
            let gap = pair[1].start as f64 - pair[0].end() as f64;
            // the tail and the lead lie over the pause
            assert!((gap / FS - (COMMA - TAIL - LEAD)).abs() < 2.0 / FS, "{gap}");
        }
    }

    #[test]
    fn digits_are_refused_in_words() {
        assert!(phrases("мне 5 лет", Body::Male, FS).unwrap_err().contains("словами"));
    }
}
