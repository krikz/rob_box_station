"""Диагноз по датчикам: что исправная машина показывает и чего не должна (``station_doctor``)."""

import math

import car_kit  # noqa: F401  (путь к scripts)
import pytest
from station_doctor import Doctor

ROAD = {"speed": 90.0, "rpm": 2300.0, "coolant": 88.0, "load": 40.0}
IDLE = {"speed": 0.0, "rpm": 750.0, "coolant": 88.0, "load": 25.0}


def _drove(minutes, every_s=5.0, doctor=None, **seen):
    """Столько минут таких показаний. Функция вместо числа — показание от секунды."""
    doctor = doctor or Doctor()
    for step in range(int(minutes * 60 / every_s)):
        now = {name: value(step * every_s) if callable(value) else value for name, value in seen.items()}
        doctor.look(every_s, now, set(now))
    return doctor


def _swing(middle, wide, late=0.0):
    """Датчик кислорода: качается вокруг середины."""
    return lambda second: middle + wide * math.sin(second * 1.7 - late)


@pytest.mark.parametrize("seen, signs", [
    ({**ROAD, "short_trim": 1.0, "long_trim": 5.0}, []),
    ({**ROAD, "short_trim": 3.0, "long_trim": 14.0}, ["lean"]),
    ({**ROAD, "short_trim": -4.0, "long_trim": -12.0}, ["rich"]),
    ({**ROAD, "short_trim": 0.0, "long_trim": 2.0, "short_trim_2": 2.0, "long_trim_2": 16.0}, ["lean"]),
    ({**IDLE, "short_trim": 0.0, "long_trim": 2.0}, []),
    ({**IDLE, "rpm": 1300.0}, ["idle_high"]),
    ({**IDLE, "rpm": lambda second: 750 + 120 * math.sin(second)}, ["idle_rough"]),
    ({**ROAD, "coolant": 62.0}, ["thermostat"]),
], ids=["здорова", "бедная", "богатая", "бедный второй ряд", "ровные холостые", "высокие холостые", "плавают",
        "не греется"])
def test_what_the_sensors_mean(seen, signs):
    assert _drove(30, **seen).signs() == signs


def test_gas_at_the_start_is_not_a_rough_idle():
    """30.12, живая машина: держала ровно 750, а трогаясь, водитель поддаёт газу — и колонка сказала «плавают»."""
    away = {0: 1780.0, 1: 2170.0}
    doctor = _drove(20, every_s=1.0, **{**IDLE, "rpm": lambda second: away.get(second % 60, 750.0 + second % 9 - 4)})
    assert doctor.signs() == []


def test_air_leak_is_seen_at_idle_only():
    doctor = _drove(5, **ROAD, short_trim=0.0, long_trim=3.0)
    _drove(5, doctor=doctor, **IDLE, short_trim=6.0, long_trim=13.0)
    assert doctor.signs() == ["leak"]


def test_a_minute_is_too_little_to_judge_and_old_readings_are_not_counted_twice():
    assert not _drove(1, **ROAD, long_trim=20.0, short_trim=0.0).ready()
    stale = Doctor()
    for _ in range(600):
        stale.look(1.0, {**ROAD, "long_trim": 20.0, "short_trim": 0.0}, {"speed", "rpm"})
    assert not stale.ready() and stale.signs() == []


def test_cold_engine_is_not_judged():
    """Холодному топлива льют больше, и холостые у него выше: так и задумано."""
    assert _drove(10, **{**IDLE, "coolant": 20.0, "rpm": 1500.0}, short_trim=0.0, long_trim=18.0).signs() == []


def test_whether_the_catalyst_itself_is_worn():
    """30.12, живая машина с P0420: датчик после катализатора повторял передний."""
    worn = _drove(5, **ROAD, before_cat=_swing(0.45, 0.4), after_cat=_swing(0.45, 0.3, late=0.3))
    copes = _drove(5, **ROAD, before_cat=_swing(0.45, 0.4), after_cat=_swing(0.7, 0.03))
    apart = _drove(5, **ROAD, before_cat=_swing(0.45, 0.4), after_cat=_swing(0.45, 0.3, late=1.6))
    assert worn.signs(["P0420"]) == ["worn"] and copes.signs(["P0430"]) == ["copes"] and apart.signs(["P0420"]) == []
    assert worn.signs() == [] == worn.signs(["P0301"])  # машина на него не жалуется — и мы не будем
    assert worn.numbers()["oxygen_swing_before_and_after_catalyst"] == [
        pytest.approx(0.28, abs=0.02), pytest.approx(0.21, abs=0.02)]


def test_oxygen_is_not_compared_while_coasting():
    """Накатом топлива нет, и оба датчика показывают одно: воздух. О катализаторе это не говорит."""
    coasting = _drove(10, **{**ROAD, "load": 5.0}, before_cat=_swing(0.45, 0.4), after_cat=_swing(0.45, 0.4))
    assert coasting.signs(["P0420"]) == []
