"""Рисунок → фигурка лампы: точки в четырёх размерах, как у готовых (``tools/lamp_pixels.py``).

Клетка берёт цвет, которого в ней больше всего. Редким краскам — фора: глаз и клюв меньше клетки, а без них рисунка не
узнать. Сетку двигаем, пока края рисунка не лягут на её линии. В крупных рисунках у каждой точки своя краска — средняя
по клетке, без фона: так видно свет и тень, и предмет из пятна становится круглым (31.12: статую мальчика не узнать).

На рисунок у колонки уходит две секунды, поэтому :mod:`station_artist` запускает модуль отдельной программой: на входе
рисунки JPEG в base64, списком JSON, на выходе — их строки в наборе фигурок. Настенной рамке фигурка мелка: ей — вся
картина (:func:`wall`)."""

from __future__ import annotations

import base64
import json
import math
import sys
import zlib
from collections import Counter
from itertools import compress
from operator import ne
from typing import NamedTuple, Optional

from station_jpeg import JpegError, Raster, quarter

#: Во сколько точек рисунок, в высоту и в ширину: крошка в сценку, двое рядом, один на своём месте, один во всю лампу.
#: Голова крупно стоит на срезе шеи, и чёрной каймы сверху ей не нужно: ей — все шестнадцать рядов.
SIZES = ((6, 7), (9, 10), (11, 12), (14, 14))
_HEADS = (*SIZES, (16, 14))
#: Фон: чёрный не ярче первого, у бесцветного насыщенность меньше второго, у цветного оттенок отличается не больше чем
#: на столько градусов, а в тени — на столько.
_BLACK, _PLAIN, _HUE, _SHADOW = 40, 25, 15, 30
#: Кусок меньше этой доли самого большого — блик или пылинка, а не часть рисунка.
_CRUMB = 0.04
#: Красок в рисунке не больше, насколько они должны различаться на глаз (квадрат расстояния в Lab) и какую долю его
#: занимать.
_PAINTS, _APART, _SCARCE = 10, 150, 0.0008
#: Какая доля клетки занята рисунком, чтобы она загорелась, и насколько сильнее голосуют редкие краски.
_FULL, _RARE = 0.45, 0.3
#: Рисунок от стольких рядов — со светом и тенью; красок в нём не больше. Самые светлые его точки, вот эта доля,
#: горят в полную силу: поднимаем яркость, но не больше чем во столько раз.
_SHADED, _TINTS, _LIGHTEST, _LIFT = 11, 24, 0.04, 3.0
#: Во сколько раз клетку можно растянуть, чтобы сетка легла ровнее.
_STRETCH = (1.0, 1.03, 1.06, 1.09)
#: Темнее — чёрное: контур или глаз. У диодов нет гаммы, цвет на них бледнее, а белее ``_BRIGHT`` — только жарче.
_DARK, _GAMMA, _VIVID, _STEP, _BRIGHT = 70, 1.8, 1.25, 15, 480
#: Чёрное по краю держит силуэт, чёрный почти целиком рисунок светится, а темнее ``_FAINT`` диод не виден.
_NAVY, _INK, _MOSTLY, _FAINT = (16, 24, 66), (75, 105, 195), 0.6, (30, 24, 30)
#: В скольких точках глаз, не больше, и в какой доле рисунка сверху глаза бывают. На рисунке с тенями глаз темнее того,
#: что вокруг: его яркость — не больше такой доли от их.
_EYE, _FACE, _DIMMER = 4, 0.62, 0.8
#: Краска экрана → светодиода и обратно, каждая из трёх.
_LIT = bytes(round(255 * (part / 255) ** _GAMMA) for part in range(256))
_SCREEN = bytes(round(255 * (part / 255) ** (1 / _GAMMA)) for part in range(256))
#: Точек на стороне рамки. У зрячей модели: на стороне поля для фигурки, точек экрана в поле и в просвете, его цвет.
WALL, _SIDE, _FIELD, _GAP, _GREY = 64, 16, 256, 32, 60
#: Краска точки, которая не рисунок.
FAR = 255


class Painted(NamedTuple):
    """Рисунок без фона: краска каждой точки по рядам (``FAR`` — фон), сами краски, а для светотени — где точки не
    смешаны с фоном, по рядам, и они же красками светодиода: красное, зелёное и синее отдельно."""

    rows: list
    paints: list
    inner: list
    lit: tuple


# ------------------------------------------------------------------ краски


