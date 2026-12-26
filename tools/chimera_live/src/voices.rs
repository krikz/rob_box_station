//! One phrase of one singer: what to sing, when, and how it becomes samples.
//!
//! Every phrase gets a voice of its own, so phrases can be computed side by side on several cores
//! and played one after another. A breath separates phrases, so nothing audible is lost at the seam.

use crate::diction::swell;
use chimera::anatomy::human::{BODY_CHILD, BODY_FEMALE, BODY_MALE, BodyMix, HumanBody};
use chimera::control::beat_player::BeatPlayer;
use chimera::control::score::Gesture;
use chimera::phonetics::beatbox::{BeatStep, beat_ready};
use chimera::voice::human_voice::{HumanVoice, SourcePatch, oversample_for};
use serde::Deserialize;

/// Samples per block: the engine's own render quantum.
pub const BLOCK: usize = 128;
/// The engine works the throat's shape out once in this many of its samples (0.08 ms at 16 kHz).
const STRETCH: usize = 8;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Body {
    #[default]
    Male,
    Female,
    Child,
}

impl Body {
    pub fn parse(name: &str) -> Result<Body, String> {
        match name {
            "male" => Ok(Body::Male),
            "female" => Ok(Body::Female),
            "child" => Ok(Body::Child),
            _ => Err(format!("нет голоса {name:?}: есть male, female, child")),
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Body::Male => "male",
            Body::Female => "female",
            Body::Child => "child",
        }
    }

    pub fn mix(self) -> BodyMix {
        self.name().into()
    }

    pub fn human(self) -> HumanBody {
        match self {
            Body::Male => BODY_MALE,
            Body::Female => BODY_FEMALE,
            Body::Child => BODY_CHILD,
        }
    }

    /// The pitch this body speaks at (Hz), the engine's own `render text` values.
    pub fn speaking_f0(self) -> f64 {
        match self {
            Body::Male => 112.0,
            Body::Female => 205.0,
            Body::Child => 250.0,
        }
    }

    /// The engine speaks quietly, a small body more so; this brings each of them to the level of
    /// the other voices (measured: about −16 LUFS).
    pub fn speaking_gain(self) -> f32 {
        match self {
            Body::Male | Body::Female => 2.4,
            Body::Child => 3.6,
        }
    }
}

/// What the voice does during its phrase.
#[derive(Clone, Debug)]
pub enum Sound {
    /// planned gestures: singing or speech
    Voice { source: SourcePatch, gestures: Vec<Gesture> },
    /// beatbox steps, sixteen to a bar, looped for the phrase's length
    Beat { steps: Vec<Option<BeatStep>>, bpm: f64, swing: f64 },
}

#[derive(Clone, Debug)]
pub struct Phrase {
    pub body: Body,
    pub sound: Sound,
    /// where the phrase's first sample lies in the piece
    pub start: usize,
    pub len: usize,
    pub gain: f32,
    /// where it is louder, from and to (samples from its start)
    pub noises: Vec<(f32, f32)>,
}

/// How many samples a piece takes.
pub fn length(phrases: &[Phrase]) -> usize {
    phrases.iter().map(Phrase::end).max().unwrap_or(0)
}

impl Phrase {
    pub fn end(&self) -> usize {
        self.start + self.len
    }

    /// Compute the phrase, handing over `chunk` samples at a time. `emit` returns false to stop.
    pub fn render(&self, fs: f64, chunk: usize, emit: impl FnMut(Vec<f32>) -> bool) {
        let mut voice = HumanVoice::new(fs, self.body.human(), oversample_for(fs));
        voice.use_fast(STRETCH);
        self.perform(voice, chunk, emit);
    }

    fn perform(&self, mut voice: HumanVoice, chunk: usize, mut emit: impl FnMut(Vec<f32>) -> bool) {
        let mut beat = None;
        match &self.sound {
            Sound::Voice { source, gestures } => {
                voice.set_source(source);
                voice.schedule(gestures);
            }
            Sound::Beat { steps, bpm, swing } => {
                voice.set_articulation(&beat_ready(self.body.mix()), None);
                voice.set_source(&SourcePatch { f0: Some(100.0), voiced: Some(true), pressure: Some(8.0), ..Default::default() });
                voice.set_gate(0.0);
                let mut player = BeatPlayer::new();
                player.body = self.body.mix();
                player.set_steps(steps);
                player.set_tempo(*bpm, *swing);
                player.start(voice.clock);
                beat = Some(player);
            }
        }
        let mut done = 0;
        while done < self.len {
            let mut samples = vec![0f32; chunk.min(self.len - done)];
            for block in samples.chunks_mut(BLOCK) {
                if let Some(player) = beat.as_mut() {
                    let clock = voice.clock;
                    player.tick(clock, &mut |gestures: &[Gesture]| voice.schedule(gestures));
                }
                voice.render(block);
            }
            for (at, sample) in (done..).zip(samples.iter_mut()) {
                *sample *= self.gain * swell(&self.noises, at as f32);
            }
            done += samples.len();
            if !emit(samples) {
                return;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FS: f64 = 16000.0;

    /// How far the fast rendering of a phrase is below the voice itself (dB).
    fn apart(phrase: &Phrase) -> f64 {
        let (mut full, mut fast) = (Vec::new(), Vec::new());
        phrase.perform(HumanVoice::new(FS, phrase.body.human(), oversample_for(FS)), 4096, |samples| {
            full.extend(samples);
            true
        });
        phrase.render(FS, 1000, |samples| {
            fast.extend(samples);
            true
        });
        assert_eq!(full.len(), fast.len());
        let power = |x: &mut dyn Iterator<Item = f32>| x.map(|x| (x as f64).powi(2)).sum::<f64>();
        10.0 * (power(&mut full.iter().copied()) / power(&mut full.iter().zip(&fast).map(|(a, b)| a - b))).log10()
    }

    #[test]
    fn a_fast_voice_does_what_the_full_one_does() {
        for (body, middle) in [(Body::Male, 56), (Body::Female, 67), (Body::Child, 72)] {
            let notes = [-5, 0, 4, 7, 0].map(|step| format!("[{},1]", middle + step)).join(",");
            let singer = format!(r#"{{"body": "{}", "notes": [{notes}], "lines": ["щука шла в чащу"]}}"#, body.name());
            let drummer = format!(r#"{{"body": "{}", "beat": "b . t . k . t .", "beats": 2}}"#, body.name());
            let mut phrases = crate::song::phrases(&format!(r#"{{"bpm": 110, "parts": [{singer}, {drummer}]}}"#), FS).unwrap();
            phrases.extend(crate::speech::phrases("Спит жук, цветёт чай.", body, FS).unwrap());
            for phrase in phrases {
                // a beat is bursts of noise: the same by ear long before it is the same by samples
                let least = if matches!(phrase.sound, Sound::Beat { .. }) { 15.0 } else { 25.0 };
                let apart = apart(&phrase);
                assert!(apart > least, "{body:?}, {:.1} s: {apart:.1} dB", phrase.len as f64 / FS);
            }
        }
    }
}
