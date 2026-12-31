"""Пульс колонки: жив ли цикл событий.

Слух, кнопки, страница и почти все сторожа живут в одном цикле событий. Встанет он — встанет всё, а процесс жив, и
перезапустить его некому. 31.12 цикл одиннадцать минут ждал чужого замка: колонка горела голубым, не слышала и не
отвечала на кнопки, пока зависший ``aplay`` не сняли руками. Поэтому этот сторож сидит в своём потоке.

Цикл молчит минуту — в журнал уходит, где стоит каждый поток, и процесс кончается: через десять секунд его поднимет
``S99zzzrbxhost``, он же снимет оставшиеся ``aplay`` и ``arecord``."""

from __future__ import annotations

import asyncio
import contextlib
import faulthandler
import os
import sys
import threading
import time
import traceback
from typing import Callable

#: Столько секунд цикл не отвечает — сам уже не очнётся: всё, что дольше секунды, он отдаёт потокам. И как часто
#: спрашивать.
FROZEN_S, EVERY_S = 60.0, 5.0
#: С этим кодом процесс и кончается: в журнале видно, что вышел он не сам.
FROZEN_RC = 70


def keep(loop: asyncio.AbstractEventLoop, *, frozen: float = FROZEN_S, every: float = EVERY_S, journal=None,
         leave: Callable[[int], None] = os._exit) -> threading.Thread:
    """Сторожить этот цикл, пока он идёт. Звать из него же."""
    keeper = threading.Thread(target=_watch, args=(loop, threading.get_ident(), frozen, every, journal or sys.stderr,
                                                   leave), daemon=True)
    keeper.start()
    return keeper


def _watch(loop: asyncio.AbstractEventLoop, home: int, frozen: float, every: float, journal,
           leave: Callable[[int], None]) -> None:
    while True:
        beat = threading.Event()
        try:
            loop.call_soon_threadsafe(beat.set)
        except RuntimeError:  # цикл закрыт: хост выходит сам
            return
        if not beat.wait(frozen):
            if not loop.is_running():  # и здесь сам: кончился, пока ждали
                return
            try:
                _tell(journal, frozen, home)
            finally:  # не записалось — всё равно заново: больше запускать некому
                leave(FROZEN_RC)
            return
        time.sleep(every)


def _tell(journal, frozen: float, home: int) -> None:
    """Где стоит цикл, а за ним — и все потоки. Мимо ``print``: замок вывода мог остаться у того, кто стоит."""
    with contextlib.suppress(OSError, ValueError):  # /tmp полон
        stands = "".join(traceback.format_stack(sys._current_frames().get(home)))
        os.write(journal.fileno(), f"⚠ всё замерло: цикл событий стоит {frozen:.0f} с, запускаюсь заново. Стоит он здесь:\n"
                                   f"{stands}".encode())
        faulthandler.dump_traceback(journal, all_threads=True)
