"""Интернет появился — колонка говорит об этом сама.

30.12 хозяин в дороге: интернет есть только в посёлках, а между ними километров по двадцать. Попросил: пусть предупреждает,
что он появился, «не очень часто, когда его долго не было». Хост раз в несколько секунд показывает, есть ли он
(``station_netwatch.Guard.lost``), а здесь решается, новость ли это.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

#: Не было столько — о том, что вернулся, стоит сказать, с.
AWAY_S = 300.0
#: Столько он должен продержаться, прежде чем о нём говорить. Пробыл меньше ``BLIP_S`` и пропал — не возвращался: в машине
#: он мелькает.
HOLDS_S, BLIP_S = 10.0, 60.0
#: Чаще раза в столько не говорит. Столько это ещё новость: дольше была занята — промолчит.
HUSH_S, NEWS_S = 600.0, 120.0


class Back:
    """``seen`` — есть ли интернет сейчас; ``news`` — пора ли сказать, что он появился; сказала — ``told``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lost_at: Optional[float] = None  # с какой минуты его нет; None — есть
        self._gap_from = self._back_at = self._told_at = float("-inf")
        self._away = 0.0  # сколько его не было, пока это новость

    def seen(self, lost: bool) -> None:
        now = self._clock()
        if lost and self._lost_at is None:
            if now - self._back_at > BLIP_S:
                self._gap_from = now
            self._lost_at, self._away = now, 0.0
        elif not lost and self._lost_at is not None:
            self._lost_at, self._back_at = None, now
            hush = now + HOLDS_S - self._told_at < HUSH_S
            self._away = 0.0 if hush else now - self._gap_from

    @property
    def news(self) -> bool:
        now = self._clock()
        return self._away >= AWAY_S and HOLDS_S <= now - self._back_at <= NEWS_S

    def told(self) -> None:
        self._away, self._told_at = 0.0, self._clock()
