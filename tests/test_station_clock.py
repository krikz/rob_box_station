"""«Который час», «какое сегодня число»: вопрос узнаётся по словам, отвечает код — без модели и без сети."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_clock as sc  # noqa: E402
from station_alarm import Alarms  # noqa: E402

NOW = datetime(2026, 12, 26, 7, 33)  # суббота


def _answers(text: str, now: datetime = NOW) -> set:
    """Всё, чем колонка может ответить: вариант каждый раз случайный."""
    return {sc.Clock().answer(text, now) for _ in range(60)}


@pytest.mark.parametrize("text", [
    "который час", "Который сейчас час?", "сколько время", "а сколько сейчас времени", "Сколько времени?",
    "какое сейчас время", "скажи время", "Подскажи, пожалуйста, который час", "скажи точное время"])
def test_time_is_told_by_the_clock(text):
    assert _answers(text) == {
        "Сейчас семь тридцать три утра.", "На часах семь тридцать три утра.", "Уже семь тридцать три утра."}


@pytest.mark.parametrize("text", [
    "какое сегодня число", "Какое число?", "какая сегодня дата", "какой сегодня день", "какой сегодня день недели",
    "что сегодня за день", "а какой у нас сейчас день", "скажи число"])
def test_day_is_told_with_its_date(text):
    assert _answers(text) == {
        "Сегодня суббота, двадцать шестое декабря.", "Сегодня — суббота, двадцать шестое декабря."}


@pytest.mark.parametrize("text, said", [
    ("какое завтра число", "Завтра воскресенье, двадцать седьмое декабря."),
    ("какой послезавтра день недели", "Послезавтра понедельник, двадцать восьмое декабря."),
    ("какой день был вчера", "Вчера была пятница, двадцать пятое декабря."),
    ("какое число было позавчера", "Позавчера был четверг, двадцать четвёртое декабря.")])
def test_other_days_are_counted(text, said):
    assert said in _answers(text)


@pytest.mark.parametrize("text", [
    "который час в Токио", "сколько времени варить яйцо", "сколько времени осталось", "какое время года",
    "какое завтра время", "какой сегодня праздник", "во сколько закат", "назови число от одного до десяти",
    "сколько дней до нового года", "время", "скажи", "завтра", "а завтра?", "какой ты", "какая сегодня погода",
    "сколько будет семью восемь", "какой день и который час"])
def test_other_questions_go_to_the_model(text):
    assert _answers(text) == {""}


def test_what_about_tomorrow_follows_a_question_about_the_day():
    """«Какое сегодня число?» — «а завтра?»: переспрашивать целиком не надо. Но только сразу."""
    clock = sc.Clock()
    clock.answer("какое сегодня число", NOW)
    assert "двадцать седьмое декабря" in clock.answer("а завтра?", NOW + timedelta(seconds=20))
    assert clock.answer("а послезавтра", NOW + timedelta(minutes=5)) == ""


@pytest.mark.parametrize("text", ["который час", "какое сегодня число"])
def test_clock_that_was_never_set_does_not_make_up_the_time(text):
    """Своих часов, которые идут без питания, у колонки нет: до первого ответа сети на них 1970 год."""
    assert _answers(text, datetime(1970, 1, 1, 3, 0)) == set(sc._UNKNOWN)


@pytest.mark.parametrize("day, said", [
    (datetime(2027, 1, 1), "пятница, первое января"), (datetime(2027, 3, 3), "среда, третье марта"),
    (datetime(2027, 6, 20), "воскресенье, двадцатое июня"), (datetime(2027, 6, 30), "среда, тридцатое июня"),
    (datetime(2027, 8, 31), "вторник, тридцать первое августа")])
def test_date_in_words(day, said):
    assert any(said in answer for answer in _answers("какое сегодня число", day))


def test_alarms_leave_these_questions_to_the_clock(tmp_path):
    """«Сколько осталось» — о таймере, «сколько времени» — о часах."""
    alarms = Alarms(tmp_path, print)
    alarms.do(alarms.asked("поставь таймер на пять минут"))
    assert alarms.asked("сколько осталось") and not alarms.asked("сколько времени")
    assert not alarms.asked("который час") and not alarms.asked("какое завтра число")


def test_talk_goes_by_the_microphone():
    """Ядру — когда фраза звучала на самом деле: час тишины — это час, а не пауза между шагами марафона."""
    clock = sc.TalkClock()
    clock.phrase(1000.0, 1002.5)
    assert (clock.advance(0.0), clock.now()) == (1000.0, 1000.0)
    assert clock.advance(0.7) == 1002.5  # ядро считало длину фразы по буквам
    assert clock.advance(6.0) == clock.now() == 1008.5  # а свой ответ пусть считает
    clock.phrase(4600.0, 4601.0)
    assert clock.now() == 4600.0
