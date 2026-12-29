"""Кукла для лампы: человечек, которого двигают позами (ADR-0148).

На экране в шестнадцать точек узнают не рисунок, а движение: как ходят руки и ноги. Нарисовать кадры модель не умеет, а
описать позу словами и направлениями — умеет. Направления — «по часам»: 12 вверх, 3 туда, куда кукла смотрит, 6 вниз,
9 назад. Здесь поза становится точками; в мультик позы складывает :mod:`station_film`."""

from __future__ import annotations

import math
import re
from typing import Callable, NamedTuple

import station_lux as lux

#: Длины в точках: туловище, шея с половиной головы, плечо, предплечье, бедро, голень, стопа и толщина подошвы.
_TORSO, _NECK, _ARM, _FOREARM, _THIGH, _SHIN, _FOOT, _SOLE = 4.0, 2.3, 2.7, 2.7, 3.3, 3.3, 1.6, 0.9
#: Мельче этого у куклы маленькая голова, без глаз.
_SMALL = 0.6
#: Дальше стольких точек от таза в сторону то, что в руке, не рисуем: экран — шестнадцать.
_ASIDE = 7.5
LIMBS = ("arm1", "arm2", "leg1", "leg2")
FACES = ("right", "left", "front", "back")


# ------------------------------------------------------------------ направления


def way(hour: float) -> tuple:
    """Час на циферблате → шаг по экрану, y вниз."""
    turn = math.radians(30 * hour)
    return math.sin(turn), -math.cos(turn)


def off(start: tuple, hour: float, length: float) -> tuple:
    aside, down = way(hour)
    return start[0] + aside * length, start[1] + down * length


def gap(one: float, two: float) -> float:
    """Сколько часов от одного направления до другого короткой дорогой; ровно полкруга — через «вперёд»."""
    short = (two - one + 6) % 12 - 6
    if abs(abs(short) - 6) < 1e-6:
        return 6 if one % 12 < 6 else -6
    return short


def between(one: tuple, two: tuple, share: float) -> tuple:
    return one[0] + (two[0] - one[0]) * share, one[1] + (two[1] - one[1]) * share


def near(value: float) -> int:
    return math.floor(value + 0.5)


# ------------------------------------------------------------------ поза


class Pose(NamedTuple):
    """Поза: направления частей тела. Рука и нога — двумя: до локтя и до кисти, до колена и до стопы. Первые — ближние к
    зрителю, а лицом к нему — те, что справа на экране. ``beats`` — сколько долей длится путь к следующей позе."""

    face: str = "right"
    body: float = 12.0
    head: float = 12.0
    arm1: tuple = (6.0, 6.0)
    arm2: tuple = (6.0, 6.0)
    leg1: tuple = (6.0, 6.0)
    leg2: tuple = (6.0, 6.0)
    toe: tuple = ()
    up: float = 0.0
    go: float = 0.0
    beats: float = 1.0
    hold1: float = 6.0
    hold2: float = 12.0

    @property
    def flat(self) -> bool:
        """Лицом или спиной к зрителю."""
        return self.face in ("front", "back")

    def uncrossed(self) -> "Pose":
        """Лицом к зрителю первая рука — справа, вторая — слева. Модель, зеркаля позу, меняет и имя, и сторону: обе руки
        разом идут сквозь тело. Так не бывает — значит, это другая рука."""
        pose = self
        for one, two in (("arm1", "arm2"), ("leg1", "leg2")) if self.flat else ():
            right, left = getattr(self, one), getattr(self, two)
            if 6.7 < right[0] % 12 < 11.4 and 0.6 < left[0] % 12 < 5.3:
                pose = pose._replace(**{one: left, two: right})
        return pose


