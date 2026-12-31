"""Слова о машине: таблица ошибок, числа и закрытый список фраз, который звучит без интернета."""

import re

import car_kit
import pytest
import station_car_told as told

FAULTS = told.Faults(car_kit.Path(told.__file__).resolve().parents[1] / "assets" / "car" / "codes.txt")
BOOK = set(told.phrases(FAULTS).values())


def _line(lines):
    return " ".join(line[0] for line in lines)


@pytest.mark.parametrize("code, urgent, what", [
    ("P0171", "скоро", "Бедная смесь: лишний воздух или мало топлива."),
    ("P0217", "стоп", "Двигатель перегрелся."),
    ("P0302", "скоро", "Пропуски зажигания во втором цилиндре."),
    ("P0263", "скоро", "Форсунка первого цилиндра."), ("P0296", "скоро", "Форсунка двенадцатого цилиндра."),
    ("P0353", "скоро", "Третья катушка зажигания."), ("P2303", "скоро", "Вторая катушка зажигания."),
    ("P0457", "можно", "Крышка бака не закрыта или закрыта неплотно."),
])
def test_what_an_error_means(code, urgent, what):
    fault = FAULTS.find(code)
    assert (fault.urgent, fault.what) == (urgent, what)


@pytest.mark.parametrize("code, area", [
    ("P1234", "Это код самого изготовителя."), ("P0A0F", "Дело в гибридной установке."),
    ("P0999", "Дело в коробке передач."), ("U1000", "Дело в связи между блоками машины."),
    ("C1201", "Дело в тормозах, подвеске или руле."),
])
def test_unknown_error_is_named_by_the_part_of_the_car(code, area):
    assert FAULTS.find(code).what == area


def test_every_row_of_the_table_is_whole():
    codes = list(FAULTS._known)
    assert len(codes) > 600 and len(codes) == len(set(codes))
    for fault in FAULTS._known.values():
        assert re.fullmatch("[PCBU][0-3][0-9A-F]{3}", fault.code) and fault.urgent in told.URGENT
        assert re.fullmatch(r"[А-ЯЁ][^{}|]*\.", fault.what) and len(fault.what) < 90, fault
        assert not fault.hint or re.fullmatch(r"[А-ЯЁ][^{}|]*\.", fault.hint), fault


def test_common_errors_are_in_the_table():
    assert not [code for code in told.COMMON if code not in FAULTS._known]


def test_numbers_are_said_the_way_people_say_them():
    assert told.degrees(91.4) == "Девяносто градусов." and told.degrees(-12) == "Минус десять градусов."
    assert told.degrees(2) == "Ноль градусов." and told.degrees(-6, 1) == "Минус шесть градусов."
    assert told.litres(7.4) == "Семь с половиной литров на сто." and told.litres(3.6) == "Три с половиной литра на сто."
    assert told.litres(21.2) == "Двадцать один литр на сто." and told.litres(17.6) == "Восемнадцать литров на сто."
    assert told.volts(12.6) == "Около двенадцати с половиной вольт." and told.volts(14.1) == "Около четырнадцати вольт."
    assert told.spoken("P0301") == "пэ ноль триста один" and told.spoken("P0011") == "пэ ноль ноль одиннадцать"
    assert told.spoken("U0100") == "ю ноль сто" and told.spoken("P0A0F") == "пэ ноль а ноль эф"
    assert _line(told.trip(101, 3660)) == "Проехали сто один километр за час одну минуту."
    assert _line(told.trip(52.3, 7260)) == "Проехали пятьдесят два километра за два часа одну минуту."
    assert _line(told.mileage({"mileage": 123456.0})) == "Пробег — сто двадцать три тысячи километров."


def test_the_worst_error_comes_first_and_decides_the_advice():
    said = _line(told.errors(["P0420", "P0524", "P1234"], [], FAULTS))
    assert said.startswith("Ошибок три. Давление масла слишком низкое.") and "остановись и заглуши" in said
    assert "Катализатор" not in said  # больше двух вслух не запомнить
    assert _line(told.errors(["P0420"], [], FAULTS)).startswith("Есть ошибка. Катализатор плохо чистит выхлоп. Код пэ")
    assert _line(told.errors([], ["P0171"], FAULTS)).startswith("Ошибок в памяти нет, но машина что-то заметила")


