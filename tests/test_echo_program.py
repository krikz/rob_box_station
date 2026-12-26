"""Настоящая программа ``echo``: своё эхо вычтено, голос человека остался. Собирает её ``tools/echo/build.sh``."""
import array
import math
import os
import random
import subprocess

import pytest

RATE, SECONDS = 48000, 8
pytestmark = pytest.mark.skipif(not os.environ.get("ECHO_RUN"), reason="нет собранной программы (ECHO_RUN)")


def _level(samples) -> float:
    return math.sqrt(sum(value * value for value in samples) / len(samples))


def _clean(played: list, voice: list) -> array.array:
    """Микрофон слышит динамик трижды — прямо и от двух стен — и человека; наружу — то, что оставила программа."""
    frames = array.array("h", bytes(2 * 6 * len(played)))
    for at in range(3000, len(played)):
        echo = 0.05 * played[at - 200] - 0.02 * played[at - 900] + 0.012 * played[at - 2700]
        frames[6 * at] = round(echo + voice[at])
        frames[6 * at + 4] = frames[6 * at + 5] = round(played[at])
    done = subprocess.run([os.environ["ECHO_RUN"]], input=frames.tobytes(), stdout=subprocess.PIPE, check=True)
    return array.array("h", done.stdout)


def test_own_sound_is_subtracted_and_the_voice_is_left():
    chance = random.Random(7)
    size = RATE * SECONDS
    played = [chance.gauss(0, 4000) * (0.6 + 0.4 * math.sin(at / 9000)) for at in range(size)]
    voice = [200 * math.sin(2 * math.pi * 440 * at / RATE) if 6 * RATE <= at < 7 * RATE else 0.0 for at in range(size)]
    out = _clean(played, voice)
    assert len(out) == size // 3
    alone, together = out[5 * 16000: 6 * 16000 - 800], out[6 * 16000 + 800: 7 * 16000]
    assert _level(alone) < 20  # эхо — 190
    assert 0.7 < _level(together) / (200 / math.sqrt(2)) < 1.3


def test_silent_speaker_leaves_the_sound_as_it_was():
    size = RATE * 2
    voice = [300 * math.sin(2 * math.pi * 440 * at / RATE) for at in range(size)]
    out = _clean([0.0] * size, voice)
    assert _level(out[16000:]) == pytest.approx(300 / math.sqrt(2), rel=0.05)
