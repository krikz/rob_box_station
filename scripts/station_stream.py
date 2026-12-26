"""Поток MP3 из интернета → куски звука по 0,1 с с местом в потоке. Обрыв сети — продолжить с того же байта.

Разбирает MP3 программа ``player`` (``tools/player``); здесь — сеть и трубы."""
from __future__ import annotations

import select
import subprocess
import threading
import time
from typing import Callable, Optional

import station_media as media

#: Кусок от программы: место в потоке и 0,1 с звука, s16le моно 48 кГц.
RATE, HEAD, SOUND = 48000, 8, 9600
BLOCK = HEAD + SOUND
#: Сколько сжатого звука держать впрок: полминуты обычного подкаста, пока сеть заминается.
AHEAD_BYTES = 512 * 1024
#: Столько раз подряд сеть не дала ни байта — её нет.
FAILURES = 4


def pipe_size(pipe, size: int) -> None:
    """Труба такого размера; ядро не дало — остаётся обычная, 64 КБ."""
    try:
        import fcntl  # noqa: PLC0415  (на ПК разработчика его нет)

        fcntl.fcntl(pipe.fileno(), 1031, size)  # F_SETPIPE_SZ
    except (ImportError, OSError):
        pass


class Stream:
    """Один выпуск от байта ``start`` или радио (``endless``): у него ни места, ни конца."""

    def __init__(self, program: str, url: str, start: int, endless: bool, log: Callable[[str], None],
                 fetch=media.fetch) -> None:
        self.url, self.start, self.endless, self.log, self._fetch = url, start, endless, log, fetch
        #: Сколько байт во всём выпуске; 0 — сервер не сказал.
        self.size = 0
        #: Чем кончилось: «» — доиграно, «offline» — нет сети, «format» — это не MP3.
        self.trouble = ""
        self._at, self._part, self._closed, self._past = start, b"", False, False
        self._proc = subprocess.Popen([program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        pipe_size(self._proc.stdin, AHEAD_BYTES)
        threading.Thread(target=self._feed, daemon=True).start()

    def _feed(self) -> None:
        failures = 0
        try:
            while not self._closed:
                before = self._at
                try:
                    if self._pour():
                        return
                except BrokenPipeError:
                    return  # программу сняли: выпуск сменили
                except media.TooFar:  # файл заменили на короткий: дослушано
                    self._past = True
                    return
                except (media.Offline, OSError) as exc:
                    self.log(f"📻 поток: {type(exc).__name__}: {exc}")
                failures = 0 if self._at > before else failures + 1
                if failures >= FAILURES:
                    self.trouble = "offline"
                    return
                time.sleep(0.5 * failures)
        finally:
            try:
                self._proc.stdin.close()
            except OSError:
                pass

    def _pour(self) -> bool:
        """Перелить поток в программу. ``True`` — дошли до конца, ``False`` — оборвалось."""
        with self._fetch(self.url, 0 if self.endless else self._at, timeout=15) as answer:
            length = int(answer.headers.get("Content-Length") or 0)
            whole = answer.status == 200  # с середины сервер не умеет: лишнее пропускаем сами
            skip = self._at if whole and not self.endless else 0
            if length and not self.endless:
                self.size = length if whole else length + self._at
            while not self._closed:
                data = answer.read1(16384)
                if not data:
                    break
                skip, data = max(0, skip - len(data)), data[skip:]
                while data:  # помещается не всё: ждём, пока программа не вычитает
                    put = self._proc.stdin.write(data)
                    self._at, data = self._at + put, data[put:]
        return not self.endless and self._at >= self.size

    def read(self, wait: float = 0.25) -> Optional[bytes]:
        """Кусок звука с местом впереди. ``None`` — ещё не готов, пусто — кончилось, и почему — в ``trouble``."""
        while len(self._part) < BLOCK:
            if not select.select([self._proc.stdout], [], [], wait)[0]:
                return None
            piece = self._proc.stdout.read(BLOCK - len(self._part))
            if not piece:
                if self._proc.wait() == 3 and not (self.trouble or self._past):
                    self.trouble = "format"
                return b""
            self._part += piece
        block, self._part = self._part, b""
        return block

    def place(self, block: bytes) -> int:
        """Байт потока, до которого этот кусок доигрывает."""
        return self.start + int.from_bytes(block[:HEAD], "little")

    def close(self) -> None:
        self._closed = True
        self._proc.kill()  # тот, кто сейчас читает, получит конец
        self._proc.wait()
