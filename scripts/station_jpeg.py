"""JPEG без Pillow: у колонки его нет, а художник (:mod:`station_artist`) другого не присылает.

Точки нужны вчетверо крупнее, чем в файле, поэтому от каждого квадрата 8×8 берём не 64 частоты, а четыре самые низкие:
выходит квадрат 2×2. Рисунок 512×512 колонка читает за секунду.

Снимок из чата бывает и постепенным: сначала вся картинка грубо, потом проход за проходом точнее. Из него берём проходы, где
нужные частоты появились впервые, а уточнения пропускаем: на четверти их не видно."""

from __future__ import annotations

import re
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
#: Конец сжатых точек — метка. Ноль после 0xFF — это сам байт 0xFF, а 0xD0–0xD7 — место, где счёт начинается заново.
_END = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]|\Z")


class JpegError(ValueError):
    """Не прочитать: не JPEG или обрывается."""


class Raster(NamedTuple):
    """Картинка: ширина, высота и точки R, G, B подряд."""

    wide: int
    high: int
    dots: bytes


class _Part(NamedTuple):
    """Яркость или один из двух цветов: сколько в шаге квадратов по ширине и по высоте, какая таблица делителей, сколько
    квадратов по ширине и по высоте занимает картинка, сколько их в ряду всего и первые частоты каждого, подряд."""

    wide: int
    high: int
    quant: int
    across: int
    down: int
    row: int
    low: list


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
    quants, codes, frame, parts, restart, at = {}, {}, b"", {}, 0, 2
    if data[:2] != b"\xff\xd8":
        raise JpegError("это не JPEG")
    while at + 4 <= len(data) and data[at + 1] != 0xD9:
        kind, end = data[at + 1], at + 2 + int.from_bytes(data[at + 2:at + 4], "big")
        body, at = data[at + 4:end], end
        if kind == 0xDB:
            quants.update((number & 15, _quant(table))
                          for number, table in _split(body, lambda rest: _ALL * (1 + (rest[0] >> 4))))
        elif kind == 0xC4:
            codes.update(_split(body, lambda rest: 16 + sum(rest[1:17])))
        elif kind == 0xDD:
            restart = int.from_bytes(body, "big")
        elif kind in (0xC0, 0xC1, 0xC2):
            frame, parts = body, {}
        elif kind == 0xDA:
            parts, at = parts or _parts(frame), _END.search(data, at).start()
            if body[-3] < _NEEDED and not body[-1] >> 4:
                _layer(parts, body, codes, _pieces(data[end:at], restart))
    if not parts:
        raise JpegError("в файле нет рисунка")
    return _picture(frame, list(parts.values()), quants)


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


