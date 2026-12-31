"""Лист полной проверки: что изменилось с прошлого раза, показания словами — и картинки, которые Телеграм не сожмёт."""

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_car_sheet as sheet  # noqa: E402
from station_elm import FROZEN  # noqa: E402
from station_trace import COLUMNS  # noqa: E402

EXAM = sheet.Exam(
    "Проверка машины", "31 декабря, 18:40 · Lada · двигатель работает", "Есть ошибка. Катализатор плохо чистит выхлоп.", 1,
    [(2, "P0420", "Катализатор плохо чистит выхлоп.")],
    [(1, "Стереть нельзя: P0420."), (0, "По датчикам всё в порядке."), (-1, "С лампой «чек» проехали 40 км.")],
    {"катализатор": 1.12, "датчики кислорода": 0.41, "возврат выхлопа": float("inf")}, {1: 0, 2: 3},
    {"rpm": 748, "coolant": 91, "mileage": 142300.0, "lambda": 1.0, "loop": 2, "fuel_kind": 1}, "P0420", {"speed": 87},
    ["улавливание паров бензина"], {"двигатель": "ECM"}, {"65": "1B0C"}, [(True, "Катализатор: было 86 %, стало 112 %.")])


def _size(png: bytes) -> tuple:
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    return struct.unpack("!2I", png[16:24])


def test_pictures_are_not_squeezed():
    """Картинку выше 1280 точек Телеграм сжимает: мелких подписей было бы не прочесть."""
    everything = EXAM._replace(seen={name: 50.0 for name in COLUMNS}, frozen={name: 50.0 for name in FROZEN})
    shots = sheet.pictures(everything, ROOT)
    assert len(shots) == 3 and all(wide == 1080 and 100 < high <= sheet.HIGH for wide, high in map(_size, shots))


def test_little_to_tell_is_one_picture():
    healthy = sheet.Exam("Проверка машины", "31 декабря", "Всё в порядке.", 0, [], [], {}, {}, {"rpm": 748})
    assert len(sheet.pictures(healthy, ROOT)) == 1


def test_drawn_by_a_program_of_its_own():
    told = []
    assert [_size(shot) for shot in sheet.drawn(EXAM, ROOT, told.append)] == [
        _size(shot) for shot in sheet.pictures(EXAM, ROOT)] and not told
    assert sheet.drawn(EXAM, ROOT / "nowhere", told.append) == [] and "лист проверки" in told[0]


def test_readings_in_words():
    assert sheet.readings(EXAM.seen) == [
        ("Обороты", "748 об/мин"), ("Антифриз", "91 °C"), ("Смесь", "1,000"), ("Пробег", "142 300 км")]


BEFORE = {"codes": ["P0128"], "tests": {"катализатор": 0.6, "наддув": 0.3}, "volts": 14.3, "long_trim": 2.0, "coolant": 90}


@pytest.mark.parametrize("now, told", [
    (BEFORE, []),
    ({**BEFORE, "codes": []}, [(False, "Ошибки P0128 больше нет.")]),
    ({**BEFORE, "codes": ["P0128", "P0300"]}, [(True, "Новая ошибка P0300.")]),
    ({**BEFORE, "tests": {"катализатор": 0.92}}, [(True, "Катализатор: было 60 % от порога, стало 92 %.")]),
    ({**BEFORE, "tests": {"катализатор": 0.65}}, []),
    ({**BEFORE, "volts": 13.5}, [(True, "Напряжение, В: было 14,30, стало 13,50.")]),
    ({**BEFORE, "long_trim": -8.0}, [(True, "Поправка топлива долгая, %: было 2,0, стало –8,0.")])])
def test_what_has_changed_since_the_last_time(now, told):
    assert sheet.changes(BEFORE, now) == told and sheet.changes({}, now) == []


def test_only_numbers_are_remembered():
    kept = sheet.summary({"volts": 14.234, "rpm": 800, "mileage": None}, {"катализатор": 0.913, "наддув": float("inf")},
                         ["P0420"], 1767200000.4)
    assert kept == {"at": 1767200000, "codes": ["P0420"], "tests": {"катализатор": 0.91}, "volts": 14.2}