class Body(NamedTuple):
    """Где суставы: точки, y вниз. У ноги их четыре: таз, колено, щиколотка, носок."""

    hip: tuple
    neck: tuple
    head: tuple
    arms: tuple
    legs: tuple

    def moved(self, change: Callable[[tuple], tuple]) -> "Body":
        return Body(change(self.hip), change(self.neck), change(self.head), *(
            tuple(tuple(map(change, limb)) for limb in limbs) for limbs in (self.arms, self.legs)))

    def touching(self) -> list:
        """Чем кукла может коснуться пола — уже с толщиной тела."""
        legs = [(dot, thick) for leg in self.legs for dot, thick in zip(leg[1:], (0.6, _SOLE, 0.35))]
        rest = [*legs, (self.hip, 1.0), (self.neck, 1.0), (self.head, 1.6)]
        return [(dot[0], dot[1] + thick) for dot, thick in rest] + [dot for arm in self.arms for dot in arm[1:]]


def body_of(pose: Pose, size: float) -> Body:
    """Суставы куклы ``size`` от полного роста, таз — в нуле."""
    legs = []
    for hours, side in ((pose.leg1, 1.5), (pose.leg2, -1.5)):
        start = (side if pose.flat else 0.0, 0.0)
        knee = off(start, hours[0], _THIGH * size)
        legs.append((start, knee, off(knee, hours[1], _SHIN * size)))
    low = max(ankle[1] for _, _, ankle in legs)
    legs = [(*leg, off(leg[2], _foot(pose, number, low - leg[2][1]), _FOOT)) for number, leg in enumerate(legs)]
    neck = off((0.0, 0.0), pose.body, _TORSO * size)
    arms, reach = [], (1 + 2 * size) / 3  # руки мельчают меньше: им доставать выше головы
    for hours, side in ((pose.arm1, 2.0), (pose.arm2, -2.0)):
        root = off(neck, pose.body + 6, 0.4)
        shoulder = (root[0] + (side if pose.flat else 0.0), root[1])
        elbow = off(shoulder, hours[0], _ARM * reach)
        arms.append((shoulder, elbow, off(elbow, hours[1], _FOREARM * reach)))
    return _settled(Body((0.0, 0.0), neck, off(neck, pose.head, _NECK), tuple(arms), tuple(legs)), pose)


def _foot(pose: Pose, number: int, height: float) -> float:
    """Куда смотрит носок: на полу — вперёд, на цыпочках — вниз, а в воздухе — за голенью."""
    shin = (pose.leg1, pose.leg2)[number][1]
    lifted = 1.0 if pose.up > 0.4 else min(1.0, max(0.0, (height - 0.6) / 1.4))
    if number + 1 in pose.toe:
        return 4.9 + gap(4.9, shin) * lifted
    flat = 9.0 if pose.flat and number else 3.0
    return flat + gap(flat, shin if pose.flat else shin - 2.4) * lifted


def _settled(body: Body, pose: Pose) -> Body:
    """Кто лежит, ползёт или отжимается, опирается о пол двумя местами. Угла модель не рассчитает: наклоняем всё тело,
    пока не коснутся оба, — по одному с каждой стороны от таза, где тяжесть."""
    if not 1.5 <= abs(gap(12.0, pose.body)) <= 4.5:
        return body
    middle = 0.8 * body.hip[0] + 0.2 * body.neck[0]
    spots = body.touching()
    pairs = [(one, two) for one in spots if one[0] < middle - 0.5 for two in spots if two[0] > middle + 0.5]
    if not pairs:
        return body
    one, two = max(pairs, key=lambda pair: pair[0][1] + (pair[1][1] - pair[0][1]) * (middle - pair[0][0]) / (
        pair[1][0] - pair[0][0]))
    turn = max(-0.9, min(0.9, -math.atan2(two[1] - one[1], two[0] - one[0])))
    cos, sin = math.cos(turn), math.sin(turn)
    return body.moved(lambda dot: (dot[0] * cos - dot[1] * sin, dot[0] * sin + dot[1] * cos))


# ------------------------------------------------------------------ наряд

#: Краски словом. Чёрное на тёмной лампе — тёмно-синее (:mod:`station_lux`), а кожа у людей своя.
INKS = {**lux.PAINTS, "skin": (255, 120, 55), "tan": (150, 70, 25), "dark": (95, 40, 12)}
#: Что какого цвета, если не сказано.
_USUAL = {"skin": "skin", "hair": "brown", "top": "white", "pants": "blue", "shoes": "red", "hat": "gray",
          "band": "red", "skirt": "pink", "belt": "black", "gloves": "white", "socks": "white", "beard": "white",
          "tail": "brown", "hold1": "gold", "hold2": "brown"}
