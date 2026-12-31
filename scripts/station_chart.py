"""Графики картинкой: числа по времени → PNG. Ни Pillow, ни matplotlib у колонки нет — рисует сама, строками байт.

Буквы нарисованы заранее (``assets/chart/letters.bin``, готовит ``tools/chart_letters.py``). Картинки — под телефон:
тысяча точек в ширину, четыре графика один под другим, у каждого подписаны среднее и крайние значения."""
from __future__ import annotations

import functools
import json
import math
import struct
import time
import zlib
from pathlib import Path
from typing import NamedTuple, Optional

LETTERS = "assets/chart/letters.bin"
#: Ширина картинки, поля слева и справа, высота заголовка, шапки графика, самого графика и подписей времени, точек.
WIDE, LEFT, RIGHT, HEAD, CAP, HIGH, FOOT = 1080, 92, 28, 104, 44, 200, 46
#: Подписи, заголовки графиков, название картинки — размеры букв; половина толщины линии.
SMALL, BOLD, TITLE, HALF = 21, 26, 36, 1.6
GROUND, BOARD, GRID, INK, FAINT = (16, 20, 26), (24, 29, 37), (46, 54, 66), (230, 234, 240), (140, 150, 163)
#: Точки дальше друг от друга не соединять: тут показаний не было, с.
GAP_S = 150.0
#: Графиков на картинке: картинку выше 1280 точек Telegram сожмёт, и подписей не прочесть.
PAGE = 4


class Line(NamedTuple):
    """Одна линия. ``points`` — (секунда от начала, значение) по порядку."""

    name: str
    paint: tuple
    points: list


class Panel(NamedTuple):
    """Один график: линии с общей шкалой. ``low`` и ``high`` — уже этого шкала не бывает; ``places`` — знаков после
    запятой; ``filled`` — закрасить под первой линией."""

    title: str
    lines: list
    low: Optional[float] = None
    high: Optional[float] = None
    places: int = 0
    filled: bool = False


@functools.lru_cache(maxsize=1)
def _letters(path: Path) -> tuple:
    """Опись букв и их точки."""
    data = zlib.decompress(path.read_bytes())
    size = struct.unpack("!I", data[:4])[0]
    return json.loads(data[4:4 + size]), memoryview(data)[4 + size:]


