"""Векторный рисунок → точки лампы. Для ``tools/lamp_figures.py``; колонке не нужен.

Клетка берёт не средний цвет — выходит грязь, — а тот, которого в ней больше всего, и загорается, если рисунок занял в
ней почти половину. Редким краскам — фора: глаз, клюв и огонёк свечи меньше клетки, но без них рисунка не узнать. Сетку
сдвигаем и чуть меняем масштаб, пока клетки не станут чище всего: тогда полосы ложатся ровно в точки.
"""

from __future__ import annotations

import io
from typing import NamedTuple, Optional

import numpy as np
import resvg_py
from PIL import Image

GAMMA = 1.8  #: у светодиодов её нет: цвет с экрана компьютера на лампе вышел бы блёклым
VIVID = 1.25  #: во сколько раз сочнее, чем на экране
STEP = 15  #: цвета ближе друг к другу на лампе не отличить
BRIGHT = 480  #: r + g + b, больше — не белее, а только жарче
DARK = 0.27  #: ярчайшая из трёх красок ниже — чёрное: контур или глаз
NAVY = (16, 24, 66)  #: контур, выходящий к краю: силуэт должен быть виден на чёрном
INK = (75, 105, 195)  #: рисунок чёрный почти целиком — паук, следы: светится вместо чёрного
MOSTLY = 0.6  #: какая доля чёрного — «почти целиком»
FAINT = (30, 24, 30)  #: темнее диод почти не виден
CANVAS = 256  #: во столько точек по ширине рисуем вектор, прежде чем разложить по клеткам
FULL = 0.44  #: какая доля клетки занята рисунком, чтобы она загорелась
COLOURS = 14  #: красок в одном рисунке, не больше
RARE = 0.3  #: насколько сильнее голосуют редкие краски
EYE = 4  #: в скольких точках глаз, не больше


class Dots(NamedTuple):
    """Рисунок точками: цвета букв A, B, … и ряды. ``.`` — пусто, ``o`` — глаз, ``x`` — прорезь. ``step`` — ряды второго
    кадра, если герой умеет шагать или махать."""

    colours: list
    rows: list
    step: list = []


