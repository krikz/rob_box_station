#!/usr/bin/env python3
"""Картинка «Фрактал» для лампы — ``assets/lamp/fraktal.lux``: бесконечное приближение множества Мандельброта.

    python tools/lamp_fractal.py assets/lamp/fraktal.lux

Рядом с большим «жуком», на его игле, сидит такой же, но в 52 раза меньше. Кадры идут от большого к маленькому, а
последний переходит в первый: приближаемся без конца. Точка тем ярче, чем ближе она к краю множества, — считая в точках
экрана, поэтому рисунок одинаково чёткий на любом приближении. Написать такое на языке лампы нельзя: нет ни циклов, ни
своих переменных, и модель вместо фрактала рисовала шум. Нужен numpy; колонке — нет.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy

#: «Жук» целиком на одной стороне лампы: сколько в ней точек, где середина и каков шаг точки.
SIDE, MIDDLE, PITCH = 16, complex(-0.75, 0), 0.156
#: Малый «жук»: где он и во сколько раз меньше.
SMALL, SMALLER = complex(-1.7548776662466927, 0), 1 / 52.5
FRAMES = 14
#: Проб на точку по каждой стороне и шагов на пробу.
SAMPLES, STEPS = 6, 500
#: Краски от края множества прочь; N — внутри него и совсем вдали.
GLOW = {"A": (235, 160, 35), "B": (215, 78, 0), "C": (185, 20, 0), "D": (135, 0, 36), "E": (85, 0, 85),
        "F": (46, 0, 100), "G": (22, 0, 76), "H": (8, 0, 46), "N": (0, 0, 0)}

HEAD = """// Фрактал | множество Мандельброта, Мандельброт, фракталы, фрактал Мандельброта
effect "Фрактал"

clock {
  enabled = 0
}
"""
SCENE = """
for k = 0; k < 32; k = k + 16 {
layer now {
  use fractal
  x = k
  frame = floor(t * 1.5)
}
layer nearer {
  use fractal
  x = k
  frame = floor(t * 1.5) + 1
  alpha = smoothstep(0, 1, fract(t * 1.5))
}
}
"""


def frame(middle: complex, pitch: float) -> list:
    """Один кадр буквами палитры."""
    inside_dot = (numpy.arange(SAMPLES) + 0.5) / SAMPLES - 0.5
    line = (numpy.arange(SIDE) - (SIDE - 1) / 2)[:, None] + inside_dot
    point = middle + pitch * (line[None, :, None, :] + 1j * line[:, None, :, None])
    value, slope = numpy.zeros_like(point), numpy.zeros_like(point)
    far, held = numpy.zeros(point.shape), numpy.ones(point.shape, bool)
    for _ in range(STEPS):
        slope[held] = 2 * value[held] * slope[held] + 1
        value[held] = value[held] ** 2 + point[held]
        gone = held & (abs(value) > 1e3)
        size = abs(value[gone])
        far[gone] = size * numpy.log(size) / abs(slope[gone]) / pitch  # до множества, в точках экрана
        held &= ~gone
    inside = held.mean(axis=(2, 3))
    level = (numpy.log2(1 + far).mean(axis=(2, 3)) / 3.2) ** 0.8 + 0.6 * inside
    level[inside > 0.75] = 1
    letters, last = list(GLOW), len(GLOW) - 1
    return ["".join(letters[min(int(part * last), last)] for part in row) for row in level]


def frames() -> list:
    """Кадры от большого «жука» к малому, каждый ближе прежнего в одно и то же число раз."""
    still = SMALL / (1 - SMALLER)  # эта точка стоит на месте: у малого «жука» она там же, где у большого
    nearer = [SMALLER ** (number / FRAMES) for number in range(FRAMES)]
    return [frame(still + (MIDDLE - still) * share, PITCH * share) for share in nearer]


def picture() -> str:
    palette = "".join(f"  {letter} = rgb({red}, {green}, {blue})\n" for letter, (red, green, blue) in GLOW.items())
    drawn = "".join('  frame f{} {{\n  bitmap """\n{}  """\n  }}\n'.format(
        number, "".join(f"  {row}\n" for row in rows)) for number, rows in enumerate(frames()))
    return f"{HEAD}\npalette fractal {{\n{palette}}}\nsprite fractal palette fractal {{\n{drawn}}}\n{SCENE}"


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(picture(), encoding="utf-8", newline="\n")
