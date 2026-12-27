"""HLS: эфир кусками по нескольку секунд. Список кусков сервер всё время дописывает, а колонка берёт новые по порядку и
отдаёт подряд — дальше это обычный поток. Так вещают BBC, NHK, «Голос Кореи» и ещё четверть радио мира."""
from __future__ import annotations

import re
from typing import Callable, NamedTuple, Optional
from urllib.parse import urljoin

#: Со стольких последних кусков начинаем: меньше — эфир заминается, больше — отстаём от него.
EDGE = 3
#: Качества выше этого не берём: динамику хватает, а сеть домашняя. Бит в секунду.
RATE_MAX = 200_000
#: Столько секунд нет ни одного нового куска — эфир встал.
STALE_S = 25.0
_ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


class Unplayable(Exception):
    """Эфир есть, но не для нас: зашифрован или не разобрать."""


class Part(NamedTuple):
    """Кусок: номер, адрес и адрес заголовка, без которого его не разобрать (``""`` — не нужен)."""

    number: int
    url: str
    head: str


def is_list(start: bytes) -> bool:
    """Ответ сервера — список HLS, а не звук."""
    return start.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"#EXTM3U") and b"#EXT-X-" in start


def _attributes(line: str) -> dict:
    return {name: value.strip('"') for name, value in _ATTRIBUTE.findall(line.partition(":")[2])}


def chosen(text: str, base: str) -> str:
    """Из списка вариантов — тот, что слушать: без картинки и не тяжелее :data:`RATE_MAX`. Пусто — это сами куски."""
    lines, found = [line.strip() for line in text.splitlines()], []
    for number, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            about = _attributes(line)
            link = next((next_line for next_line in lines[number + 1:] if next_line and next_line[0] != "#"), "")
            rate = int(about.get("BANDWIDTH") or 0)
            if link:
                found.append((("RESOLUTION" in about), rate > RATE_MAX, rate if rate > RATE_MAX else -rate, link))
        elif line.startswith("#EXT-X-MEDIA:"):
            about = _attributes(line)
            if about.get("TYPE") == "AUDIO" and about.get("URI"):  # звук отдельно от картинки
                found.append((False, True, 0, about["URI"]))
    return urljoin(base, min(found)[-1]) if found else ""


def parts(text: str, base: str) -> tuple:
    """Куски, конец ли это и сколько секунд длится самый длинный."""
    number, head, found, over, longest = 0, "", [], False, 6.0
    for line in map(str.strip, text.splitlines()):
        if line.startswith("#EXT-X-MEDIA-SEQUENCE"):
            number = int(line.partition(":")[2] or 0)
        elif line.startswith("#EXT-X-TARGETDURATION"):
            longest = float(line.partition(":")[2] or longest)
        elif line.startswith("#EXT-X-MAP"):
            head = urljoin(base, _attributes(line).get("URI", ""))
        elif line.startswith("#EXT-X-KEY") and _attributes(line).get("METHOD", "NONE") != "NONE":
            raise Unplayable("эфир зашифрован")
        elif line.startswith("#EXT-X-ENDLIST"):
            over = True
        elif line and line[0] != "#":
            found.append(Part(number, urljoin(base, line), head))
            number += 1
    return found, over, longest


class Hls:
    """Эфир по адресу списка. Связь оборвалась — следующий :meth:`pour` пойдёт с того же куска."""

    def __init__(self, url: str, read: Callable[[str], bytes], nap: Callable[[float], object]) -> None:
        """``read`` — скачать целиком, ``nap`` — подождать столько секунд."""
        self.url, self._read, self._nap = url, read, nap
        self._last: Optional[int] = None
        self._head = ""

    def pour(self, write: Callable[[bytes], object], closed: Callable[[], bool], text: str = "") -> bool:
        """Отдавать куски в ``write``, пока эфир идёт. ``text`` — список, если он уже скачан. ``True`` — передача
        кончилась. Эфир встал — ``TimeoutError``."""
        idle, text = 0.0, text or self._list()
        inner = chosen(text, self.url)
        if inner:
            self.url, text = inner, ""
        while not closed():
            found, over, longest = parts(text or self._list(), self.url)
            for part in self._fresh(found, over):
                if closed():
                    return False
                if part.head != self._head:
                    self._head = part.head
                    if part.head:
                        write(self._read(part.head))
                write(self._read(part.url))
                self._last, idle = part.number, 0.0
            if over:
                return True
            if idle > STALE_S:
                raise TimeoutError("новых кусков нет")
            self._nap(longest / 2)
            idle, text = idle + longest / 2, ""
        return False

    def _list(self) -> str:
        return self._read(self.url).decode("utf-8", "replace")

    def _fresh(self, found: list, over: bool) -> list:
        """Ещё не слышанные куски. Нумерация пошла заново или мы отстали — снова с последних."""
        numbers = [part.number for part in found]
        if self._last is None or numbers and not numbers[0] <= self._last + 1 <= numbers[-1] + 1:
            return found if over and self._last is None else found[-EDGE:]
        return [part for part in found if part.number > self._last]
