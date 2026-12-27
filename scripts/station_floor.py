"""План дома глазами пылесоса: файл карты → комнаты, стены, база и картинка для страницы.

Карту пылесос отдаёт только в облако (:meth:`station_xiaomi.Account.plan`), по домашней сети молчит. Она из
квадратиков по ``cell`` миллиметров. Ноль — у базы, x и y в миллиметрах, y растёт вверх.

Файл: base64 (с ``_`` и ``-``), внутри zlib. Дальше шапка в 27 байт, по байту на квадратик снизу вверх и JSON. В JSON
под именем ``rism`` лежит такой же файл — сохранённый план, где пол уже поделён на комнаты. Формат — по открытым
разборам: https://github.com/PiotrMachowski/Python-package-vacuum-map-parser-dreame и
https://github.com/Tasshack/dreame-vacuum."""

from __future__ import annotations

import base64
import json
import struct
import zlib
from typing import NamedTuple, Optional

HEAD = struct.Struct("<HHBhhhhhhhHHhh")
#: Целый план; бывают ещё кадры-поправки к нему.
_WHOLE = 73
#: Что в квадратике, кроме номера комнаты.
OUT, FREE, WALL = 0, 254, 255
#: Больше этого план не бывает: файл — чужой или битый.
_MOST = 4_000_000
#: Цвета на картинке: пусто (прозрачно), стены, пол без комнаты и комнаты по кругу — соседние номера непохожи.
_PLAIN = {OUT: (255, 255, 255), WALL: (118, 112, 108), FREE: (214, 218, 224)}
_ROOMS = ((174, 214, 241), (250, 215, 160), (171, 235, 198), (245, 183, 177), (210, 180, 222), (249, 231, 159),
          (163, 228, 215), (237, 187, 153), (174, 182, 191), (169, 204, 227))


