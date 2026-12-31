"""Счёт поездки: расход, привычки и когда говорить самой."""

import car_kit  # noqa: F401  (путь к scripts)
import pytest
from station_trip import Guard, Trip, burning, compared

ROAD = {"speed": 90.0, "rpm": 2300.0, "air": 16.0, "coolant": 90.0}


def _drive(trip, seconds, **seen):
    for _ in range(seconds):
        trip.feed(1.0, {**ROAD, **seen})
    return trip


def test_consumption_is_what_the_car_says_and_otherwise_what_the_air_says():
    assert burning({"burn": 7.5, "air": 16.0}) == 7.5
    assert burning({"air": 16.0}) == pytest.approx(5.26, abs=0.01)
    assert burning({"air": 16.0, "fuel_kind": 4}) is None  # дизель берёт воздуха, сколько хочет
    assert burning({"rpm": 2000.0, "pressure": 40.0, "intake": 37.0}) is None
    assert burning({"rpm": 2000.0, "pressure": 40.0, "intake": 37.0}, volume=1.6) == pytest.approx(2.37, abs=0.02)


@pytest.mark.parametrize("rpm, pressure, intake, load", [
    (750.0, 32.0, 34.0, 20.0), (2400.0, 90.0, 14.0, 80.0), (3230.0, 61.0, 12.0, 45.5), (2450.0, 45.0, 14.0, 32.0)])
def test_pressure_tells_the_same_as_the_car_itself(rpm, pressure, intake, load):
    """Ровный ход живой машины, 30.12. Нагрузка по SAE J1979 — доля от воздуха, который берёт двигатель с газом в пол:
    0,87 цилиндра, на морозе он плотнее."""
    air = rpm / 120 * 1.587 * load / 100 * 0.87 * 1.184 * (298 / 270) ** 0.5
    own = air * 3600 / (14.7 * 745)
    assert burning({"rpm": rpm, "pressure": pressure, "intake": intake}, 1.587) == pytest.approx(own, rel=0.15)
    assert burning({"rpm": 2300.0, "pressure": 10.0, "intake": 14.0}, 1.587) == 0.0


def test_average_of_a_steady_road():
    trip = _drive(Trip(), 3600)
    assert trip.km == pytest.approx(90) and trip.average == pytest.approx(5.84, abs=0.02) and trip.habits() == []


def test_consumption_of_the_last_minute():
    trip = _drive(_drive(Trip(), 1200), 90, speed=60.0, air=24.0)
    assert trip.lately == pytest.approx(13.1, abs=0.1) and trip.average < 7
    assert _drive(trip, 90, speed=0.0, rpm=800.0, air=2.5).lately is None  # на светофоре литров на сто нет
    assert _drive(Trip(), 5).lately is None


def test_too_early_to_judge():
    assert _drive(Trip(), 60).average is None and Trip().habits() == []


@pytest.mark.parametrize("habit, seconds, seen", [
    ("idle", 900, {"speed": 0.0, "rpm": 800.0, "air": 2.5}), ("fast", 1200, {"speed": 135.0}),
    ("revs", 900, {"rpm": 3600.0}), ("cold", 4000, {"coolant": 40.0}),
])
def test_where_fuel_is_wasted(habit, seconds, seen):
    assert _drive(_drive(Trip(), 1200), seconds, **seen).habits() == [habit]


def test_on_the_highest_gear_there_is_nowhere_to_shift():
    """30.12, живая машина: на пятой 105 км/ч — это 3230 оборотов, и «переключайся раньше» было бы ни к чему."""
    assert _drive(Trip(), 1800, speed=105.0, rpm=3230.0).habits() == []
    assert _drive(Trip(), 1800, speed=80.0, rpm=3150.0).habits() == ["revs"]  # а это четвёртая


def test_jerks_are_counted_once_each():
    trip = _drive(Trip(), 600)
    for _ in range(6):
        for speed in (20.0, 20.0, 20.0, 28.0, 36.0, 40.0, 40.0, 40.0, 30.0, 20.0):
            trip.feed(1.0, {**ROAD, "speed": speed})
    assert (trip.jerks, trip.brakes) == (6, 7)  # седьмое торможение — с девяноста, перед первым рывком
    assert set(trip.habits()) == {"jerks", "brakes"}