#: Шапки: ряды над лбом, нижний ложится на верхний ряд головы. B — цвет шапки, C — её ленты, A — волос, W — белый.
HATS = {
    "fedora": (".CCC.", "BBBBBBB"), "bowler": (".BBB.", "BBBBB"), "tophat": (".BBB.", ".CCC.", "BBBBB"),
    "cap": (".BBB.", ".BBBBB"), "crown": ("B.B.B", "BBBBB"), "santa": ("WB...", ".BBB.", "WWWWW"),
    "helmet": (".BBB.", "BBBBB"), "headband": ("CCCCC",), "chef": ("BBBBB", "BBBBB", ".BBB."),
    "turban": (".BBB.", "BBBBB"), "ushanka": (".BBB.", "BBBBB"), "witch": ("..B..", ".BBB.", "BBBBBBB"),
    "sombrero": (".BBB.", "BBBBBBB"), "halo": (".BBB.", ".....", ".AAA."), "bun": ("..A..", ".AAA."),
    "mohawk": ("..A..", ".AAA."), "horns": ("B...B", ".AAA."), "antenna": ("..C..", "..B..", ".AAA."),
    "bow": ("BB.BB", ".ABA."),
    "cat": ("A...A", "AAAAA"), "bear": ("AA.AA", "AAAAA"), "rabbit": (".A.A.", ".A.A.", ".AAA."),
}
SKIRTS = ("tutu", "short", "long")
#: Что держат: палкой рисуется всё, кроме последних семи; у тех, что в ``_TIPPED``, на конце навершие.
HOLDS = ("stick", "sword", "bow", "cane", "axe", "hammer", "broom", "torch", "racket", "flag", "guitar", "barbell",
         "violin", "shield", "rope", "accordion", "drum")
_TIPPED = ("axe", "hammer", "broom", "torch", "racket", "flag")
#: Это держат обеими руками: второй вещи места нет.
BOTH_HANDS = ("guitar", "barbell", "rope", "accordion", "drum")
#: Как ещё модель зовёт то, что кукла умеет носить и держать, и краски, которых у лампы нет.
_ALSO = {word: known for known, others in {
    "guitar": "balalaika ukulele banjo bass", "sword": "katana saber sabre knife dagger rapier machete",
    "broom": "mop rake", "hammer": "mace club sledgehammer", "rope": "jumprope", "stick": "staff spear pole wand baton",
    "ushanka": "papakha papaha beanie", "cap": "beret kepi visor", "fedora": "cowboy panama trilby tricorn pirate",
    "helmet": "hood kerchief headscarf scarf mask hardhat", "crown": "tiara kokoshnik diadem", "horns": "antlers devil",
    "tophat": "bucket pot cylinder", "accordion": "garmon bayan concertina harmonica", "drum": "drums tambour",
    "cat": "fox wolf tiger squirrel", "bear": "dog mouse monkey panda lion", "rabbit": "hare bunny donkey",
    "gray": "grey silver steel", "gold": "golden", "blue": "navy", "cyan": "turquoise azure teal", "tan": "beige khaki",
    "green": "olive lime", "purple": "violet lilac", "pink": "magenta", "red": "crimson scarlet maroon burgundy",
    "white": "cream ivory",
}.items() for word in others.split()}
#: Чем перекрасить вещь, которая одного цвета с одеждой: первым, что с ней не сольётся.
_BRIGHT = ("white", "yellow", "cyan", "pink")


class Look(NamedTuple):
    """Наряд: краски букв и то, что на герое и у него в руках."""

    paints: dict
    hat: str = ""
    hair: str = ""
    skirt: str = ""
    belt: bool = False
    gloves: int = 0
    socks: bool = False
    beard: bool = False
    tail: bool = False
    hold1: str = ""
    hold2: str = ""
    reach1: float = 4
    reach2: float = 4
    glasses: bool = False
    #: Голову и туловище закрывает чёрное: на тёмной лампе его не видно, нужен свет позади.
    black: bool = False
    #: На голове несут ношу: от шапки видны одни поля.
    loaded: bool = False


