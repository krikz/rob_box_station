"""Просьбы без облака: своё ухо слышит слово — и колонка понимает его так, как понял бы код расслышанное облаком."""
import os
import shutil
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import car_kit  # noqa: E402
import station_car_ask  # noqa: E402
import station_car_told as told  # noqa: E402
import station_ear  # noqa: E402
import station_media_ask  # noqa: E402
import station_own_words as sw  # noqa: E402
import station_phrases as sp  # noqa: E402
import test_serve_loop as loop  # noqa: E402
import test_station_car as cars  # noqa: E402

room, station, Ear = loop.room, cars.station, station_ear.Ear
SECOND = bytes(2 * station_ear.WINDOW)
#: Подставная программа: дослушивает звук и отвечает заготовленным; сколько звука дали — в файл рядом.
SPEAKS = """#!/usr/bin/env python3
import pathlib, sys
sound = sys.stdin.buffer.read()
pathlib.Path(sys.argv[0] + ".given").write_text(f"{{len(sound)}} {{sys.argv[2]}}")
print({answers!r})
"""


@pytest.fixture
def base(tmp_path) -> Path:
    if os.name == "nt":
        pytest.skip("программа — под Linux")
    (tmp_path / "assets" / "kws").mkdir(parents=True)
    (tmp_path / sw.MODEL).write_bytes(b"")
    return tmp_path


def _program(base: Path, text: str) -> None:
    (base / station_ear.PROGRAM).write_text(text, encoding="utf-8")
    (base / station_ear.PROGRAM).chmod(0o755)


@pytest.mark.parametrize("answers, own, wish", [
    ("mashina 0.100 rashod 0.200\nmashina 0.030 rashod 0.950", {}, sw.MEANT["rashod"]),
    ("benzin 0.990 rashod 0.850\nbenzin 0.100 rashod 0.100", {}, sw.MEANT["rashod"]),  # «расход бензина»
    ("benzin 0.100 rashod 0.620", {}, sw.MEANT["rashod"]),
    ("benzin 0.590 rashod 0.550", {}, ()),
    ("prodolzhai 0.800 benzin 0.100", {}, ()),
    ("benzin 0.100 rashod 0.100", {"igorek": 0.99, "louder": 0.9}, ("громче",)),
    ("prodolzhai 0.900 rashod 0.100", {"igorek": 0.99, "stop": 0.85}, sw.MEANT["prodolzhai"]),
])
def test_the_loudest_place_of_the_phrase_decides(base, answers, own, wish):
    _program(base, SPEAKS.format(answers=answers))
    assert sw.asked(base, 3 * SECOND, own, print) == wish
    assert (base / f"{station_ear.PROGRAM}.given").read_text() == f"{5 * len(SECOND)} {sw.EVERY}"  # и тишина вокруг


def test_words_about_the_car_are_not_trusted_at_home(base):
    _program(base, SPEAKS.format(answers="temperatura 0.950 prodolzhai 0.900"))
    assert sw.asked(base, SECOND, {}, print, sw.CAR) == sw.MEANT["prodolzhai"]
    assert sw.asked(base, SECOND, {}, print) == sw.MEANT["temperatura"]


def test_while_the_cloud_may_still_answer_only_a_clear_word_counts(base):
    """Облако думает — оно и расслышит лучше; облака нет — выбирать не из чего."""
    _program(base, SPEAKS.format(answers="rashod 0.650"))
    assert sw.asked(base, SECOND, {}, print) == sw.MEANT["rashod"]
    assert sw.asked(base, SECOND, {}, print, hasty=True) == ()


@pytest.mark.parametrize("answers, wish", [("rashod 0.100", sp.ALONE), ("rashod 0.950", sw.MEANT["rashod"])])
def test_word_in_the_hum_is_louder_than_a_bare_name(base, monkeypatch, answers, wish):
    """Буквами слышно одно имя, а слово за ним — нет: может, просьбу проглотил гул, а может, её ещё не сказали."""
    monkeypatch.setattr(sp, "asked", lambda *given: sp.ALONE)
    _program(base, SPEAKS.format(answers=answers))
    assert sw.asked(base, SECOND, {}, print) == wish


def test_a_long_talk_is_not_a_request(base):
    _program(base, SPEAKS.format(answers="rashod 0.990"))
    assert sw.asked(base, 9 * SECOND, {"stop": 0.9}, print) == ()
    assert not (base / f"{station_ear.PROGRAM}.given").exists()


@pytest.mark.parametrize("text", [
    "#!/bin/sh\nexit 2\n", "#!/bin/sh\ncat >/dev/null; echo не то\n", "#!/bin/sh\nsleep 60\n", "не программа"])
def test_broken_program_is_one_line_in_the_log(base, monkeypatch, text):
    monkeypatch.setattr(sw, "ANSWER_S", 0.3)
    _program(base, text)
    lines: list = []
    assert sw.asked(base, SECOND, {}, lines.append) == () and len(lines) == 1


