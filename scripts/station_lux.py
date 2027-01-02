"""Картинки лампы: заливка цветом, надпись, готовые из комплекта и то, что нарисовала модель.

Экран лампы — трубка 32×16 точек: по кругу 32, край сходится с краем. Картинка для неё — короткая программа на языке
Lux (``docs/LUX.md`` прошивки mylamp); здесь — всё, что колонка знает об этом языке."""

from __future__ import annotations

import collections
import hashlib
import itertools
import random
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Iterator, NamedTuple, Optional, Tuple

from station_keep import keep
from station_words import alike, stem, words_of

Colour = Tuple[int, int, int]

#: Доля полной яркости всех диодов, выше которой колонка картинку не держит: ограничителя тока у лампы нет, а белый во
#: весь экран втрое прожорливее самого яркого из её собственных эффектов (замер 25.12: «Нян Кот» 0,82, белый 3,0).
LOAD_MAX = 0.8

NO_CLOCK = "clock {\n  enabled = 0\n}\n"
_DOT = 'sprite {name} {{\n  bitmap """\n  #\n  """\n}}\n'
DOT = _DOT.format(name="dot")


def load(frame: bytes) -> float:
    """Насколько нагружены диоды: 1 — все горят чистым красным, 3 — все белым."""
    return 3 * sum(frame) / (255 * len(frame)) if frame else 0.0


def layer(name: str, use: str, *lines: str) -> str:
    return "\n  ".join((f"layer {name} {{", f"use {use}", *lines)) + "\n}\n"


def sprite(name: str, *rows: str) -> str:
    """Форма без палитры: ``#`` красит цвет слоя."""
    return f'sprite {name} {{\n  bitmap """\n' + "".join(f"  {row}\n" for row in rows) + '  """\n}\n'


def fill(rgb: Colour) -> str:
    """Весь экран одним цветом. Слишком прожорливый цвет — тусклее, но тот же."""
    share = min(1.0, LOAD_MAX * 255 / max(1, sum(rgb)))
    red, green, blue = (round(part * share) for part in rgb)
    return (f'effect "colour"\n\n{NO_CLOCK}\n' + _DOT.format(name="dot")
            + layer("all", "dot", f"color rgb({red}, {green}, {blue})", "scale = 32"))


def limited(source: str, share: float) -> str:
    """Та же картинка, приглушённая: ``share`` от прежней яркости. Приглушённую можно приглушить ещё раз."""
    grey, name = round(255 * share), f"igor_limit{source.count('layer igor_limit')}"
    return (source.rstrip() + "\n\n" + _DOT.format(name=name)
            + layer(name, name, f"color rgb({grey}, {grey}, {grey})", "scale = 32", "blend = multiply", "z = 99"))


# ------------------------------------------------------------------ с обеих сторон лампы

#: Экран: по кругу 32 столбца, с одной стороны видно половину. Темнее ``_SEEN`` столбец не виден, а тёмных подряд
#: полкруга — это картинка, которой с другой стороны нет.
_AROUND, _HALF, _SEEN = 32, 16, 60


def one_sided(frames: list) -> bool:
    """Картинка только на одной стороне: на всех кадрах тёмная одна и та же дуга лампы."""
    row = 3 * _AROUND
    lit = [any(sum(frame[at:at + 3]) > _SEEN for frame in frames for at in range(3 * column, len(frame), row))
           for column in range(_AROUND)]
    arcs = "".join("#" if column else "." for column in lit * 2).split("#")
    return any(lit) and max(map(len, arcs)) >= _HALF


#: Слой или цикл со слоями и, если это цикл, откуда, докуда и через сколько он идёт.
_BLOCK = re.compile(r"^[ \t]*(?:layer[ \t]+\w+|for\b[^{\n]*)[ \t]*\{", re.M)
_TIMES = re.compile(r"\s*for\s+\w+\s*=\s*(-?\d+)\s*;\s*\w+\s*<(=?)\s*(-?\d+)\s*;\s*\w+\s*=\s*\w+\s*\+\s*(\d+)")