class Floor(NamedTuple):
    """План. ``left`` и ``bottom`` — где его нижний левый угол; ``names`` — как комнаты назвали в приложении."""

    cell: int
    width: int
    height: int
    left: int
    bottom: int
    cells: bytes
    dock: tuple = (0, 0)
    names: dict = {}

    def at(self, x: float, y: float) -> int:
        """Что в этой точке: номер комнаты, :data:`FREE`, :data:`WALL` или :data:`OUT`."""
        column, row = int((x - self.left) // self.cell), int((y - self.bottom) // self.cell)
        inside = 0 <= column < self.width and 0 <= row < self.height
        return self.cells[row * self.width + column] if inside else OUT

    def rooms(self) -> dict:
        """Комнаты: номер → точка внутри, где писать имя."""
        spots: dict = {}
        for place, what in enumerate(self.cells):
            if what not in (OUT, FREE, WALL):
                spots.setdefault(what, []).append(place)
        return {number: self._middle(places) for number, places in sorted(spots.items())}

    def _middle(self, places: list) -> tuple:
        """Квадратик комнаты, ближайший к её середине: у комнаты углом середина бывает и за стеной."""
        points = [(place % self.width, place // self.width) for place in places]
        x, y = (sum(axis) / len(points) for axis in zip(*points))
        column, row = min(points, key=lambda point: (point[0] - x) ** 2 + (point[1] - y) ** 2)
        return self.left + round((column + 0.5) * self.cell), self.bottom + round((row + 0.5) * self.cell)

    def cropped(self, margin: int = 2) -> "Floor":
        """Без пустых полей: от плана в сто метров на телефоне был бы виден пятачок."""
        rows = [self.cells[at:at + self.width] for at in range(0, len(self.cells), self.width)]
        lines = [number for number, row in enumerate(rows) if any(row)]
        if not lines:
            raise ValueError("план пустой")
        first = min(len(row) - len(row.lstrip(b"\0")) for row in rows)
        last = max(len(row.rstrip(b"\0")) for row in rows)
        low, high = max(0, lines[0] - margin), min(self.height, lines[-1] + 1 + margin)
        first, last = max(0, first - margin), min(self.width, last + margin)
        return self._replace(width=last - first, height=high - low, left=self.left + first * self.cell,
                             bottom=self.bottom + low * self.cell,
                             cells=b"".join(row[first:last] for row in rows[low:high]))

    def picture(self) -> bytes:
        """PNG, точка на квадратик: растянет его страница."""
        table = {number: _ROOMS[number % len(_ROOMS)] for number in range(256)} | _PLAIN
        rows = [b"\0" + self.cells[at:at + self.width] for at in range(0, len(self.cells), self.width)]
        parts = ((b"IHDR", struct.pack(">IIBBBBB", self.width, self.height, 8, 3, 0, 0, 0)),
                 (b"PLTE", b"".join(bytes(table[number]) for number in range(256))), (b"tRNS", b"\0"),
                 (b"IDAT", zlib.compress(b"".join(reversed(rows)), 9)), (b"IEND", b""))
        return b"\x89PNG\r\n\x1a\n" + b"".join(struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data)) for kind, data in parts)

    # ---------------------------------------------------------------- на диск и обратно

    def packed(self) -> dict:
        return {**self._asdict(), "cells": base64.b64encode(zlib.compress(self.cells, 9)).decode("ascii"),
                "names": {str(number): name for number, name in self.names.items()}}


def unpacked(book: dict) -> Floor:
    """:meth:`Floor.packed` обратно. Чего-то не хватает — ``ValueError`` или ``KeyError``."""
    return Floor(**{**book, "cells": zlib.decompress(base64.b64decode(book["cells"])), "dock": tuple(book["dock"]),
                    "names": {int(number): name for number, name in book["names"].items()}})


# ------------------------------------------------------------------ файл из облака


def read(data: bytes) -> Floor:
    """Разобрать файл карты. Не тот файл — ``ValueError``: чем именно."""
    floor, more = _one(data)
    saved = more.get("rism")
    if saved:
        inner, inner_more = _one(saved.encode("ascii"), saved=True)
        if any(cell not in (OUT, FREE, WALL) for cell in inner.cells):
            return inner._replace(dock=inner.dock if any(inner.dock) else floor.dock,
                                  names=_names(inner_more) or _names(more))
    return floor._replace(names=_names(more))


def _one(data: bytes, saved: bool = False) -> tuple:
    try:
        raw = zlib.decompress(base64.b64decode(data.translate(bytes.maketrans(b"_-", b"/+"))))
    except (ValueError, zlib.error) as exc:
        raise ValueError(f"карта не распаковалась: {exc}") from exc
    if len(raw) < HEAD.size:
        raise ValueError(f"карта в {len(raw)} байт")
    _map, _frame, kind, _x, _y, _angle, dock_x, dock_y, _turn, cell, width, height, left, bottom = HEAD.unpack_from(raw)
    size = width * height
    if kind != _WHOLE or not cell or not 0 < size <= min(_MOST, len(raw) - HEAD.size):
        raise ValueError(f"карта вида {kind}, {width} на {height} по {cell} мм")
    try:
        more = json.loads(raw[HEAD.size + size:] or b"{}")
    except ValueError:
        more = None
    if not isinstance(more, dict):
        raise ValueError("к карте приложен не JSON")
    table = _SAVED if saved else _ROOMED if more.get("fsm") == 1 else _FRAME
    cells = raw[HEAD.size:HEAD.size + size].translate(table)
    return Floor(cell, width, height, left, bottom, cells, (dock_x, dock_y)), more


def _table(means) -> bytes:
    return bytes(means(value) for value in range(256))


def _low_bits(value: int) -> int:
    """Два младших бита квадратика: 1 и 3 — пол, 2 — стена."""
    return {0: OUT, 2: WALL}.get(value & 3, FREE)


#: Байт файла → что в квадратике. В сохранённом плане — номер комнаты и отдельный бит стены; в текущем — только пол и
#: стены, а если он поделён на комнаты (``fsm``), номер — в шести старших битах.
_SAVED = _table(lambda value: WALL if value & 0x80 else value & 0x3F)
_FRAME = _table(_low_bits)
_ROOMED = _table(lambda value: {0: _low_bits(value), 63: WALL, 62: FREE, 61: OUT}.get(value >> 2, value >> 2))


def _names(more: dict) -> dict:
    """Имена комнат из приложения: ``seg_inf`` — номер → {имя в base64}."""
    found = {}
    for number, about in (more.get("seg_inf") or {}).items():
        try:
            name = base64.b64decode(about.get("name") or "").decode("utf-8").strip()
        except (AttributeError, ValueError):
            continue
        if name and str(number).isdigit():
            found[int(number)] = name
    return found


def room_of(floor: Optional[Floor], x: float, y: float) -> int:
    """Номер комнаты в точке; мимо комнат — 0."""
    what = floor.at(x, y) if floor else OUT
    return what if what not in (OUT, FREE, WALL) else 0