class Sheet:
    """Лист: по три байта на точку."""

    def __init__(self, base: Path, wide: int, high: int) -> None:
        self.wide, self.high, self._dots = wide, high, bytearray(bytes(GROUND) * (wide * high))
        self._book, self._shapes = _letters(base / LETTERS)

    def box(self, left: int, top: int, right: int, bottom: int, paint: tuple) -> None:
        row = bytes(paint) * (right - left)
        for line in range(top, bottom):
            at = (line * self.wide + left) * 3
            self._dots[at:at + len(row)] = row

    def dot(self, across: int, down: int, paint: tuple, share: float) -> None:
        """Подкрасить точку: ``share`` — насколько она закрыта."""
        if not (0 <= across < self.wide and 0 <= down < self.high):
            return
        at, dots = (down * self.wide + across) * 3, self._dots
        for part in range(3):
            under = dots[at + part]
            dots[at + part] = round(under + (paint[part] - under) * share)

    def post(self, across: int, top: float, bottom: float, paint: tuple) -> None:
        """Столбик в одну точку шириной; края — вполсилы, чтобы линия была гладкой."""
        first, last = math.floor(top), math.ceil(bottom)
        for down in range(max(0, first), min(self.high, last)):
            cover = min(down + 1, bottom) - max(down, top)
            if cover >= 1:
                at = (down * self.wide + across) * 3
                self._dots[at:at + 3] = bytes(paint)
            elif cover > 0:
                self.dot(across, down, paint, cover)

    def width(self, words: str, size: int) -> int:
        letters = self._book[str(size)]["letters"]
        return sum(letters.get(sign, letters["?"])[2] for sign in words)

    def text(self, across: int, top: int, words: str, size: int, paint: tuple = INK, side: str = "left") -> int:
        """Написать; ``side`` — какой стороной строка стоит на ``across``. Ответ — где кончилась."""
        font = self._book[str(size)]
        across -= {"left": 0, "right": 1, "middle": 0.5}[side] * self.width(words, size)
        across = round(across)
        for sign in words:
            place, wide, step = font["letters"].get(sign, font["letters"]["?"])
            shape = self._shapes[font["at"] + place:][:wide * font["high"]]
            for at, level in enumerate(shape):
                if level:
                    self.dot(across + at % wide, top + at // wide, paint, level / 255)
            across += step
        return across

    def png(self) -> bytes:
        def chunk(kind: bytes, body: bytes) -> bytes:
            return struct.pack("!I", len(body)) + kind + body + struct.pack("!I", zlib.crc32(kind + body))

        step = self.wide * 3
        rows = b"".join(b"\0" + self._dots[at:at + step] for at in range(0, len(self._dots), step))
        size = struct.pack("!2I5B", self.wide, self.high, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b"")


def number(value: float, places: int = 0) -> str:
    """Число, как его пишут по-русски."""
    return f"{value:.{places}f}".replace(".", ",").replace("-", "–")


def steps(low: float, high: float, most: int) -> list:
    """Круглые отметки шкалы: не больше ``most``."""
    rough = (high - low) / most
    power = 10.0 ** math.floor(math.log10(rough))
    step = next(power * nice for nice in (1, 2, 2.5, 5, 10) if power * nice >= rough)
    return [step * count for count in range(math.ceil(low / step - 1e-9), math.floor(high / step + 1e-9) + 1)]


def _scale(panel: Panel) -> tuple:
    """Низ и верх шкалы: с запасом и по круглым числам."""
    values = [value for line in panel.lines for _, value in line.points]
    low = min([*values, *([panel.low] if panel.low is not None else [])])
    high = max([*values, *([panel.high] if panel.high is not None else [])])
    if high - low < 10 ** -panel.places * 2:
        low, high = low - 10 ** -panel.places, high + 10 ** -panel.places
    room = (high - low) * 0.06
    return low if low == panel.low else low - room, high if high == panel.high else high + room


def _columns(points: list, where, level) -> dict:
    """Линия по столбцам: где в каждом её верх и низ."""
    spans: dict = {}

    def mark(across: int, down: float) -> None:
        top, bottom = spans.get(across, (down, down))
        spans[across] = min(top, down), max(bottom, down)

    before = None
    for moment, value in points:
        across, down = where(moment), level(value)
        if before and moment - before[0] <= GAP_S:
            _, left, was = before
            for column in range(math.ceil(left - 0.5), math.floor(across + 0.5) + 1):
                for edge in (column - 0.5, column + 0.5):
                    share = (min(max(edge, left), across) - left) / (across - left) if across > left else 1.0
                    mark(column, was + (down - was) * share)
        else:
            mark(round(across), down)
        before = moment, across, down
    return spans


def _clock_marks(began: float, seconds: float) -> list:
    """Где на шкале времени подписи: через круглое число минут."""
    every = next((step for step in (15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200) if seconds / step <= 7), 14400)
    shift = time.localtime(began).tm_gmtoff
    first = math.ceil((began + shift) / every) * every - shift
    form = "%H:%M:%S" if every < 60 else "%H:%M"
    return [(moment - began, time.strftime(form, time.localtime(moment)))
            for moment in range(int(first), int(began + seconds) + 1, every)]


def charts(base: Path, title: str, note: str, panels: list, began: float, seconds: float) -> list:
    """Графики один под другим, картинками по :data:`PAGE`. ``began`` — когда начали, ``seconds`` — сколько длилось;
    ``note`` — строка под названием. График без единой точки пропускается."""
    panels = [panel._replace(lines=[line for line in panel.lines if line.points]) for panel in panels]
    panels = [panel for panel in panels if panel.lines]
    marks, shots = _clock_marks(began, seconds), []
    for start in range(0, len(panels), PAGE):
        page = panels[start:start + PAGE]
        sheet = Sheet(base, WIDE, HEAD + len(page) * (CAP + HIGH + FOOT) + 16)
        sheet.text(LEFT - 64, 18, title, TITLE)
        sheet.text(LEFT - 64, 62, note, SMALL, FAINT)
        for place, panel in enumerate(page):
            _panel(sheet, panel, HEAD + place * (CAP + HIGH + FOOT), marks, seconds)
        shots.append(sheet.png())
    return shots


def _panel(sheet: Sheet, panel: Panel, top: int, marks: list, seconds: float) -> None:
    low, high = _scale(panel)
    left, right, roof, floor = LEFT, WIDE - RIGHT, top + CAP, top + CAP + HIGH
    span = max(seconds, 1.0)

    def where(moment: float) -> float:
        return left + min(max(moment / span, 0.0), 1.0) * (right - left - 1)

    def level(value: float) -> float:
        return floor - 1 - (value - low) / (high - low) * (HIGH - 1)

    sheet.box(left, roof, right, floor, BOARD)
    for value in steps(low, high, 4):
        down = round(level(value))
        if roof <= down < floor:
            sheet.box(left, down, right, down + 1, GRID)
            said = number(value, 0 if value == int(value) else 1)
            sheet.text(left - 12, max(roof - 2, down - 13), said, SMALL, FAINT, "right")
    for moment, said in marks:
        across = round(where(moment))
        sheet.box(across, roof, across + 1, floor, GRID)
        half = sheet.width(said, SMALL) // 2
        sheet.text(min(max(across, left + half - 40), right - half + 20), floor + 6, said, SMALL, FAINT, "middle")
    for place, line in reversed(list(enumerate(panel.lines))):
        spans = _columns(line.points, where, level)
        if panel.filled and not place:
            shade = tuple(round(under + (over - under) * 0.28) for under, over in zip(BOARD, line.paint))
            for across, (peak, _) in spans.items():
                sheet.post(across, min(peak, floor - 1), floor - 1, shade)
        for across, (peak, dip) in spans.items():
            sheet.post(across, max(roof, peak - HALF), min(floor, dip + HALF), line.paint)
    end = sheet.text(LEFT - 64, top + 6, panel.title, BOLD)
    for line in panel.lines:
        values = [value for _, value in line.points]
        told = f"от {number(min(values), panel.places)} до {number(max(values), panel.places)}"
        if len(panel.lines) == 1:
            told += f", в среднем {number(sum(values) / len(values), panel.places)}"
        sheet.box(end + 26, top + 18, end + 46, top + 26, line.paint)
        end = sheet.text(end + 54, top + 9, f"{line.name} {told}".strip(), SMALL, FAINT)
