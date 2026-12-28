"""Счёт Яндекса: что в него попадает, что о нём говорят и о чём спрашивают."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_spent  # noqa: E402
from station_spent import HEAR_RUB, KEEP_DAYS, KEEP_EVERY, SAY_RUB, Spent, asked  # noqa: E402


class _Book:
    """Счёт и календарь, который листает тест."""

    def __init__(self, base: Path) -> None:
        self.base, self.day, self.log = base, date(2026, 12, 28), []
        self.spent = self.opened()

    def opened(self) -> Spent:
        return Spent(self.base, self.log.append, lambda: self.day)

    def kept(self) -> dict:
        return json.loads((self.base / "spent.json").read_text(encoding="utf-8"))


@pytest.fixture
def book(tmp_path) -> _Book:
    return _Book(tmp_path)


def test_every_started_quarter_of_a_minute_is_paid_for(book):
    for seconds in (0.4, 15.0, 15.1, 0.0, 2.0):
        book.spent.heard(seconds)
    assert book.kept() == {"2026-12-28": [5, 0, round(6 * HEAR_RUB, 4)]}


def test_nothing_spent(book):
    assert "не потратил" in book.spent.told() and book.spent.line() == ""


def test_today_and_since_the_first_day(book):
    for _ in range(21):
        book.spent.heard(2.0)
    assert "меньше рубля" not in book.spent.told() and " А с " not in book.spent.told()
    book.spent.said("Я" * 1000)
    assert "5 рублей: 21 раз распознавал речь, 1 раз говорил запасным голосом" in book.spent.told()
    book.day = date(2026, 12, 30)
    book.spent.heard(2.0)
    assert "меньше рубля: 1 раз распознавал речь. А с двадцать восьмого декабря — 5 рублей." in book.spent.told()
    assert book.spent.line() == "На Яндекс ушло: сегодня 0 ₽, с 28.12 — 5 ₽"
    book.day = date(2027, 1, 1)
    assert "не потратил" in book.spent.told() and book.spent.line() == ""  # новый месяц — новый счёт


def test_restart_does_not_forget(book):
    for _ in range(KEEP_EVERY + 1):
        book.spent.said("Готово.")
    book.spent = book.opened()
    assert f"{KEEP_EVERY} раз" in book.spent.told()  # последние — не важнее износа памяти
    assert book.kept()["2026-12-28"][2] == pytest.approx(KEEP_EVERY * 7 * SAY_RUB, abs=1e-3)


def test_old_days_are_dropped(book):
    for ordinal in range(KEEP_DAYS + 9):
        book.day = date.fromordinal(date(2026, 1, 1).toordinal() + ordinal)
        book.spent.heard(1.0)
    assert len(book.spent._days) == KEEP_DAYS and min(book.spent._days) == "2026-01-10"


@pytest.mark.parametrize("broken", ["", "[]", '{"2026-12-28": 5}', '{"2026-12-28": [1, 2, "много"]}'])
def test_spoiled_book_is_started_anew(book, broken):
    (book.base / "spent.json").write_text(broken, encoding="utf-8")
    assert "не потратил" in book.opened().told()


def test_full_disk_does_not_stop_the_talk(book, monkeypatch):
    def full(*_args, **_given) -> None:
        raise OSError("нет места")

    monkeypatch.setattr(station_spent.Path, "write_text", full)
    for _ in range(KEEP_EVERY):
        book.spent.heard(1.0)
    assert "нет места" in book.log[0] and f"{KEEP_EVERY} раз" in book.spent.told()


@pytest.mark.parametrize("phrase", [
    "сколько ты потратил?", "Сколько ты сегодня потратил", "сколько денег ты потратил на Яндекс",
    "сколько ушло на яндекс за месяц", "сколько мы тратим на Яндекс Облако", "во сколько ты нам обходишься",
    "сколько ты мне стоишь", "какие расходы на облако", "сколько уходит на распознавание"])
def test_asked_about_the_money(phrase):
    assert asked(phrase)


@pytest.mark.parametrize("phrase", [
    "сколько я потратил на такси", "запиши расходы на яндекс такси", "сколько стоит билет", "сколько стоит яндекс",
    "сколько времени ты потратил на картину", "сколько потратили на строительство", "какие облака сегодня",
    "сколько ты весишь", "расходы", ""])
def test_asked_about_something_else(phrase):
    assert not asked(phrase)
