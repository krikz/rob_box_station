"""Люди рядом, во всю лампу: приметы словами → фигурки, которые лампа примет, и каждого видно."""

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import station_company as company  # noqa: E402
import station_scene as scene  # noqa: E402
import station_stage as stage  # noqa: E402
from test_station_scene import BOOK, DIRECTOR, _checked, _told  # noqa: E402

DAD = {"who": "man", "hat": "santa", "hat_color": "red", "hat_trim": "white", "face": "beard", "mouth": "smile",
       "hair": "short", "hair_color": "brown", "top": "blue", "scarf": "black"}
MUM = {"who": "woman", "hat": "beret", "hat_color": "white", "hair": "long", "hair_color": "blond", "top": "orange"}
GIRL = {"who": "girl", "hat": "pompom", "hat_color": "pink", "hat_trim": "white", "hair": "braids", "top": "white"}
BOY = {"who": "boy", "hat": "none", "hair": "short", "hair_color": "red", "mouth": "tongue", "top": "green"}
FAMILY = [DAD, GIRL, BOY, MUM]


def _shown(people: list, **more: object) -> str:
    return _checked(scene.compose({"name": "Проба", "who": "семья", "people": people, **more}, BOOK))


def _walkers(program: str) -> list:
    """Слои людей по порядку: имя, столбец, с которого вышел, длина круга и всё прочее о нём."""
    return [(name, float(left), float(ring), body) for name, body, left, ring in (
        (name, body, *re.search(r"x = floor\(fmod\((-?[\d.]+) \+ t \* [\d.]+, (\d+)\)\)", body).groups())
        for name, body in re.findall(r"layer \w+ \{\n  use (person\d)\n(.*?)\n\}", program, re.S))]


def _rows(program: str, name: str, frame: int = 0) -> list:
    """Рисунок человека: ряды букв в одном из кадров."""
    body = re.search(rf"^sprite {name} palette {name} \{{\n(.*?)^\}}", program, re.M | re.S)[1]
    return re.findall(r'bitmap """\n(.*?)"""', body, re.S)[frame].split()


def _paint(program: str, name: str, letter: str) -> tuple:
    palette = re.search(rf"^palette {name} \{{\n(.*?)^\}}", program, re.M | re.S)[1]
    return tuple(map(int, re.search(rf"^  {letter} = rgb\((.*)\)", palette, re.M)[1].split(", ")))


# ------------------------------------------------------------------ круг


def test_four_take_the_whole_lamp():
    """01.01: «можно на всю поверхность лампы разместить всех четверых горизонтально, а не мелкие квадраты вертикально»."""
    walkers = _walkers(_shown(FAMILY))
    assert [name for name, *_ in walkers] == ["person0", "person1", "person2", "person3"], "и порядок — как на снимке"
    assert [left for _, left, *_ in walkers] == [4, 12, 20, 28] and {ring for *_, ring, _ in walkers} == {stage.ROUND}


@pytest.mark.parametrize("count, lefts, ring", [
    (1, [8, 24], 32), (2, [4, 12, 20, 28], 32), (3, [4, 15, 26], 32), (5, [4, 12, 20, 28, 36], 40),
    (8, [4 + 8 * number for number in range(8)], 64), (9, [4 + 8 * number for number in range(8)], 64)])
def test_any_number_of_them(count, lefts, ring):
    """Двое — с обеих сторон, троим — места побольше, а кому его не хватило, ждёт своей очереди войти в круг."""
    program = _shown([dict(DAD, top=paint) for paint in ("red green blue pink gold lime teal navy gray".split()[:count])])
    walkers = _walkers(program)
    assert [left for _, left, *_ in walkers] == lefts and {one[2] for one in walkers} == {ring}
    assert all(("visible = " in body) is (ring > stage.ROUND) for *_, body in walkers)


def test_three_reach_each_other():
    """Руки — через весь просвет: и у троих каждый держится за соседа."""
    program = _shown([DAD, MUM, BOY])
    widths = [len(_rows(program, f"person{number}")[0]) for number in range(3)]
    assert sum(widths) == stage.ROUND
    for number in range(3):
        rows = _rows(program, f"person{number}")
        assert [row for row in rows if row[0] == row[-1] == "a"], rows


@pytest.mark.parametrize("people", [FAMILY, [MUM, GIRL], [DAD, {"who": "baby"}, MUM]])
def test_hands_meet(people):
    """Большой берётся с маленьким: руки у всех на одной высоте — у малыша в коляске на ряд ниже."""
    program = _shown(people)
    levels = set()
    for number in range(len(people)):
        rows = _rows(program, f"person{number}")
        levels.add(next(len(rows) - row for row, line in enumerate(rows) if line[0] == "a"))
    assert levels <= {3, 4}