def test_standing_with_a_dead_engine_costs_nothing():
    trip = _drive(Trip(), 600, speed=0.0, rpm=0.0)
    assert trip.idle_s == trip.litres == trip.seconds == 0


def test_more_or_less_than_usual():
    assert compared(9.0, [7.0, 7.2]) == "" and compared(9.0, [7.0, 7.2, 7.1]) == "more"
    assert compared(6.0, [7.0, 7.2, 7.1]) == "less" and compared(7.3, [7.0, 7.2, 7.1]) == "same"


def _said(guard, seconds, seen, start=0):
    return [name for second in range(start, start + seconds) for name in guard.notice(float(second), seen)]


def test_overheating_is_told_at_once_and_repeated():
    guard = Guard()
    assert guard.notice(0.0, {"rpm": 2000.0, "coolant": 123.0}) == []  # один раз датчику не верим
    assert guard.notice(1.0, {"rpm": 2000.0, "coolant": 123.0}) == ["over"]
    assert _said(guard, 300, {"rpm": 2000.0, "coolant": 123.0}, 2) == ["over", "over"]
    assert _said(Guard(), 700, {"rpm": 2000.0, "coolant": 116.0}) == ["hot", "hot"]
    assert _said(Guard(), 700, {"rpm": 2000.0, "coolant": 112.0}) == []  # у новых машин это обычная температура


def test_battery_that_does_not_charge_is_noticed_only_on_a_running_engine():
    assert _said(Guard(), 1000, {"rpm": 0.0, "volts": 12.2}) == []
    assert _said(Guard(), 119, {"rpm": 900.0, "volts": 11.5}) == []  # сразу после пуска ещё рано
    assert _said(Guard(), 200, {"rpm": 900.0, "volts": 11.5}) == ["weak"]  # совсем плохо — ждать нечего
    assert _said(Guard(), 1000, {"rpm": 900.0, "volts": 12.1}) == ["weak"]
    assert _said(Guard(), 1000, {"rpm": 900.0, "volts": 14.2}) == []
    assert _said(Guard(), 1000, {"rpm": 900.0, "volts": 15.3}) == []  # мороз


def test_clever_generator_that_rests_is_not_a_trouble():
    """У новых машин он заряжает урывками: отпустили газ — 14,5 В, поехали — 12,4."""
    guard, said = Guard(), []
    for second in range(4 * 3600):
        volts = 14.5 if second % 540 < 20 else 12.1
        said += guard.notice(float(second), {"rpm": 1800.0, "volts": volts})
    assert said == []
    assert _said(Guard(), 3 * 3600, {"rpm": 1800.0, "volts": 12.4}) == []  # трасса, аккумулятор полон


def test_low_fuel_is_told_once_and_then_when_it_is_almost_gone():
    guard = Guard()
    assert _said(guard, 100, {"rpm": 900.0, "fuel": 11.0}) == ["low"]
    assert _said(guard, 100, {"rpm": 900.0, "fuel": 5.0}, 100) == ["empty"]
    splash = [40.0, 5.0, 41.0, 40.0, 39.0, 6.0, 40.0]  # поворот: топливо плеснуло от датчика
    guard = Guard()
    assert [name for second, fuel in enumerate(splash) for name in guard.notice(second, {"fuel": fuel})] == []


def test_two_hours_without_a_stop():
    guard = Guard()
    assert _said(guard, 2 * 3600 + 5, {"speed": 80.0}) == ["rest2"]
    assert _said(guard, 3600, {"speed": 80.0}, 2 * 3600 + 5) == ["rest3"]
    assert _said(guard, 300, {"speed": 0.0}, 3 * 3600 + 5) == []  # светофор — не отдых
    assert _said(guard, 3600, {"speed": 80.0}, 3 * 3600 + 305) == ["rest4"]
    assert _said(guard, 700, {"speed": 0.0}, 20000) == [] and _said(guard, 7100, {"speed": 80.0}, 20700) == []
