"""Который час и какое число — из кусочков, озвученных впрок."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_hours  # noqa: E402

WORDS = station_hours.pieces()


@pytest.mark.parametrize("moment, time_told, day_told", [
    (datetime(2026, 12, 31, 23, 59), "Сейчас двадцать три часа, пятьдесят девять минут.", "Сегодня четверг, тридцать первое декабря."),
    (datetime(2027, 1, 1, 0, 0), "Сейчас ноль часов, ровно.", "Сегодня пятница, первое января."),
    (datetime(2027, 2, 22, 1, 1), "Сейчас один час, одна минута.", "Сегодня понедельник, двадцать второе февраля."),
    (datetime(2027, 5, 30, 14, 32), "Сейчас четырнадцать часов, тридцать две минуты.", "Сегодня воскресенье, тридцатое мая."),
    (datetime(2027, 9, 20, 21, 11), "Сейчас двадцать один час, одиннадцать минут.", "Сегодня понедельник, двадцатое сентября.")])
def test_answer_is_put_together_from_pieces(moment, time_told, day_told):
    assert " ".join(WORDS[key] for key in station_hours.time_told(moment)) == time_told
    assert " ".join(WORDS[key] for key in station_hours.day_told(moment)) == day_told


@pytest.mark.parametrize("text, what", [
    *((one, "time") for one in (
        "который час?", "Который сейчас час", "время сколько", "сколько время", "сколько сейчас времени?", "а сколько у нас времени",
        "скажи время", "подскажи, который час", "какое сейчас время", "точное время", "время", "ну а времени сколько сейчас",
        "час который", "сейчас сколько времени", "сколько уже времени", "какой сейчас час", "сколько там натикало")),
    *((one, "day") for one in (
        "какое сегодня число?", "сегодня какое число", "какой сегодня день", "какой сегодня день недели", "какая сегодня дата",
        "какое число", "скажи, какой день недели сегодня", "число какое сегодня", "а день какой", "день недели какой сегодня",
        "сегодняшнее число")),
    *((one, "") for one in (
        "сколько времени в Омске", "который час в Токио", "сколько времени осталось", "сколько времени ехать до дома", "время пить чай",
        "какой сегодня праздник", "какой день недели был вчера", "какое число я загадал", "какой завтра день", "", "число от одного до ста",
        "число", "время сколько осталось", "день какой хороший", "сколько", "который"))])
def test_what_is_asked_about_the_time(text, what):
    assert station_hours.asked(text) == what


def test_what_was_asked_is_what_is_told():
    now = datetime(2027, 1, 2, 9, 6)
    assert [" ".join(WORDS[key] for key in station_hours.told(what, now)) for what in ("time", "day")] == [
        "Сейчас девять часов, шесть минут.", "Сегодня суббота, второе января."]


def test_every_moment_of_a_year_can_be_told():
    moment, used = datetime(2027, 12, 31, 23, 59), set()
    for step in range(367):
        now = moment + timedelta(days=step, minutes=61 * step)
        used |= {*station_hours.time_told(now), *station_hours.day_told(now)}
    assert used <= set(WORDS) and len(WORDS) == 24 + 60 + 7 + 31 + 12
    assert not {word for text in WORDS.values() for word in text.lower().split()} & {"стоп", "стоп.", "стоп,", "игорёк"}
