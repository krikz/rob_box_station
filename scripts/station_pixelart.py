"""Пиксельная картинка — на лампу её же точками, без художника.

01.01 хозяин прислал пиксельных медведя и кошку. Зрячая модель пересказала их словами, художник нарисовал по словам — и вышли
другие. А у такой картинки точки уже крупные: находим их сетку, берём из каждой клетки краску и рисуем на диодах то же самое.
Не влезает — уменьшаем: диод берёт краску, которой под ним больше.

Сетка — та, по которой картинка режется на одноцветные клетки, а сдвинь её на полшага — на пёстрые, и края рисунка ложатся на её
линии. Вместе это одно число (:data:`_REAL`): у трёхсот обычных снимков — до 0,56, у пиксельных картинок — от трёх, а у медведя с
кошкой, снятых телефоном с экрана, — 0,83 (01.01). Фон — всё, до чего от края доходишь малыми шагами краски: блик от экрана — тоже
он, а контур рисунка не пускает. Сам контур снимаем: на лампе вокруг и так темно."""

from __future__ import annotations

import json
import sys
from collections import Counter
from math import atan2, ceil, cos, hypot, log, pi, sin, sqrt
from typing import NamedTuple

from station_dots import _drawing, _fewer
from station_jpeg import JpegError, Raster, quarter

#: Уже стольких точек картинка — и разбирать нечего.
_SMALL = 24
#: Шаг сетки, точек: от и до, во сколько раз растёт от пробы к пробе, сколько лучших проверяем и насколько настоящей ей быть.
_LEAST, _MOST, _FINER, _TRIES, _REAL = 2.3, 26, 1.01, 4, 0.68
#: У сетки крупнее клетки пестреют от сдвига не меньше вот такой доли прежнего, но во столько раз самое меньшее, а уж во столько —
#: и без того ясно: она-то и настоящая.
_SAME, _SOME, _MANY = 0.5, 2.4, 12
#: Точка — это одно число: красный, зелёный и синий складываем так или так. Как лучше, видно уже по каждой такой точке.
_MIXES, _EVERY = ((1, 1, 1), (1.22, -1.22, 0), (0, 1.22, -1.22), (1.22, 0, -1.22)), 7
#: Край — перепад между точками, не громче стольких; медленные перемены на стольких точках по обе стороны — не край.
_LOUDEST, _SLOW = 150, 7
#: Соседние клетки фона различаются не больше, чем на столько, — в каждой из трёх красок. А край картинки — фон, если он не дальше
#: стольких от самой частой его краски: рисунок бывает и обрезан краем.
_STEP, _EDGE = 30, 40
#: Кусок меньше этой доли самого большого — не рисунок, а его ладонь или искра, если до него не больше стольких клеток. Дальше или
#: на самом краю картинки — пылинка. Рисунков рядом бывает не больше.
_CRUMB, _CLOSE, _BESIDE = 0.04, 3, 4
#: На снятом с экрана и чёрное светится: его краска — у самых тёмных клеток, вот этой доли рисунка. Ярче или цветнее — не чёрное.
_DARKEST, _VEIL, _VEILED = 0.05, 128, 0.7
#: Без засветки чёрное — не ярче первого. А под бликом экрана глаз серый: тогда — вдвое тусклее всего рисунка и почти без цвета.
_BLACK, _DIMMER, _TINGE = 72, 0.55, 0.5
#: Чёрного больше такой доли — чёрный он сам, пусть светится. А просто тёмный, вот досюда, — светлее: на лампе его не видно.
_MOSTLY, _COAL, _LIT = 0.6, 20, 170
#: Контур — чёрное на краю, не толще стольких клеток, и обведена им самое меньшее такая доля края, и сверху, и снизу. Чёрное
#: только сверху — это волосы.
_THICK, _ROUND = 2, 0.4
#: Чёрное на краю, больше пятнами, чем линиями, и занимает самое меньшее такую долю — волосы, сапоги: на лампе они тёмно-синие.
#: А кто чёрный весь, тот светлее.
_PATCH, _NAVY, _NIGHT = 0.02, (55, 69, 120), (129, 156, 220)
#: Мелкое чёрное внутри рисунка, не больше стольких клеток, — глаза, нос и рот: на диодах их слышно во столько раз громче. Под
#: бликом такой глаз чёрен не весь: рядом с чёрной клеткой считаем и ту, что светлее её предела во столько раз.
_EYE, _LOUD, _GLARE = 14, 1.6, 1.25
#: Чёрные линии — нули, а у глаза вместо синего — его номер, не больше такого. Занял глаз на диоде хотя бы такую долю — диод его.
_LINE, _EYES, _SEEN = (0, 0, 0), 70, 0.25
#: Во сколько диодов рисунок, в высоту и в ширину: в сценку и один на своём месте. А рядом, сколько их есть, — вся лампа.
SIZES, _LAMP = ((9, 10), (14, 14)), (16, 32)
#: Не влезли рядом с просветом в диод — все мельче во столько раз.
_TIGHTER = 1.05
#: Какую долю рисунка не жалко обрезать, во сколько раз уменьшить лишнего и какой долей места обойтись, лишь бы на диод пришлось
#: целое число клеток — или на клетку целое число диодов. Клеток на диод больше стольких — каша: такое пусть рисует художник.
_CROP, _LOSS, _ROOMY, _COARSE = 0.96, 1.15, 0.75, 3.2
#: На столько частей диода двигаем сетку, когда клеток на нём не целое число. А целое — то на клетку.
_SHIFTS = 4
#: Какую долю диода должен занимать рисунок, чтобы тот загорелся, во сколько раз чёрного под ним должно быть больше, чтобы погас,
#: и как громко судим о похожести по линиям: они в рисунке — не главное.
_FULL, _INK, _QUIET = 0.4, 1.2, 0.5
#: Одна ли это краска — у клеток под одним диодом.
_KIN = 70
#: Две краски рисунка для :func:`station_dots._drawing`: чёрная и та, что у каждого диода своя.
_PAINTS = [(0, 0, 0), (255, 255, 255)]


