"""Который час и какой сегодня день — отвечает код, по часам колонки (ADR-0148).

Модель времени не знает и звала за ним тул: два запроса вместо одного, и от вопроса до ответа проходило 3–5 с (замер
26.12). Вопрос узнаётся по словам. Есть в нём что-то ещё — «который час в Токио», «сколько времени варить яйцо» —
значит, спросили о другом, и отвечает модель.
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timedelta

from station_alarm import YEAR
from station_when import date_words, hour_words
from station_words import words_of

_ASK = set("который какой какое какая сколько что скажи подскажи".split())
_TIME, _DATE = {"час", "время", "времени"}, {"число", "дата", "дату", "день"}
_DAYS = {"позавчера": -2, "вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2}
#: Что ещё может стоять в таком вопросе, не меняя его.
_NEAR = set("а ну и же вот там сейчас теперь у нас тебя мне пожалуйста точное точно это за недели "
            "будет был была было".split())
_ALL = _ASK | _TIME | _DATE | _NEAR | set(_DAYS)
#: Столько после ответа о дне «а завтра?» — вопрос о нём же, с.
FOLLOW_S = 60.0

_NOW = ("Сейчас {}.", "На часах {}.", "Уже {}.")
_DAY = ("{0} {1}.", "{0} — {1}.")
#: «Вчера был понедельник», «была среда», «было воскресенье».
_WAS = ("был", "был", "была", "был", "была", "была", "было")
_UNKNOWN = ("Не знаю: время я сверяю по интернету, а он ещё не ответил.",
            "Часы у меня ещё не сверены: жду интернета.")


class TalkClock:
    """Часы беседы для ядра: когда звучала фраза, знает микрофон.

    У стенда ядра часы марафона: фраза и пауза двигают их, а час тишины — нет. На колонке они стояли, пока с ней не
    говорят (26.12): сказанное рядом восемь минут назад было «полторы минуты назад», и на голое «Игорёк» она отвечала
    на него; разговор, законченный вечером, утром продолжался с того же места."""

    def __init__(self) -> None:
        self._now, self._ended = time.time(), None

    def now(self) -> float:
        return self._now

    def wall(self) -> datetime:
        return datetime.now().astimezone()

    def phrase(self, began: float, ended: float) -> None:
        """Следующая фраза звучала с ``began`` до ``ended``."""
        self._now, self._ended = began, ended

    def advance(self, seconds: float) -> float:
        """Шаг модели времени ядра. Первый после :meth:`phrase` — сама фраза, и когда она кончилась, уже известно."""
        if seconds > 0:
            self._now = self._now + seconds if self._ended is None else self._ended
            self._ended = None
        return self._now


class Clock:
    """Ответы на вопросы о времени и дне. Помнит, что о дне только что спрашивали."""

    def __init__(self) -> None:
        self.asked_at = datetime.min

    def answer(self, text: str, now: datetime) -> str:
        """Что сказать; спросили о другом — пусто."""
        words = set(words_of(text))
        days = [_DAYS[word] for word in words if word in _DAYS]
        more = bool(days) and words <= set(_DAYS) | {"а", "и"} and now - self.asked_at < timedelta(seconds=FOLLOW_S)
        of_time, of_day = bool(words & _TIME), bool(words & _DATE) or more
        if not (words & _ASK or more) or of_time == of_day or len(days) > 1 or not words <= _ALL:
            return ""
        if of_time and any(days):  # «какое завтра время» — непонятно о чём
            return ""
        if now.year < YEAR:
            return random.choice(_UNKNOWN)
        if of_time:
            return random.choice(_NOW).format(hour_words(now.hour, now.minute))
        self.asked_at = now
        ahead = days[0] if days else 0
        day = (now + timedelta(days=ahead)).date()
        name = next(word for word, shift in _DAYS.items() if shift == ahead).capitalize()
        if ahead < 0:
            return f"{name} {_WAS[day.weekday()]} {date_words(day)}."
        return random.choice(_DAY).format(name, date_words(day))
