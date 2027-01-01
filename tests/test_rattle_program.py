"""Настоящая программа ``rattle`` — на придуманных поездках с известной неисправностью. Собирает её ``tools/rattle/build.sh``.

Мотор, дорога и лишний звук считаются здесь же; передачи — как у машины Шифу 30.12: 54, 39,5 и 31 оборот в минуту на
километр в час. До этого программу проверили на 480 поездках с его настоящими оборотами и скоростью: мотор с колёсами она
не спутала ни разу, а на двухстах исправных — с разговорами, поворотником, дворниками и дребезгом — ошиблась однажды."""
import array
import math
import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_rattle_ear as ear  # noqa: E402

pytestmark = pytest.mark.skipif(not os.environ.get("RATTLE_RUN"), reason="нет собранной программы (RATTLE_RUN)")
RATE, SECONDS, WHEEL_M, TURN = 16000, 30, 2.02, 2 * math.pi
THIRD, FOURTH, IDLE_RPM = 54.0, 39.5, 800.0


def shifting(t: float) -> tuple:
    """Разогнались на третьей, на четырнадцатой секунде включили четвёртую: об/мин, км/ч."""
    kmh = 42 + 2.2 * min(t, 14) - 1.5 * max(0.0, min(t - 14, 1)) + 0.7 * max(0.0, t - 15)
    turned = min(1.0, max(0.0, t - 14))
    return kmh * (THIRD + (FOURTH - THIRD) * turned), kmh


def one_gear(t: float) -> tuple:
    kmh = 62 + 12 * math.sin(t / 5)
    return kmh * FOURTH, kmh


def braking(t: float) -> tuple:
    kmh = 74 - 8.5 * max(0.0, min(t - 17, 5.5)) + 0.5 * math.sin(t)
    return kmh * FOURTH, kmh


def standing(t: float) -> tuple:
    return IDLE_RPM + 8 * math.sin(t), 0.0


def _record(drive, extra=None, seed: int = 1, seconds: float = SECONDS) -> tuple:
    """Звук салона и показания адаптера: они опаздывают на 0,4 с и округлены. ``extra(t, оборотов мотора, оборотов колеса)`` —
    лишний звук."""
    chance, out, low = random.Random(seed), array.array("h"), 0.0
    engine = wheel = 0.0
    for at in range(int(seconds * RATE)):
        t = at / RATE
        if at % 160 == 0:
            rpm, kmh = drive(t)
            crank, spin, road = rpm / 60 / RATE, kmh / 3.6 / WHEEL_M / RATE, 0.02 + 0.0009 * kmh
        engine += crank
        wheel += spin
        low += 0.11 * (chance.uniform(-1, 1) * road - low)
        motor = sum(loud * math.sin(TURN * order * engine + order) for order, loud in ((2, 0.03), (4, 0.016), (6, 0.008), (1, 0.003)))
        out.append(int(32000 * max(-1.0, min(1.0, low * 2 + motor + chance.gauss(0, 0.0006) + (extra(t, engine, wheel) if extra else 0.0)))))
    rows = []
    for step in range(int(seconds / 0.4)):
        rpm, kmh = drive(max(0.0, step * 0.4 - 0.4))
        rows.append([round(step * 0.4, 2), round(rpm * 4) / 4, round(kmh)])
    return out.tobytes(), rows


def _hit(turns: float, per_turn: float, hz: float, loud: float, spins: float) -> float:
    """Удар ``per_turn`` раз за оборот: звон ``hz``, затухает за несколько миллисекунд. ``spins`` — оборотов в секунду."""
    since = (turns * per_turn) % 1 / per_turn / max(spins, 0.1)
    return loud * math.exp(-since / 0.004) * math.sin(TURN * hz * since) if since < 0.03 else 0.0