def _lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB 0..1 → CIE Lab: в нём расстояние между красками похоже на то, как их различает глаз."""
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    matrix = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = linear @ matrix.T / np.array([0.9505, 1.0, 1.089])
    curve = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    lightness, red, blue = 116 * curve[..., 1] - 16, curve[..., 0] - curve[..., 1], curve[..., 1] - curve[..., 2]
    return np.stack([lightness, 500 * red, 200 * blue], -1)


def _painted(picture: Image.Image) -> tuple:
    """Рисунок → номер краски в каждой точке (−1 — прозрачно) и сами краски 0..1: самые частые из настоящих."""
    rgba = np.asarray(picture.convert("RGBA")).astype(np.int32)
    solid = rgba[..., 3] >= 128
    seen = rgba[..., :3][solid]
    packed = (seen[:, 0] << 16) | (seen[:, 1] << 8) | seen[:, 2]
    values, counts = np.unique(packed, return_counts=True)
    every = np.stack([(values >> 16) & 255, (values >> 8) & 255, values & 255], -1) / 255.0
    lab, chosen = _lab(every), []
    for place in np.argsort(-counts)[:400]:
        if chosen and (counts[place] < 0.0012 * len(packed) or len(chosen) == COLOURS):
            break
        if all(((lab[place] - lab[other]) ** 2).sum() > 30 for other in chosen):
            chosen.append(place)
    nearest = ((lab[:, None] - lab[chosen][None]) ** 2).sum(-1).argmin(1)
    index = np.full(solid.shape, -1, dtype=np.int16)
    index[solid] = nearest[np.searchsorted(values, packed)]
    return index, every[chosen]


def _summed(index: np.ndarray, count: int) -> np.ndarray:
    """Накопленные суммы по каждой краске: сколько её в любом прямоугольнике — четыре обращения."""
    layers = np.zeros((index.shape[0] + 1, index.shape[1] + 1, count), dtype=np.float32)
    for number in range(count):
        layers[1:, 1:, number] = (index == number).cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
    return layers


def _cells(layers: np.ndarray, top: float, left: float, cell: float, size: tuple) -> np.ndarray:
    """Доли красок в клетках сетки: ряды × столбцы × краски."""
    ys = np.clip(np.round(top + cell * np.arange(size[0] + 1)).astype(int), 0, layers.shape[0] - 1)
    xs = np.clip(np.round(left + cell * np.arange(size[1] + 1)).astype(int), 0, layers.shape[1] - 1)
    corner = layers[np.ix_(ys, xs)]
    return (corner[1:, 1:] - corner[:-1, 1:] - corner[1:, :-1] + corner[:-1, :-1]) / (cell * cell)


def _best_cells(index: np.ndarray, layers: np.ndarray, size: tuple) -> np.ndarray:
    """Сетка не больше ``size`` (рядов, столбцов), в клетках которой краски смешались меньше всего."""
    solid = index >= 0
    rows, columns = np.where(solid.any(axis=1))[0], np.where(solid.any(axis=0))[0]
    top, left = rows[0], columns[0]
    tall, wide = rows[-1] + 1 - top, columns[-1] + 1 - left
    best = (-1.0, None)
    for stretch in (1.0, 1.025, 1.05, 1.08):
        cell = max(tall / size[0], wide / size[1]) * stretch
        grid = tuple(max(1, int(np.ceil(side / cell - 0.05))) for side in (tall, wide))
        spare = [amount * cell - side for amount, side in zip(grid, (tall, wide))]
        for down in np.linspace(0, 1, 5):
            for right in np.linspace(0, 1, 5):
                shares = _cells(layers, top - spare[0] * down, left - spare[1] * right, cell, grid)
                purest = np.maximum(shares.max(axis=2), 1 - shares.sum(axis=2))
                best = max(best, (float((purest**2).mean()) - 0.15 * (stretch - 1), shares), key=lambda pair: pair[0])
    return best[1]


def _near(mask: np.ndarray) -> np.ndarray:
    """Клетки, у которых сверху, снизу или сбоку есть сосед из ``mask``."""
    wide = np.pad(mask, 1)
    return wide[:-2, 1:-1] | wide[2:, 1:-1] | wide[1:-1, :-2] | wide[1:-1, 2:]


def _spread(seed: np.ndarray, field: np.ndarray) -> np.ndarray:
    """``seed`` и всё, что с ним срослось внутри ``field``."""
    grown = seed & field
    while (more := field & _near(grown) & ~grown).any():
        grown |= more
    return grown


def _leds(rgb: np.ndarray, solid: np.ndarray) -> tuple:
    """Краски экрана → краски светодиодов и прорези. Чёрное у края держит силуэт, внутри — это глаза, рот, окна."""
    grey = rgb.mean(axis=2, keepdims=True)
    rgb = np.clip(grey + (rgb - grey) * VIVID, 0, 1)
    dark = solid & (rgb.max(axis=2) < DARK)
    lit = 255 * rgb**GAMMA
    if dark.sum() > MOSTLY * solid.sum():
        lit[dark], dark = INK, np.zeros_like(dark)
    lit = STEP * np.round(lit * np.minimum(1, BRIGHT / np.maximum(lit.sum(axis=2, keepdims=True), 1)) / STEP)
    outside = np.pad(~solid, 1, constant_values=True)
    edge = (outside[:-2, 1:-1] | outside[2:, 1:-1] | outside[1:-1, :-2] | outside[1:-1, 2:]) & solid
    contour = _spread(edge, dark)
    faint = solid & ~dark & (lit.max(axis=2) < 45)
    lit[faint] = np.maximum(lit[faint], FAINT)
    lit[contour] = NAVY
    return lit.astype(int), dark & ~contour


def _eyes(holes: np.ndarray) -> np.ndarray:
    """Какие из прорезей — глаза: маленькие и в верхней части."""
    eyes, left = np.zeros_like(holes), holes.copy()
    while left.any():
        seed = np.zeros_like(holes)
        seed[tuple(np.argwhere(left)[0])] = True
        spot = _spread(seed, left)
        left &= ~spot
        if spot.sum() <= EYE and np.argwhere(spot)[:, 0].mean() < 0.62 * len(holes):
            eyes |= spot
    return eyes


def traced(svg: str, sizes: tuple, alive: bool) -> list:
    """Вектор → точки в каждом из размеров ``(рядов, столбцов)``. ``alive`` — у рисунка бывают глаза."""
    picture = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=svg, width=CANVAS))))
    index, palette = _painted(picture)
    layers = _summed(index, len(palette))
    # Редкая краска голосует сильнее, а близкие — вместе: два оттенка рыжего не проиграют одному чёрному контуру
    area = np.array([(index == number).sum() for number in range(len(palette))]) / (index >= 0).sum()
    lab = _lab(palette)
    akin = np.exp(-((lab[:, None] - lab[None]) ** 2).sum(-1) / (2 * 12.0**2))
    made = (
        _dotted(_best_cells(index, layers, size), palette, (1 / (area + 0.03)) ** RARE, akin, alive) for size in sizes
    )
    return [dots for dots in made if dots]


def _dotted(
    shares: np.ndarray, palette: np.ndarray, weight: np.ndarray, akin: np.ndarray, alive: bool
) -> Optional[Dots]:
    """Клетки с долями красок → точки цветами светодиодов."""
    votes = (shares * weight) @ akin
    votes[shares <= 0.05] = 0
    solid = shares.sum(axis=2) >= FULL
    if not solid.any():
        return None
    rows, columns = np.where(solid.any(axis=1))[0], np.where(solid.any(axis=0))[0]
    part = np.s_[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
    solid = solid[part]
    lit, holes = _leds(palette[votes.argmax(axis=2)][part], solid)
    eyes = _eyes(holes) if alive else np.zeros_like(holes)

    colours, drawn = [], []
    for row in range(solid.shape[0]):
        line = ""
        for column in range(solid.shape[1]):
            colour = tuple(int(led) for led in lit[row, column])
            if not solid[row, column]:
                line += "."
            elif holes[row, column]:
                line += "o" if eyes[row, column] else "x"
            else:
                if colour not in colours:
                    colours.append(colour)
                line += chr(65 + colours.index(colour))
        drawn.append(line)
    return Dots(colours, drawn) if colours else None
