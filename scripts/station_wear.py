"""Что надето на герое лампы: «кот в шапке Деда Мороза», «собака в короне».

Шапка становится частью рисунка: дальше она шагает, поворачивается и мигает вместе с головой, на которой сидит."""

from __future__ import annotations

from typing import Union

import station_lux as lux

_PAINTS = {"R": (255, 20, 0), "W": (168, 170, 184), "Y": (255, 180, 0), "P": (255, 60, 130), "C": (0, 180, 220),
           "B": (0, 80, 255), "K": (50, 60, 150)}
#: Слово листа → шапка на голову поменьше и побольше. Нижний ряд ложится на лоб, лицо — слева.
HATS = {
    "santa": (("..RR.", ".RRRW", "WWWW."), ("...RRR..", "..RRRRR.", ".RRRRRRW", "WWWWWWW.")),
    "crown": (("Y.Y.Y", "YYYYY"), ("Y..Y..Y", "YY.Y.YY", "YYYYYYY")),
    "bow": (("P.P", "PPP"), ("PP.PP", "PPPPP", "PP.PP")),
    "tophat": ((".KKK.", ".RRR.", "KKKKK"), ("..KKKK..", "..KKKK..", "..RRRR..", "KKKKKKKK")),
    "party": (("..Y..", ".CPC.", "PCPCP"), ("...Y...", "..PCP..", ".CPCPC.", "PCPCPCP")),
    "cap": ((".BBB.", "BBBBB"), ("..BBBB.", ".BBBBBB", "BBBBBBB")),
}
#: Голова не уже — ей большая шапка.
_BIG_HEAD = 7


def worn(hero: Union[lux.Figure, lux.Drawing], hat: str) -> Union[lux.Figure, lux.Drawing]:
    """Герой в шапке — во всех своих размерах."""
    if isinstance(hero, lux.Figure):
        return hero._replace(sizes=[_dressed(drawing, hat) for drawing in hero.sizes])
    return _dressed(hero, hat)


def _head(rows: list) -> tuple:
    """Где голова: ряд лба, столбец её середины и ширина. Ищем по глазам: у зверей в профиль голова слева, а выше неё
    бывает хвост. Глаз нет — это верх рисунка."""
    eyes = [(top, left) for top, row in enumerate(rows) for left, dot in enumerate(row) if dot == "o"]
    level = min(eyes)[0] if eyes else next(top for top, row in enumerate(rows) if row.strip("."))
    row = rows[level]
    line = [left for top, left in eyes if top == level] or [left for left, dot in enumerate(row) if dot != "."]
    middle = (line[0] + line[-1]) / 2 if line[-1] - line[0] > 1 else line[0] + 1
    left = right = min(int(middle), len(row) - 1)
    while left > 0 and row[left - 1] != ".":
        left -= 1
    while right < len(row) - 1 and row[right + 1] != ".":
        right += 1

    def solid(top: int) -> bool:
        return sum(dot != "." for dot in rows[top][max(0, int(middle) - 2):int(middle) + 3]) > 2

    brow = next((top for top in range(level) if solid(top)), level - 1) if eyes else level - 1
    return brow, middle, right - left + 1


def _dressed(drawing: lux.Drawing, hat: str) -> lux.Drawing:
    brow, middle, wide = _head(drawing.rows)
    shape = HATS[hat][wide >= _BIG_HEAD]
    brim = [left for left, dot in enumerate(shape[-1]) if dot != "."]
    left = round(middle - (brim[0] + brim[-1]) / 2)
    top = brow - len(shape) + 1
    above, before = max(0, -top), max(0, -left)
    width = max(before + len(drawing.rows[0]), before + left + len(shape[0]))
    used = list(dict.fromkeys("".join(shape).replace(".", "")))
    letters = {letter: chr(65 + len(drawing.colours) + place) for place, letter in enumerate(used)}

    def put_on(rows: list) -> list:
        canvas = [list(("." * before + row).ljust(width, ".")) for row in [""] * above + rows]
        for down, line in enumerate(shape):
            for aside, dot in enumerate(line):
                if dot != ".":
                    canvas[above + top + down][before + left + aside] = letters[dot]
        return ["".join(row) for row in canvas]

    colours = [*drawing.colours, *(_PAINTS[letter] for letter in used)]
    return drawing._replace(colours=colours, rows=put_on(drawing.rows),
                            step=put_on(drawing.step) if drawing.step else [])