def test_without_the_model_only_the_first_ear_hears(tmp_path):
    assert sw.asked(tmp_path, SECOND, {"quieter": 0.95}, print) == ("тише",)


def test_code_understands_every_request():
    """Просьба, которую код не разберёт, ушла бы модели, а её без интернета нет."""
    paused, long_ago = sw.MEANT["prodolzhai"]
    assert station_media_ask.asked(paused, True).do == station_media_ask.asked(long_ago, False).do == "resume"
    assert station_media_ask.asked(sw.MEANT["sleduyushchii"][0], True).do == "next"
    wanted = {"rashod": "burn", "oshibki": "errors", "temperatura": "engine", "akkumulyator": "battery",
              "benzin": "fuel", "toplivo": "fuel", "mashina": "check", "avtomobil": "check", "dvigatel": "check",
              "skorost": "speed", "oboroty": "rpm", "podklyuchis": "join", "diagnostika": "doctor"}
    assert set(wanted) == sw.CAR
    assert {word: station_car_ask.asked(sw.MEANT[word][0]).do for word in wanted} == wanted


@pytest.fixture
def real(base) -> Path:
    """Настоящие программа и веса: программу собирает ``training/kws/build_kws.sh`` (CI — ``kws.yml``)."""
    program = os.environ.get("KWS_RUN", "")
    if not program:
        pytest.skip("нет KWS_RUN")
    shutil.copyfile(program, base / station_ear.PROGRAM)
    (base / station_ear.PROGRAM).chmod(0o755)
    for model in (sw.MODEL, station_ear.MODEL):
        shutil.copyfile(ROOT / model, base / model)
    return base


def _wav(path: Path) -> bytes:
    with wave.open(str(path)) as clip:
        assert (clip.getframerate(), clip.getnchannels(), clip.getsampwidth()) == (16000, 1, 2)
        return clip.readframes(clip.getnframes())


CLIPS = sorted((ROOT / "tests" / "data").glob("words_*.wav"))


@pytest.mark.parametrize("clip", CLIPS, ids=lambda path: path.stem)
def test_real_model_hears_the_request(real, clip):
    """«Игорёк, какой расход?» голосами, которых в обучении не было: синтез MiniMax."""
    assert sw.asked(real, _wav(clip), {}, print) == sw.MEANT[clip.stem.split("_")[1]]


ANSWERS = {
    "rashod": [told.EARLY], "benzin": ["В баке половина."], "oshibki": ["Ошибок нет."],
    "temperatura": ["Двигатель прогрет.", "Девяносто градусов."], "mashina": ["Ошибок нет.", "Двигатель прогрет.",
                                                                             "В баке половина."],
    "akkumulyator": ["Аккумулятор заряжается.", "Около четырнадцати вольт."], "skorost": ["Девяносто километров в час."],
    "podklyuchis": ["Ошибок нет.", "Двигатель прогрет.", "В баке половина."], "diagnostika": ["Ошибок нет.",
                                                                                              told.SENSORS_LATER],
}


@pytest.mark.parametrize("clip", CLIPS, ids=lambda path: path.stem)
def test_question_on_the_road_is_answered_without_the_internet(real, room, station, monkeypatch, clip):
    """Запись проходит через всю колонку: имя слышит первая модель, просьбу — вторая, отвечает машина. Подкаста нет —
    «продолжай» честно остаётся без ответа."""
    car = station(car_kit.Car(), cars.KNOWN)
    car.start, car.online = lambda: None, lambda: False
    monkeypatch.setattr(loop._Live, "car", car, raising=False)
    monkeypatch.setattr(loop._Live, "did", lambda *_deed: None, raising=False)
    monkeypatch.setattr(station_ear, "Ear", Ear)
    monkeypatch.setattr(loop.sh, "BASE", real)
    monkeypatch.setattr(loop.sh, "net_trouble", lambda: "no_internet")
    room.guard.lost = True
    sound, step = _wav(clip), loop.sh.FRAME_IN
    room.mic.record(3.0, loop.QUIET)
    for at in range(0, len(sound) - step + 1, step):
        room.mic.now += loop.sh.FRAME_S
        room.mic.q.put((room.mic.now, sound[at:at + step]))
    room.mic.record(1.5, loop.QUIET)
    loop._serve(room)
    assert room.live.said == ANSWERS.get(clip.stem.split("_")[1], ["no_internet"]) and not room.phrases


def test_real_model_hears_no_request_in_other_sounds(real):
    clips = [*(ROOT / "tests" / "data").glob("igorek*.wav"), *(ROOT / "tests" / "data").glob("other*.wav"),
             *(ROOT / "assets" / "chimera").glob("*.wav")]
    heard = {path.stem: wish for path in clips if (wish := sw.asked(real, _wav(path), {}, print))}
    assert len(clips) >= 7 and not heard, heard
