"""Что колонка скажет о лишнем звуке в машине: решение по строкам программы ``rattle``. Саму программу проверяет
``test_rattle_program.py``."""
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_rattle_ear as ear  # noqa: E402

CAR, BY_EAR = "engine адаптер 0.40 1650 2210 2740", "engine слух 0.00 957 1344 2335"


def _says(*lines, before=None) -> str:
    return ear.judge(ear.parse("\n".join([*lines, "done"])), before)[0]


def _tone(follows: str, engine: float = 9.66, wheel: float = 62.6, *, height=18.0, loud=5.0, share=0.9) -> str:
    return f"tone {follows} {height} {loud} {share} 391 437 512 {engine} {wheel}"


@pytest.mark.parametrize("follows, line", [
    ("e", ear.ENGINE), ("w", ear.WHEELS), ("ew", ear.EITHER), ("f", ear.STEADY), ("ef", ear.IDLE), ("wf", ear.CRUISE),
    ("ewf", ear.CRUISE), ("-", ear.CRUISE)])
def test_what_the_sound_follows_is_what_it_is(follows, line):
    assert _says(CAR, _tone(follows)) == line


def test_nothing_extra_is_said_to_be_nothing():
    assert _says(CAR) == ear.CLEAN
    assert _says(CAR, _tone("w", height=4.1)) == ear.CLEAN  # едва заметен
    assert _says(CAR, _tone("f", loud=-10.3)) == ear.CLEAN  # писк на 4 кГц, который заглушает дорога
    assert _says(CAR, _tone("f", share=0.1)) == ear.CLEAN  # пискнуло и прошло
    assert _says(CAR, _tone("e", engine=18.02)) == ear.CLEAN  # гармоника самого мотора
    assert _says(CAR, _tone("e", engine=42.03)) == ear.ENGINE  # так высоко гармоник уже не слышно: это навесное


@pytest.mark.parametrize("knock, line", [
    ("knock w 1.0 9.0", ear.WHEEL_ONCE), ("knock w 6.0 12.1", ear.WHEEL_MANY), ("knock e 1.0 8.1", ear.PULLEY),
    ("knock e 0.5 13.0", ear.VALVES), ("knock e 0.5 7.4", ear.CLEAN), ("knock w 1.0 2.9", ear.CLEAN)])
def test_knocks_are_counted_by_the_turn(knock, line):
    assert _says(CAR, knock) == line


def test_the_strongest_knock_is_judged_even_if_it_is_the_usual_one():
    """Мотор и сам стучит через оборот; на иной передаче это же похоже на «четыре раза за оборот колеса»."""
    assert _says(CAR, "knock w 4.0 5.0", "knock e 0.5 7.4") == ear.CLEAN
    assert _says(CAR, "knock w 2.0 8.0", "knock w 6.0 15.1", "knock e 0.5 5.5") == ear.WHEEL_MANY


def test_loud_tone_outweighs_a_faint_knock():
    assert _says(CAR, _tone("w"), "knock w 2.0 4.0") == ear.WHEELS
    assert _says(CAR, _tone("ewf", height=6.7), _tone("ewf", height=6.3), _tone("ewf", height=7.5), "knock w 6.0 4.1") == ear.WHEEL_MANY


def test_brakes_squeal_only_when_braking():
    assert _says(CAR, "brake 2897 14.0 0.4") == ear.BRAKES
    assert _says(CAR, _tone("f"), "brake 1680 19.0 19.1") == ear.STEADY  # свистит и без тормоза
    assert _says(CAR, "brake 1866 7.8 -0.4") == ear.CLEAN


def _steady(hz: float, height: float = 9.0) -> str:
    return f"tone f {height} -1.0 0.8 {hz} {hz} {hz} 0 0"


def test_the_radio_is_many_steady_tones_out_of_step():
    """Песня — тоже ровные тона, но их много и они не кратны; вентилятор гудит одним, с гармониками."""
    assert _says(CAR, _steady(1178), _steady(984), _steady(1316), _steady(883)) == ear.RADIO
    assert _says(CAR, _steady(400), _steady(800), _steady(1200), _steady(2000)) == ear.STEADY
    assert _says(CAR, _steady(1178), _steady(984)) == ear.STEADY
    assert _says(CAR, _steady(1178), _steady(984), _steady(1316), _steady(883), "knock w 6.0 13.1") == ear.WHEEL_MANY


def test_without_the_adapter_the_wheels_are_not_guessed():
    assert _says(BY_EAR, _tone("e", wheel=0)) == ear.BLIND
    assert _says(BY_EAR, _tone("ef", wheel=0)) == ear.IDLE
    assert _says("engine нет 0.00 60 60 60", _tone("f", engine=0, wheel=0)) == ear.STEADY


