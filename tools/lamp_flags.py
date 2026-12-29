#!/usr/bin/env python3
"""Флаги лампы — ``assets/lamp/flags.txt``: полотнища по 15×9–12 точек (rob_box_project#5119).

Картинки — общественное достояние: страны — https://flagcdn.com (``/w320/jp.png``, код страны ISO), республики, города и
СССР — Wikimedia Commons. Кого мелкие детали делают неузнаваемым — звёзды, серп и молот, череп, — те нарисованы от руки
в ``lamp_flags_drawn.txt`` рядом. Имена правят прямо в наборе: пересборка их не трогает.

    python tools/lamp_flags.py flags/ assets/lamp/flags.txt

``flags/`` — папка с ``ru.png``, ``jp.png``, … — по коду из набора. Картинки нет — рисунок остаётся прежним. Строка
набора: ``jp|Япония|Японии,японский|a5a5a5 f0001e|AAAA/ABBA/…`` — код, имя страны, как ещё зовут флаг, краски A, B, … и
ряды точек. ``.`` — пусто: у Непала флаг не прямоугольный. Нужны numpy, Pillow и resvg-py; колонке — нет.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

from lamp_pixels import BRIGHT, DARK, GAMMA, NAVY, STEP, VIVID, _painted

#: Во сколько точек полотнище: выбираем то, в клетках которого краски смешались меньше всего. Рядом с флагом — древко, и
#: ему ещё качаться.
WIDTHS, HEIGHTS = (15, 14), (10, 11, 12, 9)
#: Точек картинки на клетку в каждую сторону и насколько сильнее голосуют редкие краски: крест, полумесяц, звезда.
CELL, RARE = 24, 0.45
#: Ярчайший из трёх диодов горит не слабее: тёмно-синее полотнище Франции иначе погасло бы.
DIM = 100
#: У себя от руки.
DRAWN = Path(__file__).with_name("lamp_flags_drawn.txt")


def led(colour: np.ndarray) -> tuple:
    """Краска экрана 0..1 → светодиода. Чёрное — тёмно-синее: иначе полосы Германии не было бы видно."""
    if colour.max() < DARK:
        return NAVY
    grey = colour.mean()
    lit = 255 * np.clip(grey + (colour - grey) * VIVID, 0, 1) ** GAMMA
    lit *= min(1.0, BRIGHT / max(lit.sum(), 1)) * max(1.0, DIM / max(lit.max(), 1))
    return tuple(int(min(255, STEP * round(part / STEP))) for part in lit)


def woven(picture: Image.Image) -> tuple:
    """Картинка → краски и ряды букв."""
    best = None
    for tall in HEIGHTS:
        for wide in WIDTHS:
            index, paints = _painted(picture.convert("RGBA").resize((wide * CELL, tall * CELL), Image.LANCZOS))
            whole = np.stack([index == number for number in range(len(paints))])
            shares = whole.reshape(len(paints), tall, CELL, wide, CELL).mean(axis=(2, 4))
            score = float((shares.max(axis=0) ** 2).mean()) - 0.012 * (wide == 14) - 0.006 * abs(tall - 10.5) - (
                0.02 * (tall == 9))
            if best is None or score > best[0]:
                best = score, shares, paints, whole.mean(axis=(1, 2))
    _, shares, paints, common = best
    chosen = (shares / np.maximum(common, 0.004)[:, None, None] ** RARE).argmax(axis=0)
    rows = [[None if shares[:, y, x].sum() < 0.45 else led(paints[chosen[y, x]]) for x in range(chosen.shape[1])]
            for y in range(chosen.shape[0])]
    return lettered(rows)


def lettered(rows: list) -> tuple:
    """Ряды красок → сами краски и ряды букв A, B, … по порядку появления."""
    colours = list(dict.fromkeys(dot for row in rows for dot in row if dot))
    letters = {None: ".", **{colour: chr(65 + place) for place, colour in enumerate(colours)}}
    return colours, ["".join(letters[dot] for dot in row) for row in rows]


def by_hand(path: Path) -> dict:
    """Нарисованные от руки: код, краски ``W=a5a5a5 R=ff0000``, ряды букв; между флагами — пустая строка."""
    flags = {}
    for block in path.read_text(encoding="utf-8").split("\n\n"):
        lines = [line for line in block.split("\n") if line and not line.startswith("#")]
        if lines:
            paints = {pair[0]: tuple(bytes.fromhex(pair[2:])) for pair in lines[1].split()}
            flags[lines[0]] = lettered([[paints[dot] for dot in row] for row in lines[2:]])
    return flags


def line_of(code: str, title: str, names: str, made: tuple) -> str:
    colours, rows = made
    return "|".join([code, title, names, " ".join(bytes(colour).hex() for colour in colours), "/".join(rows)])


def main() -> int:
    folder, book = map(Path, sys.argv[1:3])
    ours, lines, old = by_hand(DRAWN), [], 0
    for line in book.read_text(encoding="utf-8").splitlines():
        code, title, names, _colours, _rows = line.split("|")
        picture = folder / f"{code}.png"
        if code in ours:
            made = ours[code]
        elif picture.exists():
            made = woven(Image.open(picture))
        else:
            old += 1
            lines.append(line)
            continue
        lines.append(line_of(code, title, names, made))
    book.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"флагов {len(lines)}, от руки {len(ours)}, без картинки {old}; {book.stat().st_size // 1024} КБ")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
