"""Передачи: узнать коробку по дороге — и подсказать вовремя, но редко."""

import car_kit  # noqa: F401  (путь к scripts)
import pytest
from station_gears import Coach, Gears
from station_trip import DIESEL

#: Обороты на каждый км/ч у коробки, с которой всё началось: живая поездка 30.12, пять передач.
BOX = (143.0, 78.3, 53.6, 39.6, 30.9)
CITY = ((1, 25), (2, 40), (3, 60), (2, 45), (1, 20))
ROAD = ((2, 50), (3, 65), (4, 90), (4, 100), (3, 70))


def went(gears, *legs, seconds=30, clutch=3, box=BOX, load=40):
    """Дорога кусками — (передача с нуля, км/ч); перед каждым ``clutch`` секунд на сцеплении."""
    for gear, speed in legs:
        for _ in range(clutch):
            gears.feed(1.0, {"speed": float(speed), "rpm": 820.0, "load": 15})
        for second in range(seconds):
            fast = speed + second % 5
            gears.feed(1.0, {"speed": float(fast), "rpm": box[gear] * (fast + 0.3), "load": load})


@pytest.fixture
def known():
    """Коробка, которую колонка уже знает: проехали город и дорогу."""
    gears = Gears()
    went(gears, *CITY, *ROAD, (0, 14))
    return gears


def drive(coach, seconds, speed, rpm, gains=0.0, start=0, **seen):
    """Столько секунд таких показаний, раз в секунду → (секунда, что сказала)."""
    said = []
    for second in range(start, start + seconds):
        fast = speed + gains * (second - start)
        said += [(second, name) for name in coach.notice(float(second), {
            "speed": round(fast), "rpm": rpm * fast / speed, "load": 40, "coolant": 90, **seen})]
    return said


# ---------------------------------------------------------------- какая коробка


def test_gears_are_found_on_the_way_and_remembered(known):
    assert known.lines == [pytest.approx(line, rel=0.02) for line in BOX] and known.kind == "hand"
    again = Gears(known.notes())
    assert again.lines == [pytest.approx(line, rel=0.02) for line in BOX] and again.kind == "hand"
    assert again.now(100, 3090) == 4 and again.now(60, 3215) == 2 and again.now(60, 800) is None


def test_gear_that_was_never_used_is_not_made_up():
    gears = Gears()
    went(gears, (2, 50), (3, 65), (2, 55), (3, 70))
    assert gears.lines == [pytest.approx(53.6, rel=0.02), pytest.approx(39.6, rel=0.02)]


def test_until_the_clutch_is_seen_a_request_is_enough():
    """На трассе сцепления не видно часами — но раз просят подсказывать, передачи меняет человек."""
    gears = Gears()
    went(gears, (3, 80), (4, 95), (4, 105), clutch=0)
    assert gears.kind == ""
    gears.asked = True
    assert gears.kind == "hand"


def test_gearbox_without_steps_is_an_automatic():
    """Вариатор: обороты стоят, а скорость растёт. Даже если просили — подсказывать нечего."""
    gears = Gears()
    gears.asked = True
    for second in range(600):
        gears.feed(1.0, {"speed": 20.0 + second % 80, "rpm": 1800.0 + 4 * (second % 80), "load": 40})
    assert gears.kind == "self"


def test_steps_without_a_clutch_are_an_automatic_too():
    gears = Gears()
    for _ in range(9):
        went(gears, *CITY, seconds=30, clutch=0)
        gears.feed(1.0, {"speed": 0.0, "rpm": 700.0})
    assert len(gears.lines) == 3 and gears.kind == "self"
    assert gears.facts({}) == {"kind": "changes gears itself"}


def test_what_the_model_hears(known):
    told = known.facts({"speed": 60.0, "rpm": 2376.0})
    assert told == {"kind": "changed by the driver", "gears_seen_so_far": 5, "higher_gears_left": 1}
    assert Gears().facts({"speed": 60.0, "rpm": 2376.0}) == {}


