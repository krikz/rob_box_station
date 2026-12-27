"""План дома: файл карты пылесоса → комнаты, точки и картинка; места на нём — по имени в любом падеже."""

import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_floor import FREE, OUT, WALL, read, room_of, unpacked  # noqa: E402
from station_places import NAME_MOST, SIDE, Places  # noqa: E402
from vacuum_kit import map_file  # noqa: E402

#: Кухня (1) и коридор углом (2); база — в коридоре. Клетка — полметра, левый нижний угол плана — (-1000, -500).
HOME = """
    .########.
    .#1111#22#
    .#1111#22#
    .#1111022#
    .#1111#22#
    .########.
    .........."""


@pytest.fixture(params=[True, False], ids=["сохранённый", "текущий"])
def floor(request):
    return read(map_file(HOME, dock=(3300, 1200), names={2: "Коридор"}, saved=request.param))


def test_rooms_are_found_where_they_are(floor):
    assert (floor.cell, floor.width, floor.height) == (500, 10, 7)
    assert (floor.dock, floor.names) == ((3300, 1200), {2: "Коридор"})
    assert floor.at(250, 700) == 1 and floor.at(2700, 700) == 2 and floor.at(-800, 700) == OUT
    assert floor.at(-300, 700) == WALL and floor.at(99999, 0) == OUT
    assert room_of(floor, 250, 700) == 1 and room_of(floor, -300, 700) == 0 and room_of(None, 0, 0) == 0
    for number, (x, y) in floor.rooms().items():
        assert floor.at(x, y) == number  # подпись — внутри своей комнаты


def test_floor_without_a_room_is_not_a_room():
    floor = read(map_file(HOME, saved=False))
    assert floor.at(2250, 1200) == FREE and sorted(floor.rooms()) == [1, 2]


def test_empty_margins_are_cut_and_the_places_stay(floor):
    small = floor.cropped(0)
    assert (small.width, small.height) == (9, 6) and small.at(250, 700) == 1 and small.rooms() == floor.rooms()
    assert floor.cropped(99) == floor


def test_the_plan_is_kept_and_drawn(floor):
    assert unpacked(floor.packed()) == floor
    picture = floor.picture()
    assert picture.startswith(b"\x89PNG") and picture.endswith(b"IEND\xaeB`\x82")
    pixels = zlib.decompress(picture[picture.index(b"IDAT") + 4:picture.index(b"IEND") - 8])
    assert len(pixels) == (floor.width + 1) * floor.height
    assert pixels[1:1 + floor.width] == floor.cells[-floor.width:]  # сверху — дальний край


@pytest.mark.parametrize("data", [b"", b"!!!", b"AAAA", map_file("...", saved=False)[:-8], map_file(HOME)[::-1]])
def test_a_broken_file_is_said_to_be_broken(data):
    with pytest.raises(ValueError):
        read(data)


def test_an_empty_plan_is_not_taken():
    with pytest.raises(ValueError):
        read(map_file("... ...", saved=False)).cropped()


# ------------------------------------------------------------------ места


@pytest.fixture
def places(tmp_path, floor):
    made = Places(tmp_path / "vacuum_map.json")
    made.learn(floor)
    return made


def test_rooms_named_in_the_app_are_known_at_once(places):
    assert places.told() == "Коридор" and places.find("в коридоре").room == 2


def test_places_outlive_the_restart(places, tmp_path):
    places.add("кухня", room=1)
    places.add("у дивана", x=400, y=900, side=1000)
    again = Places(tmp_path / "vacuum_map.json")
    assert again.rows == places.rows and again.floor == places.floor
    assert again.find("к дивану").square() == [-100, 400, 900, 1400]
    again.forget()
    assert not Places(tmp_path / "vacuum_map.json").rows


@pytest.mark.parametrize("text, name, rest", [
    ("пропылесось на кухне", "кухня", "пропылесось"),
    ("Пропылесось, пожалуйста, кухню!", "кухня", "пропылесось пожалуйста"),
    ("пылесос, подъедь к дивану", "у дивана", "пылесос подъедь"),
    ("уберись в детской комнате", "детская комната", "уберись"),
    ("убери под столом", "под столом", "убери"), ("пропылесось", "", "пропылесось"), ("включи свет в зале", "", None)])
def test_a_place_is_heard_in_any_case(places, text, name, rest):
    for number, known in enumerate(("кухня", "у дивана", "детская комната", "под столом")):
        places.add(known, x=number * 100, y=0)
    place, left = places.heard(text)
    assert (place.name if place else "", left) == (name, text if rest is None else rest)


def test_a_room_has_one_name_and_a_name_one_place(places):
    places.add("столовая", room=1)
    places.add("кухня", room=1)
    places.add("кухню", x=5, y=5)
    assert [(row.name, row.room) for row in places.rows] == [("Коридор", 2), ("кухню", 0)]
    assert places.rows[-1].side == SIDE
    places.drop("кухню")
    assert places.told() == "Коридор"


@pytest.mark.parametrize("name", ["", "  ", "на", "а" * (NAME_MOST + 1)])
def test_a_name_must_be_a_name(places, name):
    with pytest.raises(ValueError):
        places.add(name, x=1, y=1)