def test_children_are_shorter_even_on_a_slope():
    for more in ({}, {"place": "slope"}):
        program = _shown(FAMILY, **more)
        dad, girl, boy, mum = (len(_rows(program, f"person{number}")) for number in range(4))
        assert max(girl, boy) < min(dad, mum) and dad <= stage.TALL


def test_children_alone_stand_full_height():
    """Взрослых рядом нет — и лампа вся их."""
    program = _shown([BOY, GIRL, {"who": "girl"}, {"who": "baby"}])
    boy, girl, sister, baby = (len(_rows(program, f"person{number}")) for number in range(4))
    assert boy == girl == sister == stage.TALL > baby
    braids, tail = ("".join(row[0] + row[-1] for row in _rows(program, f"person{number}")) for number in (1, 2))
    assert "kk" in braids and "k" in tail and "kk" not in tail, "а косички и хвостик — те же"


def test_words_run_under_them():
    program = _shown(FAMILY, text="С Новым годом")
    assert max(len(_rows(program, f"person{number}")) for number in range(4)) <= 10
    assert all(float(re.search(r"y = (\d+)", body)[1]) + len(_rows(program, name)) == 10
               for name, _, _, body in _walkers(program))


@pytest.mark.parametrize("does, frames", [("", 4), ("dance", 4), ("run", 4), ("jump", 4), ("stand", 2), ("sleep", 1)])
def test_what_they_do(does, frames):
    program = _shown([DAD, MUM], does=does)
    assert program.count("frame look") == 4 * frames
    assert ("t * 0," in program) is (does in ("stand", "sleep"))
    eyes = {"o" in "".join(_rows(program, "person1", frame)) for frame in range(frames)}
    assert eyes == ({False} if does == "sleep" else {True, False}), "спят — с закрытыми глазами"


def test_tongue_goes_in_and_out():
    program = _shown([BOY, GIRL])
    shots = ["t" in "".join(_rows(program, "person0", frame)) for frame in range(8)]
    assert shots == [False] * 4 + [True] * 4 and "4 * step(0.45" in _walkers(program)[0][3]
    assert "4 * step(0.45" not in _walkers(program)[1][3], "а девочка его не показывает"


def test_snowman_walks_with_them():
    program = _shown([DAD, MUM], second="снеговик")
    assert [left for _, left, *_ in _walkers(program)][:2] == [4, 15] and "sprite person2 palette person2" in program
    crowd = _shown(FAMILY, second="собака")
    assert {ring for *_, ring, _ in _walkers(crowd)} == {40}, "пятой в круг на четверых не втиснуть"


def test_weather_is_behind_them():
    """Снежинка на лице в шесть точек — это пол-лица."""
    program = _shown(FAMILY, weather="snow")
    flakes = [float(depth) for depth in re.findall(r"use dot\n(?:  .*\n)*?  z = (.*)", program)]
    assert flakes and max(flakes) < min(float(re.search(r"z = (.*)", body)[1]) for *_, body in _walkers(program))


@pytest.mark.parametrize("place", stage.PLACES)
def test_every_place(place):
    _shown(FAMILY, place=place)


@pytest.mark.parametrize("show", ["disco", "fire", "stars"])
def test_light_is_behind_them(show):
    assert "use person3" in _shown(FAMILY, show=show)


def test_round_dance_goes_round_the_big_tree():
    """Мальчик и девочка вокруг ёлки: сама она посередине, большая, как и была."""
    program = _shown([BOY, GIRL], who="мальчик", does="circle")
    assert "person" not in program and "sprite second" in program
    assert "use person1" in _shown([BOY, GIRL], who="люди со снимка", does="circle"), "а этих в наборе нет"


# ------------------------------------------------------------------ приметы


@pytest.mark.parametrize("key, word", [(key, word) for key, words in company.TRAITS.items() for word in words])
@pytest.mark.parametrize("who", company.TRAITS["who"])
def test_every_trait_is_drawn(key, word, who):
    _shown([{**DAD, "who": who, key: word}, MUM])


@pytest.mark.parametrize("key", company.PAINTED)
def test_every_colour_is_seen(key):
    """Другой цвет — другая картинка: приметы, которая ничего не меняет, спрашивать незачем."""
    whole = {**DAD, "hair": "long", "legs": "gray", "hat": "pompom", "scarf": "gray"}
    drawn = {paint: _shown([{**whole, key: paint}, MUM]) for paint in ("green", "purple", "white")}
    assert len(set(drawn.values())) == 3