def _words(said: dict, part: str) -> list:
    """Слова о части наряда. «None» и «nothing» — тоже ответ: этого на герое нет."""
    words = [_ALSO.get(word, word) for word in re.findall(r"[a-z]+|\d+", str(said.get(part) or "").lower())]
    return [] if {"none", "no", "nothing"} & set(words) else words


def _merges(one: tuple, two: tuple) -> bool:
    """Два цвета на лампе не различить: и оттенок тот же, и яркость."""
    light, other = max(one), max(two)
    return max(abs(a / light - b / other) for a, b in zip(one, two)) < 0.25 and 0.5 < light / other < 2


def standing_out(rgb: tuple, clothes: list) -> tuple:
    """Цвет вещи; сливается с одеждой — другой, поярче."""
    if not any(_merges(rgb, one) for one in clothes):
        return rgb
    return next((INKS[name] for name in _BRIGHT if not any(_merges(INKS[name], one) for one in clothes)), rgb)


def _dimmed(rgb: tuple, share: float) -> tuple:
    return tuple(round(part * share) for part in rgb)


def _shades(rgb: tuple) -> tuple:
    """Ближнее, туловище и дальнее: одним цветом рука сливается с телом. Тёмному темнеть некуда — светлеет ближнее."""
    return tuple(_dimmed(rgb, share) for share in ((1.7, 1.0, 0.65) if max(rgb) < 130 else (1.0, 0.62, 0.38)))


def dressed(said: dict) -> Look:
    """Наряд со слов модели: «black fedora» — и что это, и какого цвета. Незнакомая шапка — купол, незнакомая вещь в
    руке — пара точек, того же цвета; остальное незнакомое — как будто его нет."""
    words = {part: _words(said, part) for part in (*_USUAL, "sleeves", "glasses")}
    named = {part: next((word for word in words[part] if word in INKS), "") for part in words}
    inks = [word for word in words["hold1"] if word in INKS]
    got = {part: INKS[named[part] or usual] for part, usual in _USUAL.items()}
    if named["skin"] == "black":
        got["skin"] = INKS["dark"]
    legs = got["skin"] if {"skin", "bare"} & set(words["pants"]) else got["pants"]
    sleeve, leg, shoe = _shades(INKS[named["sleeves"]] if named["sleeves"] else got["top"]), _shades(legs), _shades(
        got["shoes"])

    def kind(part: str, known) -> str:
        return next((word for word in words[part] if word in known), "")

    def held(part: str) -> tuple:
        what = kind(part, HOLDS)
        long = next((int(word) for word in words[part] if word.isdigit()), {"sword": 5, "": 1}.get(what, 4))
        return what or ("stick" if words[part] else ""), max(1, min(9, long))

    (hold1, reach1), (hold2, reach2) = held("hold1"), held("hold2")
    if hold1 in BOTH_HANDS:
        hold2 = ""
    for part in ("hold1", "hold2"):
        got[part] = standing_out(got[part], [got["top"], sleeve[0], legs])
    paints = {"A": got["hair"], "H": got["skin"], "h": _dimmed(got["skin"], 0.45), "E": (4, 4, 8),
              "R": got["beard"], "T": _shades(got["top"])[1], "S": sleeve[0], "s": sleeve[2], "L": leg[0], "l": leg[2],
              "F": shoe[0], "f": shoe[2], "W": got["socks"], "B": got["hat"], "C": got["band"], "K": got["skirt"],
              "k": _dimmed(got["skirt"], 0.6), "b": got["belt"], "G": got["gloves"], "P": got["hold1"],
              "Q": got["hold2"], "D": got["tail"], "O": INKS[named["glasses"] or "black"], "p": got["hold1"]}
    if hold1 == "guitar":  # гриф — не цвета корпуса
        paints["Q"] = standing_out(INKS["brown"], [got["top"], got["hold1"], sleeve[0]])
    if hold1 in ("accordion", "drum"):  # складки мехов; кожа и обручи барабана, палочки
        paints["Q"] = standing_out(INKS[inks[1] if len(inks) > 1 else "white"], [got["hold1"]])
        paints["p"] = standing_out(INKS["brown"], [got["hold1"]])
    if set(_TIPPED) & set(words["hold1"]):  # «axe gray brown» — топор серый, топорище коричневое
        paints["P"] = INKS[inks[1] if len(inks) > 1 else "brown"]
    dome = "helmet" if set(words["hat"]) - {"sunglasses", "glasses", *INKS} else ""
    return Look(paints, kind("hat", HATS) or kind("hair", HATS) or dome, kind("hair", ("bald", "long")),
                kind("skirt", SKIRTS) or ("short" if words["skirt"] else ""), bool(words["belt"]),
                0 if not words["gloves"] else 1 if "one" in words["gloves"] else 2, bool(words["socks"]),
                bool(words["beard"]), bool(words["tail"]), hold1, hold2, reach1, reach2,
                bool(words["glasses"]) or "sunglasses" in words["hat"], named["top"] == named["pants"] == "black")