@pytest.fixture(scope="module")
def told(tmp_path_factory):
    """Ответ колонки о записи — настоящей программой."""
    base = tmp_path_factory.mktemp("rbx")
    program = base / ear.PROGRAM
    program.parent.mkdir(parents=True)
    program.symlink_to(os.environ["RATTLE_RUN"])

    def tell(sound: bytes, rows: list) -> str:
        log = []
        line, known = ear.heard(sound, rows, base, log.append)
        print(line, known, log, sep="\n")
        return line

    return tell


def test_sound_car_is_left_alone(told):
    for drive in (shifting, one_gear, braking, standing):
        assert told(*_record(drive)) == ear.CLEAN


def test_what_hangs_on_the_belt_follows_the_engine(told):
    assert told(*_record(shifting, lambda t, engine, wheel: 0.008 * math.sin(TURN * 21.7 * engine))) == ear.ENGINE


def test_a_bearing_follows_the_wheels(told):
    assert told(*_record(shifting, lambda t, engine, wheel: 0.008 * math.sin(TURN * 64.1 * wheel))) == ear.WHEELS


def test_in_one_gear_it_asks_to_shift(told):
    assert told(*_record(one_gear, lambda t, engine, wheel: 0.008 * math.sin(TURN * 64.1 * wheel))) == ear.EITHER
    assert told(*_record(one_gear, lambda t, engine, wheel: 0.008 * math.sin(TURN * 21.7 * engine))) == ear.EITHER


def test_a_steady_tone_follows_nothing(told):
    assert told(*_record(shifting, lambda t, engine, wheel: 0.008 * math.sin(TURN * 620 * t))) == ear.STEADY


def test_pads_squeal_while_braking(told):
    assert told(*_record(braking, lambda t, engine, wheel: 0.01 * math.sin(TURN * 2900 * t) if 17.3 < t < 22.2 else 0.0)) == ear.BRAKES


def test_a_stone_in_the_tread_knocks_once_a_turn(told):
    for drive in (shifting, one_gear):
        sound = _record(drive, lambda t, engine, wheel: _hit(wheel, 1, 900, 0.05, drive(t)[1] / 3.6 / WHEEL_M))
        assert told(*sound) == ear.WHEEL_ONCE


def test_a_worn_joint_clicks_six_times_a_turn(told):
    sound = _record(one_gear, lambda t, engine, wheel: _hit(wheel, 6, 1600, 0.05, one_gear(t)[1] / 3.6 / WHEEL_M))
    assert told(*sound) == ear.WHEEL_MANY


def test_the_blinker_is_not_a_fault(told):
    assert told(*_record(standing, lambda t, engine, wheel: _hit(t, 1.5, 2200, 0.08, 1.0) + _hit(t + 0.33, 1.5, 1700, 0.06, 1.0))) == ear.CLEAN


def _song(t: float, *_) -> float:
    """Радио: бочка на каждую долю и аккорды, которые сменяются раз в две секунды."""
    beat, chord = t % 0.5, ((0, 4, 7), (9, 12, 16), (5, 9, 12), (7, 11, 14))[int(t / 2) % 4]
    notes = sum(math.sin(TURN * 220 * 2 ** (step / 12) * part * t) / part for step in chord for part in (1, 2, 3))
    return 0.012 * notes * math.exp(-beat / 0.5) + 0.05 * math.sin(TURN * 55 * beat) * math.exp(-beat / 0.09)


def test_the_radio_is_asked_to_be_quiet(told):
    assert told(*_record(shifting, _song)) == ear.RADIO


def test_without_the_adapter_it_listens_to_the_engine(told):
    sound, _ = _record(shifting, lambda t, engine, wheel: 0.01 * math.sin(TURN * 21.7 * engine))
    assert told(sound, []) == ear.BLIND


def test_silent_speedometer_leaves_the_engine(told):
    sound, rows = _record(shifting, lambda t, engine, wheel: 0.008 * math.sin(TURN * 21.7 * engine))
    assert told(sound, [[at, rpm, None] for at, rpm, _ in rows]) == ear.ENGINE


def test_a_few_seconds_are_not_enough(told):
    assert told(*_record(shifting, seconds=5)) == ""