def pulls(gears, turns, seconds=40):
    """Газ в пол на 90 км/ч: сколько оборотов на км/ч в каждую из секунд."""
    for second in range(seconds):
        gears.feed(1.0, {"speed": 90.0, "rpm": 90 * turns(second), "load": 85})


def test_clutch_that_slips_under_full_throttle(known):
    pulls(known, lambda second: 30.9)
    assert not known.slips() and known.facts({})["clutch"] == "holds"
    pulls(known, lambda second: 30.9 * (1.06 + 0.015 * (second % 10)))  # обороты убегают, и всё дальше
    assert known.slips() and known.facts({})["clutch"] == "slips"


def test_gear_not_met_yet_is_not_a_slipping_clutch():
    gears = Gears()
    went(gears, (2, 50), (3, 65), (2, 45), (3, 70), (2, 55), (3, 75))
    pulls(gears, lambda second: 30.9 * (1 + 0.004 * (second % 3)))  # пятая, в первый раз — и сразу газ в пол
    assert gears.kind == "hand" and not gears.slips()


# ---------------------------------------------------------------- пора ли сменить


def test_one_gear_up_is_told_once(known):
    """Четвёртая, 68 км/ч ровно, 2700 оборотов: так было 30.12, а пятая тянула бы на двух тысячах."""
    coach = Coach(known)
    assert drive(coach, 300, 68, 2700) == [(8, "up")]
    assert drive(coach, 60, 68, 2100, start=300) == []  # послушал: пятая
    assert drive(coach, 100, 68, 2700, start=360) == []  # вернулся на четвёртую — ему виднее


@pytest.mark.parametrize("why, speed, rpm, more", [
    ("пятая — последняя", 105, 3245, {}), ("оборотов ещё немного", 60, 2376, {}),
    ("на спуске двигатель притормаживает нарочно", 68, 2700, {"load": 14}), ("разгоняется", 60, 2620, {"gains": 1.5}),
    ("в гору: на пятой не потянет", 68, 2700, {"load": 75}), ("на сцеплении", 60, 850, {"gains": -1.0}),
])
def test_silence(known, why, speed, rpm, more):
    assert drive(Coach(known), 20, speed, rpm, **more) == [], why


def test_engine_that_struggles_wants_a_lower_gear(known):
    """30.12: пятая, 47 км/ч, 1450 оборотов, газ почти в пол — и так двадцать секунд."""
    assert drive(Coach(known), 20, 47, 1450, load=83) == [(3, "down")]
    assert drive(Coach(known), 20, 47, 1450, load=83, fuel_kind=DIESEL) == []  # дизель отсюда ещё тянет
    assert drive(Coach(known), 20, 36, 1112, load=45) == [(3, "down")]  # дёргается и под малым газом
    assert drive(Coach(known), 20, 12, 1716, load=95) == []  # первая: ниже некуда


def test_cold_engine_is_not_revved(known):
    coach = Coach(known)
    assert drive(coach, 40, 58, 3109, coolant=30, load=90) == [(2, "cold")]
    assert drive(coach, 40, 58, 3109, coolant=30, load=90, start=100) == []


def rolls(coach, seconds, slows=0.0, start=0):
    """Накат на нейтрали с 60 км/ч."""
    return [(second, name) for second in range(start, start + seconds) for name in coach.notice(
        float(second), {"speed": 60.0 - slows * (second - start), "rpm": 800.0, "load": 14, "coolant": 90})]


def test_downhill_in_neutral(known):
    assert rolls(Coach(known), 15, slows=2.0) == []  # подкатывается к светофору
    coach = Coach(known)
    assert rolls(coach, 60) == [(8, "roll")] and rolls(coach, 60, start=900) == []


def test_nothing_is_told_while_the_gearbox_is_unknown_or_automatic():
    gears = Gears()
    assert drive(Coach(gears), 20, 68, 2700) == []