def test_everyone_is_told_from_the_others():
    program = _shown(FAMILY)
    assert _paint(program, "person0", "H") == (255, 0, 0) and "b" in "".join(_rows(program, "person0")), "папа с бородой"
    assert _paint(program, "person3", "h") == (255, 160, 20) != _paint(program, "person2", "h"), "блондинка и рыжий"
    faces = ["\n".join(_rows(program, f"person{number}")) for number in range(4)]
    assert len(set(faces)) == 4


def test_eyes_are_seen_on_any_skin():
    """Тёмная точка на тёмном лице — дырка: 28.12 дети сказали про такие глаза «выколотые»."""
    program = _shown([dict(DAD, skin="dark"), dict(DAD, skin="light")])
    assert sum(_paint(program, "person0", "o")) > 500 and sum(_paint(program, "person1", "o")) == 0


def test_what_is_not_seen_is_thought_up():
    """Прижались щеками, и куртки не видно: у соседей они разные."""
    bare = [{"who": "man"}, {"who": "woman"}, {"who": "boy"}, {"who": "girl"}]
    program = _shown(bare)
    assert len({_paint(program, f"person{number}", "c") for number in range(4)}) == 4
    assert len({"\n".join(_rows(program, f"person{number}")) for number in range(4)}) == 4, "и причёски тоже"


@pytest.mark.parametrize("said, known", [
    (None, []), ("man", []), ({"who": "man"}, []), ([None, "girl"], []),
    ([{"who": "Man ", "hat": "NONE", "hair": "short"}], [{"who": "man", "hair": "short"}]),
    ([{"who": "wizard", "hat": "turban", "hat_color": "ultraviolet", "wings": "two"}], [{"who": "man"}]),
    ([{"who": "girl", "hair_color": "light brown", "top": "dark green", "skin": "green", "legs": None}],
     [{"who": "girl", "hair_color": "brown", "top": "green", "skin": "green"}]),
    ([{"who": "woman", "hair_color": "blonde", "top": "blond"}], [{"who": "woman", "hair_color": "blonde"}])])
def test_words_the_code_does_not_know_are_skipped(said, known):
    assert company.listed(said) == known and company.listed(known) == known


def test_sheet_of_a_photo():
    sheet = company.sheet("семья на прогулке", FAMILY)
    assert sheet["name"] == "Семья на прогулке" and sheet["weather"] == "snow" and sheet["people"] == FAMILY
    assert "weather" not in company.sheet("друзья у моря", [{"who": "man"}, {"who": "woman", "hat": "brimmed"}])


# ------------------------------------------------------------------ режиссёр


def test_director_knows_every_word():
    told = set(re.findall(r"[a-z_]+", _told("people")))
    words = {word for words in company.TRAITS.values() for word in words[1:]} | {"man", *company.TRAITS, *company.PAINTED}
    assert words <= told, words - told
    assert set(company.PAINTS) <= told | set(re.findall(r"[a-z]+", _told("paint"))), "цвета — как у paint и ещё свои"
    example = re.search(r"\[\{.*\}\]", _told("people"))[0]
    assert len(company.listed(json.loads(example))) == 2


def test_director_may_leave_them_out():
    """Поправляют не их самих — приметы код помнит сам."""
    was = {"name": "Семья", "sheet": company.sheet("семья", FAMILY)}
    danced = scene.kept({"name": "Семья танцует", "who": "люди со снимка", "does": "dance"}, was)
    assert danced["people"] == FAMILY and danced["does"] == "dance"
    blue = [dict(DAD, hat_color="blue"), GIRL, BOY, MUM]
    assert scene.kept({"who": "люди со снимка", "people": blue}, was)["people"] == company.listed(blue)
    assert "people" not in scene.kept({"name": "Кот", "who": "кошка"}, was), "попросили другое"
    assert "people" in scene.kept({"name": "С Новым годом!", "text": "С Новым годом!"}, {**was, "posed": True}), "подпись"


def test_people_need_neither_the_artist_nor_the_choreographer():
    sheet = {**company.sheet("семья", FAMILY), "second": "ёжик в сапогах", "act": {"does": "вприсядку"},
             "draw": {"ёжик в сапогах": "hedgehog in boots"}}
    assert scene.strangers(sheet, BOOK, exact=True) == {"ёжик в сапогах": "hedgehog in boots"}
    assert scene.ordered(sheet) == {}
    assert DIRECTOR.index("people — ") < DIRECTOR.index("look — ")
