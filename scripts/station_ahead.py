"""Запас: выпуск качается вперёд, пока есть сеть, и звучит там, где её нет.

Шифу 30.12, из машины: интернет есть в посёлках, а между ними пятнадцать–тридцать километров без связи. «Было бы круто,
если бы я сказал Игорьку включить подкаст, он его всосал, где есть интернет, и спокойно рассказывает там, где его нет».

Раньше впрок держалось полминуты. Теперь — сколько есть памяти, но не больше :data:`MOST`: двадцать пять минут обычного
подкаста. Скачан целиком — за ним следующие выпуски (:meth:`Larder.provide`). На диск не пишем: там восемь мегабайт.
"""
from __future__ import annotations

import collections
import mmap
import threading
import time
from typing import Callable, Iterable, Optional

import station_media as media
import station_net

#: Всего впрок — не больше. Звучащему, даже когда памяти нет, — столько: раньше хватало и этого.
MOST, LEAST = 24 << 20, 512 << 10
#: Столько памяти колонке оставляем: песня, картинка для лампы, обновление.
SPARE = 45 << 20
#: Память берём и отдаём кусками: отдельный кусок система забирает назад сразу, а мелочь осела бы в процессе.
PIECE = 256 << 10
#: Столько раз подряд сеть не дала ни байта — её нет. Пробуем и дальше, но не чаще раза в столько секунд. А замолчало
#: соединение на столько — оно умерло: открыть новое и качать с того же байта (в поле с плохой связью первое молчание
#: стоило пятнадцати секунд тишины после «включаю»).
FAILURES, RETRY_S, STALL_S = 2, 5.0, 8.0
#: Передышка после каждых 16 КБ: полтора мегабайта в секунду — и ладно, а звук и слух колонки не ждут.
BREATH_S = 0.01


def free_memory() -> int:
    """Сколько памяти свободно, байт. Не узнать — считаем, что нисколько."""
    try:
        with open("/proc/meminfo", encoding="ascii") as told:
            return next(int(line.split()[1]) << 10 for line in told if line.startswith("MemAvailable"))
    except (OSError, StopIteration, ValueError):
        return 0


class Stock:
    """Скачанное и ещё не взятое, по порядку."""

    def __init__(self) -> None:
        self._pieces: collections.deque = collections.deque()  # [память, откуда брать, докуда заполнена]
        self._turn = threading.Condition()
        self.held, self.closed, self.ended = 0, False, False

    def put(self, data: bytes) -> None:
        with self._turn:
            while data and not self.closed:
                if not self._pieces or self._pieces[-1][2] == PIECE:
                    self._pieces.append([mmap.mmap(-1, PIECE), 0, 0])
                piece = self._pieces[-1]
                part = data[:PIECE - piece[2]]
                piece[0][piece[2]:piece[2] + len(part)] = part
                piece[2] += len(part)
                self.held, data = self.held + len(part), data[len(part):]
            self._turn.notify_all()

    def take(self, most: int, wait: float) -> Optional[bytes]:
        """До ``most`` байт. ``None`` — пока пусто, пусто — больше не будет."""
        with self._turn:
            if not self.held and not (self.closed or self.ended):
                self._turn.wait(wait)
            if self.closed or not self.held:
                return b"" if self.closed or self.ended else None
            piece = self._pieces[0]
            data = piece[0][piece[1]:min(piece[2], piece[1] + most)]
            piece[1] += len(data)
            self.held -= len(data)
            if piece[1] == piece[2]:
                self._pieces.popleft()[0].close()
            self._turn.notify_all()
            return data

    def end(self) -> None:
        """Больше класть нечего."""
        with self._turn:
            self.ended = True
            self._turn.notify_all()

    def rest(self, seconds: float) -> None:
        """Подождать, но закрытых не держать."""
        with self._turn:
            if not self.closed:
                self._turn.wait(seconds)

    def close(self) -> None:
        with self._turn:
            self.closed, self.held = True, 0
            while self._pieces:
                self._pieces.popleft()[0].close()
            self._turn.notify_all()


