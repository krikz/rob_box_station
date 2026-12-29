"""JPEG без Pillow: у колонки его нет, а художник (:mod:`station_artist`) другого не присылает.

Точки нужны вчетверо крупнее, чем в файле, поэтому от каждого квадрата 8×8 берём не 64 частоты, а четыре самые низкие:
выходит квадрат 2×2. Понимает обычный JPEG; постепенный — нет. Рисунок 512×512 колонка читает за секунду."""

from __future__ import annotations

from array import array
from functools import lru_cache
from typing import Iterator, NamedTuple

#: Во сколько раз картинка меньше файла и сколько точек на стороне квадрата остаётся.
SHRINK, _SIDE = 4, 2
#: Вес частот в точке квадрата 2×2 — средней, соседней с ней и косой, — в долях ``1 << _FINE``.
_FINE = 12
_EVEN, _SLOPE, _CROSS = (round(weight * (1 << _FINE)) for weight in (0.125, 0.113266, 0.102634))
#: Яркость в пределах 0–255: считается она и в минус триста, и в шестьсот.
_ROOM = 1024
_SHADE = bytes(min(255, max(0, value - _ROOM + 128)) for value in range(2 * _ROOM))
#: Частоты по порядку файла: нужные — до пятой, всего — столько.
_NEEDED, _ALL = 5, 64


class JpegError(ValueError):
    """Не прочитать: не JPEG, постепенный или обрывается."""


class Raster(NamedTuple):
    """Картинка: ширина, высота и точки R, G, B подряд."""

    wide: int
    high: int
    dots: bytes


class _Part(NamedTuple):
    """Яркость или один из двух цветов: сколько в шаге квадратов по ширине и по высоте, делители частот, коды яркости
    и частот, сколько от каждого кода пропустить, ширина и сами точки."""

    wide: int
    high: int
    quant: list
    light: array
    waves: array
    skips: array
    row: int
    dots: bytearray


@lru_cache(maxsize=8)
def _codes(table: bytes, skip: bool) -> array:
    """Шестнадцать бит вперёд → ``длина кода << 8 | символ``. ``skip`` — сразу «сколько бит << 8 | на сколько частот
    вперёд»: ноль — квадрат кончился, 0xF0 — шестнадцать нулей."""
    found, place = array("H"), 16
    for length, count in enumerate(table[:16], 1):
        for symbol in table[place:place + count]:
            entry = length << 8 | symbol
            if skip:
                entry = length + (symbol & 15) << 8 | ((symbol >> 4) + 1 if symbol & 15 or symbol else _ALL)
            found.extend(array("H", [entry]) * (1 << 16 - length))
        place += count
    found.extend(array("H", [_ALL]) * ((1 << 16) - len(found)))
    return found


def _split(body: bytes, size) -> Iterator[tuple]:
    """Таблицы, которые лежат в куске подряд: номер и сама таблица. ``size`` — сколько в ней байтов."""
    while body:
        end = 1 + size(body)
        yield body[0], body[1:end]
        body = body[end:]


def _quant(table: bytes) -> list:
    """Делители первых частот."""
    wide = len(table) // _ALL
    return [int.from_bytes(table[wide * place:wide * (place + 1)], "big") for place in range(_NEEDED)]


def quarter(data: bytes) -> Raster:
    """Картинка вчетверо меньше, чем в файле."""
    quants, codes, frame, restart, at = {}, {}, b"", 0, 2
    if data[:2] != b"\xff\xd8":
        raise JpegError("это не JPEG")
    while at + 4 <= len(data):
        kind, end = data[at + 1], at + 2 + int.from_bytes(data[at + 2:at + 4], "big")
        body, at = data[at + 4:end], end
        if kind == 0xDB:
            quants.update((number & 15, _quant(table))
                          for number, table in _split(body, lambda rest: _ALL * (1 + (rest[0] >> 4))))
        elif kind == 0xC4:
            codes.update(_split(body, lambda rest: 16 + sum(rest[1:17])))
        elif kind == 0xDD:
            restart = int.from_bytes(body, "big")
        elif kind in (0xC0, 0xC1):
            frame = body
        elif kind == 0xC2:
            raise JpegError("постепенный JPEG")
        elif kind == 0xDA:
            return _picture(frame, body, quants, codes, _pieces(data[at:], restart))
    raise JpegError("в файле нет рисунка")


def _pieces(coded: bytes, restart: int) -> tuple:
    """Через сколько шагов счёт начинается заново и сжатые точки без служебных байтов, кусками от метки до метки."""
    if not restart:
        return 0, iter([coded.replace(b"\xff\x00", b"\xff")])
    found, start, place = [], 0, 0
    while 0 <= (place := coded.find(b"\xff", place)) < len(coded) - 1:
        if 0xD0 <= coded[place + 1] <= 0xD7:
            found.append(coded[start:place])
            start = place + 2
        place += 2
    return restart, iter([piece.replace(b"\xff\x00", b"\xff") for piece in (*found, coded[start:])])


