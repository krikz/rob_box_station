"""Мультик лампы из поз куклы: лист движения от модели → кадры (ADR-0148).

Модель пишет, что делает тело, и четыре-восемь крайних поз. Всё, чего она не сосчитает, — здесь: плавный ход между
позами, опора на пол, сдвиг вокруг лампы от опорной ноги, размер, при котором кукла влезает целиком, и вещи, которые
держат, несут или которые летают сами. Сами позы рисует :mod:`station_puppet`."""

from __future__ import annotations

import base64
import collections
import json
import math
import re
import string
import sys
from typing import NamedTuple, Optional, Union

import station_dots
from station_puppet import (BOTH_HANDS, FACES, INKS, LIMBS, Look, Page, Pose, Puppet, between, body_of, dressed, gap,
                            near, silhouette, standing_out)

#: Сценка — половина круга лампы: 16 точек в ширину и в высоту.
WIDE, TALL = 16, 16
#: Кадров в круге не больше: у лампы на все рисунки 16384 точки. И столько в секунду — чаще на такой сетке не видно.
_FRAMES, _PACE = 40, 10
#: Круг не дольше, с: кадров на него сорок, и в длинном движение пошло бы рывками.
_LAP_S = 7
_POSES, _THINGS, _THING_TALL, _THING_SMALL = 12, 3, 10, 9
#: Что держат в руке, не крупнее: героя закрывать нельзя.
_HAND_WIDE, _HAND_TALL = 7, 5
#: Размеры куклы от полного роста: какой влез, тот и её.
_SIZES = (1.0, 0.93, 0.86, 0.8, 0.74, 0.68, 0.62, 0.56, 0.5)
#: Ради того, что летает само или что в руках, кукла мельче этого не станет.
_ROOMY = 0.74
FLOWS, PAIRS, MOVES = ("smooth", "swing", "sharp"), ("same", "mirror", "late"), {"forward": 1, "back": -1}
#: За что держится вещь. «heads» — лежит на головах всех, кто несёт.
HANGS = ("hand1", "hand2", "hands", "heads", "foot1", "foot2", "back")
#: Ноша на двоих: не уже и не выше.
_LOAD_WIDE, _LOAD_TALL = 11, 4
#: Что кукла умеет держать сама (:data:`station_puppet.HOLDS`): слово для наряда → начала имён вещи. Скрипку и щит — во
#: второй руке. Те, что в обеих, сами по себе не летают.
_OWN = {"guitar": "гитар электрогитар балалай укулел", "barbell": "штанг", "rope": "скакалк", "axe": "топор секир",
        "accordion": "гармон гармош баян аккордеон", "drum": "барабан",
        "sword": "меч катан сабл шашк кинжал шпаг", "hammer": "молот кувалд", "broom": "метл швабр", "torch": "факел",
        "racket": "ракетк", "flag": "флаг знам", "cane": "трост", "stick": "посох палк копь", "violin": "скрипк",
        "shield": "щит"}
_SECOND = ("violin", "shield")
#: Буквы красок, которых нет у самой куклы.
_FREE = "UVXYZIJMN"


class SheetError(ValueError):
    """Лист не сыграть: что в нём не так, словами для модели."""


class Thing(NamedTuple):
    """Вещь: ряды букв и где она в каждой позе — за что держится (:data:`HANGS`) или места копий, [вперёд, вверх]."""

    rows: list
    path: list

    @property
    def carried(self) -> bool:
        """Ноша: лежит на головах."""
        return "heads" in self.path

    @property
    def large(self) -> bool:
        """Стул, забор, груша: стоят позади куклы, иначе закроют её."""
        return len(self.rows) * len(self.rows[0]) > _THING_SMALL


class Act(NamedTuple):
    """Движение: наряд, позы и вещи; ``tempo`` — долей в секунду, ``moves`` — шагает вперёд, пятится или стоит."""

    look: Look
    poses: list
    things: list
    tempo: float
    flow: str
    moves: int
    crew: int
    pair: str


