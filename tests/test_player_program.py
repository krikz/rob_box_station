"""Настоящая программа ``player``: MP3, AAC, Ogg, Opus и FLAC → звук 48 кГц, ровная громкость и место в потоке.
Собирает её ``tools/player/build.sh``. В ``data/tone.*`` — четыре секунды одного тона, 1 кГц, −15 дБ: MP3 — 44,1 кГц и
32 кбит/с, остальное сделано PyAV и libsndfile; ``tone.ts`` — так приходят куски HLS."""
import array
import math
import os
import random
import subprocess
from pathlib import Path

import pytest

RATE, RECORD = 48000, 8 + 9600
DATA = Path(__file__).resolve().parent / "data"
TONE = (DATA / "tone.mp3").read_bytes()
pytestmark = pytest.mark.skipif(not os.environ.get("PLAYER_RUN"), reason="нет собранной программы (PLAYER_RUN)")


def _play(stream: bytes) -> tuple:
    """Код программы, место каждого куска и весь звук."""
    done = subprocess.run([os.environ["PLAYER_RUN"]], input=stream, stdout=subprocess.PIPE, check=False)
    records = [done.stdout[at:at + RECORD] for at in range(0, len(done.stdout), RECORD)]
    sound = array.array("h", b"".join(record[8:] for record in records))
    return done.returncode, [int.from_bytes(record[:8], "little") for record in records], sound


def _level(sound) -> float:
    return 20 * math.log10(math.sqrt(sum(value * value for value in sound) / len(sound)) / 32768)


def _pitch(sound) -> float:
    return sum(1 for one, two in zip(sound, sound[1:]) if one < 0 <= two) * RATE / len(sound)


@pytest.mark.parametrize("kind", ["mp3", "aac", "ts", "ogg", "opus", "flac"])
def test_tone_at_the_speed_and_loudness_of_the_speaker(kind):
    stream = (DATA / f"tone.{kind}").read_bytes()
    code, places, sound = _play(stream)
    assert code == 0 and len(sound) == pytest.approx(4 * RATE, rel=0.04)
    middle = sound[2 * RATE: 3 * RATE]
    assert _pitch(middle) == pytest.approx(1000, abs=2) and _level(middle) == pytest.approx(-21, abs=0.7)
    assert places == sorted(places) and places[-1] == len(stream)


@pytest.mark.parametrize("kind", ["mp3", "aac", "ts"])
def test_air_is_joined_in_the_middle_and_broken_off(kind):
    """Эфир начинается с любого байта, а после обрыва сети — с другого: программа та же, звук идёт дальше."""
    stream = (DATA / f"tone.{kind}").read_bytes()
    third = len(stream) // 3
    code, _, sound = _play(stream[777:2 * third + 55] + stream[third + 111:])
    assert code == 0 and len(sound) > 4 * RATE
    assert _pitch(sound[RATE // 2: RATE]) == pytest.approx(1000, abs=5)
    assert _pitch(sound[-RATE:-RATE // 2]) == pytest.approx(1000, abs=5)


def test_goes_on_from_any_byte():
    places = _play(TONE)[1]
    code, later, sound = _play(TONE[places[20]:])
    assert code == 0 and len(later) == pytest.approx(len(places) - 20, abs=3)
    assert _pitch(sound[RATE // 2: RATE]) == pytest.approx(1000, abs=5)


def test_cover_in_the_tag_is_not_music():
    """Картинка в метке ID3 — сотни килобайт, и в ней попадаются байты, похожие на начало кадра."""
    chance = random.Random(3)
    cover = bytes(chance.randrange(256) for _ in range(300_000))
    size = bytes(len(cover) >> shift & 127 for shift in (21, 14, 7, 0))
    code, places, sound = _play(b"ID3\x04\x00\x00" + size + cover + TONE)
    assert code == 0 and places[0] > len(cover) and len(sound) == len(_play(TONE)[2])


def test_not_an_mp3():
    chance = random.Random(5)
    for stream in (b"", bytes(chance.randrange(256) for _ in range(50_000)), "<html>404</html>".encode() * 2000):
        assert _play(stream)[0] == 3