def _picture(frame: bytes, scan: bytes, quants: dict, codes: dict, pieces: tuple) -> Raster:
    if len(frame) < 6 or frame[0] != 8:
        raise JpegError("в файле нет размеров")
    high, wide = int.from_bytes(frame[1:3], "big"), int.from_bytes(frame[3:5], "big")
    kinds = [frame[6 + 3 * place:9 + 3 * place] for place in range(frame[5])]
    most_wide, most_high = max(kind[1] >> 4 for kind in kinds), max(kind[1] & 15 for kind in kinds)
    across, down = -(-wide // (8 * most_wide)), -(-high // (8 * most_high))
    used = {scan[1 + 2 * place]: scan[2 + 2 * place] for place in range(scan[0])}
    try:
        parts = []
        for name, share, quant in kinds:
            row, waves = _SIDE * across * (share >> 4), codes[16 | used[name] & 15]
            parts.append(_Part(share >> 4, share & 15, quants[quant], _codes(codes[used[name] >> 4], False),
                               _codes(waves, False), _codes(waves, True), row,
                               bytearray(row * _SIDE * down * (share & 15))))
        _decode(parts, pieces, across, down)
    except (KeyError, IndexError):
        raise JpegError("файл испорчен") from None
    wide, high = wide // SHRINK, high // SHRINK
    return Raster(wide, high, _coloured(parts, wide, high, most_wide, most_high))


def _decode(parts: list, pieces: tuple, across: int, down: int) -> None:
    """Разложить квадраты по местам. Одной длинной петлёй: вызов функции на каждый — это ещё секунда на колонке."""
    restart, coded = pieces
    words, at, before = array("I"), 0, []
    for step in range(across * down):
        if step == 0 or restart and step % restart == 0:
            # По три байта с каждого места: сколько бы бит ни понадобилось, они в одном числе
            piece = next(coded) + bytes(4)
            words = array("I", (one << 16 | two << 8 | three for one, two, three in zip(piece, piece[1:], piece[2:])))
            at, before = 0, [0] * len(parts)
        for number, (wide, high, quant, light, waves, skips, row, dots) in enumerate(parts):
            for square in range(wide * high):
                code = light[words[at >> 3] >> 8 - (at & 7) & 0xFFFF]
                at += code >> 8
                if size := code & 15:
                    value = words[at >> 3] >> 24 - (at & 7) - size & (1 << size) - 1
                    before[number] += value if value >> size - 1 else value - (1 << size) + 1
                    at += size
                low, place = [0] * _NEEDED, 1
                while place < _NEEDED:
                    code = waves[words[at >> 3] >> 8 - (at & 7) & 0xFFFF]
                    at += code >> 8
                    if size := code & 15:
                        place += code >> 4 & 15
                        if place < _NEEDED:
                            value = words[at >> 3] >> 24 - (at & 7) - size & (1 << size) - 1
                            low[place] = value if value >> size - 1 else value - (1 << size) + 1
                        at += size
                        place += 1
                    else:
                        place += 16 if code & 0xF0 else _ALL
                while place < _ALL:
                    skip = skips[words[at >> 3] >> 8 - (at & 7) & 0xFFFF]
                    at += skip >> 8
                    place += skip & 0xFF
                corner = _SIDE * ((step // across * high + square // wide) * row + step % across * wide + square % wide)
                even = before[number] * quant[0] * _EVEN + (_ROOM << _FINE)
                side, tilt, cross = low[1] * quant[1] * _SLOPE, low[2] * quant[2] * _SLOPE, low[4] * quant[4] * _CROSS
                dots[corner] = _SHADE[even + side + tilt + cross >> _FINE]
                dots[corner + 1] = _SHADE[even - side + tilt - cross >> _FINE]
                dots[corner + row] = _SHADE[even + side - tilt - cross >> _FINE]
                dots[corner + row + 1] = _SHADE[even - side - tilt + cross >> _FINE]


def _coloured(parts: list, wide: int, high: int, most_wide: int, most_high: int) -> bytes:
    """Яркость и два цвета → красный, зелёный, синий. У чёрно-белой цветов нет."""
    found = bytearray()
    for y in range(high):
        lines = []
        for part in parts:
            start = y * part.high // most_high * part.row
            line = part.dots[start:start + part.row]
            lines.append(line if part.wide == most_wide else [line[x * part.wide // most_wide] for x in range(wide)])
        for light, blue, red in zip(lines[0][:wide], *(lines[1:] or [[128] * wide] * 2)):
            light, blue, red = light + _ROOM - 128, blue - 128, red - 128
            found += bytes((_SHADE[light + (359 * red >> 8)], _SHADE[light - (88 * blue + 183 * red >> 8)],
                            _SHADE[light + (454 * blue >> 8)]))
    return bytes(found)