def silhouette(paints: dict) -> dict:
    """Те же краски для светлого фона: чёрное — по-настоящему чёрное."""
    dark = _shades(INKS["black"])
    return {letter: (0, 0, 0) if rgb in dark else rgb for letter, rgb in paints.items()}


# ------------------------------------------------------------------ рисунок

#: Голова сбоку (смотрит вправо), спереди и сзади: A волосы, H лицо, E глаз. У мелкой куклы глазу места нет.
_HEADS = {"side": (".AAA", "AAHH", "AHEH", ".HHH"), "front": (".AAA.", "AHHHA", "HEHEH", ".HHH."),
          "back": (".AAA.", "AAAAA", "AAAAA", ".AAA.")}
_SMALL_HEADS = {"side": ("AAA", "AHH", ".HH"), "front": ("AAA", "HHH", "HHH"), "back": ("AAA", "AAA", "AAA")}
_LONG = {"side": ("AAHH", "A..."), "front": ("AHHHA", "A...A"), "back": ("AAAAA", ".AAA.")}


def _over(below: str, above: str) -> str:
    size = max(len(below), len(above))
    return "".join(top if top != "." else low for low, top in zip(below.ljust(size, "."), above.ljust(size, ".")))


def _head(view: str, look: Look, small: bool) -> tuple:
    """Голова с волосами, бородой и шапкой: ряды букв и место внутри них, которым её сажают на шею."""
    rows = list((_SMALL_HEADS if small else _HEADS)[view])
    wide = len(rows[0])
    if look.hair == "bald":
        rows = [row.replace("A", "H") for row in rows]
    if look.glasses and view != "back" and not small:
        rows[2] = {"side": rows[2][:2] + "OO", "front": "OOHOO"}[view]
    if look.beard and view != "back":
        rows = [*rows[:-1], rows[-1].replace("H", "R"), *([] if small else [".RRR"[:wide].ljust(wide, ".")])]
    elif look.hair == "long" and not small:
        rows[3:] = _LONG[view]
    middle = [wide / 2 - 0.5, 1.1 if small else 1.6]
    hat = HATS.get(look.hat, ())
    if look.loaded and hat and "A" not in hat[-1]:
        hat = hat[-1:]
    if hat:
        spare = max(0, max(map(len, hat)) - wide)
        left = spare // 2 if view == "side" else (spare + 1) // 2
        rows = ["." * left + row + "." * (spare - left) for row in rows]
        rows[0] = _over(rows[0], hat[-1].center(len(rows[0]), "."))
        rows = [row.center(len(rows[0]), ".") for row in hat[:-1]] + rows
        middle = [middle[0] + left, middle[1] + len(hat) - 1]
    wide = max(map(len, rows))
    return [row.ljust(wide, ".") for row in rows], middle


def _turned(rows: list, middle: list, quarters: int) -> tuple:
    """Рисунок, повёрнутый на четверти круга по часовой стрелке."""
    for _ in range(quarters % 4):
        tall = len(rows)
        rows = ["".join(rows[tall - 1 - down][aside] for down in range(tall)) for aside in range(len(rows[0]))]
        middle = [tall - 1 - middle[1], middle[0]]
    return rows, middle