def _tone(colour: tuple) -> tuple:
    """Оттенок по кругу в градусах, насыщенность в сотых и яркость."""
    light, least = max(colour), min(colour)
    spread, (red, green, blue) = light - least, colour
    if not spread:
        return 0, 0, light
    turn = ((green - blue) / spread if light == red else (blue - red) / spread + 2 if light == green
            else (red - green) / spread + 4)
    return round(60 * turn) % 360, 100 * spread // light, light


def _ground(edge: list) -> tuple:
    """Фон — то, чего на краю картинки больше: середина, а не среднее, — рисунок края тоже касается."""
    common = Counter(edge).most_common(1)[0][0][0]
    hues, *others = zip(*(((hue - common + 180) % 360, rich, light) for hue, rich, light in edge))
    hue, rich, light = (sorted(row)[len(edge) // 2] for row in (hues, *others))
    return (hue + common - 180) % 360, rich, light


def _alike(tone: tuple, back: tuple) -> bool:
    """Фон ли это. Цветной узнаём по оттенку: на складках и в тени он темнее, на свету бледнее."""
    (hue, rich, light), (ground, colourful, bright) = tone, back
    if bright < _DARK:
        return light < _BLACK
    if colourful < _PLAIN:
        return abs(light - bright) < _BLACK and rich < _PLAIN
    near = _HUE if 5 * light > 4 * bright else _SHADOW  # тень героя на полу уходит в сторону дальше складки
    return min((hue - ground) % 360, (ground - hue) % 360) <= near and 2 * rich > colourful and 3 * light > bright


def _lab(colour: tuple) -> tuple:
    """Краска экрана → CIE Lab: в нём расстояние похоже на то, как краски различает глаз."""
    red, green, blue = (part / 3294.6 if part <= 10 else ((part / 255 + 0.055) / 1.055) ** 2.4 for part in colour)
    curve = [value ** (1 / 3) if value > 0.008856 else 7.787 * value + 16 / 116 for value in (
        (0.4124 * red + 0.3576 * green + 0.1805 * blue) / 0.9505, 0.2126 * red + 0.7152 * green + 0.0722 * blue,
        (0.0193 * red + 0.1192 * green + 0.9505 * blue) / 1.089)]
    return 116 * curve[1] - 16, 500 * (curve[0] - curve[1]), 200 * (curve[1] - curve[2])


def _apart(one: tuple, other: tuple) -> float:
    return sum((first - second) ** 2 for first, second in zip(one, other))


def _leds(paint: tuple) -> tuple:
    """Краска экрана → краска светодиода."""
    grey = sum(paint) / 3
    lit = [255 * (min(255, max(0, grey + (part - grey) * _VIVID)) / 255) ** _GAMMA for part in paint]
    share = min(1, _BRIGHT / max(1, sum(lit)))
    lit = [_STEP * round(part * share / _STEP) for part in lit]
    return tuple(lit) if max(lit) >= 3 * _STEP else tuple(map(max, lit, _FAINT))


# ------------------------------------------------------------------ рисунок и фон


def _grown(start: list, inside: bytearray, row: int) -> list:
    """Всё, что срослось с ``start`` внутри ``inside``; оттуда оно уходит. По краям ``inside`` — нули."""
    found = [place for place in start if inside[place]]
    for place in found:
        inside[place] = 0
    for place in found:  # список растёт, пока идём по нему
        for near in (place - 1, place + 1, place - row, place + row):
            if inside[near]:
                inside[near] = 0
                found.append(near)
    return found


def _subject(like: list, wide: int, high: int, everywhere: bool) -> bytearray:
    """Где рисунок: единица — он, ноль — фон и рамка в точку вокруг. ``like`` — похожа ли точка на фон; ``everywhere`` —
    такого цвета в рисунке нет, фон и в просветах: между ногами, в петле шланга. Иначе он только снаружи: чёрный глаз —
    это рисунок. Пылинки — не рисунок."""
    row = wide + 2
    mask, back = bytearray(row * (high + 2)), bytearray(row * (high + 2))
    for top in range(high):
        start = row * (top + 1) + 1
        mask[start:start + wide] = b"\1" * wide
        back[start:start + wide] = bytes(like[wide * top:wide * (top + 1)])
    edge = [*range(row, 2 * row), *range(row * high, row * (high + 1)), *range(row + 1, row * (high + 1), row),
            *range(row + wide, row * (high + 1), row)]
    for place in [place for place, here in enumerate(back) if here] if everywhere else _grown(edge, back, row):
        mask[place] = 0
    parts, left = [], bytearray(mask)
    while (place := left.find(1)) >= 0:
        parts.append(_grown([place], left, row))
    most = max(map(len, parts), default=0)
    for place in (place for part in parts if len(part) < _CRUMB * most for place in part):
        mask[place] = 0
    return mask


def _inner(mask: bytearray, row: int) -> bytes:
    """Рисунок без точек на краю: они смешаны с фоном, и краску по ним не судим."""
    whole = int.from_bytes(mask, "big")
    return (whole & whole >> 8 & whole << 8 & whole >> 8 * row & whole << 8 * row).to_bytes(len(mask), "big")


def painted(picture: Raster) -> Optional[Painted]:
    """Рисунок без фона и в нескольких красках. Рисунка нет — ``None``."""
    wide, high, dots = picture
    row = wide + 2
    keys = [red >> 4 << 8 | green >> 4 << 4 | blue >> 4 for red, green, blue in zip(dots[::3], dots[1::3], dots[2::3])]
    colours = {key: ((key >> 8) * 16 + 8, (key >> 4 & 15) * 16 + 8, (key & 15) * 16 + 8) for key in set(keys)}
    tones = {key: _tone(colour) for key, colour in colours.items()}
    back = _ground([tones[key] for key in keys[:wide] + keys[-wide:] + keys[::wide] + keys[wide - 1::wide]])
    ground = {key: _alike(tone, back) for key, tone in tones.items()}
    mask = _subject([ground[key] for key in keys], wide, high, everywhere=back[2] >= _DARK and back[1] >= _PLAIN)
    inner = _inner(mask, row)
    lines = [slice(row * (top + 1) + 1, row * (top + 1) + 1 + wide) for top in range(high)]
    seen = Counter(compress(keys, b"".join(inner[line] for line in lines)))
    if not seen:
        return None
    looks, chosen = {key: _lab(colour) for key, colour in colours.items()}, []
    for key, count in seen.most_common():
        if len(chosen) == _PAINTS or chosen and count < _SCARCE * seen.total():
            break
        if all(_apart(looks[key], other) > _APART for other in chosen):
            chosen.append(looks[key])
    nearest = {key: min(range(len(chosen)), key=lambda number: _apart(looks[key], chosen[number])) for key in colours}
    paints = []
    for number in range(len(chosen)):
        own = {key: count for key, count in seen.items() if nearest[key] == number}
        paints.append(tuple(sum(colours[key][part] * count for key, count in own.items()) / sum(own.values())
                            for part in range(3)))
    light = dots.translate(_LIT)
    return Painted([bytes(nearest[key] if here else FAR for key, here in zip(keys[wide * top:], mask[line]))
                    for top, line in enumerate(lines)], paints, [inner[line] for line in lines],
                   tuple(light[part::3] for part in range(3)))


# ------------------------------------------------------------------ сетка


def _borders(lines: list) -> list:
    """Сколько раз краска меняется между соседними линиями — по местам: там и просится линия сетки."""
    solid = [bytes(paint == FAR for paint in line) for line in lines]
    found = [0, *(sum(map(ne, lines[place - 1], lines[place])) + sum(map(ne, solid[place - 1], solid[place]))
                  for place in range(1, len(lines))), 0]
    return [2 * here + found[max(0, place - 1)] + found[min(len(found) - 1, place + 1)]
            for place, here in enumerate(found)]


def _ends(lines: list) -> tuple:
    """Первая линия, где есть рисунок, и сколько их до последней."""
    filled = [place for place, line in enumerate(lines) if line.count(FAR) < len(line)]
    return filled[0], filled[-1] + 1 - filled[0]


class _Side(NamedTuple):
    """Одна сторона рисунка: где меняется краска, где он начинается и сколько точек занимает."""

    borders: list
    first: int
    size: int

    def laid(self, cell: float) -> tuple:
        """Сетка, на линии которой ложится больше всего краёв рисунка: сколько легло, начало и сколько клеток."""
        count, last = max(1, math.ceil(self.size / cell - 0.05)), len(self.borders) - 1
        spare = count * cell - self.size
        starts = [self.first - spare * step / 6 for step in range(7)]
        return max((sum(self.borders[min(last, max(0, round(start + cell * place)))] for place in range(count + 1)),
                    start, count) for start in starts)


def _grid(down: _Side, across: _Side, size: tuple) -> tuple:
    """Сетка не больше ``size`` (рядов, столбцов): какие точки рисунка в каждом её ряду и в каждом столбце."""
    grids = []
    for stretch in _STRETCH:
        cell = max(down.size / size[0], across.size / size[1]) * stretch
        one, other = down.laid(cell), across.laid(cell)
        grids.append((one[0] + other[0], cell, one[1:], other[1:]))
    _, cell, (top, high), (left, wide) = max(grids)

    return tuple([slice(max(0, round(start + cell * place)), max(0, round(start + cell * (place + 1))))
                  for place in range(count)] for start, count in ((top, high), (left, wide)))


def _cells(rows: list, grid: tuple) -> list:
    """Доли красок в клетках сетки: ряды, в них — словари «краска → доля»."""
    found = []
    for down in grid[0]:
        lines = rows[down]
        pieces = [b"".join(line[across] for line in lines) for across in grid[1]]
        found.append([{paint: piece.count(paint) / len(piece) for paint in set(piece) - {FAR}} for piece in pieces])
    return found


# ------------------------------------------------------------------ точки


def _voted(cells: list, paints: list, area: list) -> dict:
    """Клетка → краска, за которую в ней больше голосов. Близкие краски голосуют вместе, редкие — громче."""
    looks = [_lab(paint) for paint in paints]
    akin = [[math.exp(-_apart(one, other) / 288) for other in looks] for one in looks]
    loud = [(1 / (share + 0.03)) ** _RARE for share in area]
    found = {}
    for row, line in enumerate(cells):
        for column, shares in enumerate(line):
            if sum(shares.values()) >= _FULL:
                votes = {paint: sum(share * loud[other] * akin[other][paint] for other, share in shares.items())
                         for paint in shares if shares[paint] > 0.05}
                found[row, column] = max(votes, key=votes.get, default=max(shares, key=shares.get))
    return found


def _shades(drawn: Painted, grid: tuple, dots: dict) -> dict:
    """Клетка → средняя краска рисунка в ней, без фона, как её зажечь: самое светлое — в полную силу."""
    wide, found = len(drawn.rows[0]), {}
    for row, column in dots:
        across, lines = grid[1][column], range(*grid[0][row].indices(len(drawn.rows)))
        clean = [drawn.inner[line][across] for line in lines]
        count = sum(map(sum, clean))
        if count:  # тоньше точки всё смешано с фоном: останется краска, за которую голосовали
            found[row, column] = [
                sum(sum(compress(plane[wide * line + across.start:wide * line + across.stop], here))
                    for line, here in zip(lines, clean)) / count for plane in drawn.lit]
    light = sorted(map(max, found.values()))
    lift = min(_LIFT, 255 / max(1, light[-1 - int(_LIGHTEST * len(light))])) if light else 1
    return {place: tuple(_SCREEN[min(255, round(part * lift))] for part in paint) for place, paint in found.items()}


def _fewer(shades: dict) -> dict:
    """Красок в рисунке — не больше ``_TINTS``: берём самые непохожие, а остальные — как ближайшая из них."""
    looks = {paint: _lab(paint) for paint in set(shades.values())}
    if len(looks) <= _TINTS:
        return shades
    chosen = [max(looks, key=lambda paint: looks[paint][0])]
    gaps = {paint: _apart(look, looks[chosen[0]]) for paint, look in looks.items()}
    while len(chosen) < _TINTS:
        chosen.append(max(gaps, key=gaps.get))
        gaps = {paint: min(gap, _apart(looks[paint], looks[chosen[-1]])) for paint, gap in gaps.items()}
    nearest = {paint: min(chosen, key=lambda one: _apart(look, looks[one])) for paint, look in looks.items()}
    return {place: nearest[paint] for place, paint in shades.items()}


def _near(place: tuple) -> list:
    row, column = place
    return [(row + 1, column), (row - 1, column), (row, column + 1), (row, column - 1)]


def _spot(start: list, inside: set) -> set:
    """Клетки ``inside``, сросшиеся с ``start``."""
    found, edge = set(start), list(start)
    while edge:
        fresh = {place for place in _near(edge.pop()) if place in inside} - found
        found |= fresh
        edge += fresh
    return found


def _signs(holes: set, top: int, high: int) -> dict:
    """Чёрное внутри рисунка: маленькое и сверху — глаз ``o``, он умеет моргать, остальное — прорезь ``x``."""
    found, left = {}, set(holes)
    while left:
        spot = _spot([min(left)], left)
        left -= spot
        eye = len(spot) <= _EYE and sum(row - top for row, _ in spot) / len(spot) < _FACE * high
        found.update(dict.fromkeys(spot, "o" if eye else "x"))
    return found


def _eyes(holes: set, lit: dict, top: int, high: int) -> dict:
    """Глаза на рисунке с тенями: средняя краска их клетки уже не чёрная, но темнее всего вокруг."""
    found, left = {}, set(holes)
    while left:
        spot = _spot([min(left)], left)
        left -= spot
        around = [sum(lit[near]) for place in spot for near in _near(place) if near in lit and near not in spot]
        inside = len(around) == sum(near not in spot for place in spot for near in _near(place))
        if len(spot) <= _EYE and inside and sum(row - top for row, _ in spot) / len(spot) < _FACE * high and all(
                sum(lit[place]) < _DIMMER * sum(around) / len(around) for place in spot):
            found.update(dict.fromkeys(spot, "o"))
    return found


def _drawing(dots: dict, paints: list, shades: dict) -> str:
    """Клетки с красками → «краски букв A, B, …|ряды точек». Чёрное на лампе не горит: по краю оно тёмно-синее. У клеток
    из ``shades`` краска своя."""
    black = {place for place, paint in dots.items() if max(paints[paint]) < _DARK}
    lit = {place: shades.get(place, paints[paint]) for place, paint in dots.items()}
    dark = {place for place in black if max(lit[place]) < _DARK}
    if len(dark) > _MOSTLY * len(dots):
        dark = set()
    contour = _spot([place for place in dark if any(near not in dots for near in _near(place))], dark)
    top, left = (min(place[axis] for place in dots) for axis in (0, 1))
    bottom, right = (max(place[axis] for place in dots) for axis in (0, 1))
    signs, colours = _signs(dark - contour, top, bottom + 1 - top), []
    signs.update(_eyes(black - dark, lit, top, bottom + 1 - top))
    for place in dots:
        if place not in signs:
            shade = lit[place]
            colour = _NAVY if place in contour else _INK if max(shade) < _DARK else _leds(shade)
            if colour not in colours:
                colours.append(colour)
            signs[place] = chr(65 + colours.index(colour))
    rows = ("".join(signs.get((row, column), ".") for column in range(left, right + 1))
            for row in range(top, bottom + 1))
    return " ".join(bytes(colour).hex() for colour in colours) + "|" + "/".join(rows)


def figure(picture: Raster, shaded: bool = True, sizes: tuple = SIZES) -> str:
    """Рисунки всех размеров, как в строке набора фигурок после имён: ``0a8c1e ffd200|..AA../.AoBA.|0a8c1e|…``. ``shaded``
    — крупные со светом и тенью. На картинке пусто — пусто и тут."""
    drawn = painted(picture)
    if drawn is None:
        return ""
    turned = [bytes(column) for column in zip(*drawn.rows)]
    down, across = _Side(_borders(drawn.rows), *_ends(drawn.rows)), _Side(_borders(turned), *_ends(turned))
    whole = b"".join(drawn.rows)
    area = [whole.count(number) / (len(whole) - whole.count(FAR)) for number in range(len(drawn.paints))]
    found = []
    for size in sizes:
        grid = _grid(down, across, size)
        dots = _voted(_cells(drawn.rows, grid), drawn.paints, area)
        shades = _fewer(_shades(drawn, grid, dots)) if shaded and size[0] >= _SHADED else {}
        found += [_drawing(dots, drawn.paints, shades)] if dots else []
    return "|".join(found)


def flat(picture: Raster) -> str:
    """То же с плоского рисунка: теней на нём нет, а глаз, усы и нос-морковка — в одну точку, и средняя краска их съела бы."""
    return figure(picture, shaded=False)


def head(picture: Raster) -> str:
    """То же, но голова крупно: ещё и во все ряды лампы."""
    return figure(picture, shaded=False, sizes=_HEADS)


# ------------------------------------------------------------------ картина для рамки


def wall(picture: Raster) -> str:
    """Та же картинка целиком, 64×64 точки красками светодиодов, — для настенной рамки. Байты R, G, B в base64."""
    step, found = picture.wide // WALL, bytearray()
    for top in range(0, step * WALL, step):
        lines = [picture.dots[3 * picture.wide * row:3 * picture.wide * (row + 1)] for row in range(top, top + step)]
        for left in range(0, 3 * step * WALL, 3 * step):
            paint = [sum(sum(line[left + part:left + 3 * step:3]) for line in lines) / step ** 2 for part in range(3)]
            grey = sum(paint) / 3
            found += bytes(round(min(255, max(0, grey + (part - grey) * _VIVID))) for part in paint)
    return base64.b64encode(found.translate(_LIT)).decode()


# ------------------------------------------------------------------ крупнее и глаже


def epx(rows: list) -> list:
    """EPX: точка делится на четыре; угол берёт цвет соседей, если они одинаковы."""
    high, wide = len(rows), len(rows[0])

    def at(y: int, x: int) -> str:
        return rows[y][x] if 0 <= y < high and 0 <= x < wide else "."

    doubled = []
    for y in range(high):
        upper, lower = [], []
        for x in range(wide):
            up, right, left, down = at(y - 1, x), at(y, x + 1), at(y, x - 1), at(y + 1, x)
            corners = [rows[y][x]] * 4
            if left == up and left != down and up != right:
                corners[0] = up
            if up == right and up != left and right != down:
                corners[1] = right
            if down == left and down != right and left != up:
                corners[2] = left
            if right == down and right != up and down != left:
                corners[3] = down
            upper += corners[:2]
            lower += corners[2:]
        doubled += ["".join(upper), "".join(lower)]
    return doubled


# ------------------------------------------------------------------ показать зрячей модели


def png(wide: int, dots: bytes) -> bytes:
    """Точки R, G, B подряд → файл PNG."""
    high = len(dots) // (3 * wide)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")

    lines = b"".join(b"\0" + dots[3 * wide * row:3 * wide * (row + 1)] for row in range(high))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", wide.to_bytes(4, "big") + high.to_bytes(4, "big") + b"\x08\2\0\0\0")
            + chunk(b"IDAT", zlib.compress(lines)) + chunk(b"IEND", b""))


def on_screen(paint: tuple) -> tuple:
    """Краска светодиода → та же на экране."""
    return tuple(_SCREEN[part] for part in paint)


def _hung(fields: list) -> bytes:
    """Квадраты в ряд, крупными точками: в каждом — ряды точек красками светодиодов. Краски переводим в экранные: зрячая
    модель видит то же, что человек."""
    grey = bytes([_GREY] * 3)
    lines = [grey * _GAP] * _FIELD
    for rows in fields:
        cell = _FIELD // len(rows)
        big = [b"".join(row[at:at + 3] * cell for at in range(0, len(row), 3)).translate(_SCREEN) for row in rows]
        lines = [line + big[place // cell] + grey * _GAP for place, line in enumerate(lines)]
    edge = grey * (len(lines[0]) // 3) * _GAP
    return png(len(lines[0]) // 3, edge + b"".join(lines) + edge)


def sheet(figures: list) -> bytes:
    """Самые крупные рисунки фигурок рядом. Не вышла — на её месте чёрное поле."""
    fields = []
    for one in figures:
        colours, rows = one.split("|")[-2:] if one else ("", "")
        paints, rows = [bytes.fromhex(colour) for colour in colours.split()], rows.split("/")
        top, left = (_SIDE - len(rows)) // 2, (_SIDE - len(rows[0])) // 2
        rows = [""] * top + ["." * left + row for row in rows]
        fields.append([b"".join(paints[ord(dot) - 65] if dot.isupper() else bytes(3) for dot in row.ljust(_SIDE, "."))
                       for row in rows + [""] * (_SIDE - len(rows))])
    return _hung(fields)


def walls(pictures: list) -> bytes:
    """Картины для рамки рядом."""
    return _hung([[dots[3 * WALL * row:3 * WALL * (row + 1)] for row in range(WALL)]
                  for dots in map(base64.b64decode, pictures)])


def main() -> None:
    """Во что перевести — первым словом: ``figure``, ``flat``, ``head`` или ``wall``."""
    into, found = {"figure": figure, "flat": flat, "head": head, "wall": wall}[sys.argv[1]], []
    for coded in json.load(sys.stdin):
        try:
            found.append(into(quarter(base64.b64decode(coded))))
        except JpegError as exc:
            print(f"рисунок не прочитать: {exc}", file=sys.stderr)
            found.append("")
    json.dump(found, sys.stdout)


if __name__ == "__main__":
    main()
