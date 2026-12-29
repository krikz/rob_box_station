"""Флаги на лампе: настоящий, а не полосы похожих цветов.

28.12 дома просили флаг Польши и флаг Иерусалима. Режиссёр (:mod:`station_scene`) умеет одни полосы, и флаг Японии у
него выходил белой полосой над красной — это Польша. Здесь полотнища готовые, ``assets/lamp/flags.txt``: их рисует код,
и модель не нужна (ADR-0148). Собирает набор ``tools/lamp_flags.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator, NamedTuple, Optional

import station_lux as lux
from station_words import alike, words_of

#: Так начинается слово, по которому ясно, что речь о флаге: «флаги», «флажок».
_FLAG = ("флаг", "флаж")
#: О каком флаге речь, эти слова не говорят: «большой флаг Польши на этом на колонке».
_IDLE = frozenset("на с лампе лампу лампы колонке колонку этой этом экране большой большие красивый красивые настоящий "
                  "настоящие правильный нормальный обычный государственный национальный страны страна государства "
                  "республики города рядом два 2 оба пожалуйста мне нам а ну ка теперь еще давай".split())
#: Сторона лампы и её высота в точках; древко — первый столбец стороны.
_SIDE, _TALL, _POLE = 16, 16, "color rgb(70, 45, 20)"
#: Ветер: на сколько точек качается полотнище, на сколько соседний столбец отстаёт, как быстро бежит волна и насколько
#: темнее её склон. Сильнее качать нельзя: серп, звезду и череп рвёт на части.
_SWING, _LAG, _PACE, _SHADE = 0.72, 0.42, 3, 0.2
#: У древка полотнище не ходит: во всю силу оно качается с этого столбца.
_FREE = 5


class Flag(NamedTuple):
    """Строка набора: код, страна, как ещё зовут её флаг — первое имя в нём главное, — краски и ряды точек."""

    code: str
    country: str
    names: list
    colours: list
    rows: list

    @property
    def title(self) -> str:
        """«Флаг Японии» и «Пиратский флаг»."""
        name = self.names[0]
        return f"{name.capitalize()} флаг" if name.islower() else f"Флаг {name}"


def flags(book: Path) -> Iterator[Flag]:
    with book.open(encoding="utf-8") as lines:
        for line in lines:
            code, country, names, colours, rows = line.rstrip("\n").split("|")
            yield Flag(code, country, names.split(","), [tuple(bytes.fromhex(colour)) for colour in colours.split()],
                       rows.split("/"))


def _telling(words: list) -> list:
    return [word for word in words if word not in _IDLE and not word.startswith(_FLAG)]


def find(book: Path, what: str) -> list:
    """Флаги, о которых просят: «флаг Японии», «японский флаг» — один, «флаги России и Китая» — два, по одному на
    сторону лампы. Просят не только флаг («кот с флагом Японии») или такого нет — ни одного."""
    words = words_of(what)
    asked = _telling(words)
    if not asked or not any(word.startswith(_FLAG) for word in words) or not book.exists():
        return []
    known = [(flag, [_telling(words_of(name)) for name in (*flag.names, flag.country)]) for flag in flags(book)]

    def called(name: list) -> Optional[Flag]:
        return next((flag for flag, names in known if any(alike(one, name) for one in names)), None)

    if one := called(asked):  # раньше пары: «Босния и Герцеговина» — одна страна
        return [one]
    cut = asked.index("и") if "и" in asked else 0
    pair = [called(asked[:cut]), called(asked[cut + 1:])] if cut else []
    return pair if all(pair) else []


def titled(shown: list) -> str:
    first, *second = (flag.title for flag in shown)
    return " и ".join([first, *(title[:1].lower() + title[1:] for title in second)])


def show(shown: list) -> str:
    """Программа: на каждой стороне лампы древко и полотнище на ветру. Оно — из полосок в один столбец, и каждая
    качается чуть позже соседней. Белое полотнище — самое прожорливое, поэтому сразу тусклее (``lux.LOAD_MAX``)."""
    sides = 2 // len(shown)
    burning = sides * sum(sum(flag.colours[ord(dot) - 65]) for flag in shown for row in flag.rows for dot in row
                          if dot != ".")
    share = min(1.0, lux.LOAD_MAX * 255 * 2 * _SIDE * _TALL / burning)
    parts = [f'effect "{titled(shown)}"\n', lux.NO_CLOCK, lux.sprite("pole", *["#"] * _TALL),
             _along(0, 2, lux.layer("pole", "pole", "x = k", "y = 0", _POLE, "z = 2"))]
    for place, flag in enumerate(shown):
        paints = "".join(f"  {chr(65 + number)} = rgb({', '.join(str(round(part * share)) for part in colour)})\n"
                         for number, colour in enumerate(flag.colours))
        parts.append(f"palette flag{place} {{\n{paints}}}")
        top = max(1, (_TALL - 1 - len(flag.rows)) // 2)
        for column in range(len(flag.rows[0])):
            name, wind = f"cloth{place}_{column}", f"t * {_PACE} - {column * _LAG:.2f}"
            strip = "".join(f"  {row[column]}\n" for row in flag.rows)
            parts.append(f'sprite {name} palette flag{place} {{\n  bitmap """\n{strip}  """\n}}')
            parts.append(_along(place * _SIDE, sides, lux.layer(
                name, name, f"x = k + {column + 1}",
                f"y = {top} + floor(0.5 + {_SWING * min(1, (column + 1) / _FREE):.2f} * sin({wind}))",
                f"alpha = {1 - _SHADE:g} + {_SHADE:g} * cos({wind})")))
    return "\n".join(parts)


def _along(start: int, sides: int, layer: str) -> str:
    """Слой на каждой из сторон, начиная со столбца ``start``."""
    return f"for k = {start}; k < {start + sides * _SIDE}; k = k + {_SIDE} {{\n{layer}}}\n"