class Load:
    """Одна запись с байта ``start``: качает её свой поток, а брать — :meth:`take`."""

    #: Сколько байт во всей записи, 0 — сервер не сказал; чем кончилось: «» — скачано, «gone» — на сервере её больше нет.
    size, trouble = 0, ""
    #: Скачана до конца; сети сейчас нет; файл кончился раньше места, с которого просили.
    whole = lost = past = False

    def __init__(self, url: str, start: int, log: Callable[[str], None], fetch=media.fetch,
                 full: Callable[["Load"], bool] = lambda load: False) -> None:
        self.url, self.start, self.at, self.log, self._fetch, self._full = url, start, start, log, fetch, full
        self._stock, self.touched = Stock(), False
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def held(self) -> int:
        """Сколько байт лежит впрок."""
        return self._stock.held

    @property
    def dry(self) -> bool:
        """Скачанное кончилось, а сети нет."""
        return self.lost and not self.held

    def take(self, most: int = 1 << 16, wait: float = 0.5) -> Optional[bytes]:
        self.touched = True
        return self._stock.take(most, wait)

    def close(self) -> None:
        self._stock.close()

    def _run(self) -> None:
        failures = 0
        try:
            while not self._stock.closed:
                before = self.at
                try:
                    if self._pour():
                        self.whole = True
                        return
                except media.TooFar:  # файл заменили на короткий: дослушано
                    self.past = True
                    return
                except media.Gone as exc:
                    self.log(f"📻 поток: {exc}")
                    self.trouble = "gone"
                    return
                except (media.Offline, OSError) as exc:
                    if not failures:
                        self.log(f"📻 поток: {type(exc).__name__}: {exc}")
                        station_net.PACE.hurry()
                failures = 0 if self.at > before else failures + 1
                enough = FAILURES if self.at > self.start else 1  # не пришло ни байта — и второй раз ждать незачем
                if failures == enough:
                    self.log(f"📻 сети нет, впрок {self.held >> 10} КБ")
                self.lost = failures >= enough
                self._stock.rest(min(RETRY_S, 0.5 * failures))
        finally:
            self._stock.end()

    def _pour(self) -> bool:
        """Качать, пока даёт. ``True`` — дошли до конца, ``False`` — оборвалось."""
        with self._fetch(self.url, self.at, timeout=STALL_S) as answer:
            length = int(answer.headers.get("Content-Length") or 0)
            entire = answer.status == 200  # с середины сервер не умеет: лишнее пропускаем сами
            skip = self.at if entire else 0
            if length:
                self.size = length if entire else length + self.at
            while not self._stock.closed:
                data = answer.read1(16384)
                if not data:
                    break
                skip, data = max(0, skip - len(data)), data[skip:]
                if data and self.lost:
                    self.log(f"📻 сеть вернулась, качаю с {self.at >> 10} КБ")
                    self.lost = False
                while self._full(self) and not self._stock.closed:
                    self._stock.rest(0.5)
                self._stock.put(data)
                self.at += len(data)
                time.sleep(BREATH_S)
        return self.at >= self.size


class Larder:
    """Всё, что качается: звучащее и за ним следующие. Вместе — не больше :data:`MOST` и не в ущерб колонке."""

    def __init__(self, log: Callable[[str], None], fetch=media.fetch, free: Callable[[], int] = free_memory,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._log, self._fetch, self._free, self._clock = log, fetch, free, clock
        self._loads: "collections.OrderedDict[str, Load]" = collections.OrderedDict()
        self._lock = threading.Lock()
        self._looked, self._memory = float("-inf"), 0

    def open(self, url: str, at: int) -> Load:
        """То, что зазвучит сейчас. Скачано заранее — оно и есть; что было до него — больше не нужно."""
        with self._lock:
            while self._loads and next(iter(self._loads)) != url:
                self._loads.popitem(last=False)[1].close()
            load = self._loads.get(url)
            if load is None or load.touched or load.start != at:
                self._close()
                load = self._loads[url] = self._load(url, at)
            return load

    def provide(self, following: Iterable[tuple]) -> None:
        """``following`` — (адрес, место) следующих. Скачано всё, что начато, и есть память — качать ещё один."""
        with self._lock:
            loads = list(self._loads.values())
            if not loads or not all(load.whole or load.trouble for load in loads) or self._tight():
                return
            for url, at in following:
                if url not in self._loads:
                    self._loads[url] = self._load(url, at)
                    return

    def following(self) -> list:
        """Что лежит за тем, что звучит: по порядку."""
        with self._lock:
            return list(self._loads.values())[1:]

    def clear(self) -> None:
        with self._lock:
            self._close()

    def _close(self) -> None:
        while self._loads:
            self._loads.popitem()[1].close()

    def _load(self, url: str, at: int) -> Load:
        return Load(url, at, self._log, self._fetch, self._full)

    def _full(self, load: Load) -> bool:
        """Этому пока хватит. Звучащему :data:`LEAST` положено всегда.

        Под замком: поток записи начинает качать раньше, чем она попала в список, и скачанное ею не считалось.
        """
        with self._lock:
            first = next(iter(self._loads.values()), load)
            return self._tight() and not (load is first and load.held < LEAST)

    def _tight(self) -> bool:
        if self._clock() - self._looked > 1.0:
            self._looked, self._memory = self._clock(), self._free()
        return sum(load.held for load in list(self._loads.values())) >= MOST or self._memory < SPARE
