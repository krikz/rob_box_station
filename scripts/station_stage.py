"""Сцена лампы: слои программы на Lux, места действия, погода и свет без героя.

Кто на сцене и что делает, решает :mod:`station_scene`. Экран — трубка 32×16; сценка шириной 16 точек стоит на ней
дважды, чтобы её видели с обеих сторон. Декорации здесь темнее героя, а его место — посередине — оставляют пустым."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_lux as lux

#: Экран: по кругу 32 точки, сценка — половина; 16 точек в высоту.
ROUND, WIDE, TALL = 32, 16, 16
#: Слоёв у программы не больше; частицам достаётся то, что осталось.
LAYERS = 64
#: Кто идёт, бежит, едет, плывёт и летит, движется вокруг лампы: столько точек в секунду. До 27.12 он стоял, а мимо
#: бежал мир, и человек трижды просил танк поехать: на ровной траве не видно, что бежит она.
AROUND = {"walk": 2.5, "run": 6, "ride": 5, "swim": 2.5, "fly": 4}
#: А мимо того, кто прыгает с трамплина, мир бежит: трамплин подъезжает раз в три секунды.
PACE = {"flip": 16 / 3}


class Actor(NamedTuple):
    """Кто на сцене: рисунок, цвет, куда смотрит и где его левый верхний угол (вместе с каймой)."""

    name: str
    drawing: lux.Drawing
    paint: str = ""
    right: bool = False
    left: float = 0
    top: float = 0

    @property
    def width(self) -> int:
        return len(self.drawing.rows[0]) + 2

    @property
    def height(self) -> int:
        return len(self.drawing.rows) + 1

    @property
    def middle(self) -> float:
        return self.left + self.width / 2

    @property
    def front(self) -> float:
        """Столбец, где у него лицо."""
        return self.left + (self.width - 2 if self.right else 1)

    @property
    def alive(self) -> bool:
        return self.drawing.alive


class Stage:
    """Программа, которая собирается слой за слоем."""

    def __init__(self, book: Path, tempo: float = 1) -> None:
        """``tempo`` — во сколько раз быстрее идёт всё, кроме надписи: её надо успеть прочесть."""
        self.book, self.tempo = book, tempo
        self.sprites: dict = {"dot": lux.DOT}
        self.parts: list = []
        self.count = 0
        #: Куда едет то, что рисуется с двух сторон: добавка к столбцу. Декорации ставят раньше, они на месте.
        self.going = ""
        #: На сколько глубже обычного ложатся слои и на сколько точек в сторону от героя отходит середина света: так
        #: свет без героя становится фоном за ним (:func:`behind`).
        self.depth = self.aside = 0

    def layer(self, use: str, *lines: str, times: int = 1, step: int = 1) -> None:
        """Слой; ``times`` — столько раз, с ``k`` от нуля через ``step``."""
        if self.depth:
            own = next((float(line[4:]) for line in lines if line.startswith("z = ")), 0)
            lines = (*(line for line in lines if not line.startswith("z = ")), f"z = {own - self.depth:g}")
        body = lux.layer(f"part{len(self.parts)}", use, *lines)
        if self.tempo != 1 and use != "words":
            body = re.sub(r"\bt\b", f"(t * {self.tempo:g})", body)
        self.count += times
        self.parts.append(body if times == 1 else f"for k = 0; k < {times * step}; k = k + {step} {{\n{body}}}\n")

    def field(self, colour: str, alpha: str = "", z: float = -5) -> None:
        """Слой во весь экран: форма — в ``alpha``, она и цвет считаются для каждой точки."""
        self.layer("dot", "scale = 32", f"color {colour}", *([f"alpha = {alpha}"] if alpha else []), f"z = {z:g}")

    def twice(self, use: str, left: str, *lines: str) -> None:
        """Слой с обеих сторон лампы."""
        self.layer(use, f"x = k + {left}{self.going}", *lines, times=2, step=WIDE)

    def motes(self, number: int, left: str, top: str, *lines: str, use: str = "dot", speed: float = 1.0) -> None:
        """Частицы с обеих сторон лампы. ``{p}`` — доля пути частицы 0..1, ``{n}`` — её номер."""
        number = max(3, min(number, (LAYERS - self.count) // 2))
        path = f"fract(t * {speed:g} + k * {1 / number:.4f})"

        def spelled(line: str) -> str:
            return line.replace("{p}", path).replace("{n}", f"(k % {number})")

        self.layer(use, spelled(f"x = floor(k / {number}) * 16 + {left}{self.going}"), spelled(f"y = {top}"),
                   *map(spelled, lines), times=2 * number)

    def cast(self, actor: Actor, right: Optional[bool] = None) -> str:
        """Рисунок того, кто выходит на сцену. Отдаёт имя спрайта. Флаги и цифры не зеркалим."""
        right = (actor.right if right is None else right) and not actor.drawing.upright
        name = actor.name + "_right" * right
        self.sprites.setdefault(name, lux.declared(name, actor.drawing, right, actor.paint))
        return name

    def prop(self, slug: str, height: int) -> Actor:
        """Декорация из набора: дерево, облако, кактус."""
        return Actor(f"prop_{slug}_{height}", lux.fitting(lux.figure_by_slug(self.book, slug), WIDE, height + 1))

    def program(self, title: str) -> str:
        quoted = re.sub(r'["\\\n]', " ", title).strip() or "Рисунок"
        return "\n".join([f'effect "{quoted}"\n', lux.NO_CLOCK, *self.sprites.values(), *self.parts])


def drift(speed: float, right: bool) -> str:
    """Столбец узора, который едет мимо героя: тот смотрит вправо — узор едет влево."""
    if not speed:
        return "x"
    return f"(x + t * {speed:g})" if right else f"(x + 32 - fmod(t * {speed:g}, 32))"


def passing(place: str, speed: float, right: bool) -> str:
    """То же для предмета: где он сейчас, если в начале был в ``place``."""
    return f"x = {place}" + (f" {'-' if right else '+'} t * {speed:g}" if speed else "")


# ------------------------------------------------------------------ небо

LIGHTS = {"day": "rgb(2, 24 + 18 * ny, 76)", "sunset": "rgb(24 + 90 * ny, 30 * ny, 54 - 44 * ny)",
          "night": "rgb(0, 2, 16)"}
#: Что бывает вверху: слово из листа → фигурка.
SKY = {"sun": "sun", "moon": "crescent_moon", "full_moon": "full_moon", "cloud": "cloud", "star": "star",
       "planet": "ringed_planet", "rainbow": "rainbow"}


def sky(stage: Stage, light: str) -> None:
    if light:
        stage.field(LIGHTS[light], z=-20)


def heaven(stage: Stage, what: str, right: bool) -> None:
    """Солнце, луна или облако — в верхнем углу, за спиной героя."""
    if what:
        prop = stage.prop(SKY[what], 6)
        stage.twice(stage.cast(prop), f"{0 if right else WIDE - prop.width}", "y = 0", "alpha = 0.8", "z = -13")


def big_sun(stage: Stage, light: str, top: int) -> None:
    """Вид без героя: большое солнце садится за край."""
    stage.sprites["disc"] = lux.sprite("disc", "..#####..", ".#######.", *["#########"] * 4, ".#######.", "..#####..")
    colour = {"sunset": "rgb(255, 90 + 6 * (y - 4), 0)", "day": "rgb(255, 170, 40)", "night": "rgb(150, 155, 175)"}
    stage.twice("disc", "4", f"y = {top}", f"color {colour[light]}", "z = -18")


# ------------------------------------------------------------------ места: слои и где у места земля


def _grass(stage: Stage, speed: float, right: bool, colour: str = "rgb(16, 74, 8)") -> int:
    stage.field(colour, f"step(14 - step(0.6, fract(sin(floor({drift(speed, right)}) * 5) * 7)), y)")
    return 14


def _field(stage: Stage, speed: float, right: bool, _light: str) -> int:
    stage.layer("dot", passing("k * 9 + 3", speed, right), "y = 13", "color hsv(k * 97, 0.9, 0.9)", "z = -4", times=4)
    return _grass(stage, speed, right)


def _forest(stage: Stage, speed: float, right: bool, _light: str) -> int:
    trees = stage.cast(stage.prop("evergreen_tree", 11))
    stage.layer(trees, passing("k * 8 + 2", speed / 2, right), "y = 3", "alpha = 0.4", "z = -8", times=4)
    return _grass(stage, speed, right, "rgb(12, 52, 10)")


def _garden(stage: Stage, speed: float, right: bool, _light: str) -> int:
    for number, (slug, height) in enumerate((("tulip", 9), ("sunflower", 9), ("blossom", 6))):
        stage.layer(stage.cast(stage.prop(slug, height)), passing(f"k * 16 + {number * 5}", speed, right),
                    f"y = {13 - height}", "alpha = 0.35", "z = -7", times=2)
    return _grass(stage, speed, right)


def _peaks(stage: Stage, speed: float, right: bool) -> None:
    ridge = f"3 + abs(fmod({drift(speed / 4, right)} + 8, 16) - 8) * 0.9"
    stage.field("rgb(38, 42, 88)", f"step({ridge}, y)", -12)
    stage.field("rgb(120, 132, 160)", f"step({ridge}, y) * step(y, 6)", -11)


def _mountains(stage: Stage, speed: float, right: bool, _light: str) -> int:
    _peaks(stage, speed, right)
    return _grass(stage, speed, right, "rgb(24, 60, 14)")


def _slope(stage: Stage, speed: float, right: bool, _light: str) -> int:
    _peaks(stage, speed, right)
    stage.field("rgb(80, 95, 125)", f"step(13 + 0.7 * sin({drift(speed, right)} * pi / 8), y)")
    return 13


def _snow(stage: Stage, speed: float, right: bool, _light: str) -> int:
    trees = stage.cast(stage.prop("evergreen_tree", 9))
    stage.layer(trees, passing("k * 11", speed / 2, right), "y = 4", "alpha = 0.45", "z = -8", times=3)
    stage.field("rgb(84, 98, 126)", f"step(13.4 + 0.7 * sin({drift(speed, right)} * pi / 8), y)")
    return 14


def _ice(stage: Stage, _speed: float, _right: bool, light: str) -> int:
    _sea(stage, 1, True, light)
    for middle in (7.5, 23.5):
        stage.field("rgb(110, 140, 170)", f"step(abs(x - {middle:g}), 6.5) * step(12, y) * step(y, 13)", 3.5)
    return 12


def _desert(stage: Stage, speed: float, right: bool, _light: str) -> int:
    cactus = stage.cast(stage.prop("cactus", 9))
    stage.layer(cactus, passing("k * 16 + 12", speed, right), "y = 4", "alpha = 0.45", "z = -8", times=2)
    stage.field("rgb(110, 62, 8)", f"step(13 + sin({drift(speed * 0.6, right)} * pi / 8), y)")
    return 13


def _beach(stage: Stage, speed: float, right: bool, _light: str) -> int:
    palm = stage.cast(stage.prop("palm_tree", 11))
    stage.field("rgb(0, 60, 110)", "step(10 + 0.6 * sin(nx * 2 * pi * 4 + t * 2), y)", -12)
    stage.layer(palm, passing("k * 16 + 10", speed, right), "y = 2", "alpha = 0.5", "z = -8", times=2)
    stage.field("rgb(125, 82, 18)", "step(13, y)")
    return 13


def _sea(stage: Stage, speed: float, right: bool, _light: str) -> int:
    wave = f"1.1 * sin({drift(speed + 1, right)} * pi / 5.3333 + t)"
    stage.field("rgb(0, 28 + 26 * (1 - ny), 104)", f"step(11.5 + {wave}, y)", 2)
    stage.field("rgb(110, 160, 180)", f"step(abs(y - 11.5 - {wave}), 0.55)", 3)
    return 13


def _underwater(stage: Stage, _speed: float, _right: bool, _light: str) -> int:
    stage.field("rgb(0, 34 - 26 * ny, 96 - 50 * ny)", z=-20)
    stage.field("rgb(0, 60, 80)", "0.5 * (1 - ny) * step(0.4, sin(nx * 2 * pi * 4 + ny * 2.5 + t * 0.4))", -15)
    stage.layer("dot", "x = floor(k / 4) * 8 + 2 + sin(t * 1.3 + k % 4 * 0.8) * 0.3 * (k % 4)", "y = 15 - k % 4",
                "color rgb(0, 120, 40)", "smooth = 1", "z = -10", times=16)
    return 15


def _clouds(stage: Stage, speed: float, right: bool, light: str) -> int:
    sky(stage, "" if light else "day")
    cloud = stage.cast(stage.prop("cloud", 6))
    for number, (top, depth) in enumerate(((0, 0.6), (12, 1.4))):  # над героем и под ним, а он — на чистом небе
        stage.layer(cloud, passing(f"k * 16 + {number * 7}", max(2, speed) * depth, right), f"y = {top}",
                    "alpha = 0.3", f"z = {-10 + number * 14}", times=2)
    return 15


def _space(stage: Stage, speed: float, right: bool, _light: str) -> int:
    stage.layer("dot", passing("k * 11", max(1.5, speed) * 0.6, right), "y = fmod(k * 7 + 2, 16)",
                "color rgb(150, 160, 190)", "alpha = 0.35 + 0.6 * abs(sin(t * 0.8 + k * 1.9))", "z = -15", times=10)
    return 15


def _city(stage: Stage, speed: float, right: bool, _light: str) -> int:
    across = drift(speed * 0.4, right)
    roof = f"3 * sin(floor({across} / 4) * 2.4)"
    window = (f"step(1, {across} % 4) * step({across} % 4, 2.9) * step(floor(y) % 2, 0)"
              f" * step(0.4, fract(sin(floor({across} / 4) * 5 + floor(y / 2) * 3) * 7))")
    stage.field("rgb(18, 20, 58)", f"step(7 + {roof}, y)", -10)
    stage.field("rgb(200, 125, 20)", f"step(8 + {roof}, y) * {window}", -9)
    stage.field("rgb(34, 36, 50)", "step(14, y)")
    return 14


def _road(stage: Stage, speed: float, right: bool, _light: str) -> int:
    stage.field("rgb(34, 36, 50)", "step(13, y)")
    stage.field("rgb(190, 160, 50)", f"step(abs(y - 14), 0.4) * step(fract({drift(speed, right)} / 8), 0.5)", -4)
    return 13


def _rails(stage: Stage, speed: float, right: bool, _light: str) -> int:
    stage.field("rgb(110, 60, 20)", f"step(14.5, y) * step(fract({drift(speed, right)} / 4), 0.5)")
    stage.field("rgb(110, 115, 135)", "step(abs(y - 14), 0.4)", -4)
    return 14


def _floor(stage: Stage, speed: float, right: bool, _light: str) -> int:
    stage.field("rgb(90, 42, 8)", "step(14, y)")
    stage.field("rgb(50, 20, 2)", f"step(14, y) * step(fract({drift(speed, right)} / 4), 0.25)", -4)
    return 14


def _holiday(stage: Stage, speed: float, right: bool, light: str) -> int:
    """Комната, а между сценками — новогодняя ёлка: её видно и за спиной героя, и поверх двоих."""
    ground = _floor(stage, speed, right, light)
    tree = stage.prop("christmas_tree", 14)
    lights = lux.stepping(tree.drawing, 1.5)
    stage.twice(stage.cast(tree), f"{WIDE - tree.width / 2:g}", "y = 0", "alpha = 0.85", "z = -8", lights)
    return ground


def _disco(stage: Stage, _speed: float, _right: bool, _light: str) -> int:
    stage.field("hsv(floor(x / 4) * 77 + floor(t * 3) * 50, 1, 0.85)", "step(14, y)")
    beam = "step(abs(fmod(x + (y - 4) * sin(t * 1.3) * 0.7 + 32, 8) - 4), 0.8)"
    stage.field("hsv(t * 90 + x * 11, 1, 0.5)", f"0.75 * {beam} * (1 - ny)", -12)
    return 14


def _castle(stage: Stage, speed: float, right: bool, _light: str) -> int:
    castle = stage.cast(stage.prop("castle", 14))
    stage.layer(castle, passing("k * 16 + 8", speed * 0.4, right), "y = 0", "alpha = 0.2", "z = -9", times=2)
    return _grass(stage, speed, right)


def _lava(stage: Stage, speed: float, right: bool, _light: str) -> int:
    wave = f"0.8 * sin({drift(speed + 1, right)} * pi / 4 + t)"
    stage.field("hsv(4 + 26 * noise(x * 0.4, y * 0.5, t * 0.8), 1, 0.7)", f"step(13 + {wave}, y)")
    stage.motes(5, "fmod({n} * 7 + 2, 16)", "13 - 9 * {p}", "color rgb(255, 90, 0)", "alpha = 1 - {p}", "z = -6",
                speed=0.4)
    return 13


PLACES: dict[str, Callable] = {
    "field": _field, "forest": _forest, "garden": _garden, "mountains": _mountains, "slope": _slope, "snow": _snow,
    "ice": _ice, "desert": _desert, "beach": _beach, "sea": _sea, "underwater": _underwater, "clouds": _clouds,
    "space": _space, "city": _city, "road": _road, "rails": _rails, "floor": _floor, "holiday": _holiday,
    "disco": _disco,
    "castle": _castle, "lava": _lava,
}
#: Где не стоят, а парят: герой — посередине высоты.
AIRY = ("", "space", "clouds", "underwater")

# ------------------------------------------------------------------ погода


def _rain(stage: Stage) -> None:
    stage.layer("dot", "x = k * 13 - t * 2", "y = fmod(t * (11 + k % 3) + k * 7, 17) - 1", "color rgb(40, 100, 220)",
                "z = 7", times=14)


def _storm(stage: Stage) -> None:
    flash = "step(0.9, fract(t * 0.4))"
    stage.field(f"rgb(46 + 110 * {flash}, 50 + 110 * {flash}, 84 + 90 * {flash})",
                "step(y, 1.5 + sin(nx * 2 * pi * 3 + t * 0.5) + sin(nx * 2 * pi * 5 - t * 0.3))", 8)
    stage.sprites["bolt"] = lux.sprite("bolt", "..##", ".##.", "####", "..#.", ".#..", "#...")
    stage.twice("bolt", "2 + 9 * step(0.5, fract(t * 0.2))", "y = 2", "color rgb(255, 210, 60)", f"visible = {flash}",
                "z = -7")
    _rain(stage)


def _snowfall(stage: Stage) -> None:
    stage.layer("dot", "x = k * 7 + 1.5 * sin(t * 0.7 + k)", "y = fmod(t * 2.5 + k * 5, 17) - 1",
                "color rgb(140, 155, 180)", "smooth = 1", "z = 7", times=13)


def _fog(stage: Stage) -> None:
    stage.field("rgb(70, 78, 92)", "0.75 * smoothstep(0.35, 0.8, noise(nx * 6, y * 0.35, t * 0.35))"
                " * smoothstep(2, 12, y)", 7)


def _falling(stage: Stage, colour: str) -> None:
    stage.layer("dot", "x = k * 9 + 2.5 * sin(t * 1.1 + k)", "y = fmod(t * 2.2 + k * 5, 17) - 1", f"color {colour}",
                "smooth = 1", "z = 7", times=11)


def _confetti(stage: Stage) -> None:
    stage.layer("dot", "x = k * 11 + sin(t * 2 + k)", "y = fmod(t * (3 + k % 3) + k * 5, 17) - 1",
                "color hsv(k * 67, 1, 1)", "z = 7", times=16)


def _stars(stage: Stage) -> None:
    stage.layer("dot", "x = k * 11 + 3", "y = fmod(k * 5, 11)", "color rgb(165, 170, 190)",
                "alpha = 0.15 + 0.8 * abs(sin(t * 0.8 + k * 1.9))", "z = -15", times=12)


def _aurora(stage: Stage) -> None:
    band = "4 + 2 * sin(nx * 2 * pi * 2 + t * 0.5) + sin(nx * 2 * pi * 3 - t * 0.3)"
    stage.field("hsv(140 + 90 * ny + 30 * sin(nx * 2 * pi + t * 0.3), 1, 0.6)",
                f"clamp(1 - abs(y - {band}) / 3.5, 0, 1)", -14)


def _hearts(stage: Stage, number: int = 6) -> None:
    stage.sprites["heart"] = lux.sprite("heart", "#.#", "###", ".#.")
    stage.layer("heart", "x = k * 11 + 1.5 * sin(t + k)", "y = 16 - fmod(t * (2 + k % 3) + k * 5, 20)",
                "color hsv(345 + 10 * (k % 2), 1, 0.9)", "alpha = 0.8", "z = -7", times=number)


def _fireworks(stage: Stage, rays: int = 10, z: int = -14, paints: tuple = ()) -> None:
    """Салют: с двух сторон лампы, в разное время и разными цветами."""
    phase = f"t * 0.45 + floor(k / {rays}) * 0.5"
    when, which, turn = f"fract({phase})", f"floor({phase})", f"k * {6.2832 / rays:.4f}"
    colour = f"hsv({which} * 77 + floor(k / {rays}) * 120, 0.9, 1)"
    if paints:
        colour = _mixed(list(paints), 1, f"{which} % 2")
    stage.layer("dot", f"x = floor(k / {rays}) * 16 + 4 + {which} % 3 * 4 + 6 * sqrt({when}) * cos({turn})",
                f"y = 5 + 5 * sqrt({when}) * sin({turn}) + 2 * {when} * {when}", f"color {colour}",
                f"alpha = 1 - {when}", "smooth = 1", f"z = {z}", times=2 * rays)


WEATHER: dict[str, Callable] = {
    "rain": _rain, "storm": _storm, "snow": _snowfall, "fog": _fog, "confetti": _confetti, "stars": _stars,
    "aurora": _aurora, "hearts": _hearts, "fireworks": _fireworks,
    "leaves": lambda stage: _falling(stage, "hsv(8 + 34 * fract(k * 0.37), 1, 0.9)"),
    "petals": lambda stage: _falling(stage, "hsv(335 + 15 * fract(k * 0.37), 0.65, 0.9)"),
}

# ------------------------------------------------------------------ свет без героя: сцена и цвета, если их назвали

#: Цвет по датчику лампы, угол на цветовом круге: от синего к красному. Датчик внутри, рядом с диодами: в комнате 23°, а
#: он показывает 30–33 (замер 27.12), и это посередине — зелёный.
SENSORS = {"temp": "clamp((38 - temp()) * 14, 0, 230)", "humidity": "clamp(4 * humidity() - 40, 10, 230)"}


def _tint(paints: list, place: int, spare: str) -> tuple:
    return lux.PAINTS[paints[place % len(paints)] if paints else spare]


def _rgb(colour: tuple, share: float = 1.0) -> str:
    return "rgb({}, {}, {})".format(*(round(part * share) for part in colour))


def _mixed(paints: list, share: float, by: str, *spare: str) -> str:
    """Цвет, который переливается между двумя красками: ``by`` — 0..1. Вместо красок может быть датчик."""
    if paints and paints[0] in SENSORS:
        return f"hsv({SENSORS[paints[0]]} + 30 * ({by}), 1, {share:g})"
    one, two = (_tint(paints, place, spare[place] if spare else "") for place in (0, 1))
    return "rgb({})".format(", ".join(
        f"mix({round(first * share)}, {round(last * share)}, {by})" for first, last in zip(one, two)))


def _named_paints(paints: list) -> list:
    """Краски без датчиков: рисунку, у которого цвета посчитаны заранее, датчик не подставить."""
    return [paint for paint in paints if paint not in SENSORS]


def _show_waves(stage: Stage, paints: list) -> None:
    by = "0.5 + 0.25 * sin(nx * 2 * pi * 2 + t) + 0.25 * sin(ny * 5 - t * 1.3 + nx * 2 * pi)"
    stage.field(_mixed(paints, 0.6, by, "blue", "purple"))


def _show_glow(stage: Stage, paints: list) -> None:
    stage.field(_mixed(paints, 0.55, "0.5 + 0.5 * sin(nx * 2 * pi + t * 0.4)", "orange", "red"),
                "0.7 + 0.3 * sin(t * 0.9)")


def _show_fire(stage: Stage, paints: list) -> None:
    heat = "clamp(ny * 2.2 - 1.3 + 1.1 * noise(nx * 12, y * 0.3 + t * 3, t), 0, 1)"
    flame = f"hsv(4 + 34 * {heat} * {heat}, 1, {heat})"
    if _named_paints(paints):
        colour = lux.PAINTS[_named_paints(paints)[0]]
        flame = "rgb({})".format(", ".join(f"{part} * {heat} + 90 * pow({heat}, 4)" for part in colour))
    stage.field(flame)


def _show_disco(stage: Stage, _paints: list) -> None:
    lit = "step(0.45, fract(sin(floor(x / 4) * 3 + floor(y / 4) * 5 + floor(t * 2)) * 9))"
    stage.field(f"hsv(floor(x / 4) * 47 + floor(y / 4) * 90 + floor(t * 2) * 60, 1, 0.75 * {lit})")


def _show_lava(stage: Stage, paints: list) -> None:
    """Лава-лампа: капли воска всплывают, сливаются и тонут, а внизу и под крышкой — его запас."""
    wax = ["pow(max(0, y - 11.5) * 0.3, 2)", "pow(max(0, 2.5 - y) * 0.3, 2)"]
    for number, (size, pace) in enumerate(((3.4, 0.22), (2.5, 0.33), (3, 0.28), (3.4, 0.25), (2.5, 0.36), (3, 0.3))):
        across = f"{2.7 + 5.33 * number:.1f} + 1.6 * sin(t * {0.19 + 0.05 * (number % 3):.2f} + {1.7 * number:.1f})"
        up = f"8 + 7.5 * sin(t * {pace:g} + {2.4 * number:.1f})"
        wax.append(f"pow({size:g} / (0.8 + dist(x, y, {across}, {up})), 2)")
    named = _named_paints(paints)
    stage.field(_mixed(named[::-1], 0.14, "ny") if named else "rgb(34 + 30 * ny, 0, 46 - 26 * ny)", z=-9)
    stage.field(_mixed(paints, 1, "1 - ny") if paints else "hsv(8 + 34 * (1 - ny), 1, 1)",
                f"smoothstep(0.75, 1.2, {' + '.join(wax)})")


def _show_rain(stage: Stage, _paints: list) -> None:
    stage.field("rgb(0, 4, 18)")
    stage.layer("dot", "x = k * 7", "y = fmod(t * (1.5 + k % 4 * 0.9) + k * 5, 19) - 1", "color rgb(60, 120, 220)",
                "smooth = 1", times=20)


def _show_stars(stage: Stage, _paints: list) -> None:
    stage.layer("dot", "x = k * 13 + 3", "y = fmod(k * 7, 16)", "color hsv(210 + 40 * (k % 2), 0.35, 0.9)",
                "alpha = 0.1 + 0.9 * pow(abs(sin(t * 0.7 + k * 1.9)), 3)", times=26)
    fall = "fract(t * 0.22)"  # и падающая звезда с хвостом
    stage.layer("dot", f"x = 30 - 40 * {fall} - k", f"y = 2 + 12 * {fall} - k * 0.35", "color rgb(170, 180, 200)",
                "alpha = 1 - k / 6", "smooth = 1", f"visible = step({fall}, 0.4)", times=6)


def _show_waterfall(stage: Stage, paints: list) -> None:
    stage.field(_mixed(paints, 0.75, "noise(floor(x) * 1.7, y * 0.35 - t * 6, 0)", "blue", "cyan"),
                "0.35 + 0.65 * noise(floor(x) * 2.3, y * 0.5 - t * 8, 3)")
    stage.field("rgb(140, 165, 185)", "step(12.5 + noise(x * 0.9, t * 3, 0) * 2, y)", -4)


def _show_equalizer(stage: Stage, paints: list) -> None:
    bar = "floor(x / 2)"
    height = (f"3 + 6 * abs(sin(t * (2 + {bar} % 3) + {bar} * 1.7))"
              f" + 5 * abs(sin(t * 4.1 + {bar} * 2.9)) * pow(1 - fract(t * 2), 2)")
    colour = _mixed(paints, 1, "1 - ny") if len(paints) > 1 or set(paints) & set(SENSORS) else "hsv(ny * 130, 1, 0.9)"
    stage.field(colour, f"step(16 - ({height}), y)")


def _show_matrix(stage: Stage, _paints: list) -> None:
    fall = "fract(y / 16 - t * (0.3 + 0.35 * fract(sin(floor(x) * 5) * 7)) + fract(sin(floor(x) * 3) * 9))"
    flicker = "step(0.25, fract(sin(floor(x) * 7 + floor(y) * 3 + floor(t * 5)) * 9))"
    stage.field("rgb(0, 200, 40)", f"pow({fall}, 5) * {flicker}")
    stage.field("rgb(140, 200, 150)", f"step(0.95, {fall})", -4)


def _show_spiral(stage: Stage, paints: list) -> None:
    stage.field(_mixed(paints, 0.8, "0.5 + 0.5 * sin(nx * 2 * pi)", "red", "orange"),
                "step(0.55, 0.5 + 0.5 * sin(nx * 2 * pi * 2 + y * 0.55 - t * 3))")


def _show_rings(stage: Stage, paints: list) -> None:
    stage.field(_mixed(paints, 0.9, "0.5 + 0.5 * sin(t * 0.7)", "cyan", "purple"),
                "pow(0.5 + 0.5 * cos(min(dist(x, y, 8, 8), dist(x, y, 24, 8)) * 1.3 - t * 4), 3)")


def _show_stripes(stage: Stage, paints: list) -> None:
    colours = [lux.PAINTS[paint] for paint in _named_paints(paints)[:4] or ("white", "blue", "red")]
    wave, height = "1.1 * sin(nx * 2 * pi * 2 - t * 2.5)", 12 / len(colours)
    for number, colour in enumerate(colours):
        stage.field(_rgb(colour, 0.85), f"step({2 + number * height:g} + {wave}, y)"
                    f" * step(y, {1.99 + (number + 1) * height:g} + {wave})", -5 + number)


def _show_checkers(stage: Stage, paints: list) -> None:
    stage.field(_mixed(paints, 0.75, "step(1, (floor(x / 4) + floor(y / 4)) % 2)", "white", "red"))


def _show_heartbeat(stage: Stage, paints: list) -> None:
    stage.sprites["beat"] = lux.sprite(
        "beat", "......#.........", "......#.........", ".....##.........", ".....#.#........", ".....#.#........",
        "######.#..######", ".......#.#......", ".......#.#......", "........##......", "........#.......")
    stage.twice("beat", "32 - fmod(t * 8, 32)", "y = 3", f"color {_mixed(paints or ['green'], 1, '0')}")


def _show_tetris(stage: Stage, _paints: list) -> None:
    cell = "sin(floor(x / 2) * 3 + floor(y / 2) * 5) * 9"
    stage.field(f"hsv(floor(7 * fract({cell})) * 51, 1, 0.8)", f"step(12, y) * step(0.18, fract({cell} * 3))")
    shapes = (("######", "######", "..##..", "..##.."), ("####", "####", "####", "####"), ("########", "########"),
              ("##....", "##....", "######", "######"), ("####..", "####..", "..####", "..####"))
    for number, rows in enumerate(shapes):
        stage.sprites[f"piece{number}"] = lux.sprite(f"piece{number}", *rows)
        stage.twice(f"piece{number}", f"{2 + number * 2}", "y = floor(fract(t / 3) * 9) * 2 - 4",
                    f"color hsv({number * 77 + 20}, 1, 1)", f"visible = step(abs(floor(t / 3) % 5 - {number}), 0.5)")


def _show_fractal(stage: Stage, paints: list) -> None:
    """Множество Мандельброта, к которому приближаемся без конца: посчитано заранее, ``tools/lamp_fractal.py``."""
    picture = stage.book.with_name("fraktal.lux").read_text(encoding="utf-8")
    drawn = picture[picture.index("palette fractal"):picture.index("for k")]
    paints = _named_paints(paints)
    if paints:  # у самого края — первая краска, дальше — вторая, и скоро темнота
        near, far = (_tint(paints, place, "") for place in (0, 1))
        for place, letter in enumerate("ABCDEFGH"):
            share = place / 7
            colour = tuple(first + (last - first) * share for first, last in zip(near, far))
            drawn = re.sub(rf"^  {letter} = .*$", f"  {letter} = {_rgb(colour, (1 - share) ** 2 + 0.03)}",
                           drawn, flags=re.M)
    stage.sprites["fractal"] = drawn
    stage.twice("fractal", "0", "frame = floor(t * 1.5)")
    stage.twice("fractal", "0", "frame = floor(t * 1.5) + 1", "alpha = smoothstep(0, 1, fract(t * 1.5))")


def _show_explosion(stage: Stage, paints: list) -> None:
    """Ядерный взрыв: вспышка, огненный шар, волна по земле, столб и шляпа гриба, которая остывает в дым.

    То, что зависит только от столбца или только от строки, сложено отдельно: это движок считает раз на столбец или
    строку, и лампа успевает рисовать двадцать пять кадров в секунду, а не десять."""
    column = f"(x + {WIDE - stage.aside:g})" if stage.aside else "x"
    age, aside, swirl = "fmod(t, 9)", f"abs({column} % 16 - 7.5)", "noise(x * 0.62, y * 0.62 + t * 1.1, t * 0.5)"
    top, grown = f"(13.5 - 9 * smoothstep(0.2, 3.6, {age}))", f"sqrt(clamp({age} / 4.2, 0, 1))"
    ball = f"0.6 + 1.9 * smoothstep(0, 0.35, {age})"
    across, up = f"({aside} / ({ball} + 4.4 * {grown}))", f"((y - {top}) / ({ball} + 1.5 * {grown}))"
    cap = f"(1.25 - 2.2 * {across} * {across}) - (2.2 * {up} * {up})"
    stem = f"(2.6 * step({top}, y) + 5.3 * pow(clamp((y - {top}) / 11, 0, 1), 6) - 1) - (1.76 * {aside})"
    heat = (f"clamp((1 - {age} / 5.5 - 0.035 * {aside} * {aside}) - (0.3 * min(1, {up} * {up})) + 1.2 * {swirl}, 0, 1)")
    flash, warm = f"pow(clamp(1 - {age} / 1.1, 0, 1), 2)", f"clamp(1.3 - {age} / 5, 0, 1)"
    earth = "step(14.5, y)"
    stage.field(f"rgb(2 + 170 * {flash} + (46 * ny * ny + 80 * {earth}) * {warm} + 40 * {earth}, "
                f"80 * {flash} + (8 * ny + 24 * {earth}) * {warm} + 14 * {earth}, 14 + 24 * {flash})", z=-9)
    fire = f"rgb(56 + 330 * {heat}, 22 + 205 * {heat} * {heat}, 30 + 95 * {heat} * {heat} * {heat} * {heat})"
    if named := _named_paints(paints):
        fire = "rgb({})".format(", ".join(
            f"{8 + part // 5} + {part} * {heat} + {235 - part // 2} * {heat} * {heat} * {heat} * {heat}"
            for part in lux.PAINTS[named[0]]))
    stage.field(fire, f"clamp(max({cap}, {stem}) + 1.98 * {swirl}, 0, 1)"
                      f" * ((1 - smoothstep(7.2, 8.8, {age})) * step(y, 14.5))", z=1)
    for far, bright in ((9, 1), (7.5, 0.55)):
        stage.layer("dot", "scale = 2", f"x = floor(k / 2) * 16 + {7 + stage.aside:g} + (k % 2 * 2 - 1) * {far:g} * "
                    f"sqrt(clamp({age} / 1.5, 0, 1))", "y = 13", "color rgb(255, 150, 50)",
                    f"alpha = {bright:g} * (1 - smoothstep(0.7, 1.6, {age}))", "smooth = 1", "z = 2", times=4)
    stage.motes(5, f"{7.5 + stage.aside:g}" + " + 8.5 * sin({n} * 2.4) * (0.5 + 0.5 * {p})", "3 + 12 * {p}",
                "color rgb(255, 110, 20)",
                f"alpha = (1 - {{p}}) * smoothstep(1.2, 2.4, {age}) * (1 - smoothstep(5.5, 7.5, {age}))", "smooth = 1",
                "z = 4", speed=0.45)


SHOWS: dict[str, Callable] = {
    "waves": _show_waves, "glow": _show_glow, "fire": _show_fire, "disco": _show_disco, "lava": _show_lava,
    "rain": _show_rain, "stars": _show_stars, "waterfall": _show_waterfall, "equalizer": _show_equalizer,
    "matrix": _show_matrix, "spiral": _show_spiral, "rings": _show_rings, "stripes": _show_stripes,
    "checkers": _show_checkers, "heartbeat": _show_heartbeat, "tetris": _show_tetris, "fractal": _show_fractal,
    "explosion": _show_explosion,
    "rainbow": lambda stage, _paints: stage.field("hsv(nx * 360 + ny * 60 - t * 40, 1, 0.55)"),
    "aurora": lambda stage, _paints: (_aurora(stage), _stars(stage)),
    "hearts": lambda stage, _paints: _hearts(stage, 14),
    "fireworks": lambda stage, paints: _fireworks(stage, 16, 2, tuple(paints)),
    "snow": lambda stage, _paints: (_snowfall(stage), stage.field(
        "rgb(80, 95, 125)", "step(14 + sin(nx * 2 * pi * 2), y)")),
    "confetti": lambda stage, _paints: (_confetti(stage), _confetti(stage)),
}

#: Свет, который рядом с героем — погода или место: в каком поле листа для него есть то же слово.
FOR_A_HERO = {**dict.fromkeys((show for show in SHOWS if show in WEATHER), "weather"), "disco": "place"}
#: Места во весь экран: за ними не видно никакого фона.
SOLID = ("clouds", "underwater")


def behind(stage: Stage, show: str, paints: list, hero: bool) -> int:
    """Свет — позади всего и темнее, чтобы видно было того, кто перед ним, а его середина — у героя за плечом. Отдаёт
    ряд, где у этого света земля.

    29.12 человек трижды просил Майкла Джексона на фоне ядерного взрыва, и трижды взрыва не было."""
    stage.depth, stage.aside = 40, 6.5 * hero
    SHOWS[show](stage, paints)
    stage.field("rgb(0, 0, 0)", "0.3", z=9)
    stage.depth = stage.aside = 0
    return TALL - (show == "explosion")


#: Те из них, что можно просто включить: как их зовут. Остальные есть среди готовых картинок.
CALLED = {
    "lava": ("Лава-лампа", "лавовая лампа"), "equalizer": ("Эквалайзер", "столбики музыки"), "matrix": ("Матрица",),
    "disco": ("Дискотека", "цветомузыка", "диско"), "waterfall": ("Водопад",), "waves": ("Волны цвета",),
    "tetris": ("Тетрис",), "heartbeat": ("Кардиограмма",), "confetti": ("Конфетти",),
    "explosion": ("Ядерный взрыв", "ядерный гриб", "атомный взрыв", "атомный гриб", "взрыв", "бабах"),
}
