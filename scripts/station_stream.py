"""Поток из интернета → куски звука по 0,1 с с местом в потоке.

Звук разбирает программа ``player`` (``tools/player``); здесь — трубы и эфир, а записи качает вперёд ``station_ahead``. У
эфира бывает ещё три вида: список ссылок (``.pls``, ``.m3u``), HLS (``station_hls``) и названия песен прямо внутри потока."""
from __future__ import annotations

import re
import select
import subprocess
import threading
import time
from typing import Callable, Optional
from urllib.parse import urljoin

import station_media as media
from station_ahead import Load
from station_hls import Hls, Unplayable, is_list

#: Кусок от программы: место в потоке и 0,1 с звука, s16le моно 48 кГц.
RATE, HEAD, SOUND = 48000, 8, 9600
BLOCK = HEAD + SOUND
#: Сколько сжатого звука держит труба к программе: полминуты, пока сеть заминается. Записям впрок — ещё и ``Load``.
AHEAD_BYTES = 512 * 1024
#: Столько раз подряд эфир не дал ни байта — сети нет.
FAILURES = 4
#: Эфир обрывается, не дав и стольких байт, вот уже который раз подряд: дальше не пропускает провайдер.
GULP, CUT = 64 * 1024, 2
#: Эфир молчит столько секунд — подключиться снова.
AIR_S = 8
#: Станция не зазвучала за столько секунд — ждать её незачем: человек стоит и слушает тишину.
SILENT_S = 15.0
#: Сколько раз список ссылок может вести на другой список, какой длины он бывает и сколько весит кусок HLS.
LISTS, LIST_BYTES, PART_BYTES = 4, 64 * 1024, 4 * 1024 * 1024
#: Так начинается список, а не звук.
_LIST = re.compile(rb"(?:\xef\xbb\xbf)?\s*(?:\[playlist\]|#EXTM3U|https?://)", re.I)


def pipe_size(pipe, size: int) -> None:
    """Труба такого размера; ядро не дало — остаётся обычная, 64 КБ."""
    try:
        import fcntl  # noqa: PLC0415  (на ПК разработчика его нет)

        fcntl.fcntl(pipe.fileno(), 1031, size)  # F_SETPIPE_SZ
    except (ImportError, OSError):
        pass


def listed(start: bytes, base: str) -> str:
    """Первая ссылка из списка ``.pls`` или ``.m3u``. Это не список или ссылок в нём нет — пусто."""
    link = _LIST.match(start) and re.search(
        rb"^(?:\xef\xbb\xbf)?\s*(?:File\d+\s*=\s*)?((?:https?://|/)\S+)\s*$", start, re.I | re.M)
    return urljoin(base, link[1].decode("utf-8", "replace")) if link else ""


def _decoded(text: bytes) -> str:
    """Название песни: одни станции пишут его в UTF-8, русские постарше — в cp1251."""
    for code in ("utf-8", "cp1251"):
        try:
            return text.decode(code)
        except UnicodeDecodeError:
            pass
    return text.decode("latin-1")


class Titles:
    """Названия песен внутри потока: после каждых ``step`` байт звука — строка ``StreamTitle='…';``."""

    def __init__(self, step: int, hear: Callable[[str], object]) -> None:
        self._step, self._left, self._size, self._text, self._hear = step, step, 0, b"", hear

    def sound(self, data: bytes) -> bytes:
        """Тот же поток без названий."""
        out = []
        while data:
            if self._size:
                self._text, data, self._size = (
                    self._text + data[:self._size], data[self._size:], max(0, self._size - len(data)))
                if not self._size:
                    title = re.search(rb"StreamTitle='(.*?)'(?:;|$)", self._text.rstrip(b"\0"), re.S)
                    self._text, self._left = b"", self._step
                    if title:
                        self._hear(" ".join(_decoded(title[1]).split()))
            elif self._left:
                out.append(data[:self._left])
                data, self._left = data[self._left:], max(0, self._left - len(data))
            else:
                self._size, data = 16 * data[0], data[1:]
                self._left = 0 if self._size else self._step
        return b"".join(out)


class Blocks:
    """Звук от программы кусками: место в потоке и 0,1 с."""

    #: Сколько байт во всём выпуске; 0 — сервер не сказал.
    size = 0
    #: Чем кончилось: «» — доиграно, «offline» — нет сети, «gone» — файла на сервере больше нет, «format» — звука там
    #: нет или он не для нас.
    trouble = ""
    #: Что сейчас в эфире, по словам самой станции: обычно «Исполнитель - Песня».
    title = ""
    #: Скачано до конца; скачанное кончилось, а сети нет; докуда скачано — о записи, а у эфира и шума такого не бывает.
    whole, dry, loaded = False, False, 0
    #: До какого времени ждать первого звука, 0 — сколько угодно; кончился ли файл раньше места, с которого просили.
    _until, _past, _closed = 0.0, False, False

    def __init__(self, proc: "subprocess.Popen") -> None:
        self._proc, self._part = proc, b""

    def read(self, wait: float = 0.25) -> Optional[bytes]:
        """Кусок звука с местом впереди. ``None`` — ещё не готов, пусто — кончилось, и почему — в ``trouble``."""
        while len(self._part) < BLOCK:
            if not select.select([self._proc.stdout], [], [], wait)[0]:
                if not self._until or time.monotonic() < self._until:
                    return None
                self.trouble = "offline"
                self.close()
                return b""
            piece = self._proc.stdout.read(BLOCK - len(self._part))
            if not piece:
                if self._proc.wait() == 3 and not (self.trouble or self._past):
                    self.trouble = "format"
                return b""
            self._part += piece
        block, self._part, self._until = self._part, b"", 0.0
        return block

    def close(self) -> None:
        self._closed = True
        self._proc.kill()  # тот, кто сейчас читает, получит конец
        self._proc.wait()


