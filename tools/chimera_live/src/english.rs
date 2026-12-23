//! English words, as far as songs and small talk go.
//!
//! Without a dictionary the engine reads English letter by letter: "one" comes out as "oun", and
//! "the" loses its vowel, so a line no longer matches its notes. The whole CMUdict is 126 thousand
//! words and megabytes of memory; `english.dict` keeps the common ones.

use chimera::phonetics::english::EnglishG2P;
use std::sync::LazyLock;

const WORDS: &str = include_str!("english.dict");

pub fn english() -> &'static EnglishG2P {
    static ENGLISH: LazyLock<EnglishG2P> = LazyLock::new(|| {
        let mut english = EnglishG2P::new();
        english.load_dict(WORDS);
        english
    });
    &ENGLISH
}

#[cfg(test)]
mod tests {
    use super::*;
    use chimera::phonetics::mandarin::MandarinLexicon;
    use chimera::phonetics::syllables::{Lang, lyrics_in};

    fn sounds(word: &str) -> String {
        english().word(word, false).iter().map(|s| s.ipa.as_str()).collect()
    }

    #[test]
    fn common_words_are_said_and_not_spelled() {
        assert_eq!(sounds("one"), "wʌn");
        assert_eq!(sounds("The"), "ðə");
        // a word the list has not got is still read
        assert!(!sounds("blorp").is_empty());
    }

    #[test]
    fn every_word_of_the_list_takes_a_note_per_vowel() {
        let mandarin = MandarinLexicon::new();
        for (word, phones) in WORDS.lines().filter_map(|line| line.split_once('\t')) {
            // CMUdict writes the stress as a digit after every vowel
            let vowels = phones.matches(['0', '1', '2']).count();
            assert_eq!(lyrics_in(word, english(), &mandarin, Lang::En).len(), vowels, "{word}: {phones}");
        }
    }
}
