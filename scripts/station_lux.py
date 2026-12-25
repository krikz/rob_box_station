"""Картинки лампы: заливка цветом, надпись, готовые из комплекта и то, что нарисовала модель.

Экран лампы — трубка 32×16 точек: по кругу 32, край сходится с краем. Картинка для неё — короткая программа на языке
Lux (``docs/LUX.md`` прошивки mylamp); здесь — всё, что колонка знает об этом языке."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import NamedTuple, Optional, Tuple

from station_words import alike, stem, words_of

Colour = Tuple[int, int, int]

#: Доля полной яркости всех диодов, выше которой колонка картинку не держит: ограничителя тока у лампы нет, а белый во
#: весь экран втрое прожорливее самого яркого из её собственных эффектов (замер 25.12: «Нян Кот» 0,82, белый 3,0).
LOAD_MAX = 0.8

_NO_CLOCK = "clock {\n  enabled = 0\n}\n"
_DOT = 'sprite {name} {{\n  bitmap """\n  #\n  """\n}}\n'


def load(frame: bytes) -> float:
    """Насколько нагружены диоды: 1 — все горят чистым красным, 3 — все белым."""
    return 3 * sum(frame) / (255 * len(frame)) if frame else 0.0


def _layer(name: str, use: str, *lines: str) -> str:
    return "\n  ".join((f"layer {name} {{", f"use {use}", *lines)) + "\n}\n"


def fill(rgb: Colour) -> str:
    """Весь экран одним цветом. Слишком прожорливый цвет — тусклее, но тот же."""
    share = min(1.0, LOAD_MAX * 255 / max(1, sum(rgb)))
    red, green, blue = (round(part * share) for part in rgb)
    return (f'effect "colour"\n\n{_NO_CLOCK}\n' + _DOT.format(name="dot")
            + _layer("all", "dot", f"color rgb({red}, {green}, {blue})", "scale = 32"))


def limited(source: str, share: float) -> str:
    """Та же картинка, приглушённая: ``share`` от прежней яркости. Приглушённую можно приглушить ещё раз."""
    grey, name = round(255 * share), f"igor_limit{source.count('layer igor_limit')}"
    return (source.rstrip() + "\n\n" + _DOT.format(name=name)
            + _layer(name, name, f"color rgb({grey}, {grey}, {grey})", "scale = 32", "blend = multiply", "z = 99"))


# ------------------------------------------------------------------ надпись

#: Знаки, которые есть в шрифте лампы. Ё в нём нет.
_SIGNS = set("АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 !.,:-+?")
_ALIKE = str.maketrans({"Ё": "Е", "—": "-", "–": "-", ";": ",", "…": "."})
#: Столько знаков видно вокруг лампы сразу; столько — в самой длинной надписи (слоёв у эффекта не больше 64).
ROUND, TEXT_MAX = 8, 48
_INK = "color rgb(255, 120, 20)"


def ticker(text: str) -> str:
    """Надпись вокруг лампы. Короткая медленно поворачивается вся, длинная бежит. Писать нечего — пусто."""
    known = "".join(sign for sign in text.upper().translate(_ALIKE) if sign in _SIGNS)
    line = " ".join(known.split())[:TEXT_MAX].rstrip()
    head = f'effect "text"\n\n{_NO_CLOCK}\n'
    if len(line) <= ROUND:
        big = 2 if len(line) <= ROUND // 2 else 1
        return line and head + f'text words "{line}"\n' + _layer("words", "words", _INK, "x = -t * 6",
                                                                 f"y = {8 - 3 * big}", f"scale = {big}")
    # Лампа круглая: целиком длинная строка налезла бы сама на себя. Буквы идут по одной и видны только на круге
    letters = {sign: f"sign{number}" for number, sign in enumerate(sorted(set(line) - {" "}))}
    around = 4 * len(line) + 32
    parts = [f'text {name} "{sign}"\n' for sign, name in letters.items()]
    for place, sign in enumerate(line):
        if sign != " ":
            where = f"32 + {4 * place} - fmod(t * 7, {around})"
            parts.append(_layer(f"at{place}", letters[sign], _INK, f"x = {where}", "y = 5",
                                f"visible = step(0, {where}) * step({where}, 28)"))
    return head + "".join(parts)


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
    spare = path.with_suffix(".new")
    spare.write_text(f"// {name} | {' '.join(words_of(asked))}\n{source}\n", encoding="utf-8")
    spare.replace(path)


# ------------------------------------------------------------------ фигурки


class Figure(NamedTuple):
    """Строка ``assets/lamp/figures.txt``: имя для модели, имена для человека, цвета букв A, B, … и ряды точек."""

    slug: str
    names: list
    colours: list
    rows: list


