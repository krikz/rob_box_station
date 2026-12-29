"""Флаги на лампе: настоящие, по имени в любом падеже, на ветру и не слишком жадные."""

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_flags as sf  # noqa: E402
import station_lux as lux  # noqa: E402
from station_words import words_of  # noqa: E402

BOOK = ROOT / "assets" / "lamp" / "flags.txt"
FLAGS = {flag.code: flag for flag in sf.flags(BOOK)}
BLACK = (16, 24, 66)


def _found(what: str) -> list:
    return [flag.code for flag in sf.find(BOOK, what)]


def test_book_is_whole():
    """Краски и буквы сходятся, полотнище умещается рядом с древком и ему есть где качаться; имя — у одного флага."""
    assert len(FLAGS) > 250
    owners = {}
    for flag in FLAGS.values():
        assert len({len(row) for row in flag.rows}) == 1 and len(flag.rows[0]) <= 15 and 9 <= len(flag.rows) <= 12
        letters = set("".join(flag.rows)) - {"."}
        assert letters == {chr(65 + place) for place in range(len(flag.colours))}, flag.code
        for name in flag.names:
            assert owners.setdefault(" ".join(words_of(name)), flag.code) == flag.code


@pytest.mark.parametrize("code", FLAGS)
def test_every_flag_is_found_by_its_names(code):
    flag = FLAGS[code]
    for name in (*flag.names, flag.country):
        assert _found(f"{name} флаг" if name.islower() else f"флаг {name}") == [code], name


@pytest.mark.parametrize("what, codes", [
    ("флаг польши на этом на колонке", ["pl"]),  # так просили 28.12
    ("флаг Иерусалима", ["jerusalem"]),
    ("большой флаг Америки", ["us"]),
    ("Японский флаг", ["jp"]), ("японского флага", ["jp"]), ("флажок Казахстана", ["kz"]),
    ("флаг Кореи", ["kr"]), ("флаг Северной Кореи", ["kp"]),
    ("флаг Боснии и Герцеговины", ["ba"]),
    ("флаги России и Китая", ["ru", "cn"]), ("флаг США и флаг Англии", ["us", "gb"]),
    ("рядом два флага, российский и белорусский", ["ru", "by"]),
    ("флаг", []), ("флаг Хогвартса", []), ("флаги России и Хогвартса", []),  # придумает режиссёр
    ("кот с флагом Японии", []), ("флаг России на башне", []),  # просят не только флаг
    ("Япония", []),
])
def test_flag_in_the_request(what, codes):
    assert _found(what) == codes


def _stripes(code: str) -> list:
    """Краски сверху вниз, в столбце у края: там нет ни гербов, ни звёзд."""
    flag, column = FLAGS[code], -1
    seen = [flag.colours[ord(row[column]) - 65] for row in flag.rows]
    return [colour for place, colour in enumerate(seen) if not place or colour != seen[place - 1]]


def _hue(colour: tuple) -> str:
    red, green, blue = colour
    if colour == BLACK:
        return "чёрный"
    if min(colour) > 0.6 * max(colour):
        return "белый"
    if red > 1.5 * max(green, blue):
        return "красный"
    return "жёлтый" if red > 2 * blue and green > 2 * blue else "синий" if blue > max(red, green) else "зелёный"


@pytest.mark.parametrize("code, stripes", [
    ("ru", "белый синий красный"), ("pl", "белый красный"), ("de", "чёрный красный жёлтый"), ("ua", "синий жёлтый"),
    ("nl", "красный белый синий"), ("bg", "белый зелёный красный"), ("jp", "белый"), ("cn", "красный"),
])
def test_colours_are_the_real_ones(code, stripes):
    assert " ".join(map(_hue, _stripes(code))) == stripes


@pytest.mark.parametrize("what, title", [
    ("флаг японии", "Флаг Японии"), ("флаг пиратов", "Пиратский флаг"),
    ("флаг США и пиратский", "Флаг США и пиратский флаг"),
])
def test_title(what, title):
    assert sf.titled(sf.find(BOOK, what)) == title


@pytest.mark.parametrize("what", ["флаг Японии", "флаги России и Китая", "флаг Непала"])
def test_program_fits_the_lamp(what):
    """Слоёв у лампы 64, а полотнище с каждой стороны — своё: вместе с древком на всю окружность."""
    shown = sf.find(BOOK, what)
    source = sf.show(shown)
    loops = re.findall(r"for k = (\d+); k < (\d+); k = k \+ 16 \{\nlayer (\w+)", source)
    assert source.count("layer ") == len(loops)
    assert sum((int(end) - int(start)) // 16 for start, end, _ in loops) <= 64
    assert len({name for *_, name in loops}) == len(loops)
    for place, flag in enumerate(shown):
        columns = [(int(start), int(end)) for start, end, name in loops if name.startswith(f"cloth{place}_")]
        assert columns == [(16 * place, 16 * place + 32 // len(shown))] * len(flag.rows[0])


@pytest.mark.parametrize("code", ["jp", "fi", "va", "ru", "pirate"])
def test_white_flag_does_not_overload_the_lamp(code):
    """Белое во всё полотнище — втрое прожорливее красного: сразу тусклее, а не после того, как лампу измерили."""
    source, flag = sf.show([FLAGS[code]]), FLAGS[code]
    paints = dict(re.findall(r"(\w) = rgb\((.*?)\)", source))
    burning = 2 * sum(sum(map(int, paints[dot].split(", "))) for row in flag.rows for dot in row if dot != ".")
    assert 3 * burning / (255 * 3 * 512) <= lux.LOAD_MAX + 0.01