def test_whole_check_is_short_and_says_only_what_matters():
    fine = {"errors": [], "maybe": [], "coolant": 90, "fuel": 48, "volts": 14.2, "rpm": 900}
    assert _line(told.check(fine, FAULTS)) == "Ошибок нет. Двигатель прогрет. В баке половина."
    assert "не заряжается" in _line(told.check({**fine, "volts": 11.7}, FAULTS))
    assert _line(told.check({**fine, "volts": 12.4}, FAULTS)) == _line(told.check(fine, FAULTS))  # генератор отдыхает
    assert _line(told.check({"errors": [], "maybe": [], "volts": 14.2, "rpm": 900}, FAULTS)) == "Ошибок нет."


def test_battery_is_judged_by_whether_the_engine_runs():
    assert _line(told.battery({"volts": 12.4, "rpm": 0})).startswith("Аккумулятор заряжен.")
    assert _line(told.battery({"volts": 12.4, "rpm": 900})).startswith("Сейчас генератор аккумулятор не заряжает")
    assert _line(told.battery({"volts": 11.7, "rpm": 900})).startswith("Аккумулятор не заряжается")


def test_consumption_comes_with_advice():
    assert _line(told.burn(8.4, ["idle", "fast", "cold"], "more")) == (
        f"Средний расход за поездку. Восемь с половиной литров на сто. {told._USUAL['more']} {told.HABITS['idle']} "
        f"{told.HABITS['fast']}")
    assert _line(told.burn(6.0, [], "same")).endswith("Это как обычно. Расход небольшой, менять ничего не надо.")
    assert _line(told.burn(None, [])) == told.EARLY and "объём двигателя" in _line(told.burn(None, [], why="burn"))


def test_check_up_joins_errors_and_what_the_sensors_show():
    worn = _line(told.doctor({"errors": ["P0420"], "maybe": []}, FAULTS, ["worn"], True))
    assert worn.startswith("Есть ошибка. Катализатор плохо чистит выхлоп.") and worn.endswith(
        f"похоже, отработал сам катализатор. {told.REST_FINE}")
    many = _line(told.doctor({"errors": [], "maybe": []}, FAULTS, ["lean", "thermostat", "idle_rough"], True))
    assert "не хватает топлива" in many and "термостат" in many and "плавают" not in many and "в порядке" not in many


def _offline(lines):
    """Без интернета звучит хоть один вариант каждой строки."""
    return [line for line in lines if not BOOK & set(line)]


def test_everything_the_driver_needs_sounds_without_the_internet():
    """Закрытый список и вправду закрыт: любые показания складываются из озвученных заранее фраз."""
    for warm in range(-30, 131):
        assert not _offline(told.engine({"coolant": warm}))
    for left in range(101):
        assert not _offline(told.fuel({"fuel": left}))
    for tenth in range(110, 156):
        for rpm in (0, 900):
            assert not _offline(told.battery({"volts": tenth / 10, "rpm": rpm}))
    for tenth in range(30, 250):
        assert not _offline(told.burn(tenth / 10, list(told.HABITS)[:2], "more"))
    for number in range(0, 180):
        assert not _offline(told.speed({"speed": number}) + told.rpm({"rpm": 35 * number}))
    for code in FAULTS._known:  # номер кода без интернета не прозвучит, а чья это часть — всегда
        assert [line[0][:4] for line in _offline(told.errors([code], [], FAULTS))] == ["Код "] or FAULTS.find(code).hint
    for table in (told.ALARMS, told.TROUBLE):
        assert not set(table.values()) - BOOK
    for sign in told.SIGNS:
        assert not _offline(told.doctor({}, FAULTS, [sign], True) + told.doctor({}, FAULTS, [sign], False))
    assert not _offline(told.doctor({"errors": ["P0420"]}, FAULTS, [], True)[:-1][:2])
    assert {told.HELLO, told.OLD_ERROR, told.NEW_ERROR, told.CLEAN, told.ONLINE_ONLY} <= BOOK


def test_an_error_met_once_is_voiced_whole():
    hint = FAULTS.find("P2463")
    assert hint.what not in BOOK and {hint.what, hint.hint} <= set(told.phrases(FAULTS, ["P2463"]).values())


def test_voiced_phrases_fit_the_speaker():
    """30.12 на флешке колонки свободно пять мегабайт — и ещё три, когда прежние фразы переложат в Opus. Секунда речи в
    нём — 4 КБ, в секунде букв четырнадцать."""
    assert sum(map(len, BOOK)) / 14 * 4 / 1024 < 2.8
    assert len(told.phrases(FAULTS)) == len(BOOK)
