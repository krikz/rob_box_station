"""Голосовые: программа зовётся как надо, сбой её — не сбой колонки, а громкость ровная."""

import audioop
import math
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_opus import LEVEL, PEAK, Opus, even  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _tone(level: int, seconds: float = 1.0, rate: int = 24000) -> bytes:
    return b"".join(struct.pack("<h", int(level * math.sin(at * 0.05))) for at in range(int(rate * seconds)))


def _opus(tmp_path, answer) -> tuple:
    (tmp_path / "assets/voice").mkdir(parents=True)
    (tmp_path / "assets/voice/voice").write_bytes(b"")
    asked, lines = [], []

    def run(command, input, **_how):  # noqa: A002  (имя — как у subprocess)
        asked.append((command[1], input))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return Opus(tmp_path, lines.append, run=run), asked, lines


def test_a_message_is_opened_and_packed(tmp_path):
    opus, asked, lines = _opus(tmp_path, SimpleNamespace(returncode=0, stdout=_tone(300), stderr=b""))
    assert audioop.rms(opus.sound(b"OggS"), 2) > 2000 and asked == [("open", b"OggS")]  # шёпот стал слышен
    assert opus.message(_tone(300)) == _tone(300)
    assert asked[1][0] == "pack" and audioop.rms(asked[1][1], 2) > 2000 and lines == []


def test_ready_phrases_are_packed_tighter_than_letters(tmp_path):
    opus, asked = _opus(tmp_path, None)[0], []
    opus._run = lambda command, **_how: asked.append(command[1:]) or SimpleNamespace(returncode=0, stdout=b"OggS", stderr=b"")
    assert opus.pack(_tone(300)) == opus.pack(_tone(300), 16000) == b"OggS" and asked == [["pack"], ["pack", "16000"]]


@pytest.mark.parametrize("answer, why", [
    (SimpleNamespace(returncode=1, stdout=b"scrap", stderr="voice: это не Ogg\n".encode()), "это не Ogg"),
    (subprocess.TimeoutExpired("voice", 30), "TimeoutExpired"), (OSError("нет программы"), "нет программы")])
def test_a_broken_one_is_empty(tmp_path, answer, why):
    opus, _asked, lines = _opus(tmp_path, answer)
    assert opus.sound(b"ID3") == b"" and why in lines[0]


def test_nothing_is_not_asked_about(tmp_path):
    opus, asked, _lines = _opus(tmp_path, None)
    assert opus.sound(b"") == opus.message(b"") == b"" and asked == []


@pytest.mark.parametrize("level", [120, 1500, 30000])
def test_every_voice_is_as_loud_as_the_speaker(level):
    assert audioop.rms(even(_tone(level)), 2) == pytest.approx(LEVEL, rel=0.03)


def test_loud_is_measured_by_the_words_and_not_by_the_silence():
    """Полминуты молчания вокруг слова громкости не добавляют, а щелчок — не убавляет пиками через край."""
    said = _tone(1000, 2) + bytes(24000 * 2)
    assert audioop.rms(even(said)[:48000], 2) == pytest.approx(LEVEL, rel=0.05)
    click = struct.pack("<h", 32000)
    assert audioop.max(even(_tone(1000) + click), 2) <= PEAK
    assert even(bytes(4800)) == bytes(4800) and even(b"") == b"" and even(b"\x01") == b""


def test_the_program_is_in_the_kit():
    """Для колонки: ELF, aarch64. Из этого ли исходника она собрана, сверяет CI (voice.yml)."""
    program = (ROOT / "assets/voice/voice").read_bytes()
    assert program[:5] == b"\x7fELF\x02" and struct.unpack_from("<H", program, 18) == (183,)
    assert (ROOT / "assets/voice/LICENSE.opus").stat().st_size
