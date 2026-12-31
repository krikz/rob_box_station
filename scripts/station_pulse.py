"""Пульс колонки: жив ли цикл событий.

Слух, кнопки, страница и почти все сторожа живут в одном цикле событий. Встанет он — встанет всё, а процесс жив, и
перезапустить его некому. 31.12 цикл одиннадцать минут ждал чужого замка: колонка горела голубым, не слышала и не
отвечала на кнопки, пока зависший ``aplay`` не сняли руками. Поэтому этот сторож сидит в своём потоке.

Цикл молчит минуту — в журнал уходит, где стоит каждый поток, и процесс кончается: через десять секунд его поднимет
``S99zzzrbxhost``, он же снимет оставшиеся ``aplay`` и ``arecord``."""

from __future__ import annotations

import asyncio
import faulthandler
import os
import sys
import threading
import time
from typing import Callable

#: Столько секунд цикл не отвечает — сам уже не очнётся: всё, что дольше секунды, он отдаёт потокам. И как часто
#: спрашивать.
FROZEN_S, EVERY_S = 60.0, 5.0
#: С этим кодом процесс и кончается: в журнале видно, что вышел он не сам.
FROZEN_RC = 70


def keep(loop: asyncio.AbstractEventLoop, *, frozen: float = FROZEN_S, every: float = EVERY_S, journal=None,
         leave: Callable[[int], None] = os._exit) -> threading.Thread:
    """Сторожить этот цикл, пока он не закрыт."""
    keeper = threading.Thread(target=_watch, args=(loop, frozen, every, journal or sys.stderr, leave), daemon=True)
    keeper.start()
    return keeper


def _watch(loop: asyncio.AbstractEventLoop, frozen: float, every: float, journal, leave: Callable[[int], None]) -> None:
    while True:
        beat = threading.Event()
        try:
            loop.call_soon_threadsafe(beat.set)
        except RuntimeError:  # цикл закрыли: хост выходит сам
            return
        if not beat.wait(frozen):
            # мимо print: замок вывода мог остаться у того, кто стоит
            os.write(journal.fileno(), f"⚠ всё замерло: цикл событий стоит {frozen:.0f} с, запускаюсь заново\n".encode())
            faulthandler.dump_traceback(journal, all_threads=True)
            return leave(FROZEN_RC)
        time.sleep(every)