class Page:
    """Лист в точках: где какая краска. ``zoom`` — во сколько раз он крупнее экрана: лампе — один к одному, а критику
    (:func:`station_film.strip`) те же позы покажем подробнее."""

    def __init__(self, zoom: int = 1) -> None:
        self.zoom, self.dots = zoom, {}

    def dot(self, spot: tuple, paint: str) -> None:
        self.stamp(spot, [paint], [0, 0])

    def limb(self, one: tuple, two: tuple, thick: tuple, paint: str) -> None:
        """Отрезок ровной толщины: в начале и в конце она может быть своя."""
        one, two = (tuple((part + 0.5) * self.zoom - 0.5 for part in spot) for spot in (one, two))
        along = 0 if abs(two[0] - one[0]) > abs(two[1] - one[1]) else 1
        if one[along] > two[along]:
            one, two, thick = two, one, thick[::-1]
        length = two[along] - one[along]
        spare = (near(thick[0] * self.zoom) - 1) // 2 if self.zoom > 1 else 0  # крупно видно, что концы обрублены
        for place in range(near(one[along]) - spare, near(two[along]) + spare + 1):
            share = min(1.0, max(0.0, (place - one[along]) / length)) if length else 0.0
            middle = one[1 - along] + (two[1 - along] - one[1 - along]) * share
            size = max(1, round((thick[0] + (thick[1] - thick[0]) * share) * self.zoom))
            start = math.floor(middle - size / 2 + 1)
            for aside in range(start, start + size):
                self.dots[(place, aside) if along == 0 else (aside, place)] = paint

    def stamp(self, spot: tuple, rows: list, middle: list) -> None:
        """Рисунок рядами букв; ``middle`` — его точка, которая ложится на ``spot``."""
        left, top, zoom = near(spot[0] - middle[0]), near(spot[1] - middle[1]), self.zoom
        cells = [(cell % zoom, cell // zoom) for cell in range(zoom * zoom)]
        for down, row in enumerate(rows):
            for aside, letter in enumerate(row):
                if letter != ".":
                    x, y = (left + aside) * zoom, (top + down) * zoom
                    self.dots.update(((x + right, y + low), letter) for right, low in cells)


class Puppet:
    """Кукла в одной позе: пол — ноль, таз по ширине — ноль. ``wag`` — насколько отведён хвост, ``roof`` — сколько рядов
    до верха экрана: что в руке выше него, рисуем короче; ``page`` — на каком листе (:class:`Page`)."""

    def __init__(self, pose: Pose, look: Look, size: float, zoom: int = 1, wag: float = 0.0, roof: int = 0,
                 page: type = Page) -> None:
        self.pose, self.look, self.size, self.wag, self.roof = pose, look, size, wag, roof
        self.small = size < _SMALL and zoom == 1  # крупно видно и лицо мелкой куклы
        body = body_of(pose, size)
        drop = -max(spot[1] for spot in body.touching()) - pose.up
        self.body = body.moved(lambda dot: (dot[0], dot[1] + drop))
        self.page = page(zoom)
        self.crown = 0  # ряд, в котором макушка: на неё кладут ношу

    def drawn(self) -> Page:
        far, close, face = 1, 0, self.pose.face
        if face == "back":
            order = ((self._arm, close), (self._arm, far), (self._second_hold,), (self._hold,), (self._leg, far),
                     (self._leg, close), (self._trunk,), (self._skirt,), (self._crowned,), (self._tail,))
        elif face == "front":
            order = ((self._tail,), (self._leg, far), (self._leg, close), (self._trunk,), (self._skirt,),
                     (self._crowned,), (self._second_hold,), (self._arm, far), (self._arm, close), (self._hold,))
        else:
            order = ((self._tail,), (self._arm, far), (self._leg, far), (self._leg, close), (self._trunk,),
                     (self._skirt,), (self._crowned,), (self._second_hold,), (self._hold,), (self._arm, close))
        for paint, *what in order:
            paint(*what)
        return self.page

    def _shade(self, number: int, letter: str) -> str:
        """Дальние рука и нога сбоку — тёмные: иначе две ноги сливаются в одну."""
        return letter if number == 0 or self.pose.flat else letter.lower()

    def _leg(self, number: int) -> None:
        hip, knee, ankle, tip = self.body.legs[number]
        page, paint, shoe = self.page, self._shade(number, "L"), self._shade(number, "F")
        page.limb(hip, knee, (2, 2), paint)
        page.limb(knee, ankle, (2, 1 if self.look.socks else 2), paint)
        for spot in (ankle, between(ankle, knee, 0.3)) if self.look.socks else ():
            page.dot(spot, "W")
        if abs(tip[1] - ankle[1]) < 0.5 and tip[1] < 0.5:  # стоит всей стопой
            side, start = (-1 if number else 1, 0.0) if self.pose.flat else (1, -0.35)
            for along in range(2 if self.pose.flat else 3):
                page.dot((ankle[0] + start + side * along, ankle[1] + _SOLE), shoe)
        else:
            page.limb(between(ankle, tip, 0.55), between(ankle, tip, 1.15), (1, 1), shoe)

    def _arm(self, number: int) -> None:
        shoulder, elbow, hand = self.body.arms[number]
        self.page.limb(shoulder, elbow, (1, 1), self._shade(number, "S"))
        self.page.limb(elbow, hand, (1, 1), self._shade(number, "S"))
        gloved = self.look.gloves == 2 or self.look.gloves == 1 and number == 0
        self.page.dot(hand, "G" if gloved else self._shade(number, "H"))

    def _trunk(self) -> None:
        shoulders = (4 if self.small else 5) if self.pose.flat else 3
        self.page.limb(self.body.hip, self.body.neck, (3, shoulders), "T")
        if self.look.belt:
            waist = off(self.body.hip, self.pose.body, 0.7)
            self.page.limb(*(off(waist, self.pose.body + side, 1) for side in (3, 9)), (1, 1), "b")

    def _tail(self) -> None:
        if self.look.tail:
            start = off(self.body.hip, self.pose.body + 9, 1.4)
            bend = off(start, self.pose.body + 9 + self.wag, 1.6)
            self.page.limb(start, bend, (1, 1), "D")
            self.page.limb(bend, off(bend, self.pose.body + 10.5 + self.wag, 1.6), (1, 1), "D")

    def _skirt(self) -> None:
        kind, (x, y), page = self.look.skirt, self.body.hip, self.page
        if kind == "tutu":
            page.limb((x - 4, y - 1), (x + 4, y - 1), (1, 1), "K")
            page.limb((x - 2, y - 2), (x + 2, y - 2), (1, 1), "K")
        elif kind:
            ends = [leg[1 if kind == "short" else 2] for leg in self.body.legs]
            left, right = min(x - 1, *(end[0] for end in ends)) - 1, max(x + 1, *(end[0] for end in ends)) + 1
            rows = max(1, near(max(end[1] for end in ends) - y))
            for down in range(rows + 1):
                hem = between((x - 1, x + 1), (left, right), down / rows)
                page.limb((hem[0], y + down), (hem[1], y + down), (1, 1), "K" if down < rows else "k")

    def _crowned(self) -> None:
        tilt = gap(12.0, self.pose.head)
        rows, middle = _turned(*_head(self.pose.face if self.pose.flat else "side", self.look, self.small),
                               0 if abs(tilt) < 2 else round(tilt / 3))
        self.page.stamp(self.body.head, rows, middle)
        self.crown = near(self.body.head[1] - middle[1])

    def _hold(self) -> None:
        """То, что в первой руке; штанга, гитара и скакалка — в обеих."""
        kind, page = self.look.hold1, self.page
        hand, other = self.body.arms[0][2], self.body.arms[1][2]
        if kind == "barbell":
            x, y = between(hand, other, 0.5)
            page.limb((x - 6, y), (x + 6, y), (1, 1), "P")
            for aside in (-6.5, 6.5):
                page.limb((x + aside, y - 1.5), (x + aside, y + 1.5), (2, 2), "Q")
        elif kind == "rope":
            self._rope(hand, other)
        elif kind == "accordion":
            self._bellows(hand, other)
        elif kind == "drum":  # палочки продолжают руки: куда предплечье, туда и удар
            for (_, _, hand), hours in zip(self.body.arms, (self.pose.arm1, self.pose.arm2)):
                page.limb(off(hand, hours[1], 0.8), off(hand, hours[1], 2.6), (1, 1), "p")
        elif kind == "guitar":
            page.limb(hand, other, (1, 1), "Q")
            page.stamp(between(hand, self.body.hip, 0.35), [".PP.", "PPPP", "PPPP", ".PP."], [1.5, 1.5])
        elif kind:
            end = self._tip(hand, self.pose.hold1, self.look.reach1)
            page.limb(hand, end, (1, 1), "P")
            if kind in _TIPPED:
                page.stamp(end, ["pp", "pp"], [0.5, 0.5])

    def _bellows(self, one: tuple, two: tuple) -> None:
        """Гармонь от руки до руки: разводят их — тянутся мехи, сводят — складываются. Уже четырёх точек не бывает."""
        length = math.dist(one, two)
        aside, down = ((one[0] - two[0]) / length, (one[1] - two[1]) / length) if length > 1 else (1.0, 0.0)
        page, middle, step = self.page, between(one, two, 0.5), 1.0 if self.page.zoom == 1 else 0.75
        last = (near(max(length, 4.0) / step) | 1) - 1  # чётное: с обоих краёв крышки, и они одного цвета

        def at(place: int, over: float = 0.0) -> tuple:
            along = (place - last / 2) * step
            return middle[0] + aside * along + down * over, middle[1] + down * along - aside * over

        if step == 1:  # гармонь наискось: между складками в точку остались бы дыры
            page.limb(at(0), at(last), (3, 3), "P")
        for place in range(1, last):
            page.limb(at(place, 1.3), at(place, -1.3), (step, step), "PQ"[place % 2])
        for place in (0, last):
            page.limb(at(place, 1.6), at(place, -1.6), (1, 1), "P")
            page.dot(at(place), "G" if self.look.gloves else "H")

    def _tip(self, hand: tuple, hour: float, length: float) -> tuple:
        """Конец того, что в руке. За край экрана не выходит: топор над головой заносят назад, и он кажется короче."""
        aside, down = way(hour)
        if self.roof and down < -0.1:
            length = min(length, max(1.0, (self.roof - 1.5 + hand[1]) / -down))
        if self.roof and abs(aside) > 0.1:
            length = min(length, max(1.0, (_ASIDE - math.copysign(hand[0], hand[0] * aside)) / abs(aside)))
        return off(hand, hour, length)

    def _rope(self, one: tuple, two: tuple) -> None:
        """Скакалка от руки до руки: середина проходит над головой, когда ``hold1`` — 12, и под ногами — 6."""
        rise = -way(self.pose.hold1)[1]
        deep = (self.body.head[1] - 2.6 - one[1]) * rise if rise > 0 else (0.2 + one[1]) * rise
        if self.roof:
            deep = max(deep, 1.0 - self.roof - one[1])
        swell = 0 if self.pose.flat else 1.6
        for step in range(15):
            bow = math.sin(math.pi * step / 14)
            x, y = between(one, two, step / 14)
            self.page.dot((x + swell * bow * (1 if step > 7 else -1), y + deep * bow ** 0.5), "P")

    def _second_hold(self) -> None:
        """То, что во второй руке; скрипка — от подбородка до неё. И барабан на животе: руки и палочки — поверх."""
        kind, hand, page = self.look.hold2, self.body.arms[1][2], self.page
        if self.look.hold1 == "drum":
            x, y = self.body.hip
            page.stamp((x if self.pose.flat else x + 3, y), ["QQQQQQ", "PPPPPP", "PPPPPP", "QQQQQQ"], [2.5, 1])
        if kind == "violin":
            page.limb(self.body.neck, off(hand, self.pose.arm2[0], 1), (2, 1), "Q")
        elif kind == "shield":
            page.stamp(hand, ["QQQ", "QQQ", "QQQ", ".Q."], [1, 1.5])
        elif kind:
            page.limb(hand, self._tip(hand, self.pose.hold2, self.look.reach2), (1, 1), "Q")