class Film(NamedTuple):
    """Мультик: кадры рядами букв, сколько их в секунду, на сколько точек кукла уходит за круг, краски букв и тень на
    земле — по ряду на кадр."""

    frames: list
    pace: float
    lap: int
    paints: dict
    black: bool
    shade: list = []

    @classmethod
    def told(cls, fields: list) -> "Film":
        """Мультик, который прислала отдельная программа (:func:`main`)."""
        frames, pace, lap, paints, *more = fields
        return cls(frames, pace, lap, {letter: tuple(rgb) for letter, rgb in paints.items()}, *more)

    @property
    def top(self) -> int:
        """Ряд, выше которого пусто во всех кадрах."""
        return min(next((row for row, dots in enumerate(frame) if dots.strip(".")), 0) for frame in self.frames)

    @property
    def glow(self) -> tuple:
        """Каким цветом кукла светится: самая сочная из заметных красок."""
        dots = collections.Counter("".join(map("".join, self.frames)).replace(".", ""))
        return max((self.paints[letter] for letter in dots), default=(255, 190, 90), key=lambda rgb: (
            (max(rgb) - min(rgb) + 1) * sum(many for letter, many in dots.items() if self.paints[letter] == rgb)))

    def sprite(self, name: str) -> str:
        """Палитра и рисунок на языке лампы."""
        used = sorted(set("".join(map("".join, self.frames))) - {"."})
        letters = dict(zip(used, string.ascii_letters))
        palette = "".join(f"  {letters[letter]} = rgb({', '.join(map(str, self.paints[letter]))})\n" for letter in used)
        shots = []
        for number, frame in enumerate(self.frames):
            rows = "".join("  " + "".join(letters.get(dot, ".") for dot in row) + "\n" for row in frame[self.top:])
            shots.append(f'  frame f{number} {{\n  bitmap """\n{rows}  """\n  }}\n')
        return f"palette {name} {{\n{palette}}}\nsprite {name} palette {name} {{\n{''.join(shots)}}}\n"

    def shadow(self, name: str) -> str:
        """Тень на языке лампы: рисунок в один ряд, кадров столько же."""
        shots = [f'  frame f{number} {{\n  bitmap """\n  {row}\n  """\n  }}\n' for number, row in enumerate(self.shade)]
        return f"sprite {name} {{\n{''.join(shots)}}}\n"

    def played(self) -> tuple:
        """Выражения Lux: столбец куклы и номер кадра."""
        lap = f"t * {self.pace / len(self.frames):.5f}"
        gone = f"fmod({self.lap} * floor({lap}), 32)" if self.lap % WIDE else "0"
        return gone, f"frame = floor(fract({lap}) * {len(self.frames)})"


# ------------------------------------------------------------------ лист модели


def _number(said, low: float, high: float, usual: float) -> float:
    try:
        return min(high, max(low, float(said)))
    except (TypeError, ValueError):
        return usual


def _hours(said, usual: tuple) -> tuple:
    """«[5, 6]», «[5]» или «5» → два направления."""
    told = said if isinstance(said, list) else [said]
    hours = [_number(one, -24, 24, usual[place]) for place, one in enumerate(told[:2])]
    return (hours[0], hours[-1]) if hours else usual


def _pose(said: dict, before: Pose) -> Pose:
    """Поза листа: чего в ней не сказано, то как в прошлой, а прыжок, цыпочки и рывок — только свои."""
    numbers = {key: _number(said[key], low, high, getattr(before, key)) for key, low, high in (
        ("body", -12, 24), ("head", -12, 24), ("hold1", -12, 24), ("hold2", -12, 24)) if key in said}
    if "body" in said:
        numbers.setdefault("head", numbers["body"])
    toes = said.get("toe") if isinstance(said.get("toe"), list) else [said.get("toe")]
    return before._replace(
        **numbers, **{limb: _hours(said[limb], getattr(before, limb)) for limb in LIMBS if limb in said},
        face=said["face"] if said.get("face") in FACES else before.face,
        toe=tuple(foot for foot in (1, 2) if foot in toes or str(foot) in toes), up=_number(said.get("up"), 0, 8, 0),
        go=_number(said.get("go"), -12, 12, 0), beats=_number(said.get("beats"), 0.2, 6, 1)).uncrossed()


def _where(said) -> Union[str, list]:
    """«hand1» → за что держится; «[4, 0]» или «[[4, 0], [6, 2]]» → где копии. Пусто — вещи не видно."""
    if isinstance(said, str):
        return said if said in HANGS else "heads" if said in ("shoulders", "head") else []
    if not isinstance(said, list) or not said:
        return []
    pairs = said if isinstance(said[0], list) else [said]
    return [(_number(pair[0], -16, 16, 0), _number(pair[1], -4, 20, 0)) for pair in pairs[:5] if len(pair) == 2]


def _shrunk(rows: list, wide: int, tall: int) -> list:
    """Рисунок не больше ``wide`` на ``tall``: лишние ряды и столбцы пропускаем ровно."""
    share = max(1.0, len(rows[0]) / wide, len(rows) / tall)
    size = [max(1, int(part / share)) for part in (len(rows[0]), len(rows))]
    return ["".join(rows[int((down + 0.5) * len(rows) / size[1])][int((aside + 0.5) * len(rows[0]) / size[0])]
                    for aside in range(size[0])) for down in range(size[1])]