def on_both_sides(source: str) -> str:
    """Та же картинка и с другой стороны лампы. Пусто — так не выйдет: слоёв станет слишком много."""
    copies, layers, end = [], 0, 0
    for start in _BLOCK.finditer(source):
        if start.start() < end:  # слой внутри цикла: он уже взят вместе с ним
            continue
        depth, end = 1, start.end()
        while depth and end < len(source):
            depth += {"{": 1, "}": -1}.get(source[end], 0)
            end += 1
        block, count = source[start.start():end], 1
        if block.lstrip().startswith("for"):
            times = _TIMES.match(block)
            if not times:
                return ""
            first, last, step = int(times[1]), int(times[3]) + bool(times[2]), int(times[4])
            count = max(0, -(-(last - first) // step))
        layers += count * len(re.findall(r"\blayer\b", block))
        copies.append(_LAYER.sub(_moved, block))
    return "\n".join([source.rstrip(), "", *copies, ""]) if copies and 2 * layers <= 64 else ""


def _moved(layer: re.Match) -> str:
    """Слой на полкруга дальше. Столбец экрана, от которого считают цвет и прозрачность, — тоже."""
    lines = []
    for line in re.sub(r"\blayer(\s+\w+)", r"layer\1_too", layer[0], count=1).splitlines():
        key = re.match(r"\s*(\w+)", line)
        if key and key[1] in ("color", "alpha"):
            line = re.sub(r"\bnx\b", f"((x + {_HALF}) % {_AROUND} / {_AROUND})", re.sub(
                r"\bx\b", f"((x + {_HALF}) % {_AROUND})", line))
        elif key and key[1] == "x":
            line = re.sub(r"=\s*(.*)$", rf"= (\1) + {_HALF}", line)
        elif key and key[1] == "use" and not re.search(r"^\s*x\s*=", layer[0], re.M):
            line += f"\n  x = {_HALF}"
        lines.append(line)
    return "\n".join(lines)


# ------------------------------------------------------------------ надпись

#: Знаки, которые есть в шрифте лампы. Ё в нём нет.
_SIGNS = set("АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 !.,:-+?")
_ALIKE = str.maketrans({"Ё": "Е", "—": "-", "–": "-", ";": ",", "…": "."})
#: Столько знаков видно вокруг лампы сразу; столько — в самой длинной надписи (слоёв у эффекта не больше 64).
ROUND, TEXT_MAX = 8, 48
_INK = "color rgb(255, 120, 20)"


def lettered(text: str) -> str:
    """Те же слова буквами лампы; чего в её шрифте нет — пропущено."""
    return " ".join("".join(sign for sign in text.upper().translate(_ALIKE) if sign in _SIGNS).split())


def ticker(text: str) -> str:
    """Надпись вокруг лампы. Короткая медленно поворачивается вся, длинная бежит. Писать нечего — пусто."""
    line = lettered(text)[:TEXT_MAX].rstrip()
    head = f'effect "text"\n\n{NO_CLOCK}\n'
    if len(line) <= ROUND:
        big = 2 if len(line) <= ROUND // 2 else 1
        return line and head + f'text words "{line}"\n' + layer("words", "words", _INK, "x = -t * 6",
                                                                f"y = {8 - 3 * big}", f"scale = {big}")
    # Лампа круглая: целиком длинная строка налезла бы сама на себя. Буквы идут по одной и видны только на круге
    letters = {sign: f"sign{number}" for number, sign in enumerate(sorted(set(line) - {" "}))}
    around = 4 * len(line) + 32
    parts = [f'text {name} "{sign}"\n' for sign, name in letters.items()]
    for place, sign in enumerate(line):
        if sign != " ":
            where = f"32 + {4 * place} - fmod(t * 7, {around})"
            parts.append(layer(f"at{place}", letters[sign], _INK, f"x = {where}", "y = 5",
                               f"visible = step(0, {where}) * step({where}, 28)"))
    return head + "".join(parts)


# ------------------------------------------------------------------ картинка с телефона

#: Рядов на экране, красок в картинке и кадров в ней — не больше: краска — буква, а память у лампы не бездонная.
_HIGH, _PHOTO_PAINTS, _PHOTO_SHOTS = 16, 26, 24
#: Темнее — точка не горит. У диодов нет гаммы: краска экрана на них бледнее.
_NIGHT, _LEDS = 24, bytes(round(255 * (part / 255) ** 1.8) for part in range(256))
#: Сколько кадров в секунду у гифки, самое меньшее и самое большее.
_PACE = 1, 15


def photo(title: str, wide: int, shots: list, seconds: float = 0) -> str:
    """Картинка, которую прислали с телефона (``assets/page/picture.html``): точки R, G, B красками экрана, ``wide``
    столбцов на 16 рядов, кадр за кадром; круг длится ``seconds``. Узкая стоит с обеих сторон лампы. Прислали не
    картинку — ``ValueError``."""
    if wide not in (_HALF, _AROUND) or not 1 <= len(shots) <= _PHOTO_SHOTS or any(
            len(shot) != 3 * wide * _HIGH for shot in shots):
        raise ValueError("картинка не того размера")
    paints = {shot[at:at + 3] for shot in shots for at in range(0, len(shot), 3)}
    paints = sorted(paint for paint in paints if max(paint) > _NIGHT)
    if len(paints) > _PHOTO_PAINTS:
        raise ValueError("в картинке слишком много красок")
    letters = {paint: chr(65 + place) for place, paint in enumerate(paints)}
    frames = []
    for number, shot in enumerate(shots):
        dots = "".join(letters.get(shot[at:at + 3], ".") for at in range(0, len(shot), 3))
        rows = "".join(f"  {dots[at:at + wide]}\n" for at in range(0, len(dots), wide))
        frames.append(f'  frame shot{number} {{\n  bitmap """\n{rows}  """\n  }}\n')
    palette = "".join(f"  {letter} = rgb({', '.join(map(str, paint.translate(_LEDS)))})\n"
                      for paint, letter in letters.items())
    slow, fast = _PACE
    pace = max(slow, min(fast, len(shots) / seconds)) if seconds > 0 else slow
    turn = [f"frame = floor(fmod(t * {pace:.3g}, {len(shots)}))"] if len(shots) > 1 else []
    name = re.sub(r'["\\\n]', " ", title).strip() or "Картинка"
    sides = [layer(f"side{left}", "photo", f"x = {left}", "y = 0", *turn) for left in range(0, _AROUND, wide)]
    return "".join([f'effect "{name}"\n\n{NO_CLOCK}\npalette photo {{\n{palette}}}\n',
                    "sprite photo palette photo {\n", *frames, "}\n", *sides])


# ------------------------------------------------------------------ цвет словами

_WHITE, _WARM, _COLD = (255, 255, 255), (255, 150, 60), (200, 220, 255)
#: Начало слова → каким горит лампа и сам цвет: у светодиодов он другой, чем на экране компьютера.
_COLOURS = {
    "красн": ("красным", (255, 0, 0)), "ал": ("алым", (255, 20, 10)), "бордов": ("бордовым", (110, 0, 20)),
    "малинов": ("малиновым", (220, 0, 80)), "розов": ("розовым", (255, 70, 130)),
    "оранжев": ("оранжевым", (255, 90, 0)), "рыж": ("рыжим", (230, 80, 10)), "янтарн": ("янтарным", (255, 130, 0)),
    "золот": ("золотым", (255, 160, 20)), "золотист": ("золотистым", (255, 160, 20)),
    "желт": ("жёлтым", (255, 200, 0)), "лимонн": ("лимонным", (220, 255, 20)),
    "салатов": ("салатовым", (130, 255, 30)), "зелен": ("зелёным", (0, 255, 0)),
    "изумрудн": ("изумрудным", (0, 200, 80)), "мятн": ("мятным", (90, 255, 160)),
    "бирюзов": ("бирюзовым", (0, 220, 180)), "голуб": ("голубым", (60, 170, 255)), "син": ("синим", (0, 0, 255)),
    "фиолетов": ("фиолетовым", (120, 0, 255)), "сиренев": ("сиреневым", (170, 100, 255)),
    "лилов": ("лиловым", (170, 60, 220)), "пурпурн": ("пурпурным", (200, 0, 200)), "бел": ("белым", _WHITE),
    "тепл": ("тёплым белым", _WARM), "холодн": ("холодным белым", _COLD),
}
_HARD, _SOFT = "ый ой ая ое ую ым ого ом ые ою".split(), "ий ей ая яя ее ую юю им его ем ие ею".split()
_KINDS = {f"{kind}{ending}": kind for kind in _COLOURS for ending in (_SOFT if kind in ("син", "рыж") else _HARD)}
_KINDS.update({"теплее": "тепл", "потеплее": "тепл", "холоднее": "холодн", "похолоднее": "холодн"})
_SHADES = {"темно": ("тёмно-", lambda rgb: tuple(round(part * 0.35) for part in rgb)),
           "светло": ("светло-", lambda rgb: tuple(round(part + (255 - part) * 0.45) for part in rgb)),
           "нежно": ("нежно-", lambda rgb: tuple(round(part + (255 - part) * 0.45) for part in rgb)),
           "ярко": ("ярко-", lambda rgb: rgb)}


def colour(text: str) -> "Optional[tuple[Colour, str]]":
    """«Тёмно-синий» → цвет и «тёмно-синим»: лампа горит каким. Есть хоть одно другое слово — это не цвет."""
    code = re.fullmatch(r"\s*#?([0-9a-fA-F]{6})\s*", text)
    if code:
        return tuple(bytes.fromhex(code[1])), "этим цветом"
    words = words_of(text)
    if [_KINDS.get(word) for word in words] in (["тепл", "бел"], ["холодн", "бел"]):
        words = words[:1]
    shade = _SHADES.get(words[0]) if len(words) == 2 else None
    kind = _KINDS.get(words[-1]) if len(words) == 1 or shade else None
    if not kind:
        return None
    name, rgb = _COLOURS[kind]
    return (shade[1](rgb), shade[0] + name) if shade else (rgb, name)


# ------------------------------------------------------------------ готовые картинки

NAME_MAX = 60


class Picture(NamedTuple):
    """Картинка, которая лежит у колонки: имя, другие имена и сама программа."""

    name: str
    names: tuple
    source: str


def load_pictures(folder: Path) -> list:
    """Все ``*.lux`` в папке. Первая строка каждой — ``// Ёлочка | ёлка, новогодняя ёлка``."""
    pictures = []
    for path in sorted(folder.glob("*.lux")):
        source = path.read_text(encoding="utf-8")
        name, _, others = source.partition("\n")[0].lstrip("/ ").partition("|")
        pictures.append(Picture(name.strip(), tuple(filter(None, map(str.strip, others.split(",")))), source))
    return pictures


def titled(words: str) -> str:
    """Имя картинки из слов человека: одной строкой и с большой буквы."""
    name = " ".join(words.replace("|", " ").split())[:NAME_MAX].rstrip()
    return name[:1].upper() + name[1:]


def keep_picture(folder: Path, name: str, asked: str, source: str) -> None:
    """Положить картинку в папку, как лежат готовые: имя и слова, которыми её просили. Прежнюю с тем же именем она
    заменит."""
    folder.mkdir(exist_ok=True)
    path = folder / (hashlib.sha256(name.lower().encode("utf-8")).hexdigest()[:12] + ".lux")
    keep(path, f"// {name} | {' '.join(words_of(asked))}\n{source}\n")


# ------------------------------------------------------------------ фигурки


#: Глаз: зрачок и белок. Закрывается он весь.
_EYES = "ow"
#: Белок: белее и ярче — слепит. Кожа светлая, если краски в сумме не меньше ``_LIGHT``: на ней виден и тёмный глаз.
_WHITE, _LIGHT = (225, 225, 235), 330


#: Чьи рисунки не отражают: у флага сменились бы полосы, а «5» перестала бы быть пятёркой.
UPRIGHT = ("flag_", "digit_")


class Drawing(NamedTuple):
    """Рисунок точками: цвета букв A, B, … и ряды. ``.`` — пусто, ``o`` — глаз, ``w`` — белок в нём, ``x`` — прорезь:
    рот, окно. ``step`` — ряды второго кадра: шаг, взмах крыльев, оборот колёс; бывает он не у всех. ``upright`` — не
    отражать (:data:`UPRIGHT`), куда бы ни смотрел герой."""

    colours: list
    rows: list
    step: list = []
    upright: bool = False

    @property
    def alive(self) -> bool:
        return any(dot in row for row in self.rows for dot in _EYES)


class Figure(NamedTuple):
    """Строка ``assets/lamp/figures.txt``: имя для модели, имена для человека и рисунки от мелкого к крупному. У флагов
    рисунок один."""

    slug: str
    names: list
    sizes: list

    @property
    def small(self) -> Drawing:
        """Для сценки: рядом с ним ещё хватает места на дорогу, волны и луну."""
        return fitting(self, 12, 10)

    @property
    def big(self) -> Drawing:
        return self.sizes[-1]


def figure_of(line: str) -> Figure:
    """Фигурка из строки набора."""
    slug, names, *drawings = line.rstrip("\n").split("|")
    upright = slug.startswith(UPRIGHT)
    return Figure(slug, names.split(","), [
        Drawing([tuple(bytes.fromhex(colour)) for colour in colours.split()], *(
            frame.split("/") for frame in rows.split("~")), upright=upright)
        for colours, rows in zip(drawings[::2], drawings[1::2])])


@lru_cache(maxsize=32)
def figure_by_slug(book: Path, slug: str) -> Optional[Figure]:
    """Фигурка по имени для модели."""
    with book.open(encoding="utf-8") as lines:
        return next((figure_of(line) for line in lines if line.startswith(f"{slug}|")), None)


def fitting(figure: Figure, width: int, height: int) -> Drawing:
    """Самый крупный рисунок, который вместе с каймой умещается; не умещается ни один — самый мелкий."""
    return next((drawing for drawing in reversed(figure.sizes)
                 if len(drawing.rows[0]) + 2 <= width + 1 and len(drawing.rows) + 1 <= height), figure.sizes[0])


def figures(book: Path):
    """Набор по одной фигурке: целиком колонка его в памяти не держит."""
    with book.open(encoding="utf-8") as lines:
        yield from map(figure_of, lines)


#: О какой картинке речь, эти слова не говорят: «большого дракона», «две красивые ракеты», «картинку с морем».
_NOT_NAMES = {stem(word) for word in words_of(
    "большой маленький огромный красивый милый смешной забавный веселый мне нам один два две три много с со про "
    "картинка эффект анимация рисунок рисунка так там тут чтобы чтоб который это он она они его ее их")}


def _bare(what: str) -> list:
    """Слова просьбы, которые называют саму картинку."""
    return [word for word in words_of(what) if stem(word) not in _NOT_NAMES]


def called(what: str) -> list:
    """Какими словами искать картинку по имени: всеми, что сказаны («большой палец вверх»), потом — без лишних. Не
    сказано, какую («мне большую»), — искать нечего."""
    said, bare = words_of(what), _bare(what)
    return [] if not bare else [said] if said == bare else [said, bare]


def figures_called(book: Path, asked: list) -> dict:
    """Просьбы (слова каждой) → фигурка с таким именем. Набор читается один раз на все."""
    # Имён пять тысяч, разбирать каждое колонке долго: сначала — только те, что начинаются на ту же букву
    letters = {letter for words in asked for letter in {"е": "её"}.get(words[0][0], words[0][0])}
    first, found = letters | {letter.upper() for letter in letters}, {}
    with book.open(encoding="utf-8") as lines:
        for line in lines:
            for place, name in enumerate(line.split("|", 2)[1].split(",")):
                if name[0] not in first:
                    continue
                words = words_of(name)
                for number, wanted in enumerate(asked):
                    if alike(words, wanted):
                        rank = words != wanted, place
                        if number not in found or rank < found[number][0]:
                            found[number] = rank, line
    return {number: figure_of(line) for number, (_, line) in found.items()}


def figure_called(book: Path, what: str) -> Optional[Figure]:
    """Фигурка по имени в любой форме: «льва», «большую ракету». Такой в наборе нет — ``None``."""
    ways = called(what)
    found = figures_called(book, ways) if ways else {}
    return found[min(found)] if found else None


def figures_in(book: Path, what: str) -> list:
    """Все, кто назван в сценке: «дракон над белым медведем» → дракон и белый медведь. Пары слов — раньше одиночных."""
    words = _bare(what)
    spans = [(first, first + size) for size in (2, 1) for first in range(len(words) - size + 1)]
    spans = [(first, last) for first, last in spans if all(len(word) > 2 for word in words[first:last])
             and not (last == first + 1 and colour(words[first]))]  # «голубой» — не голубь, «зелёная» — не зелень
    found, taken, named = figures_called(book, [words[first:last] for first, last in spans]), set(), {}
    for number in sorted(found):
        first, last = spans[number]
        if not taken & set(range(first, last)):
            taken |= set(range(first, last))
            named[first] = found[number]
    return [named[first] for first in sorted(named)]


#: Каким цветом фигурку можно попросить: слово в её имени для модели и сам цвет на диодах.
PAINTS = {
    "red": (255, 0, 0), "orange": (255, 80, 0), "yellow": (255, 170, 0), "gold": (255, 130, 10),
    "green": (0, 200, 20), "cyan": (0, 190, 170), "blue": (0, 70, 255), "purple": (130, 0, 255),
    "pink": (255, 50, 120), "brown": (120, 50, 10), "white": (165, 170, 185), "gray": (80, 85, 100),
    "black": (30, 38, 90),
}
#: Фигурка в программе: ``use fig_cat`` — мелкая, ``use big_cat`` — крупная.
_USED = re.compile(r"\buse[ \t]+((fig|big)_(\w+))")
_LAYER = re.compile(r"\blayer\s+\w+\s*\{[^}]*\}")
#: Живые моргают сами: раз в четыре секунды, на пятую долю секунды.
BLINK = "frame = step(0.95, fract(t * 0.23))"


def stepping(drawing: Drawing, pace: float) -> str:
    """Строка слоя: герой шагает или машет крыльями, ``pace`` раз в секунду."""
    return f"frame = {1 + drawing.alive} * step(0.5, fract(t * {pace:g}))"


def _repainted(drawing: Drawing, paint: Colour) -> Drawing:
    """Та же фигурка другого цвета: меняется тот, которого в ней больше всего, с его оттенками. Синему трактору колёса и
    стёкла остаются прежние."""
    dots = "".join(drawing.rows)
    kinds = [_hue(colour) for colour in drawing.colours]
    amount: dict = {}
    for place, kind in enumerate(kinds):
        amount[kind] = amount.get(kind, 0) + dots.count(chr(65 + place))
    # Соседние оттенки — один цвет: рыжий кот написан и оранжевым, и жёлтым
    main = max(amount, key=lambda kind: sum(count for other, count in amount.items() if _akin(kind, other)))
    top = max(max(colour) for colour, kind in zip(drawing.colours, kinds) if _akin(main, kind))
    return drawing._replace(colours=[
        tuple(round(part * max(colour) / top) for part in paint) if _akin(main, kind) else colour
        for colour, kind in zip(drawing.colours, kinds)])


def _hue(colour: Colour) -> Optional[int]:
    """Оттенок по кругу, 0–11; у серого и белого его нет."""
    most, least = max(colour), min(colour)
    if most - least < 0.3 * most or not most:
        return None
    red, green, blue = colour
    turn = ((green - blue) / (most - least) % 6 if most == red else (blue - red) / (most - least) + 2 if most == green
            else (red - green) / (most - least) + 4)
    return round(2 * turn) % 12


def _akin(one: Optional[int], other: Optional[int]) -> bool:
    if one is None or other is None:
        return one is other
    return min((one - other) % 12, (other - one) % 12) <= 1


def _rimmed(rows: list) -> list:
    """Чёрная кайма вокруг рисунка, чтобы с фоном он не сливался. Снизу её нет: на земле фигурка стоит вплотную."""
    wide = ["." * (len(rows[0]) + 2), *(f".{row}." for row in rows)]

    def rim(top: int, left: int) -> bool:
        return any(dot != "." for row in wide[max(0, top - 1):top + 2] for dot in row[max(0, left - 1):left + 2])

    return ["".join("x" if dot == "." and rim(top, left) else dot for left, dot in enumerate(row))
            for top, row in enumerate(wide)]


def smaller(drawing: Drawing) -> Drawing:
    """Тот же рисунок без крайних точек: на точку меньше с каждой стороны."""
    wide = ["." * (len(drawing.rows[0]) + 2), *(f".{row}." for row in drawing.rows), "." * (len(drawing.rows[0]) + 2)]

    def edge(top: int, left: int) -> bool:
        return "." in (wide[top - 1][left], wide[top + 1][left], wide[top][left - 1], wide[top][left + 1])

    inner = ["".join("." if edge(top, left) else wide[top][left] for left in range(1, len(wide[0]) - 1))
             for top in range(1, len(wide) - 1)]
    rows = [row for row in inner if set(row) != {"."}]
    if not rows:
        return drawing
    left = min(len(row) - len(row.lstrip(".")) for row in rows)
    right = max(len(row.rstrip(".")) for row in rows)
    return drawing._replace(rows=[row[left:right] for row in rows], step=[])


def shine(drawing: Drawing, paint: str = "") -> str:
    """Каким цветом светится рисунок: «255, 120, 0». Самый сочный из заметных."""
    if paint:
        return ", ".join(map(str, PAINTS[paint]))
    dots = "".join(drawing.rows)
    seen = {colour: dots.count(chr(65 + place)) for place, colour in enumerate(drawing.colours)}
    return ", ".join(map(str, max(seen, key=lambda colour: (max(colour) - min(colour) + 1) * seen[colour])))


def _spots(rows: list) -> list:
    """Сросшиеся точки глаз: у каждого — (столбец, ряд) всех его точек."""
    left, found = {(x, y) for y, row in enumerate(rows) for x, dot in enumerate(row) if dot == "o"}, []
    while left:
        spot, edge = [], [min(left)]
        while edge:
            x, y = edge.pop()
            if (x, y) in left:
                left.remove((x, y))
                spot.append((x, y))
                edge += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
        found.append(spot)
    return found


def bright_eyed(drawing: Drawing) -> Drawing:
    """Тот же рисунок, но глаза видно. Тёмная точка на лампе — дырка: 28.12 про глаза на тёмном герое дети сказали
    «выколотые». Глазу из нескольких точек — белок, а зрачок внизу и смотрит, куда герой, влево; из одной — на тёмном
    светится сам. Белое вокруг уже нарисовано — так и задумано, а большое пятно — это очки или маска."""
    rows = [list(row) for row in drawing.rows]
    paints = {chr(65 + place): colour for place, colour in enumerate(drawing.colours)}
    for spot in _spots(drawing.rows):
        near = "".join(row[max(0, x - 1):x + 2] for x, y in spot for row in drawing.rows[max(0, y - 1):y + 2])
        skin = [paints[dot] for dot in near if dot in paints]
        pupil = min(spot, key=lambda dot: (-dot[1], dot[0]))
        if len(spot) > 4 or any(min(colour) > 0.6 * max(colour) > 84 for colour in skin):
            continue
        if len(spot) > 1 or sum(sum(colour) < _LIGHT for colour in skin) > len(skin) / 2:
            for x, y in spot:
                rows[y][x] = "o" if (x, y) == pupil and len(spot) > 1 else "w"
    return drawing._replace(rows=["".join(row) for row in rows])


def _closed(rows: list) -> list:
    """Тот же рисунок с закрытыми глазами: на их месте — то, что вокруг."""
    def lid(top: int, left: int) -> str:
        near = "".join(row[max(0, left - 1):left + 2] for row in rows[max(0, top - 1):top + 2])
        skin = [dot for dot in near if dot.isupper()]
        return max(skin, key=skin.count) if skin else "x"

    return ["".join(lid(top, left) if dot in _EYES else dot for left, dot in enumerate(row))
            for top, row in enumerate(rows)]


def declared(name: str, drawing: Drawing, right: bool = False, paint: str = "") -> str:
    """Палитра и рисунок фигурки на языке лампы. ``right`` — лицом вправо: нарисованы все лицом влево."""
    drawing = _repainted(drawing, PAINTS[paint]) if paint else drawing

    def turned(rows: list) -> list:
        return _rimmed([row[::-1] for row in rows] if right else rows)

    def bitmap(rows: list) -> str:
        return '  bitmap """\n' + "".join(f"  {row}\n" for row in rows) + '  """\n'

    still = turned(drawing.rows)
    frames = [("open", still)]
    if drawing.alive:
        frames.append(("shut", _closed(still)))
    if drawing.step:
        frames.append(("move", turned(drawing.step)))
    colours = [(chr(65 + place), colour) for place, colour in enumerate(drawing.colours)]
    colours += [(dot, _WHITE if dot == "w" else (0, 0, 0)) for dot in "oxw"
                if any(dot in row for _, rows in frames for row in rows)]
    palette = "".join(f"  {letter} = rgb({red}, {green}, {blue})\n" for letter, (red, green, blue) in colours)
    drawn = bitmap(still) if len(frames) == 1 else "".join(
        f"  frame {word} {{\n{bitmap(rows)}  }}\n" for word, rows in frames)
    return f"palette {name} {{\n{palette}}}\nsprite {name} palette {name} {{\n{drawn}}}\n"


def _ways(size: str, rest: str) -> Iterator[tuple]:
    """Как прочесть имя фигурки из программы: ``big_cat_blue_right`` → (cat, крупная, лицом вправо, blue). Сначала —
    целиком: есть и ``backhand_index_pointing_right``."""
    for right in (False, True):
        slug = rest[:-len("_right")] if right else rest
        if right and not rest.endswith("_right"):
            return
        yield slug, size == "big", right, ""
        plain, _, paint = slug.rpartition("_")
        if plain and paint in PAINTS:
            yield plain, size == "big", right, paint


def equipped(source: str, book: Path) -> str:
    """Программа модели вместе с фигурками, которые она взяла из набора. Живые в ней моргают."""
    wanted = {name: list(_ways(size, rest)) for name, size, rest in _USED.findall(source)
              if f"sprite {name} " not in source}
    slugs = {slug for ways in wanted.values() for slug, *_ in ways}
    found = {figure.slug: figure for figure in figures(book) if figure.slug in slugs} if slugs else {}
    ready = {}
    for name, ways in wanted.items():
        way = next((way for way in ways if way[0] in found), None)
        if way:
            slug, big, right, paint = way
            ready[name] = declared(name, found[slug].big if big else found[slug].small, right, paint)
    alive = {name for name, text in ready.items() if "frame shut" in text}

    def awake(layer: re.Match) -> str:
        used = _USED.search(layer[0])
        if not used or used[1] not in alive or re.search(r"^\s*frame\s*=", layer[0], re.M):
            return layer[0]
        return layer[0].replace(used[0], f"{used[0]}\n  {BLINK}", 1)

    return "\n".join([_LAYER.sub(awake, source), *ready.values()])


def boxed(drawing: Drawing) -> str:
    """Размер фигурки вместе с каймой, как его видит модель: «16×15»."""
    return f"{len(drawing.rows[0]) + 2}×{len(drawing.rows) + 1}"


def figure_show(figure: Figure) -> str:
    """Фигурка на лампе: ходит по кругу, покачивается, вокруг — свет её цвета и искры."""
    drawing, name = figure.big, f"big_{figure.slug}"
    width, height = len(drawing.rows[0]) + 2, len(drawing.rows) + 1
    dots = "".join(drawing.rows)
    used = {rgb: dots.count(chr(65 + place)) for place, rgb in enumerate(drawing.colours)}
    colour = max(used, key=lambda rgb: (max(rgb) - min(rgb) + 1) * used[rgb])
    glow = ", ".join(str(part // 5) for part in colour)
    spark = ", ".join(str(min(255, part + 60)) for part in colour)
    copies = 2 if width <= 16 else 1
    middle = 16 // copies
    left, top = middle - width / 2, max(0.0, (16 - height) / 2)
    sway = min(0.8, top) if top else 0
    look = [stepping(drawing, 2)] if drawing.step else [BLINK] if drawing.alive else []
    return (f'effect "figure"\n\n{NO_CLOCK}\n' + declared(name, drawing) + _DOT.format(name="dot")
            + layer("glow", "dot", "scale = 32", f"color rgb({glow})", "z = -2",
                    f"alpha = clamp(0.2 + 0.4 * cos((x - {middle} + t * 1.5) / 16 * pi * {copies})"
                    " + 0.3 * noise(nx * 6, ny * 3, t * 0.4), 0, 1)")
            + "for k = 0; k < 8; k = k + 1 {\n"
            + layer("spark", "dot", "x = fmod(k * 13 + 5, 32)", "y = fmod(k * 7 + 2, 16)", f"color rgb({spark})",
                    "alpha = pow(max(0, sin(t * 1.3 + k * 2.1)), 6)", "z = -1")
            + f"}}\nfor k = 0; k < {copies}; k = k + 1 {{\n"
            + layer("figure", name, *look, f"x = {left:g} + k * 16 - t * 1.5",
                    f"y = {top:g} + sin(t * 1.6 + k * 2) * {sway:g}")
            + "}\n")


#: Загадка-картинка: сколько точек в клетке занавеса; секунды — сколько видна прошлая отгадка, сколько закрыт весь занавес,
#: через сколько открывается следующая клетка и следующая пустая.
CELL, TOLD_S, SHUT_S, OPENS_S, EMPTY_S = 4, 4.0, 2.0, 2.2, 0.8


def _still(drawing: Drawing) -> tuple:
    """Где стоит фигурка, которая занимает свою половину лампы, вместе с каймой."""
    return (16 - len(drawing.rows[0]) - 2) // 2, max(0, (15 - len(drawing.rows)) // 2)


def veiled(figure: Figure, told: Optional[Figure] = None, luck=random) -> str:
    """Загадка на лампе: фигурка за занавесом, и клетки его пропадают по одной — сперва те, под которыми почти пусто.
    ``told`` — прошлая отгадка: сначала прыгает она."""
    drawing, name, begins = figure.big, f"big_{figure.slug}", TOLD_S * bool(told)
    left, top = _still(drawing)
    under = collections.Counter(((left + 1 + x) // CELL, (top + 1 + y) // CELL)
                                for y, row in enumerate(drawing.rows) for x, dot in enumerate(row) if dot != ".")
    cells = sorted(itertools.product(range(16 // CELL), repeat=2), key=lambda cell: (under[cell] // 3, luck.random()))
    look = [stepping(drawing, 2)] if drawing.step else [BLINK] if drawing.alive else []
    drawn, opens = [layer("hidden", name, *look, f"x = {left} + k * 16 - t * 1.5", f"y = {top}",
                          f"visible = t > {begins + 0.6 * bool(told):g}")], begins + SHUT_S
    for column, row in cells:
        dark = (column + row) % 2
        drawn.append(layer(f"cell{column}{row}", "dot", f"scale = {CELL}", f"x = {column * CELL} + k * 16 - t * 1.5",
                           f"y = {row * CELL}", f"color hsv({230 if dark else 262} + 14 * sin(t + {column + 2 * row}), 1, "
                           f"{0.34 if dark else 0.5})", f"alpha = clamp(({opens:g} - t) * 4, 0, 1)"
                           + f" * clamp((t - {begins:g}) * 3, 0, 1)" * bool(told), "z = 2"))
        opens += OPENS_S if under[column, row] > 2 else EMPTY_S
    both, old = "for k = 0; k < 2; k = k + 1 {\n", ""
    if told:
        x, y = _still(told.big)
        old = (both + layer("told", f"big_{told.slug}", f"x = {x} + k * 16 - t * 1.5", f"y = {2 * y} - {2 * y} * abs(sin(t * 4))",
                            f"visible = t < {begins + 0.3:g}", "z = 1")
               + "}\nfor k = 0; k < 10; k = k + 1 {\n"
               + layer("spark", "dot", "x = fmod(k * 13 + 5, 32)", "y = fmod(k * 7 + 2, 16)", "color hsv(k * 36, 1, 1)",
                       f"alpha = pow(max(0, sin(t * 3 + k * 2.1)), 4) * step(t, {begins:g})", "z = -1") + "}\n")
    seen = {figure.slug: drawing, **({told.slug: told.big} if told else {})}
    return (f'effect "Что это?"\n\n{NO_CLOCK}\n' + "".join(declared(f"big_{slug}", one) for slug, one in seen.items()) + DOT
            + both + "".join(drawn) + "}\n" + old)


# ------------------------------------------------------------------ картинка от модели


#: Картинки из комплекта — образцы: действие, бой светом, сценка, вид без фигурок и свой герой.
_SAMPLES = ("tramplin.lux", "drakon.lux", "zakat.lux", "groza.lux", "kolobok.lux")


def painter(folder: Path) -> str:
    """Что нужно знать модели, чтобы рисовать на лампе: язык и образцы."""
    samples = [(folder / name).read_text(encoding="utf-8").partition("\n")[2].strip() for name in _SAMPLES]
    return "\n\n".join([(folder / "painter.txt").read_text(encoding="utf-8").strip(), *samples])


def order_for(what: str, added: Iterable[str] = ()) -> str:
    """Просьба художнику; ``added`` — чем её потом уточняли."""
    return f"Нарисуй: {what}." + "".join(f" Человек уточнил: {more}." for more in added)


def code_of(answer: str) -> str:
    """Программа из ответа модели: пояснения и ограда ``` вокруг не нужны. Нет её — пусто."""
    fenced = re.search(r"```[^\n]*\n(.*?)```", answer, re.S)
    body = fenced[1] if fenced else answer
    start = re.search(r'^\s*effect\s+"', body, re.M)
    return body[start.start():].strip() if start else ""


def title_in(source: str) -> str:
    """Как рисунок назвала сама модель. Для человека годится только русское имя, иначе — пусто."""
    name = re.search(r'^\s*effect\s+"([^"]*)"', source, re.M)
    return titled(name[1]) if name and re.search("[а-яё]", name[1], re.I) else ""


def complaint(faults) -> str:
    """Жалобы лампы — модели, чтобы исправила."""
    places = [f"строка {fault.get('line')}, столбец {fault.get('column')}: {fault.get('message')}" for fault in faults]
    return "Лампа не приняла программу. " + "; ".join(places) + "."
