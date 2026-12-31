"""«Найду — включу сам»: связь подвела, а просьба осталась.

30.12 в машине на каждую просьбу колонка отвечала «сервер не отвечает, попробуй чуть позже», и повторять приходилось
человеку: три раза за две минуты. Теперь пробует она сама — пока не выйдет, пока не попросят о другом или пока не
скажут «не надо».
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

#: Новая попытка — через столько секунд, каждая следующая — вдвое позже, но не позже, чем через столько.
SOON_S, SELDOM_S = 5.0, 60.0


class Promise:
    """Одно обещание за раз: новое отменяет прежнее."""

    def __init__(self, attempt: Callable[[object], bool], online: Callable[[], bool], long: Callable[[], float],
                 clock: Callable[[], float] = time.monotonic, nap: Callable[[float], None] = time.sleep) -> None:
        """``attempt(просьба)`` — попробовать снова: ``True`` — вышло или уже незачем; ``long()`` — сколько секунд
        пробовать: от посёлка до посёлка едут и полчаса, а ночью заговорить через полчаса хуже, чем промолчать."""
        self._attempt, self._online, self._long, self._clock, self._nap = attempt, online, long, clock, nap
        #: Что обещано; ``None`` — ничего.
        self.order: Optional[object] = None

    def give(self, order: object) -> None:
        self.order = order
        threading.Thread(target=self._keep, args=(order,), daemon=True).start()

    def drop(self) -> bool:
        """Больше не пробовать. Было ли что бросать."""
        dropped, self.order = self.order, None
        return dropped is not None

    def _keep(self, order: object) -> None:
        until, pause = self._clock() + self._long(), SOON_S
        while self.order is order and self._clock() < until:
            self._nap(pause)
            if self.order is order and self._online():
                if self._attempt(order):
                    break
                pause = min(SELDOM_S, 2 * pause)
        if self.order is order:
            self.order = None