def _parts(frame: bytes) -> dict:
    """Номер в файле → яркость или цвет, пока без частот."""
    if len(frame) < 6 or frame[0] != 8:
        raise JpegError("в файле нет размеров")
    high, wide = int.from_bytes(frame[1:3], "big"), int.from_bytes(frame[3:5], "big")
    kinds = [frame[6 + 3 * place:9 + 3 * place] for place in range(frame[5])]
    step_wide, step_high = 8 * max(kind[1] >> 4 for kind in kinds), 8 * max(kind[1] & 15 for kind in kinds)
    found = {}
    for name, share, quant in kinds:
        one, other = share >> 4, share & 15
        row, rows = -(-wide // step_wide) * one, -(-high // step_high) * other
        found[name] = _Part(one, other, quant, -(-wide * one // step_wide), -(-high * other // step_high), row,
                            [0] * (_NEEDED * row * rows))
    return found


def _layer(parts: dict, scan: bytes, codes: dict, pieces: tuple) -> None:
    """Один проход: частоты с ``first`` по ``last``, в ``rough`` раз грубее. У обычного JPEG он один, и в нём всё."""
    first, last, rough = scan[-3], scan[-2], 1 << (scan[-1] & 15)
    try:
        used = [(parts[name], _codes(b"" if first else codes[tables >> 4], False),
                 *(_codes(codes[16 | tables & 15] if last else b"", skip) for skip in (False, True)))
                for name, tables in zip(scan[1:-3:2], scan[2:-3:2])]
        _decode(used, first, last, rough, pieces)
    except (KeyError, IndexError):
        raise JpegError("файл испорчен") from None


def _decode(used: list, first: int, last: int, rough: int, pieces: tuple) -> None:
    """Разложить частоты по квадратам. Одной длинной петлёй: вызов функции на каждый — это ещё секунда на колонке."""
    (restart, coded), (part, *_) = pieces, used[0]
    alone = len(used) == 1  # идёт один — шаг в один квадрат, и добавленных до целого шага в файле нет
    across, steps = (part.across, part.across * part.down) if alone else (
        part.row // part.wide, len(part.low) // (_NEEDED * part.wide * part.high))
    squares = [(number, *tables, part.low, part.row, *((1, 1) if alone else (part.wide, part.high)))
               for number, (part, *tables) in enumerate(used)]
    near = last if first else min(last, _NEEDED - 1)
    words, at, before, run = array("I"), 0, [], 0
    for step in range(steps):
        if step == 0 or restart and step % restart == 0:
            # По три байта с каждого места: сколько бы бит ни понадобилось, они в одном числе
            piece = next(coded) + bytes(4)
            words = array("I", (one << 16 | two << 8 | three for one, two, three in zip(piece, piece[1:], piece[2:])))
            at, before, run = 0, [0] * len(used), 0
        for number, light, waves, skips, low, row, wide, high in squares:
            for square in range(wide * high):
                if run:
                    run -= 1
                    continue
                spot = _NEEDED * ((step // across * high + square // wide) * row + step % across * wide + square % wide)
                place = first
                if not first:
                    code = light[words[at >> 3] >> 8 - (at & 7) & 0xFFFF]
                    at += code >> 8
                    if size := code & 15:
                        value = words[at >> 3] >> 24 - (at & 7) - size & (1 << size) - 1
                        before[number] += value if value >> size - 1 else value - (1 << size) + 1
                        at += size
                    low[spot] = before[number] * rough
                    place = 1
                while place <= near:
                    code = waves[words[at >> 3] >> 8 - (at & 7) & 0xFFFF]
                    at += code >> 8
                    ahead = code >> 4 & 15
                    if size := code & 15:
                        place += ahead
                        if place < _NEEDED:
                            value = words[at >> 3] >> 24 - (at & 7) - size & (1 << size) - 1
                            low[spot + place] = (value if value >> size - 1 else value - (1 << size) + 1) * rough
                        at += size
                        place += 1
                    elif ahead == 15:
                        place += 16
                    else:  # квадрат кончился, а в постепенном — и столько-то следующих
                        run = (1 << ahead) - 1 + (words[at >> 3] >> 24 - (at & 7) - ahead & (1 << ahead) - 1)
                        at += ahead
                        place = _ALL
                while place <= last:
                    skip = skips[words[at >> 3] >> 8 - (at & 7) & 0xFFFF]
                    at += skip >> 8
                    place += skip & 0xFF


def _picture(frame: bytes, parts: list, quants: dict) -> Raster:
    """Частоты → картинка: яркость и два цвета → красный, зелёный, синий. У чёрно-белой цветов нет."""
    wide, high = int.from_bytes(frame[3:5], "big") // SHRINK, int.from_bytes(frame[1:3], "big") // SHRINK
    most_wide, most_high = max(part.wide for part in parts), max(part.high for part in parts)
    planes, found = [_rows(part, quants.get(part.quant, [])) for part in parts], bytearray()
    for y in range(high):
        lines = []
        for part, rows in zip(parts, planes):
            line = rows[y * part.high // most_high]
            lines.append(line if part.wide == most_wide else [line[x * part.wide // most_wide] for x in range(wide)])
        for light, blue, red in zip(lines[0][:wide], *(lines[1:] or [[128] * wide] * 2)):
            light, blue, red = light + _ROOM - 128, blue - 128, red - 128
            found += bytes((_SHADE[light + (359 * red >> 8)], _SHADE[light - (88 * blue + 183 * red >> 8)],
                            _SHADE[light + (454 * blue >> 8)]))
    return Raster(wide, high, bytes(found))


def _rows(part: _Part, quant: list) -> list:
    """Частоты → ряды точек: от каждого квадрата — два на два."""
    weights = [divider * weight for divider, weight in zip(quant, (_EVEN, _SLOPE, _SLOPE, 0, _CROSS))]
    rows, size = [], _NEEDED * part.row
    for start in range(0, len(part.low), size):
        low, upper, lower = part.low[start:start + size], bytearray(), bytearray()
        for even, side, tilt, cross in zip(*(
                [value * weights[place] for value in low[place::_NEEDED]] for place in (0, 1, 2, 4))):
            even += _ROOM << _FINE
            upper += bytes((_SHADE[even + side + tilt + cross >> _FINE], _SHADE[even - side + tilt - cross >> _FINE]))
            lower += bytes((_SHADE[even + side - tilt - cross >> _FINE], _SHADE[even - side - tilt + cross >> _FINE]))
        rows += [upper, lower]
    return rows