def _figure(line: str) -> Figure:
    slug, names, colours, rows = line.rstrip("\n").split("|")
    return Figure(slug, names.split(","), [tuple(bytes.fromhex(colour)) for colour in colours.split()], rows.split("/"))


def figures(book: Path):
    """Набор по одной фигурке: целиком колонка его в памяти не держит."""
    with book.open(encoding="utf-8") as lines:
        yield from map(_figure, lines)


#: О какой картинке речь, эти слова не говорят: «большого дракона», «две красивые ракеты», «картинку с морем».
_NOT_NAMES = {stem(word) for word in words_of(
    "большой маленький огромный красивый милый смешной забавный веселый мне нам один два две три много с со про "
    "картинка эффект анимация рисунок рисунка")}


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
    return {number: _figure(line) for number, (_, line) in found.items()}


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


def _declared(figure: Figure) -> str:
    """Палитра и рисунок фигурки на языке лампы. Для модели она ``fig_dragon``."""
    colours = "".join(f"  {chr(65 + place)} = rgb({red}, {green}, {blue})\n"
                      for place, (red, green, blue) in enumerate(figure.colours))
    name, dots = f"fig_{figure.slug}", "".join(f"  {row}\n" for row in figure.rows)
    return f'palette {name} {{\n{colours}}}\nsprite {name} palette {name} {{\n  bitmap """\n{dots}  """\n}}\n'


def equipped(source: str, book: Path) -> str:
    """Программа модели вместе с фигурками, которые она взяла из набора."""
    wanted = {name for name in re.findall(r"\buse\s+fig_(\w+)", source) if f"sprite fig_{name} " not in source}
    ready = (_declared(figure) for figure in figures(book) if figure.slug in wanted) if wanted else ()
    return "\n".join([source, *ready])


def figure_show(figure: Figure) -> str:
    """Фигурка на лампе: ходит по кругу, покачивается, вокруг — свет её цвета и искры."""
    width, height = len(figure.rows[0]), len(figure.rows)
    big = 2 if height <= 8 and width <= 10 else 1
    copies = 2 if big * width <= 14 else 1
    dots = "".join(figure.rows)
    used = {rgb: dots.count(chr(65 + place)) for place, rgb in enumerate(figure.colours)}
    colour = max(used, key=lambda rgb: (max(rgb) - min(rgb) + 1) * used[rgb])
    glow = ", ".join(str(part // 5) for part in colour)
    spark = ", ".join(str(min(255, part + 60)) for part in colour)
    middle = 16 // copies
    left, top = middle - big * width / 2, 8 - big * height / 2
    return (f'effect "figure"\n\n{_NO_CLOCK}\n' + _declared(figure) + _DOT.format(name="dot")
            + _layer("glow", "dot", "scale = 32", f"color rgb({glow})", "z = -2",
                     f"alpha = clamp(0.2 + 0.4 * cos((x - {middle} + t * 1.5) / 16 * pi * {copies})"
                     " + 0.3 * noise(nx * 6, ny * 3, t * 0.4), 0, 1)")
            + "for k = 0; k < 8; k = k + 1 {\n"
            + _layer("spark", "dot", "x = fmod(k * 13 + 5, 32)", "y = fmod(k * 7 + 2, 16)", f"color rgb({spark})",
                     "alpha = pow(max(0, sin(t * 1.3 + k * 2.1)), 6)", "z = -1")
            + f"}}\nfor k = 0; k < {copies}; k = k + 1 {{\n"
            + _layer("figure", f"fig_{figure.slug}", f"scale = {big}", f"x = {left:g} + k * 16 - t * 1.5",
                     f"y = {top:g} + sin(t * 1.6 + k * 2) * 0.8")
            + "}\n")


# ------------------------------------------------------------------ картинка от модели


#: Картинки из комплекта — образцы: герой с кадрами, сценка по кругу и сценка из готовых фигурок.
_SAMPLES = ("kotik.lux", "more.lux", "les.lux")


def painter(folder: Path) -> str:
    """Что нужно знать модели, чтобы рисовать на лампе: язык и образцы."""
    samples = [(folder / name).read_text(encoding="utf-8").partition("\n")[2].strip() for name in _SAMPLES]
    return "\n\n".join([(folder / "painter.txt").read_text(encoding="utf-8").strip(), *samples])


def order_for(what: str, ready: list) -> str:
    """Просьба модели вместе с фигурками, которые к ней подходят."""
    hints = [f"{figure.names[0]} — fig_{figure.slug}, {len(figure.rows[0])}×{len(figure.rows)}" for figure in ready]
    return f"Нарисуй: {what}." + (f"\nГотовые фигурки к этой просьбе: {'; '.join(hints)}. Рисуй ими." if ready else "")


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
    return "Лампа не приняла программу. " + "; ".join(places) + ". Исправь и верни программу целиком."