class _Lines(NamedTuple):
    """Сетка в одну сторону: шаг и место первой линии, точек, и какая доля краёв на неё ложится."""

    pitch: float
    first: float
    sure: float


class _Sprite(NamedTuple):
    """Рисунок в клетках картинки: сколько их в её ряду и краска каждой; чёрное — как сказано у :data:`_LINE`."""

    row: int
    paints: dict

    @property
    def box(self) -> tuple:
        """Где он: первый столбец, первый ряд, ширина и высота."""
        columns, rows = [place % self.row for place in self.paints], [place // self.row for place in self.paints]
        return min(columns), min(rows), max(columns) + 1 - min(columns), max(rows) + 1 - min(rows)


def own(picture: Raster) -> list:
    """Рисунки с пиксельной картинки слева направо, каждый — строкой, как в наборе фигурок после имён: «краски|ряды» в каждом из
    размеров, все в одном масштабе. Картинка не пиксельная или не разобрать, где фон, — пусто."""
    grid = _grid(picture) if min(picture.wide, picture.high) >= _SMALL else ()
    if not grid:
        return []
    art = _native(picture, *grid)
    parts = _parts(art, _ground(art))
    if not 0 < len(parts) <= _BESIDE:
        return []
    sprites = [_sprite(art, part) for part in parts]
    if _step(sprites, _LAMP) > _COARSE:
        return []
    found = [[_sized(sprite, _step(sprites, size), size[0]) for sprite in sprites] for size in SIZES] + [_abreast(sprites)]
    return ["|".join(sizes) for sizes in zip(*found)] if all(map(all, found)) else []


def main() -> None:
    """Картинка — на входе, её рисунки — на выходе, списком JSON. Зовут модуль отдельной программой: считает он секунды."""
    try:
        found = own(quarter(sys.stdin.buffer.read()))
    except JpegError:  # стикер и чертёж — не JPEG
        found = []
    json.dump(found, sys.stdout)


# ------------------------------------------------------------------ сетка чужих точек


def _grid(picture: Raster) -> list:
    """Сетка по ширине и по высоте. Нет её — пусто."""
    wide, high, dots = picture
    bright = _mixed(dots, _mix(dots))
    rows = [bright[wide * row:wide * (row + 1)] for row in range(high)]
    sides = [_level(_borders(list(zip(*rows)))), _level(_borders(rows))]
    pitches = [_LEAST * _FINER ** number for number in range(int(log(_MOST / _LEAST) / log(_FINER)))]
    across, down = ([_laid(side, pitch)[0] for pitch in pitches] for side in sides)
    both = [one * max(down[max(0, place - 3):place + 4]) for place, one in enumerate(across)]  # клетки бывают чуть не квадратные
    peaks = sorted((place for place in range(1, len(both) - 1) if both[place - 1] <= both[place] >= both[place + 1]),
                   key=both.__getitem__, reverse=True)
    grids = [[_tuned(side, pitches[place]) for side in sides] for place in peaks[:_TRIES]]
    motley, found = max(((_motley(rows, grid), grid) for grid in grids), default=(0, []))
    if not found or motley * sqrt(found[0].sure * found[1].sure) < _REAL:
        return []
    for times in (5, 4, 3, 2):  # разрежь клетки на ровные части — и такая сетка настоящая, а нужны целые
        wider = [_wider(side, line, times) for side, line in zip(sides, found)]
        if _motley(rows, wider) >= max(_SOME, min(_MANY, _SAME * motley)):
            found = wider
    return found


def _mix(dots: bytes) -> tuple:
    """Смесь красного, зелёного и синего, в которой картинка пестрее всего: яркость у розового на зелёном одна и та же."""
    few = b"".join(dots[place:place + 3] for place in range(0, len(dots), 3 * _EVERY))

    def motley(mix: tuple) -> float:
        found = _mixed(few, mix)
        middle = sum(found) / len(found)
        return sum((one - middle) ** 2 for one in found)

    return max(_MIXES, key=motley)


def _mixed(dots: bytes, mix: tuple) -> list:
    """Каждая точка — одним числом."""
    red, green, blue = mix
    return [red * one + green * two + blue * three for one, two, three in zip(dots[::3], dots[1::3], dots[2::3])]


def _borders(rows: list) -> list:
    """Насколько каждая линия похожа на край: перепад между соседними рядами."""
    return [sum(min(_LOUDEST, abs(one - other)) for one, other in zip(upper, lower)) for upper, lower in zip(rows, rows[1:])]


def _level(borders: list) -> list:
    """Края без медленных перемен, в разбросах."""
    even = []
    for place, border in enumerate(borders):
        around = borders[max(0, place - _SLOW):place + _SLOW + 1]
        even.append(border - sum(around) / len(around))
    spread = sqrt(sum(border * border for border in even) * len(even)) or 1
    return [border / spread for border in even]


def _laid(borders: list, pitch: float) -> tuple:
    """Какая доля краёв ложится на сетку с таким шагом и где её первая линия."""
    turn = 2 * pi / pitch
    along = sum(border * cos(turn * place) for place, border in enumerate(borders, 1))
    beside = sum(border * sin(turn * place) for place, border in enumerate(borders, 1))
    return hypot(along, beside), atan2(beside, along) / turn % pitch


def _tuned(borders: list, pitch: float) -> _Lines:
    """Шаг точнее: за сотню клеток и сотая доля набегает на целую."""
    best = max((pitch * (1 + number / 400) for number in range(-16, 17)), key=lambda one: _laid(borders, one)[0])
    sure, first = _laid(borders, best)
    return _Lines(best, first, sure)


def _wider(borders: list, lines: _Lines, times: int) -> _Lines:
    """Сетка во столько раз крупнее, на тех же линиях."""
    pitch, first, _ = lines
    sure, where = _laid(borders, times * pitch)
    return _Lines(times * pitch, first + pitch * (round((where - first) / pitch) % times), sure)


def _motley(rows: list, grid: list) -> float:
    """Во сколько раз клетки пестрее, если сдвинуть сетку на полшага."""
    half = [lines._replace(first=lines.first + lines.pitch / 2) for lines in grid]
    return _spread(rows, *half) / max(1, _spread(rows, *grid))


def _spread(rows: list, across: _Lines, down: _Lines) -> float:
    """Разброс внутри клеток."""
    columns = [int((place + 0.5 - across.first) / across.pitch + 1) for place in range(len(rows[0]))]
    cells: dict = {}
    for number, row in enumerate(rows):
        line = int((number + 0.5 - down.first) / down.pitch + 1)
        for column, bright in zip(columns, row):
            cell = cells.setdefault((line, column), [0, 0, 0])
            cell[0] += 1
            cell[1] += bright
            cell[2] += bright * bright
    return sum(squares - total * total / count for count, total, squares in cells.values())


def _native(picture: Raster, across: _Lines, down: _Lines) -> Raster:
    """Картинка в её собственных точках: краска — из середины клетки, по краям она смешана с соседней."""
    wide, high, dots = picture
    columns, rows, found = _middles(across, wide), _middles(down, high), bytearray()
    for lines in rows:
        for places in columns:
            paints = [dots[3 * (wide * y + x):][:3] for y in lines for x in places]
            found += bytes(sorted(part)[len(part) // 2] for part in zip(*paints))
    return Raster(len(columns), len(rows), bytes(found))


def _middles(lines: _Lines, size: int) -> list:
    """Какие точки — середина каждой клетки."""
    pitch, middle = lines.pitch, (lines.first + lines.pitch / 2) % lines.pitch
    return [range(max(0, int(middle + pitch * number - pitch / 4)), min(size, int(middle + pitch * number + pitch / 4) + 1))
            for number in range(ceil((size - middle) / pitch))]


# ------------------------------------------------------------------ рисунок и фон


def _near(place: int, wide: int) -> list:
    """Соседи клетки. У края ряда их меньше."""
    column = place % wide
    return [place - wide, place + wide, *[place - 1] * (column > 0), *[place + 1] * (column < wide - 1)]


def _grown(place: int, left: set, wide: int) -> list:
    """Всё, что срослось с этой клеткой. Из ``left`` оно уходит."""
    left.discard(place)
    part = [place]
    for here in part:  # список растёт, пока идём по нему
        for near in _near(here, wide):
            if near in left:
                left.remove(near)
                part.append(near)
    return part


def _ground(art: Raster) -> set:
    """Клетки фона."""
    wide, high, dots = art
    size = wide * high
    edge = {*range(wide), *range(size - wide, size), *range(0, size, wide), *range(wide - 1, size, wide)}
    paints = {place: dots[3 * place:3 * place + 3] for place in sorted(edge)}
    usual = Counter(bytes(part >> 4 for part in paint) for paint in paints.values()).most_common(1)[0][0]
    queue = [place for place, paint in paints.items()
             if all(abs(part - (one << 4) - 8) <= _EDGE for part, one in zip(paint, usual))]
    found = set(queue)
    for place in queue:  # и этот список растёт
        here = dots[3 * place:3 * place + 3]
        for near in _near(place, wide):
            if 0 <= near < size and near not in found and all(
                    abs(one - other) <= _STEP for one, other in zip(here, dots[3 * near:3 * near + 3])):
                found.add(near)
                queue.append(near)
    return found


def _parts(art: Raster, ground: set) -> list:
    """Рисунки слева направо: их клетки. Куски друг над другом — один рисунок: шапка и голова, точка над «ё»."""
    wide, left, parts = art.wide, set(range(art.wide * art.high)) - ground, []
    while left:
        parts.append(_grown(min(left), left, wide))
    parts.sort(key=lambda part: min(place % wide for place in part))
    most, found = _CRUMB * max(map(len, parts), default=0), []
    for part in parts:
        if len(part) >= most:
            if found and min(place % wide for place in part) <= max(place % wide for place in found[-1]):
                found[-1] += part
            else:
                found.append(part)
    boxes = [_Sprite(wide, dict.fromkeys(part)).box for part in found]
    for crumb in parts:
        left, top, across, down = _Sprite(wide, dict.fromkeys(crumb)).box
        inside = len(crumb) < most and 0 < left < wide - across and 0 < top < art.high - down
        for part, (first, highest, width, height) in zip(found, boxes):
            if inside and first - _CLOSE <= left <= first + width + _CLOSE - across and (
                    highest - _CLOSE <= top <= highest + height + _CLOSE - down):
                part += crumb
                break
    return found


# ------------------------------------------------------------------ чёрное: контур, линии, глаза и волосы


def _sprite(art: Raster, part: list) -> _Sprite:
    """Рисунок без контура: на лампе вокруг и так темно."""
    wide, paints = art.wide, {place: tuple(art.dots[3 * place:3 * place + 3]) for place in sorted(part)}
    clear = _unveiled(paints)
    middle = sorted(map(max, clear.values()))[len(clear) // 2]
    if _COAL < middle < _BLACK:
        clear = paints = {place: tuple(round(one * min(_LIT / middle, 255 / max(1, *paint))) for one in paint)
                          for place, paint in clear.items()}
        middle = _LIT
    limit = _DIMMER * middle
    black = {place for place, paint in clear.items() if _dark(paint, limit)}
    if len(black) > _MOSTLY * len(paints):
        return _Sprite(wide, {place: _NIGHT if place in black else paint for place, paint in paints.items()})
    grey = {place for place, paint in clear.items() if _dark(paint, _GLARE * limit)}
    left = _peeled(set(paints), grey, wide)
    found, eyes = {place: _LINE if place in black else paints[place] for place in sorted(left)}, 0
    grey &= left
    for place in sorted(left & black):
        if place in grey:
            spot = _grown(place, grey, wide)
            if not all(near in left for here in spot for near in _near(here, wide)):
                spot = black.intersection(spot)
                if len(spot) > _PATCH * len(left) and len(_solid(spot, wide)) > _MOSTLY * len(spot):
                    found.update(dict.fromkeys(spot, _NAVY))
            elif len(spot) <= _EYE:
                eyes = eyes % _EYES + 1
                found.update(dict.fromkeys(spot, (0, 0, eyes)))
    return _Sprite(wide, found)


def _unveiled(paints: dict) -> dict:
    """Те же краски без засветки: самое тёмное в рисунке, если это похоже на чёрное, оно и есть."""
    darkest = sorted(paints.values(), key=max)[:ceil(_DARKEST * len(paints))]
    veil = [sorted(part)[len(part) // 2] for part in zip(*darkest)]
    if max(veil) > _VEIL or max(veil) - min(veil) > _VEILED * max(veil):
        return paints
    return {place: tuple(max(0, one - part) * 255 // (255 - part) for one, part in zip(paint, veil))
            for place, paint in paints.items()}


def _dark(paint: tuple, limit: float) -> bool:
    """Чёрное ли это."""
    most = max(paint)
    return most < _BLACK or most < limit and most - min(paint) < _TINGE * most


def _solid(black: set, wide: int) -> set:
    """Чёрное не тоньше двух клеток: не линия, а пятно."""
    corners = [place for place in black if {place + 1, place + wide, place + wide + 1} <= black]
    return {place + step for place in corners for step in (0, 1, wide, wide + 1)}


def _peeled(left: set, black: set, wide: int) -> set:
    """Рисунок без контура: край чёрный почти весь, а сразу за ним — краска. Слой за слоем, а с ними и обрывки: чёрные линии,
    которые от контура отходят внутрь."""
    for _ in range(_THICK):
        edge = sorted(place for place in left if any(near not in left for near in _near(place, wide)))
        line = {place for place in edge if place in black and any(
            other in left and other not in black for near in _near(place, wide) for other in (near, 2 * near - place))}
        half = len(edge) // 2
        if min(len(line.intersection(edge[:half])), len(line.intersection(edge[half:]))) < _ROUND * half:
            break
        left = left - line
        thin = left & black - _solid(left & black, wide)
        for place in [place for place in thin if any(near not in left for near in _near(place, wide))]:
            left.difference_update(_grown(place, thin, wide) if place in thin else ())
    return left


# ------------------------------------------------------------------ на диоды


def _abreast(sprites: list) -> list:
    """Рисунки во всю лампу: рядом и по кругу, с просветом в диод."""
    step, found = _step(sprites, _LAMP), []
    while not found or sum(len(one.rpartition("|")[2].partition("/")[0]) + 1 for one in found) > _LAMP[1]:
        found, step = [_sized(sprite, step, _LAMP[0]) for sprite in sprites], step * _TIGHTER
    return found


def _step(sprites: list, size: tuple) -> float:
    """Сколько клеток на диод: целое число, если оно почти подходит, — половина глаза на диод не ложится. И мелкий рисунок растёт
    в целое число раз, если так он займёт почти всё место."""
    wides, highs = zip(*(sprite.box[2:] for sprite in sprites))
    least = max(max(highs) / size[0], (sum(wides) + len(wides) if size == _LAMP else max(wides)) / size[1])
    if least <= 1:
        return 1 / int(1 / least) if int(1 / least) * least >= _ROOMY else least
    whole = ceil(least * _CROP)
    return whole if whole <= least * _LOSS else least


def _sized(sprite: _Sprite, step: float, high: int) -> str:
    """Рисунок строкой: ``step`` — клеток на диод, ``high`` — рядов, не больше. Сетку диодов двигаем, пока рисунок на них не
    станет похож на себя больше всего."""
    parts, box = 1 if step < 1 else int(step) if step == int(step) else _SHIFTS, sprite.box
    shifts = [(down / parts, across / parts) for down in range(parts) for across in range(parts)]
    _, shades, black = min((_laid_out(sprite, box, (step, high, *shift)) for shift in shifts), key=lambda one: one[0])
    dots = {**dict.fromkeys(_held(black, shades), 0), **dict.fromkeys(shades, 1)}
    return _drawing(dots, _PAINTS, _fewer(shades)).replace("o", "x") if shades else ""  # где там глаза, не знаем: не моргает


def _laid_out(sprite: _Sprite, box: tuple, grid: tuple) -> tuple:
    """Рисунок на сетке диодов: насколько он не похож на картинку, диоды со своими красками и чёрные."""
    (left, top, wide, high), (step, most, down, across) = box, grid
    under = {(row, column): _under(sprite, left + (column - across) * step, top + (row - down) * step, step)
             for row in range(min(most, ceil(high / step + down))) for column in range(ceil(wide / step + across))}
    paints = {place: _won(share) for place, share in under.items() if sum(share.values()) >= _FULL}
    for eye in {paint for share in under.values() for paint in share if paint != _LINE and _inked(paint)}:
        seen = {place: share[eye] for place, share in under.items() if eye in share and place in paints}
        best = max(seen, key=seen.__getitem__, default=None)
        if best and seen[best] >= _SEEN and all(paints[place] for place in seen):  # ни один диод глазу не достался
            paints[best] = ()
    wrong = total = 0.0
    for place, share in under.items():
        for paint, part in share.items():
            part *= 1 if not _inked(paint) else _QUIET if paint == _LINE else _LOUD
            wrong += part * sum(abs(this - that) for this, that in zip(paint, paints.get(place) or _LINE))
            total += part
    return wrong / (total or 1), {place: paint for place, paint in paints.items() if paint}, {
        place for place, paint in paints.items() if not paint}


def _inked(paint: tuple) -> bool:
    """Чёрное: линия или глаз."""
    return max(paint) <= _EYES


def _under(sprite: _Sprite, left: float, top: float, step: float) -> dict:
    """Что под диодом: краски и какую его долю занимает каждая. Мимо рисунка — ничего."""
    found: dict = {}
    for y in range(int(top), ceil(top + step)):
        down = min(y + 1, top + step) - max(y, top)
        for x in range(max(0, int(left)), min(sprite.row, ceil(left + step))):
            if paint := sprite.paints.get(y * sprite.row + x):
                found[paint] = found.get(paint, 0) + down * (min(x + 1, left + step) - max(x, left)) / step ** 2
    return found


def _won(share: dict) -> tuple:
    """Краска, которой под диодом больше; близкие голосуют вместе. Больше чёрного — пусто."""
    ink, votes = 0.0, []
    for paint, part in share.items():
        if _inked(paint):
            ink += part if paint == _LINE else _LOUD * part
            continue
        kin = next((vote for vote in votes if sum(abs(one - other) for one, other in zip(vote[1], paint)) < _KIN), None)
        if kin is None:
            votes.append(kin := [0.0, paint, (0.0, 0.0, 0.0)])
        kin[0] += part
        kin[2] = tuple(total + part * one for total, one in zip(kin[2], paint))
    if ink > _INK * sum(vote[0] for vote in votes):
        return ()
    best = max(votes, key=lambda vote: vote[0])
    return tuple(total / best[0] for total in best[2])


def _held(black: set, shades: dict) -> set:
    """Чёрные диоды, которые рисунок держит со всех сторон: глаза и линии. Остальные сливаются с темнотой вокруг."""
    left = set(black)
    while outer := {(row, column) for row, column in left if any(
            near not in left and near not in shades for near in (
                (row - 1, column), (row + 1, column), (row, column - 1), (row, column + 1)))}:
        left -= outer
    return left


if __name__ == "__main__":
    main()
