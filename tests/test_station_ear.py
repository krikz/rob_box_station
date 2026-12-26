"""Своё ухо: программа слушает микрофон без остановки; упала или зависла — колонка слышит громкий голос, как раньше."""
import os
import shutil
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_ear as se  # noqa: E402
import station_name as sn  # noqa: E402

FRAME = bytes(960)  # 30 мс: такими кадрами отдаёт звук микрофон
#: Подставная программа: ответ на первую секунду звука и на каждую десятую следом, как у настоящей.
SPEAKS = """#!/usr/bin/env python3
import sys
need, count = 32000, 0
while sys.stdin.buffer.read(need):
    count += 1
    need = 3200 * int(sys.argv[2])
    print("igorek 0.%d00 stop 0.010 " % (count % 10), flush=True)
"""


@pytest.fixture
def base(tmp_path) -> Path:
    """Установка, как после обновления: файлы на месте, права запуска у программы нет."""
    if os.name == "nt":
        pytest.skip("программа — под Linux")
    (tmp_path / "assets" / "kws").mkdir(parents=True)
    shutil.copyfile(ROOT / se.MODEL, tmp_path / se.MODEL)
    return tmp_path


def _program(base: Path, text: str) -> None:
    (base / se.PROGRAM).write_text(text, encoding="utf-8")
    (base / se.PROGRAM).chmod(0o644)


@pytest.mark.parametrize("every, frames", [(1, [34, 37, 40, 44, 47]), (2, [34, 40, 47])])
def test_answers_come_with_the_sound(base, every, frames):
    """Ответ приходит тем же вызовом, что и последний кадр для него: фраза знает, когда именно прозвучало имя."""
    _program(base, SPEAKS)
    ear = se.Ear(base, print, every)
    answers = {number: heard for number in range(1, 48) if (heard := ear.hear(FRAME))}
    ear.close()
    # 16000 отсчётов набираются 34-м кадром, дальше — по 1600 или реже
    assert list(answers) == frames
    assert answers[34] == {"igorek": 0.1, "stop": 0.01} and answers[frames[1]]["igorek"] == 0.2


@pytest.mark.parametrize("text", ["#!/bin/sh\nexit 2\n", "#!/bin/sh\nwhile :; do echo не то; done\n", "не программа"])
def test_broken_program_leaves_the_station_working(base, text):
    _program(base, text)
    lines: list = []
    ear = se.Ear(base, lines.append)
    assert not any(ear.hear(FRAME) for _ in range(40))
    assert len(lines) == 1 and "своё ухо" in lines[0]  # одна строка, а не на каждый кадр


def test_program_comes_back_after_a_pause(base, monkeypatch):
    _program(base, "#!/bin/sh\nexit 2\n")
    ear = se.Ear(base, lambda line: None)
    assert not any(ear.hear(FRAME) for _ in range(40))
    _program(base, SPEAKS)
    assert not any(ear.hear(FRAME) for _ in range(40))  # пауза не прошла
    monkeypatch.setattr(ear, "retry_at", 0.0)
    assert any(ear.hear(FRAME) for _ in range(40))
    ear.close()


def test_hung_program_does_not_hold_the_microphone(base, monkeypatch):
    monkeypatch.setattr(se, "ANSWER_S", 0.1)
    _program(base, "#!/bin/sh\nsleep 60\n")
    lines: list = []
    ear = se.Ear(base, lines.append)
    assert not any(ear.hear(FRAME) for _ in range(40))
    assert "не отвечает" in lines[0]


def test_no_program_at_all(tmp_path):
    ear = se.Ear(tmp_path, print)
    assert ear.hear(FRAME) == {}


@pytest.fixture
def real(base) -> se.Ear:
    """Настоящая программа: её собирает ``training/kws/build_kws.sh`` (CI — ``kws.yml``)."""
    program = os.environ.get("KWS_RUN", "")
    if not program:
        pytest.skip("нет KWS_RUN")
    shutil.copyfile(program, base / se.PROGRAM)
    ear = se.Ear(base, print)
    yield ear
    ear.close()


def _best(ear: se.Ear, pcm: bytes) -> float:
    """Насколько слышно имя, если звук идёт кадрами между секундами тишины."""
    sound = bytes(32000) + pcm + bytes(32000)
    frames = [sound[at: at + 960] for at in range(0, len(sound) - 959, 960)]
    return max(ear.hear(frame).get(sn.NAME, 0.0) for frame in frames)


def _wav(path: Path) -> bytes:
    with wave.open(str(path)) as clip:
        assert (clip.getframerate(), clip.getnchannels(), clip.getsampwidth()) == (16000, 1, 2)
        return clip.readframes(clip.getnframes())


@pytest.mark.parametrize("clip", sorted((ROOT / "tests" / "data").glob("igorek*.wav")), ids=lambda path: path.stem)
def test_real_program_hears_the_name(real, clip):
    """Имя голосами, которых в обучении не было: синтез MiniMax."""
    assert _best(real, _wav(clip)) >= sn.HEARD


def test_real_program_does_not_hear_the_name_in_other_sounds(real):
    """Чужая фраза, звери Химеры, тишина и гул — не имя."""
    sounds = {path.stem: _wav(path) for path in sorted((ROOT / "tests" / "data").glob("other*.wav"))}
    sounds |= {path.stem: _wav(path) for path in sorted((ROOT / "assets" / "chimera").glob("*.wav"))}
    sounds["гул"] = b"\x54\x01\xac\xfe" * 12000
    heard = {title: _best(real, pcm) for title, pcm in sounds.items()}
    assert len(heard) >= 7 and max(heard.values()) < sn.HEARD, heard