def _solid(rows: list) -> list:
    """Контур — в сплошное: на экране в шестнадцать точек пустота внутри вещи читается как дыра."""
    tall, wide = len(rows), len(rows[0])
    outside, front = set(), [(-1, -1)]
    while front:
        y, x = front.pop()
        inside = 0 <= y < tall and 0 <= x < wide
        if (y, x) in outside or not (-1 <= y <= tall and -1 <= x <= wide) or inside and rows[y][x] != ".":
            continue
        outside.add((y, x))
        front += [(y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)]
    out = []
    for y, row in enumerate(rows):
        filled = ""
        for x, dot in enumerate(row):
            filled += filled[-1] if dot == "." and (y, x) not in outside else dot
        out.append(filled)
    return out


def _load(rows: list, crew: int) -> list:
    """Ноша на головах: у двоих лежит на обоих, а рядов в ней немного — люди под ней важнее."""
    if crew == 2 and len(rows[0]) < _LOAD_WIDE:
        rows = ["".join(dot * (12 // len(rows[0])) for dot in row) for row in rows]
    rows = list(rows)
    while len(rows) > _LOAD_TALL:  # сначала уходят двойники соседних рядов
        del rows[next((place for place in range(1, len(rows)) if rows[place] == rows[place - 1]), len(rows) // 2)]
    return rows


def _things(said, poses: list, crew: int) -> tuple:
    """Вещи листа и их краски: букв у красок столько, сколько не занято куклой."""
    things, paints = [], {}
    for name, one in list(said.items())[:_THINGS] if isinstance(said, dict) else ():
        rows = [re.sub(r"\s", ".", str(row)) for row in one.get("rows") or []] if isinstance(one, dict) else []
        wide = max(map(len, rows), default=0)
        if not 1 <= wide <= WIDE or len(rows) > _THING_TALL:
            raise SheetError(f"Вещь «{name}» нарисуй в rows: рядов до {_THING_TALL}, точек в ряду до {WIDE}.")
        colours, letters = one.get("paints") if isinstance(one.get("paints"), dict) else {}, {}
        for dot in sorted(set("".join(rows)) - {"."}):
            words = re.findall(r"[a-z]+", str(colours.get(dot) or "").lower())
            colour = next((word for word in words if word in INKS), "")
            if not colour or len(paints) == len(_FREE):
                raise SheetError(f"У вещи «{name}» нет краски для {dot}: назови в paints цвет словом, их до трёх.")
            letters[dot] = _FREE[len(paints)]
            paints[letters[dot]] = INKS[colour]
        rows = _solid(["".join(letters.get(dot, ".") for dot in row).ljust(wide, ".") for row in rows])
        path, now = [], _where(one.get("at"))
        for pose in poses:
            told = pose.get("at", {})
            if not isinstance(told, dict):
                told = {name: told} if len(said) == 1 else {}  # одна вещь — имени не пишут
            now = _where(told[name]) if name in told else now
            path.append(now)
        thing = Thing(rows, path)
        if thing.carried:
            thing = thing._replace(rows=_load(rows, crew))
        elif any(isinstance(where, str) for where in path):
            thing = thing._replace(rows=_shrunk(rows, _HAND_WIDE, _HAND_TALL))
        things.append(thing)
    return things, paints


def _in_hands(said: dict, poses: list) -> tuple:
    """Наряд и вещи: гитару и топор кукла держит сама, и лучше, чем их нарисуют точками. 29.12 модель написала топор и
    там, и там — робот рубил двумя."""
    clothes = dict(said["look"]) if isinstance(said.get("look"), dict) else {}
    things = dict(said["things"]) if isinstance(said.get("things"), dict) else {}
    for name, thing in list(things.items()):
        named = str(name).lower()
        kind = next((kind for kind, starts in _OWN.items() if named.startswith((kind, *starts.split()))), "")
        if not kind:
            continue
        part = "hold2" if kind in _SECOND else "hold1"
        worn = str(clothes.get(part) or "")
        told = [thing.get("at"), *(pose["at"].get(name) for pose in poses if isinstance(pose.get("at"), dict))]
        if kind in BOTH_HANDS or all(where in ("hand1", "hand2", "hands") for where in told if where):
            paints = (things.pop(name).get("paints") or {}).values()
            if kind in BOTH_HANDS and kind not in worn:  # палочки к барабану кукла возьмёт сама
                worn = ""
            coloured = set(re.findall("[a-z]+", worn)) & set(INKS)
            clothes[part] = " ".join((kind, worn, *([] if coloured else map(str, paints))))
        elif kind in worn:  # брошенный топор летит один
            clothes[part] = ""
    return clothes, things


def read(said: dict) -> Act:
    """Лист движения от модели. Не сыграть — :class:`SheetError`."""
    try:
        return _read(said)
    except (AttributeError, IndexError, KeyError, TypeError) as exc:  # поля не того вида: список вместо объекта, число
        raise SheetError(f"Лист не разобрать ({type(exc).__name__}: {exc}): поля — как в указаниях.") from None


def _read(said: dict) -> Act:
    told = [one for one in said.get("poses") or [] if isinstance(one, dict)][:_POSES]
    if len(told) < 2:
        raise SheetError("В poses нужно хотя бы две разные позы.")
    poses, before = [], Pose()
    for one in told:
        before = _pose(one, before)
        poses.append(before)
    crew = int(_number(said.get("dancers"), 1, 2, 1))
    clothes, others = _in_hands(said, told)
    things, paints = _things(others, told, crew)
    look = dressed(clothes)
    wear = [look.paints[letter] for letter in "TSL"]
    paints = {letter: standing_out(rgb, wear) for letter, rgb in paints.items()}
    look = look._replace(paints={**look.paints, **paints}, loaded=any(thing.carried for thing in things))
    tempo = max(_number(said.get("tempo"), 30, 240, 100) / 60, sum(pose.beats for pose in poses) / _LAP_S)
    return Act(look, poses, things, tempo,
               said["flow"] if said.get("flow") in FLOWS else "smooth", MOVES.get(str(said.get("moves")), 0), crew,
               said["pair"] if said.get("pair") in PAIRS else "same")


def faults(act: Act) -> list:
    """Что в позах не так, словами для модели: вывернутые суставы и движение, которого не разглядеть."""
    told = []
    for number, pose in enumerate(act.poses, 1):
        for limb in () if pose.flat else LIMBS:
            bend = gap(*getattr(pose, limb))
            if limb[:3] == "leg" and bend < -0.7:
                told.append(f"поза {number}: колено {limb} выгнуто вперёд, а голень смотрит, куда бедро, или назад")
            elif limb[:3] == "arm" and bend > 1.2:
                told.append(f"поза {number}: локоть {limb} выгнут назад")
    shots = [set(Puppet(pose, act.look, 0.86).drawn().dots.items()) for pose in act.poses]
    if max(len(one ^ two) for one, two in zip(shots, shots[1:] + shots[:1])) < 14:
        told.append("позы почти одинаковы, движения не видно: руки, ноги и наклон — размашистее")
    return told


# ------------------------------------------------------------------ ход между позами


class _Track:
    """Дорожка одного угла через все позы круга, без скачков через двенадцать."""

    def __init__(self, values: list, times: list, total: float, angle: bool) -> None:
        self.times, self.total, self.values = times, total, values[:1]

        def step(one: float, two: float) -> float:
            return gap(one, two) if angle else two - one

        for one, two in zip(values, values[1:]):
            self.values.append(self.values[-1] + step(one, two))
        self.lap = self.values[-1] + step(values[-1], values[0]) - values[0]

    def _key(self, number: int) -> tuple:
        laps, place = divmod(number, len(self.values))
        return self.times[place] + laps * self.total, self.values[place] + laps * self.lap

    def at(self, number: int, share: float, flow: str) -> float:
        """Угол на доле ``share`` пути от этой позы к следующей."""
        (start, one), (end, two) = self._key(number), self._key(number + 1)
        if flow == "sharp":  # замер, потом рывок
            share = min(1.0, max(0.0, (share - 0.62) / 0.38))
        if flow != "smooth" or len(self.values) < 3:
            return one + (two - one) * share * share * (3 - 2 * share)
        (before, was), (after, will) = self._key(number - 1), self._key(number + 2)
        first, last = (two - was) / (end - before) * (end - start), (will - one) / (after - start) * (end - start)
        square, cube = share ** 2, share ** 3
        return ((2 * cube - 3 * square + 1) * one + (cube - 2 * square + share) * first
                + (3 * square - 2 * cube) * two + (cube - square) * last)


class _Score:
    """Партитура: какая поза в какой миг."""

    def __init__(self, act: Act) -> None:
        self.poses, self.flow, now, self.starts = act.poses, act.flow, 0.0, []
        for pose in act.poses:
            self.starts.append(now)
            now += pose.beats / act.tempo
        self.total = now

        def track(values: list, angle: bool = True) -> _Track:
            return _Track(values, self.starts, now, angle)

        self._one = {key: track([getattr(pose, key) for pose in act.poses], key != "up")
                     for key in ("body", "head", "hold1", "hold2", "up")}
        self._two = {limb: [track([getattr(pose, limb)[place] for pose in act.poses]) for place in (0, 1)]
                     for limb in LIMBS}

    def moment(self, now: float) -> tuple:
        """Из какой позы идём и какую долю пути прошли."""
        now %= self.total
        number = max(place for place, start in enumerate(self.starts) if start <= now + 1e-9)
        end = self.starts[number + 1] if number + 1 < len(self.starts) else self.total
        return number, (now - self.starts[number]) / (end - self.starts[number])

    def pose(self, number: int, share: float) -> Pose:
        """Поза между двумя: лицом и носками — в той, к которой ближе."""
        def now(track: _Track) -> float:
            return track.at(number, share, self.flow)

        close = self.poses[(number + (share > 0.5)) % len(self.poses)]
        return self.poses[number]._replace(
            face=close.face, toe=close.toe, **{key: now(track) for key, track in self._one.items()},
            **{limb: tuple(map(now, tracks)) for limb, tracks in self._two.items()})


# ------------------------------------------------------------------ кадры


class _Shot(NamedTuple):
    """Миг: из какой позы и какая доля пути, позы всех кукол и отведён ли хвост."""

    number: int
    share: float
    cast: list
    wag: float


def _shots(act: Act, score: _Score, count: int) -> list:
    out = []
    for place in range(count):
        now = place * score.total / count
        cast = [score.pose(*score.moment(now + (score.total / 2 if act.pair == "late" and dancer else 0)))
                for dancer in range(act.crew)]
        out.append(_Shot(*score.moment(now), cast, 1.3 * math.sin(4 * math.pi * place / count)))
    return out


def _stands(act: Act, cast: list) -> list:
    """Где стоит каждая кукла и куда смотрит: шаг от середины сценки и знак."""
    return [((number - (act.crew - 1) / 2) * WIDE / act.crew,
             -1 if (pose.face == "left") != (act.pair == "mirror" and number == 1) else 1)
            for number, pose in enumerate(cast)]


class _Layers(NamedTuple):
    """Листы одного мига, от дальнего к ближнему: что стоит позади, куклы, вещи у них в руках и то, что летает само.
    Пол — ноль, середина сценки — ноль."""

    back: Page
    cast: Page
    held: Page
    air: Page


def _painted(act: Act, shot: _Shot, size: float, lift: float, zoom: int = 1, roof: int = 0,
             page: type = Page) -> _Layers:
    back, cast, hands, air = layers = _Layers(*(page(zoom) for _ in range(4)))
    puppets = [Puppet(pose._replace(up=pose.up * lift), act.look, size, zoom, shot.wag, roof, page)
               for pose in shot.cast]
    stands = _stands(act, shot.cast)
    for puppet, (shift, sign) in zip(puppets, stands):
        for (x, y), paint in puppet.drawn().dots.items():
            cast.dots[(near(shift * zoom) + (x if sign > 0 else zoom - 1 - x), y)] = paint
    after = (shot.number + 1) % len(act.poses)
    for thing in act.things:
        now, then = thing.path[shot.number], thing.path[after]
        middle = [(len(thing.rows[0]) - 1) / 2, len(thing.rows) - 1]
        held = isinstance(now, str) and now == then
        for spot in _lying(thing, now, then if after else now, shot.share, puppets, stands):
            (cast if thing.carried else hands if held else back if thing.large else air).stamp(spot, thing.rows, middle)
    return layers


def _lying(thing: Thing, now: Union[str, list], then: Union[str, list], share: float, puppets: list,
           stands: list) -> list:
    """Куда в этот миг ложится низ и середина каждой копии вещи: из руки она летит туда, где будет в следующей позе, а
    пойманная — в руку. Из последней позы в первую не летит, а появляется там снова."""
    def spots(where: Union[str, list]) -> list:
        if where == "heads":
            return [(sum(shift for shift, _ in stands) / len(stands), max(puppet.crown for puppet in puppets) - 1)]
        if isinstance(where, str):
            return [_held(thing, where, *one) for one in zip(puppets, stands)]
        (shift, sign), size = stands[0], puppets[0].size
        return [(shift + sign * ahead * size, -high * size) for ahead, high in where]

    ours, theirs = spots(now), spots(then)
    return [between(spot, theirs[copy], share) if copy < len(theirs) and now != then else spot
            for copy, spot in enumerate(ours)]


def _held(thing: Thing, where: str, puppet: Puppet, stand: tuple) -> tuple:
    """Вещь держат серединой: за руку, за ногу, на спине."""
    body, hands, (shift, sign) = puppet.body, [arm[2] for arm in puppet.body.arms], stand
    x, y = {"hand1": hands[0], "hand2": hands[1], "hands": between(*hands, 0.5), "foot1": body.legs[0][3],
            "foot2": body.legs[1][3], "back": (body.neck[0] - 2.4, body.neck[1] + 1.4)}[where]
    return shift + sign * x, y + len(thing.rows) / 2 - 0.5


def _measured(act: Act, shots: list, tall: int) -> tuple:
    """Самая крупная кукла, которая влезает во всех позах, и какая доля прыжка ей осталась: рост важнее и его высоты, и
    того, что в руках. 29.12 робот с топором над головой вышел вполовину меньше себя."""
    highest = max(pose.up for shot in shots for pose in shot.cast)
    lifts = [1.0] if highest <= 1 else [1.0, max(0.6, 1 / highest), max(0.35, 1 / highest)]
    room = WIDE + 4 * (act.crew > 1)  # соседи по кругу руками друг друга могут и задеть
    some = [shot for shot, after in zip(shots, shots[1:] + shots[:1])  # сами позы и середины пути
            if shot.number != after.number or shot.share < 0.15 or abs(shot.share - 0.5) < 0.1]

    def lift_at(size: float) -> Optional[float]:
        """Какая доля прыжка помещается у куклы этого роста; не помещается сама — ``None``."""
        boxes, roomy = [], size > _ROOMY
        for shot in some:
            layers = _painted(act, shot, size, 0, roof=0 if roomy else tall)
            xs, ys = zip(*layers.cast.dots, *(layers.held.dots if roomy else ()))
            flying = [y for sheet in (layers.back, layers.air) for _, y in sheet.dots if roomy]  # мячу — место вверху
            boxes.append((min(xs), max(xs), min((*ys, *flying)), max(pose.up for pose in shot.cast)))
        if max(box[1] for box in boxes) - min(box[0] for box in boxes) >= room:
            return None
        return next((lift for lift in lifts if all(top - near(up * lift) > -tall for _, _, top, up in boxes)), None)

    size, found = _SIZES[-1], lifts[-1]
    large, small = 0, len(_SIZES) - 1
    while large <= small:  # чем мельче, тем просторнее: делим пополам
        middle = (large + small) // 2
        lift = lift_at(_SIZES[middle])
        if lift is None:
            large = middle + 1
        else:
            size, found, small = _SIZES[middle], lift, middle - 1
    return size, found


def _middle(shown: list, crew: int, zoom: int) -> int:
    """Столбец, где стоит кукла: чтобы и она, и то, что у неё в руках, и то, что летит, помещались."""
    wide = WIDE * zoom
    if crew > 1:
        return wide // 2
    ours = [x for layers in shown for x, _ in layers.cast.dots]
    left, right = min(ours), max(ours)
    loose = [x for layers in shown for sheet in (layers.back, layers.held, layers.air) for x, _ in sheet.dots]
    if loose:
        right = max(right, min(max(loose), left + wide - 2 * zoom))
        left = min(left, max(min(loose), right - wide + 2 * zoom))
    return min(wide - 2 * zoom, max(zoom, near((wide - 1 - left - right) / 2)))


def _path(act: Act, shots: list, size: float, zoom: int) -> tuple:
    """На сколько точек кукла ушла к каждому кадру и за весь круг. Опорная нога стоит на полу, а тело движется над ней:
    из двух ног опорная та, от которой оно едет, куда сказано. Так пятится и лунная походка: ноги идут вперёд."""
    sign = -1 if act.poses[0].face == "left" else 1
    own = [sum(pose.go for pose in act.poses[:shot.number]) + act.poses[shot.number].go * shot.share for shot in shots]
    lap = sum(pose.go for pose in act.poses)
    if act.moves:
        feet = [[leg[2][0] for leg in body_of(shot.cast[0], size).legs] for shot in shots]
        feet.append(feet[0])
        spans: dict = {}
        for place, shot in enumerate(shots):
            spans.setdefault(shot.number, []).append(place)
        gone, walked = 0.0, []
        for places in spans.values():
            first, last = places[0], places[-1] + 1
            foot = min((0, 1), key=lambda one: (feet[last][one] - feet[first][one]) * act.moves)
            for place in (*places, last):
                walked.append(gone + act.moves * max(0.0, (feet[first][foot] - feet[place][foot]) * act.moves))
            gone = walked.pop()
        own, lap = [one + two for one, two in zip(own, walked)], lap + gone
    whole = near(lap * zoom)
    share = whole / lap if lap else zoom  # круг — целое число точек, иначе на стыке кукла дёрнется
    return [near(one * share) * sign for one in own], whole * sign


class Take(NamedTuple):
    """Все кадры на листах, ещё без красок: в каком столбце стоит кукла, на сколько она ушла к каждому кадру и за круг,
    сколько кадров в секунду."""

    layers: list
    middle: int
    shifts: list
    lap: int
    pace: float

    def placed(self, number: int, wide: int, floor: int) -> dict:
        """Кадр по точкам экрана: ``floor`` — ряд, на котором стоят. Рука уходит за край — и выходит с другой стороны, а
        то, что улетело, — нет."""
        layers, dots = self.layers[number], {}
        for sheet in layers:
            aside, down = _fitted(sheet, self.middle, wide, floor) if sheet is layers.held else (0, 0)
            for (x, y), paint in sheet.dots.items():
                column, row = x + self.middle + aside, floor + y + down
                if 0 <= row <= floor and (0 <= column < wide or sheet is layers.cast):
                    dots[column, row] = paint
        return dots


def _fitted(sheet: Page, middle: int, wide: int, floor: int) -> tuple:
    """На сколько сдвинуть то, что в руках, чтобы оно не вышло за край: вправо и вниз."""
    if not sheet.dots:
        return 0, 0
    columns, rows = zip(*sheet.dots)
    left, right = min(columns) + middle, max(columns) + middle
    return max(0, -left) - max(0, right - wide + 1), max(0, -floor - min(rows))


def taken(act: Act, tall: int, pace: float, most: int, zoom: int = 1, page: type = Page) -> Take:
    """Рост куклы, её место и ход у лампы и у рамки (:mod:`station_wall`) одни. ``tall`` — рядов до пола на лампе,
    ``pace`` — кадров в секунду, ``most`` — сколько их всего, ``zoom`` и ``page`` — во сколько раз подробнее рисовать и
    на чём."""
    score = _Score(act)
    count = max(2, min(most, round(score.total * pace)))
    shots = _shots(act, score, count)
    size, lift = _measured(act, shots, tall)
    layers = [_painted(act, shot, size, lift, zoom, tall, page) for shot in shots]
    return Take(layers, _middle(layers, act.crew, zoom), *_path(act, shots, size, zoom), count / score.total)


def _shadow(cast: Page) -> range:
    """Тень на земле — под ногами, а кто подпрыгнул, у того она меньше: так видно, что он в воздухе."""
    low = max(y for _, y in cast.dots)
    feet = [x for x, y in cast.dots if y > low - 2]
    return range(min(feet) - low // 2, max(feet) + low // 2 + 1)


def shoot(act: Act, tall: int = TALL, rim: bool = False, shade: bool = False) -> Film:
    """Снять мультик, в котором ``tall`` рядов до пола. ``rim`` — с чёрной каймой: на пёстром фоне кукла без неё
    теряется; ``shade`` — под полом земля, и на ней видна тень."""
    take = taken(act, tall, _PACE, _FRAMES)
    frames = []
    for number, shift in enumerate(take.shifts):
        rows = [["."] * WIDE for _ in range(tall)]
        for (column, row), paint in take.placed(number, WIDE, tall - 1).items():
            rows[row][(column + shift) % WIDE] = paint
        frames.append(["".join(row) for row in rows])
    paints = silhouette(act.look.paints) if act.look.black else dict(act.look.paints)
    frames = [_lit(frame, paints) for frame in frames]
    if rim:
        paints[_RIM], frames = (0, 0, 0), [_rimmed(frame) for frame in frames]
    ground = []
    for layers, shift in zip(take.layers, take.shifts) if shade else ():
        dark = {(column + take.middle + shift) % WIDE for column in _shadow(layers.cast)}
        ground.append("".join("#" if column in dark else "." for column in range(WIDE)))
    return Film(frames, take.pace, take.lap, paints, act.look.black, ground)


# ------------------------------------------------------------------ объём

#: Кайма.
_RIM = "#"
#: Край к свету светлее на столько, край от света темнее во столько раз. Оттенков у краски всего три: на шестнадцати
#: точках фигура, у которой их больше, расплывается. Глаз и настоящее чёрное объёма не имеют.
_LIGHT, _SHADE, _FLAT = 0.14, 0.5, 24


def _runs(line: list) -> list:
    """Для каждой точки ряда: какая она по счёту в куске своей краски и сколько их в нём."""
    out, start = [], 0
    for place in range(1, len(line) + 1):
        if place == len(line) or line[place] != line[start]:
            out += [(at, place - start) for at in range(place - start)]
            start = place
    return out


def _rimmed(frame: list) -> list:
    """Рисунок с каймой в точку. Сценка по кругу повторяется, поэтому сосед крайнего столбца — с другого края."""
    tall, wide = len(frame), len(frame[0])

    def beside(x: int, y: int) -> bool:
        aside = frame[y][x - 1] + frame[y][(x + 1) % wide]
        return any(dot != "." for dot in aside + "".join(frame[row][x] for row in (y - 1, y + 1) if 0 <= row < tall))

    return ["".join(_RIM if dot == "." and beside(x, y) else dot for x, dot in enumerate(row))
            for y, row in enumerate(frame)]


def _lit(frame: list, paints: dict) -> list:
    """Объём: свет падает сверху и слева. Каждую часть одной краски освещаем поперёк её длины: у ноги светлый край и
    тёмный, у ноши — светлый верх. Тонкое, в одну точку, не трогаем: кисть и смычок терять нельзя. Краски оттенков
    дописывает в ``paints``."""
    colours = [[paints.get("H" if dot == "E" else dot) for dot in row] for row in frame]  # глаз лица не делит
    across, along = [_runs(row) for row in colours], [_runs(list(column)) for column in zip(*colours)]
    rows = []
    for y, row in enumerate(frame):
        line = ""
        for x, dot in enumerate(row):
            place, size = min(across[y][x], along[x][y], key=lambda run: run[1])
            edge = 0 if size < 2 else 1 if place == 0 else -1 if place == size - 1 else 0
            if dot != "." and edge and max(paints[dot]) > _FLAT:
                tone = chr(ord(dot) + (0x100 if edge > 0 else 0x200))
                paints.setdefault(tone, tuple(round(part + (255 - part) * _LIGHT if edge > 0 else part * _SHADE)
                                              for part in paints[dot]))
                dot = tone
            line += dot
        rows.append(line)
    return rows


# ------------------------------------------------------------------ лента для критика

#: Лист: во сколько раз крупнее экрана рисуем позу и во сколько ещё — точку, сколько поз в ряду и всего, какого роста
#: кукла, сколько точек над полом и просвет. И цвета: фон, пол, поля.
_ZOOM, _DOT, _ROW, _MOST, _TALL, _HIGH, _GAP = 4, 3, 3, 6, 0.8, 19, 4
_BACK, _FLOOR, _GREY = (232, 232, 238), (150, 150, 160), (90, 90, 90)


def strip(act: Act) -> bytes:
    """Позы крупно и по порядку, PNG. Зрячая модель судит хореографию: на шестнадцати точках она не отличила и бегуна от
    зомби (замер 29.12: 4 верные подписи из 12, а по крупным позам — 7 и ещё 3 вторыми)."""
    side = WIDE * _ZOOM
    line = _GREY * (_ROW * (side + _GAP) + _GAP)
    lines, tiles = [line] * _GAP, _tiles(act)
    tiles += [[_GREY * side] * len(tiles[0])] * (-len(tiles) % _ROW)
    for at in range(0, len(tiles), _ROW):
        lines += [_GREY * _GAP + sum((row + _GREY * _GAP for row in rows), ()) for rows in zip(*tiles[at:at + _ROW])]
        lines += [line] * _GAP
    big = [b"".join(bytes(line[at:at + 3]) * _DOT for at in range(0, len(line), 3)) * _DOT for line in lines]
    return station_dots.png(len(line) // 3 * _DOT, b"".join(big))


def _tiles(act: Act) -> list:
    """Позы одного движения на светлом: у каждой ряды R, G, B подряд и пол снизу."""
    count = len(act.poses)
    numbers = range(count) if count <= _MOST else [place * count // _MOST for place in range(_MOST)]
    shown = [_painted(act, _Shot(number, 0.0, [act.poses[number]] * act.crew, 0.0), _TALL, 0.6, _ZOOM)
             for number in numbers]
    xs = [x for layers in shown for x, _ in (*layers.cast.dots, *layers.held.dots)]
    side, middle = WIDE * _ZOOM, (min(xs) + max(xs) + 1) // 2
    paints = silhouette(act.look.paints) if act.look.black else act.look.paints
    screen = {letter: station_dots.on_screen(rgb) for letter, rgb in paints.items()}
    tiles = []
    for layers in shown:
        rows = [[_BACK] * side for _ in range(_HIGH * _ZOOM)] + [[_FLOOR] * side for _ in range(_ZOOM)]
        for (x, y), paint in (one for sheet in layers for one in sheet.dots.items()):
            column, row = x - middle + side // 2, y + (_HIGH - 1) * _ZOOM
            if 0 <= column < side and 0 <= row < len(rows):
                rows[row][column] = screen[paint]
        tiles.append([sum(row, ()) for row in rows])
    return tiles


def main() -> None:
    """Снять мультик отдельной программой (:mod:`station_moves`): на входе лист и ``screen`` — сколько рядов до пола и
    нужна ли кайма; на выходе — мультик, позы крупно и что в них не так; лист не сыграть — почему."""
    order = json.load(sys.stdin.buffer)
    try:
        act = read(order["act"])
        told = {"film": shoot(act, **order["screen"]), "strip": base64.b64encode(strip(act)).decode(),
                "faults": faults(act)}
    except SheetError as exc:
        told = {"trouble": str(exc)}
    sys.stdout.buffer.write(json.dumps(told).encode())


if __name__ == "__main__":
    main()