class Stream(Blocks):
    """Один выпуск от байта ``start`` или радио (``endless``): у него ни места, ни конца. ``load`` — выпуск уже качается."""

    def __init__(self, program: str, url: str, start: int, endless: bool, log: Callable[[str], None],
                 load: Optional[Load] = None, fetch=media.fetch) -> None:
        super().__init__(subprocess.Popen([program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0))
        self.url, self.start, self.endless, self.log, self._fetch = url, start, endless, log, fetch
        self._load = None if endless else load or Load(url, start, log, fetch)
        self._at = start
        self._hls: Optional[Hls] = None
        self._until = time.monotonic() + SILENT_S if endless else 0.0
        pipe_size(self._proc.stdin, AHEAD_BYTES)
        threading.Thread(target=self._feed if endless else self._pump, daemon=True).start()

    @property
    def size(self) -> int:
        return self._load.size if self._load else 0

    @property
    def whole(self) -> bool:
        """Выпуск скачан до конца: сеть свободна для следующего."""
        return bool(self._load) and self._load.whole

    @property
    def dry(self) -> bool:
        """Скачанное кончилось, а сети нет. Появится — звук пойдёт дальше сам."""
        return bool(self._load) and self._load.dry

    @property
    def loaded(self) -> int:
        return self._load.at if self._load else 0

    def close(self) -> None:
        if self._load:
            self._load.close()
        super().close()

    def _pump(self) -> None:
        """Скачанное — программе, сколько возьмёт."""
        try:
            while not self._closed:
                data = self._load.take()
                if data == b"":
                    self.trouble, self._past = self._load.trouble, self._load.past
                    return
                self._write(data or b"")
        except BrokenPipeError:
            return  # программу сняли: выпуск сменили
        finally:
            self._shut()

    def _shut(self) -> None:
        try:
            self._proc.stdin.close()
        except OSError:
            pass

    def _feed(self) -> None:
        failures = 0
        try:
            while not self._closed:
                before = self._at
                try:
                    if self._air():
                        return
                except BrokenPipeError:
                    return  # программу сняли: станцию сменили
                except Unplayable as exc:
                    self.log(f"📻 поток: {exc}")
                    self.trouble = "format"
                    return
                except media.Barred as exc:  # и через секунду будет нельзя
                    self.log(f"📻 поток: {exc}")
                    self.trouble = "offline"
                    return
                except (media.Offline, OSError) as exc:
                    self.log(f"📻 поток: {type(exc).__name__}: {exc}")
                got = self._at - before
                failures = 0 if got > GULP else failures + 1
                if failures >= (CUT if got else FAILURES):
                    self.trouble = "offline"
                    return
                if failures > 1:  # адрес списка мог устареть: снова спросить саму станцию
                    self._hls = None
                time.sleep(0.5 * failures)
        finally:
            self._shut()

    def _write(self, data: bytes) -> None:
        while data:  # помещается не всё: ждём, пока программа не вычитает
            put = self._proc.stdin.write(data)
            self._at, data = self._at + put, data[put:]

    def _air(self) -> bool:
        """Эфир: пока идёт — переливать. ``False`` — оборвался, подключиться снова."""
        if self._hls:
            return self._hls.pour(self._write, lambda: self._closed)
        url = self.url
        for _ in range(LISTS):
            with self._fetch(url, 0, timeout=AIR_S, headers={"Icy-MetaData": "1"}) as answer:
                start = answer.read1(16384)
                if not _LIST.match(start):
                    self._listen(answer, start)
                    return False
                start += answer.read(LIST_BYTES)
                url = getattr(answer, "url", None) or url
            if is_list(start):
                self._hls = Hls(url, self._whole, self._nap)
                return self._hls.pour(self._write, lambda: self._closed, start.decode("utf-8", "replace"))
            url = listed(start, url)
            if not url:
                raise Unplayable("в списке станции нет ссылок")
        raise Unplayable("список ведёт на список")

    def _listen(self, answer, data: bytes) -> None:
        step = int(answer.headers.get("icy-metaint") or 0)
        titles = Titles(step, self._heard) if step else None
        while data and not self._closed:
            self._write(titles.sound(data) if titles else data)
            data = answer.read1(16384)

    def _heard(self, title: str) -> None:
        self.title = title

    def _whole(self, url: str) -> bytes:
        with self._fetch(url, 0, timeout=AIR_S) as answer:
            return answer.read(PART_BYTES)

    def _nap(self, seconds: float) -> None:
        """Подождать, но закрытый поток не держать."""
        while seconds > 0 and not self._closed:
            time.sleep(min(0.5, seconds))
            seconds -= 0.5

    def place(self, block: bytes) -> int:
        """Байт потока, до которого этот кусок доигрывает."""
        return self.start + int.from_bytes(block[:HEAD], "little")
