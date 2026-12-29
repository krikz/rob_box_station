"""Картинки к играм: кубик и монетка катятся, подпрыгивают и ложатся тем, что выпало; буква, на которую нужен город.
Язык — лампы (``station_lux``)."""
from __future__ import annotations

import station_lux as lux

#: Где на грани точки: столбцы и ряды 0, 1, 2.
_SPOTS = {1: ((1, 1),), 2: ((0, 0), (2, 2)), 3: ((0, 0), (1, 1), (2, 2)), 4: ((0, 0), (2, 0), (0, 2), (2, 2)),
          5: ((0, 0), (2, 0), (1, 1), (0, 2), (2, 2)), 6: ((0, 0), (0, 1), (0, 2), (2, 0), (2, 1), (2, 2))}
#: Сколько секунд катится.
ROLL_S = 1.4
_DIE = {"A": (200, 0, 16), "B": (255, 225, 170)}
_COIN = {"A": (70, 28, 0), "B": (255, 240, 190), "C": (255, 140, 0)}
_ROUND = ("...AAAAAA...", ".AACCCCCCAA.", ".ACAAAAAACA.", *["ACAAAAAAAACA"] * 6, ".ACAAAAAACA.", ".AACCCCCCAA.",
          "...AAAAAA...")
#: Орёл — птица, решка — единица; ребро и то, как монета поворачивается к нему.
_EAGLE = ("...BB...", "B..BB..B", "BB.BB.BB", "BBBBBBBB", "B.BBBB.B", "...BB...", "..BBBB..", "........")
_ONE = ("...BB...", "..BBB...", ".BBBB...", "...BB...", "...BB...", "...BB...", "...BB...", ".BBBBBB.")
_NARROW = ("...AAAAAA...", "..AACCCCAA..", *["..ACAAAACA.."] * 8, "..AACCCCAA..", "...AAAAAA...")
_EDGE = (".....CC.....", *[".....CA....."] * 10, ".....CC.....")
#: Буквы 5×7: ряд — цифра по основанию 32. «Й», «Ъ», «Ы» и «Ь» город не начинают — или начинают вместо «И».
_LETTERS = {row[0]: row[1:] for row in (
    "АEHHVHHH БVGGUHHU ВUHHUHHU ГVGGGGGG Д6AAAAVH ЕVGGUGGV ЖLLLELLL ЗEH161HE ИHHJLPHH КHIKOKIH Л799999H МHRLLHHH "
    "НHHHVHHH ОEHHHHHE ПVHHHHHH РUHHUGGG СEHGGGHE ТV444444 УHHHF1HE Ф4ELLLE4 ХHHA4AHH ЦIIIIIV1 ЧHHHF111 ШLLLLLLV "
    "ЩLLLLLV1 ЭEH171HE ЮILLTLLI ЯFHHF59H").split()}


def die_rows(number: int, small: bool = False) -> list:
    """Грань: 12×12 с точками 2×2, а две рядом — по 7×7."""
    side, dot = (7, 1) if small else (12, 2)
    rows = [["A"] * side for _ in range(side)]
    for left, top in _SPOTS[number]:
        for y in range(dot):
            for x in range(dot):
                at = (1 + 2 * left, 1 + 2 * top) if small else (2 + 3 * left, 2 + 3 * top)
                rows[at[1] + y][at[0] + x] = "B"
    for y in (0, -1):
        rows[y][0] = rows[y][-1] = "."
    return ["".join(row) for row in rows]


def coin_rows(eagle: bool) -> list:
    """Сторона монеты: круг с птицей или единицей."""
    rows = [list(row) for row in _ROUND]
    for y, line in enumerate(_EAGLE if eagle else _ONE, 2):
        for x, dot in enumerate(line, 2):
            if dot != ".":
                rows[y][x] = dot
    return ["".join(row) for row in rows]


def _sprite(name: str, colours: dict, frames: list) -> str:
    palette = "".join(f"  {letter} = rgb({red}, {green}, {blue})\n" for letter, (red, green, blue) in colours.items())
    drawn = "".join(f'  frame f{number} {{\n  bitmap """\n' + "".join(f"  {row}\n" for row in rows) + '  """\n  }\n'
                    for number, rows in enumerate(frames))
    return f"palette {name} {{\n{palette}}}\nsprite {name} palette {name} {{\n{drawn}}}\n"


def _landing(name: str, title: str, parts: str, places: list) -> str:
    """Общее: пока катится — подпрыгивает всё ниже; ``places`` — (рисунок, столбец, ряд, какой кадр)."""
    layers = "".join(lux.layer(f"part{number}", sprite, f"x = k + {left}",
                               f"y = {top} - 7 * abs(sin(t * 5.5)) * (1 - smoothstep(0, {ROLL_S}, t))",
                               f"frame = {frame}", "z = 2")
                     for number, (sprite, left, top, frame) in enumerate(places))
    return f'effect "{title}"\n\n{lux.NO_CLOCK}\n{parts}\nfor k = 0; k < 32; k = k + 16 {{\n{layers}}}\n'


def dice(*thrown: int) -> str:
    """Один кубик — крупно, два — рядом. С обеих сторон лампы — одно и то же."""
    small = len(thrown) > 1
    faces = _sprite("die", _DIE, [die_rows(number, small) for number in range(1, 7)])
    rolling, top = f"step(t, {ROLL_S})", 5 if small else 2
    places = [("die", 1 + 8 * place if small else 2, top,
               f"{rolling} * floor(fmod(t * 11 + {2 * place}, 6)) + step({ROLL_S} + 0.001, t) * {number - 1}")
              for place, number in enumerate(thrown)]
    return _landing("die", "Кубик", faces, places)


def coin(eagle: bool) -> str:
    """Монета крутится в воздухе и ложится: орёл — птица, решка — единица."""
    turn = [_NARROW, _EDGE, _NARROW]
    frames = [coin_rows(eagle), *turn, coin_rows(not eagle), *turn]
    return _landing("coin", "Монетка", _sprite("coin", _COIN, frames),
                    [("coin", 2, 2, f"step(t, {ROLL_S}) * floor(fmod(t * 16, 8))")])


def letter_rows(letter: str) -> list:
    return [f"{int(row, 32):05b}".replace("1", "A").replace("0", ".") for row in _LETTERS[letter]]


def letter(which: str) -> str:
    """Буква во всю высоту лампы, с обеих сторон."""
    drawn = _sprite("letter", {"A": (255, 120, 0)}, [letter_rows(which)])
    layer = lux.layer("part0", "letter", "scale = 2", "x = k + 3", "y = 1 + sin(t * 2) * 0.6", "z = 2")
    return f'effect "Буква"\n\n{lux.NO_CLOCK}\n{drawn}\nfor k = 0; k < 32; k = k + 16 {{\n{layer}}}\n'


def picture(show: str) -> str:
    """``dice 3 5``, ``coin 1``, ``letter А`` — программа для лампы; незнакомое — пусто."""
    what, *numbers = show.split()
    if what == "dice":
        return dice(*map(int, numbers))
    if what == "letter" and numbers[0] in _LETTERS:
        return letter(numbers[0])
    return coin(numbers == ["1"]) if what == "coin" else ""
