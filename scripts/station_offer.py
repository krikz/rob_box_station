"""Колонка предложила сама — «поискать на телевизоре?» — а ей ответили одним «давай»: просьбу целиком договаривает код.

Предложение сделал он, а не модель, и она о нём не знает: на «да» после отрывка песни колонка молчала (29.12)."""
from __future__ import annotations

import time
from typing import Callable

from station_words import words_of

#: Столько предложение в силе. Но заговорили о другом — «да» уже не о нём, нужно слово яснее: «давай целиком».
FRESH_S = 180.0
_YES = frozenset("да ага давай давайте конечно хочу хотим валяй поищи найди ищи включи включай покажи поставь запусти "
                 "расскажи рассказывай сделай".split())
#: Это «да» — только на вопрос: «ладно» после «целиком могу на телевизоре» — не просьба его включить.
_SOFT = frozenset("ладно хорошо ок окей угу можно".split())
_CLEAR = frozenset("целиком полностью всю целую весь телевизоре телевизор телике телеке своими".split())
_BESIDE = frozenset("а и ну ка же то тогда пожалуйста его ее их это эту этот там тут на по сам сама самому словами мне "
                    "нам песню книгу аудиокнигу сказку лучше уж".split())


class Offer:
    """Одно предложение за раз: последнее."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._phrase, self._at = clock, "", 0.0
        self._asks = self._last = self._question = False

    def make(self, phrase: str, asks: bool = False) -> None:
        """Предложили то, что человек сказал бы словами ``phrase``. ``asks`` — спросили, и ответа ждём без имени."""
        self._phrase, self._at, self._last = phrase, self._clock(), True
        self._asks = self._question = asks

    def asking(self) -> bool:
        """Спросили ли только что. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    def taken(self, said: str) -> str:
        """Фраза без имени колонки → просьба, на которую согласились, или пусто: она о другом."""
        words, last = set(words_of(said)), self._last
        self._last = False
        if not self._phrase or self._clock() - self._at > FRESH_S or not words <= _YES | _SOFT | _CLEAR | _BESIDE:
            return ""
        agreed = _CLEAR.union(_YES if last else (), _SOFT if last and self._question else ())
        if not words & agreed:
            return ""
        phrase, self._phrase = self._phrase, ""
        return phrase
