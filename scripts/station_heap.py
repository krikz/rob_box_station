"""Память колонки: отдать системе то, что уже не нужно.

Памяти на колонке 238 МБ. 2.01 программа после озвучки семисот фраз держала 108 МБ вместо шестидесяти, и свободными остались
сорок, — а подкаст впрок копится, пока свободно больше сорока пяти (:mod:`station_ahead`). Главный виновник — запас готовой
речи в самом синтезе (``cache_size``), его больше нет. Но и без него фраза из облака — это мегабайты, которые живут секунду:
ответ, звук из него, он же для другой частоты. Куски до полумегабайта glibc режет от общей кучи, и назад она не уменьшается:
сверху уже лежит что-то маленькое и нужное. К тому же у каждого из сорока потоков куча своя.

Поэтому большое берём отдельно — оно возвращается сразу, куч держим две, а раз в десять минут отдаём всё, что свободно."""
from __future__ import annotations

import ctypes
from typing import Callable, Optional

#: Куски отсюда и больше — отдельно от кучи, байт; свободного сверху столько же — отдать; куч — не больше.
BIG, HEAPS = 128 << 10, 2
#: Раз в сколько секунд отдавать свободное и о скольких мегабайтах стоит сказать в журнале.
EVERY_S, WORTH = 600.0, 4
#: Ручки ``mallopt`` из malloc.h: M_TRIM_THRESHOLD, M_MMAP_THRESHOLD, M_ARENA_MAX.
_TRIM, _MMAP, _ARENAS = -1, -3, -8


def _libc() -> Optional[ctypes.CDLL]:
    try:
        libc = ctypes.CDLL("libc.so.6")
        return libc if hasattr(libc, "malloc_trim") and hasattr(libc, "mallopt") else None
    except OSError:  # не glibc: на Windows, где бегут тесты
        return None


def thrifty(libc=None) -> bool:
    """Настроить раздачу памяти — как можно раньше, пока потоков нет."""
    libc = libc or _libc()
    return bool(libc) and all([libc.mallopt(what, size) for what, size in ((_MMAP, BIG), (_TRIM, BIG), (_ARENAS, HEAPS))])


def taken(path: str = "/proc/self/statm") -> int:
    """Сколько занимает программа, МБ; не узнать — ноль."""
    try:
        with open(path, encoding="ascii") as told:
            return int(told.read().split()[1]) * 4096 >> 20
    except (OSError, ValueError, IndexError):
        return 0


def give_back(log: Callable[[str], None], libc=None, size: Callable[[], int] = taken) -> int:
    """Отдать системе всё свободное. Сколько отдала, МБ."""
    libc = libc or _libc()
    if not libc:
        return 0
    before = size()
    libc.malloc_trim(0)
    after = size()
    if before - after >= WORTH:
        log(f"🧹 память: {before} → {after} МБ")
    return before - after
