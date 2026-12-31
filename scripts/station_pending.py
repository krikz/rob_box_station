"""«Вернётся — отвечу сам»: связь мигнула, а просьба осталась.

30.12 в машине хозяин за две минуты позвал колонку пять раз, и каждый раз интернета как раз не было — а возвращался он
через восемь, тринадцать, семнадцать и двадцать девять секунд. Пять раз она отвечала «вайфай есть, а интернета в нём
нет» и забывала, о чём просили. Теперь последнюю просьбу помнит и отвечает на неё сама, как только связь есть.
"""
from __future__ import annotations

import time
from typing import Callable, NamedTuple, Optional

import station_back

#: Столько секунд просьба ещё нужна. Не было связи дольше — ответ уже невпопад: о том, что она вернулась, колонка скажет
#: и так.
KEEP_S = station_back.AWAY_S
#: Так часто смотреть, не вернулась ли связь, с. Есть она, а облако всё равно не ответило — ещё раз через столько.
LOOK_S, AGAIN_S = 1.0, 5.0
#: Сбои, в которых виновата связь: ждать стоит только их.
NET = frozenset(("no_net", "no_internet", "stt_fail"))


class Wish(NamedTuple):
    """Просьба как прозвучала (``pcm``), насколько своё ухо слышало в ней имя (``name``) и ждали ли её без имени
    (``awaited``). Распознать успели, а не ответила модель — сразу ``text``. А есть и ответ, но связь пропала, пока его
    озвучивали, — ``line`` и чьим голосом. ``lost`` — дело в связи; нет — запнулась сама модель: пробуем ещё раз, и об
    интернете ни слова."""

    pcm: bytes = b""
    name: float = 0.0
    awaited: bool = False
    text: str = ""
    line: str = ""
    voice: Optional[str] = None
    lost: bool = True


class Pending:
    """Одна просьба, последняя: не дождавшись ответа, просят о том же ещё раз."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._wish, self._until = clock, None, 0.0

    @property
    def wish(self) -> Optional[Wish]:
        """Что ждёт связи; ничего — или уже слишком долго — ``None``."""
        if self._wish and self._clock() > self._until:
            self._wish = None
        return self._wish

    def keep(self, wish: Wish) -> None:
        """Запомнить. Срок у просьбы один, сколько бы раз на неё ни не вышло ответить."""
        same = self.wish and (wish.text or wish.line) and (self.wish.text, self.wish.line) == (wish.text, wish.line)
        if not same:
            self._until = self._clock() + KEEP_S
        self._wish = wish

    def heard(self, text: str) -> None:
        """Её распознали: дальше дело за моделью, а срок прежний."""
        self._wish = self._wish and self._wish._replace(text=text)

    def asked(self, text: str) -> bool:
        """На эту просьбу уже пробовали ответить."""
        return bool(text and self.wish and self.wish.text == text)

    def told(self, line: str) -> None:
        """Эта фраза прозвучала целиком."""
        if self._wish and self._wish.line == line:
            self._wish = None

    def drop(self) -> None:
        """Ответили — или попросили о другом."""
        self._wish = None
