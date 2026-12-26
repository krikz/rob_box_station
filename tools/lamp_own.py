"""Фигурки, нарисованные от руки: ``tools/lamp_drawn.txt`` → точки. Как устроен файл, сказано в нём самом."""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

from lamp_pixels import Dots


class Own(NamedTuple):
    """Фигурка из файла: чья она (эмодзи или своё имя), русские имена своей и рисунки от мелкого к крупному."""

    marks: list
    names: list
    dots: list


_PAINT = re.compile(r"([A-Zo])=([0-9a-f]{6}|[A-Z])")


def _dots(rows: list, paints: dict) -> Dots:
    """Ряды с буквами красок → точки с буквами по порядку. После ``~7`` — второй кадр, с седьмого ряда."""
    turn = next((place for place, row in enumerate(rows) if row[0] == "~"), len(rows))
    still, step = rows[:turn], rows[turn + 1:]
    if step:
        first = int(rows[turn][1:])
        step = still[:first] + step + still[first + len(step):]
    width = max(map(len, still + step))
    eye = paints.get("o", "o")
    still, step = ([row.ljust(width, ".").replace("o", eye) for row in part] for part in (still, step))
    if step and len(step) != len(still):
        raise ValueError(f"второй кадр другой высоты: {rows}")
    used = [letter for letter in dict.fromkeys("".join(still + step)) if letter not in ".ox"]
    letters = {letter: chr(65 + place) for place, letter in enumerate(used)}

    def lettered(part: list) -> list:
        return ["".join(letters.get(dot, dot) for dot in row) for row in part]

    return Dots([tuple(bytes.fromhex(paints[letter])) for letter in used], lettered(still), lettered(step))


def own_figures(path: Path) -> list:
    """Все фигурки файла."""
    common, found, arts = {}, [], {}
    for block in re.split(r"(?m)^= ", path.read_text(encoding="utf-8")):
        lines = [line.rstrip() for line in block.splitlines() if line[:1] != "#"]
        if not found and not common:  # до первой фигурки — общие краски
            common = {letter: paint for line in lines if line[:1] == "!" for letter, paint in _PAINT.findall(line)}
            continue
        head, *body = lines
        paints, rows, like = dict(common), [[]], ""
        for line in body:
            if line.startswith("like "):
                like = line[5:]
            elif _PAINT.match(line):
                paints.update(_PAINT.findall(line))
            elif line:
                rows[-1].append(line)
            elif rows[-1]:
                rows.append([])
        rows = arts[like] if like else [drawing for drawing in rows if drawing]
        words = head.split()
        own_name = words[0].isascii()
        marks = words[:1] if own_name else words
        arts[marks[0]] = rows
        names = [name.strip() for name in head.partition(" ")[2].split(",")] if own_name else []
        found.append(Own(marks, names, [_dots(drawing, paints) for drawing in rows]))
    return found