def test_another_gear_settles_what_one_could_not():
    """Та же скорость, другая передача: остался прежним порядок колеса — колёса, порядок мотора — мотор."""
    line, tone = ear.judge(ear.parse("\n".join([CAR, _tone("ew", 9.66, 62.6)])))
    assert line == ear.EITHER and tone == {"engine": 9.66, "wheel": 62.6}
    assert _says(CAR, _tone("ew", 12.4, 62.9), before=tone) == ear.WHEELS
    assert _says(CAR, _tone("ew", 9.7, 48.8), before=tone) == ear.ENGINE
    assert _says(CAR, _tone("ew", 9.7, 62.9), before=tone) == ear.EITHER  # передача та же
    assert _says(CAR, _tone("ew", 20.3, 99.0), before=tone) == ear.EITHER  # и звук уже другой


def test_numbers_for_the_mechanic():
    told = ear.parse("\n".join([CAR, _tone("ew"), "knock w 1.0 9.0", "brake 2897 14.0 0.4"]))
    assert ear.details(told) == ("тон 391–512 Гц, ходит: мотор или колёса (9.7 на оборот мотора, 62.6 на оборот колеса); "
                                 "стук 1 на оборот колеса; свист на тормозах 2897 Гц")
    assert ear.details(ear.parse(CAR)) == ""


@pytest.fixture()
def program(tmp_path, monkeypatch):
    """Программа, которая отвечает что велено; запрос — в ``asked``."""
    path = tmp_path / ear.PROGRAM
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    made = SimpleNamespace(asked=[], answer=f"{CAR}\n{_tone('ew')}\ndone\n", fails=None)

    def run(command, input, **_):  # noqa: A002
        made.asked.append(input)
        if made.fails:
            raise made.fails
        return SimpleNamespace(stdout=made.answer.encode())

    monkeypatch.setattr(ear.subprocess, "run", run)
    return made


def _record(folder: Path, name: str) -> Path:
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.json").write_text(json.dumps({"columns": ["second", "rpm", "kmh"], "rows": []}), encoding="utf-8")
    (folder / f"{name}.wav").write_bytes(b"RIFF")
    return folder / f"{name}.wav"


def test_readings_go_ahead_of_the_sound(tmp_path, program):
    line, known = ear.heard(b"\x01\x00" * 4, [[0.18, 2210.25, 62], [0.6, None, 63]], tmp_path)
    assert program.asked == [b"rows 2\n0.18 2210.25 62\n0.6 nan 63\n" + b"\x01\x00" * 4]
    assert line == ear.EITHER and known.startswith("тон 391–512 Гц")


def test_what_was_heard_stays_with_the_recording_and_helps_the_next_one(tmp_path, program):
    first, second = (_record(tmp_path / "noises", f"2027-01-02_10-0{minute}-00") for minute in (1, 3))
    assert ear.heard(b"", [], tmp_path, path=first)[0] == ear.EITHER
    kept = json.loads(first.with_suffix(".json").read_text(encoding="utf-8"))
    assert kept["heard"]["tone"] == {"engine": 9.66, "wheel": 62.6} and kept["columns"] and kept["heard"]["told"] == ear.EITHER
    program.answer = f"{CAR}\n{_tone('ew', 12.4, 62.9)}\ndone\n"
    assert ear.heard(b"", [], tmp_path, path=second)[0] == ear.WHEELS


def test_yesterdays_recording_does_not_count(tmp_path, program):
    import os

    first, second = (_record(tmp_path / "noises", name) for name in ("2027-01-01_10-00-00", "2027-01-02_10-00-00"))
    ear.heard(b"", [], tmp_path, path=first)
    long_ago = time.time() - ear.LATELY_S - 60
    os.utime(first.with_suffix(".json"), (long_ago, long_ago))
    program.answer = f"{CAR}\n{_tone('ew', 12.4, 62.9)}\ndone\n"
    assert ear.heard(b"", [], tmp_path, path=second)[0] == ear.EITHER


@pytest.mark.parametrize("fails", [OSError("нет такой"), subprocess.TimeoutExpired("rattle", 25), subprocess.CalledProcessError(3, "rattle")])
def test_a_program_that_failed_says_nothing(tmp_path, program, fails):
    program.fails, log = fails, []
    assert ear.heard(b"", [], tmp_path, log.append) == ("", "") and "не вышел" in log[0]


def test_garbage_instead_of_an_answer_is_a_failure_too(tmp_path, program):
    program.answer = "tone ew много\ndone\n"
    assert ear.heard(b"", [], tmp_path) == ("", "")


def test_phrases_are_ready_to_be_voiced_beforehand():
    assert len(set(ear.SAYS)) == len(ear.SAYS) == 14
    assert all(40 < len(line) < 175 and line.endswith(".") and not any(sign.isdigit() for sign in line) for line in ear.SAYS)
