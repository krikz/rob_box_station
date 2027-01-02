"""Который час и какое сегодня число — и без интернета.

Ответов тысяча с лишним, а кусочков, из которых они складываются, — сто тридцать четыре: «Сейчас семь часов,» и «пятнадцать
минут.»; «Сегодня четверг,», «тридцать первое» и «декабря.». Озвучены они впрок голосом колонки, как и остальные фразы без
сети (:mod:`station_offline`), и звучат подряд. Просьбу разбирает своё ухо (:mod:`station_phrases`); верны ли часы, знает
:func:`station_clock.right`: без розетки они стоят.

На медленной связи — то же: 2.01 на «время сколько» модель отвечала через семь секунд, а ответ всё это время лежал готовым."""
from __future__ import annotations

import re
from datetime import datetime

from station_words import plural, spelled, words_of

_DAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_DATES = ("первое второе третье четвёртое пятое шестое седьмое восьмое девятое десятое одиннадцатое двенадцатое тринадцатое "
          "четырнадцатое пятнадцатое шестнадцатое семнадцатое восемнадцатое девятнадцатое двадцатое").split()
#: С чего начинаются ключи кусочков.
PIECE = "hours-"


def _date(day: int) -> str:
    if day <= 20:
        return _DATES[day - 1]
    return "тридцатое" if day == 30 else f"{'двадцать' if day < 30 else 'тридцать'} {_DATES[day % 10 - 1]}"


def pieces() -> dict:
    """Что озвучить впрок: ключ → слова. Запятая в конце — чтобы голос не ставил точку посреди ответа."""
    hours = {f"h{hour}": f"Сейчас {spelled(hour)} {plural(hour, 'час', 'часа', 'часов')}," for hour in range(24)}
    minutes = {f"m{minute}": f"{spelled(minute, 'одна', 'две')} {plural(minute, 'минута', 'минуты', 'минут')}."
               for minute in range(1, 60)}
    days = {f"d{day}": f"Сегодня {word}," for day, word in enumerate(_DAYS)}
    dates = {f"n{day}": _date(day) for day in range(1, 32)}
    months = {f"y{month}": f"{word}." for month, word in enumerate(_MONTHS, 1)}
    return {PIECE + key: text for key, text in {**hours, "m0": "ровно.", **minutes, **days, **dates, **months}.items()}


_FILL = r"(?:(?:а|и|ну|ка|же|скажи|подскажи|пожалуйста|мне|нам|слушай) )*"
_NOW = r"(?: (?:сейчас|там|у нас|пожалуйста|скажи))*"
_TIME = re.compile(rf"{_FILL}(?:который{_NOW} час|сколько{_NOW} врем(?:я|ени)|какое{_NOW} время|врем(?:я|ени){_NOW} сколько"
                   rf"|(?:сейчас |точное )?время){_NOW}")
_DAY = re.compile(rf"{_FILL}(?:(?:сегодня |сейчас )?как(?:ое|ой|ая) (?:сегодня |сейчас )?(?:число|день(?: недели)?|дата)"
                  rf"|(?:число|дата) как(?:ое|ая)|(?:сегодня |сегодняшн\w\w )(?:число|дата)){_NOW}(?: сегодня)?")


def asked(text: str) -> str:
    """О чём спросили: ``time`` — который час, ``day`` — какое сегодня число; «сколько времени в Омске» и прочее — пусто."""
    said = " ".join(words_of(text))
    return "time" if _TIME.fullmatch(said) else "day" if _DAY.fullmatch(said) else ""


def told(what: str, now: datetime) -> list:
    """Ответ на :func:`asked` — ключами кусочков."""
    return time_told(now) if what == "time" else day_told(now)


def time_told(now: datetime) -> list:
    """Из чего сложить «который час»."""
    return [f"{PIECE}h{now.hour}", f"{PIECE}m{now.minute}"]


def day_told(now: datetime) -> list:
    """Из чего сложить «какое сегодня число»: день недели, число, месяц."""
    return [f"{PIECE}d{now.weekday()}", f"{PIECE}n{now.day}", f"{PIECE}y{now.month}"]
