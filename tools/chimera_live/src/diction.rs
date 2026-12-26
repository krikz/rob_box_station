//! What makes the words easier to make out.
//!
//! The engine's own Russian rules lean on English: п, т and к come with a puff of breath, a soft
//! consonant is a hard one with a [j] after it, «ы» is the vowel of "roses", which Russians hear as
//! «ю», and «х» is so soft that it passes for «к». In a song consonants are short as well, and a small
//! speaker in a room loses them first.
//!
//! Each change was tried alone while a recogniser listened to the songbook, 54 lines in two voices,
//! in silence and in a room's hum 12 dB below the voice. Not here because they changed nothing: longer
//! stops and fricatives, a rolled hard «р», a hum behind б, д and г, «а» for an unstressed «о». Speech
//! needs only [`clear`] and [`clear_vowel`]: longer or louder consonants made it worse.

use chimera::anatomy::human::BodyMix;
use chimera::phonetics::inventory::{Manner, phoneme};
use chimera::phonetics::{Plan, Segment};

/// The engine writes softness as a [j] this short (s).
const GLIDE: f64 = 0.025;
/// How many times louder consonants of noise are sung: 6 dB.
const LOUDER: f32 = 2.0;
/// They get louder and quieter again over this many samples: 12 ms at the speaker's rate.
const EDGE: f32 = 200.0;

/// The consonants of a Russian word as Russians say them; vowels among them stay as they are.
pub fn clear(consonants: &mut Vec<Segment>) {
    let mut i = 0;
    while i < consonants.len() {
        let soft = consonants.get(i + 1).is_some_and(|next| next.ipa == "j" && next.dur == Some(GLIDE));
        let sound = &mut consonants[i];
        match sound.ipa.as_str() {
            "p" | "t" | "k" => sound.aspirated = Some(false),
            "x" if !soft => sound.ipa = "χ".into(),
            _ => {}
        }
        if soft && sound.ipa == "ɾ" {
            // a soft «р» keeps the [j] and rolls: palatalized, it is heard as «й»
            (sound.ipa, sound.dur) = ("r".into(), Some(0.07));
        } else if soft {
            sound.palatalized = Some(true);
            consonants.remove(i + 1);
        }
        i += 1;
    }
}

/// A vowel of a Russian word.
pub fn clear_vowel(vowel: &mut Segment) {
    if vowel.ipa == "ɨ" {
        vowel.ipa = "ɪ".into();
    }
}

/// м, н, л and р are sung as long as they are spoken: the engine sings every consonant a fifth shorter.
pub fn hold(consonants: &mut [Segment]) {
    for sound in consonants.iter_mut().filter(|sound| sound.dur.is_none() && matches!(sound.ipa.as_str(), "m" | "n" | "ɫ" | "l" | "ɾ")) {
        sound.dur = phoneme(&sound.ipa, BodyMix::MALE).map(|usual| usual.dur);
    }
}

/// Where a song's consonants of noise are, from and to (s).
pub fn noises(plan: &Plan) -> Vec<(f64, f64)> {
    let noise = |ipa: &str| phoneme(ipa, BodyMix::MALE).is_some_and(|sound| matches!(sound.manner, Manner::Stop | Manner::Fricative | Manner::Affricate));
    plan.segments.iter().filter(|sound| noise(&sound.ipa)).map(|sound| (sound.t0, sound.t1)).collect()
}

/// How many times louder the voice is at this sample, among these noises (samples).
pub fn swell(noises: &[(f32, f32)], at: f32) -> f32 {
    let inside = |(from, to): &(f32, f32)| ((at - from).min(to - at) / EDGE + 0.5).clamp(0.0, 1.0);
    1.0 + (LOUDER - 1.0) * noises.iter().map(inside).fold(0.0, f32::max)
}

/// Sounds as text: ʲ after a soft consonant, ʰ after one with a puff of breath.
#[cfg(test)]
pub fn written<'a>(sounds: impl IntoIterator<Item = &'a Segment>) -> String {
    let one = |sound: &Segment| {
        let puffs = matches!(sound.ipa.as_str(), "p" | "t" | "k") && sound.aspirated != Some(false);
        sound.ipa.clone() + if puffs { "ʰ" } else { "" } + if sound.palatalized == Some(true) { "ʲ" } else { "" }
    };
    sounds.into_iter().map(one).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use chimera::phonetics::russian;

    fn said(word: &str) -> String {
        let mut sounds = russian::word(word, false);
        clear(&mut sounds);
        sounds.iter_mut().for_each(clear_vowel);
        written(&sounds)
    }

    #[test]
    fn consonants_are_soft_or_hard_and_do_not_puff() {
        assert_eq!(said("тётя"), "tʲotʲa");
        assert_eq!(said("кот"), "kot");
        assert_eq!(said("хлеб"), "χlʲep");
        assert_eq!(said("стихи"), "stʲixʲi");
        // the [j] of «я» after «ь» is a sound of its own
        assert_eq!(said("семья"), "sʲemʲja");
    }

    #[test]
    fn a_soft_r_rolls_and_keeps_its_glide() {
        assert_eq!(said("берёт"), "bʲerjot");
        assert_eq!(said("рот"), "ɾot");
    }

    #[test]
    fn y_is_not_the_vowel_of_roses() {
        assert_eq!(said("мыши"), "mɪʂɪ");
    }

    #[test]
    fn only_sonorants_get_a_length_of_their_own() {
        let mut sounds = russian::word("лампа", false);
        hold(&mut sounds);
        let timed: Vec<&str> = sounds.iter().filter(|sound| sound.dur.is_some()).map(|sound| sound.ipa.as_str()).collect();
        assert_eq!(timed, ["ɫ", "m"]);
        // a doubled one is longer than that already
        let mut doubled = russian::word("ванна", false);
        let length = doubled[2].dur;
        hold(&mut doubled);
        assert!(doubled[2].dur == length && length > phoneme("n", BodyMix::MALE).map(|n| n.dur));
    }

    #[test]
    fn noise_is_louder_between_its_edges_and_the_rest_is_as_it_was() {
        let noises = [(1000.0, 2000.0), (2100.0, 3000.0)];
        assert_eq!([0.0, 850.0, 1000.0, 1500.0, 2500.0, 3150.0].map(|at| swell(&noises, at)), [1.0, 1.0, 1.5, 2.0, 2.0, 1.0]);
        assert_eq!(swell(&[], 5.0), 1.0);
    }
}
