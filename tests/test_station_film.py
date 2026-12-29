"""Кукла и её мультик: позы от модели → кадры. Меряем то, что видит человек: стоит ли она на полу, туда ли идёт, цела
ли."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_film as film  # noqa: E402
import station_puppet as puppet  # noqa: E402

RULES = (ROOT / "assets" / "lamp" / "choreographer.txt").read_text(encoding="utf-8")
STAND = {"body": 12, "arm1": [6, 6], "arm2": [6, 6], "leg1": [6, 6], "leg2": [6, 6]}
#: Шаг: ноги и руки накрест.
WALK = [{"leg1": [5, 5.4], "leg2": [6.8, 7], "beats": 0.5}, {"leg1": [6, 6], "leg2": [5.6, 7.6], "beats": 0.5},
        {"leg1": [6.8, 7], "leg2": [5, 5.4], "beats": 0.5}, {"leg1": [5.6, 7.6], "leg2": [6, 6], "beats": 0.5}]


def _shot(poses: list, **sheet) -> film.Film:
    return film.shoot(film.read({"poses": poses, **sheet}))


def _examples() -> dict:
    """Примеры из указаний хореографу: просьба → лист."""
    found, title, body = {}, "", []
    for row in [*RULES.split("ПРИМЕРЫ\n")[1].splitlines(), "."]:
        if row.startswith("{"):
            body.append(row)
            continue
        if body:
            found[title] = json.loads("\n".join(body))
        title, body = row, []
    return found


def _plain(frame: list) -> list:
    """Кадр без объёма: у оттенка та же буква, что у краски."""
    return ["".join(dot if ord(dot) < 0x100 else chr(ord(dot) % 0x100) for dot in row) for row in frame]


# ------------------------------------------------------------------ указания модели


def test_every_example_for_the_model_plays_without_a_single_remark():
    ready = _examples()
    assert len(ready) == 4
    for title, sheet in ready.items():
        act = film.read(sheet)
        assert not film.faults(act), title
        assert len(film.shoot(act).frames) > 8, title


def test_the_model_is_told_exactly_what_the_puppet_can_wear_and_hold():
    worn = puppet.INKS, puppet.HATS, puppet.HOLDS, puppet.SKIRTS, puppet.FACES
    for known in (*worn, film.HANGS, film.FLOWS, film.PAIRS):
        assert not [word for word in known if not re.search(rf"\b{word}\b", RULES)]


# ------------------------------------------------------------------ движение


def test_walking_goes_where_it_looks_and_moonwalk_goes_back():
    """Ноги у лунной походки идут вперёд, а едет она назад: сдвиг считается от ноги, которая стоит."""
    assert _shot(WALK).lap == 0 and _shot(WALK, moves="forward").lap > 4
    assert _shot([{"face": "left"}, *WALK], moves="forward").lap < 0
    assert film.shoot(film.read(_examples()["Лунная походка Майкла Джексона."])).lap < -4


def test_the_puppet_always_stands_on_the_floor_and_never_loses_its_head():
    for title, sheet in _examples().items():
        shot = film.shoot(film.read(sheet))
        for frame in shot.frames:
            assert frame[-1].strip("."), title
    jump = _shot([STAND, {"up": 3, "arm1": [12, 12], "arm2": [12, 12]}, STAND])
    in_the_air = [frame for frame in jump.frames if not frame[-1].strip(".")]
    assert in_the_air and all("AA" in "".join(_plain(frame)[:6]) for frame in jump.frames)  # волосы на месте


def test_who_does_push_ups_leans_on_hands_and_toes():
    """Угла туловища модель не рассчитает: ноги висели в воздухе."""
    down = _shot([{"body": 2.6, "arm1": [6, 6], "arm2": [6, 6], "leg1": [8.6, 8.6], "leg2": [8.6, 8.6]},
                  {"body": 3, "arm1": [8.5, 5], "arm2": [8.5, 5], "leg1": [9, 9], "leg2": [9, 9]}], flow="swing")
    floor = "".join(_plain(down.frames[0])[-1]).lower()
    assert "f" in floor and floor.rstrip(".")[-1] == "h" and floor.index("h") - floor.index("f") > 4


def test_mirrored_pose_does_not_cross_the_limbs():
    """Зеркаля позу, модель меняет и имя руки, и сторону: обе руки шли сквозь тело."""
    pose = puppet.Pose(face="front", arm1=(9.0, 9.0), arm2=(3.0, 3.0), leg1=(8.0, 7.0), leg2=(4.0, 5.0)).uncrossed()
    assert (pose.arm1, pose.arm2, pose.leg1, pose.leg2) == ((3.0, 3.0), (9.0, 9.0), (4.0, 5.0), (8.0, 7.0))
    aside = puppet.Pose(face="right", arm1=(9.0, 9.0), arm2=(3.0, 3.0))
    assert aside.uncrossed() == aside
    folded = puppet.Pose(face="front", arm1=(5.0, 9.0), arm2=(7.0, 3.0))  # скрестить руки на груди можно
    assert folded.uncrossed() == folded


def test_a_long_dance_is_not_jerky_and_a_short_one_is_not_rushed():
    slow = _shot([{**STAND, "beats": 6}, {"arm1": [3, 3], "beats": 6}] * 6, tempo=30)
    assert len(slow.frames) <= 40 and slow.pace > 5
    assert round(len(_shot([STAND, {"arm1": [3, 3]}], tempo=60).frames) / 10) == 2


# ------------------------------------------------------------------ вещи


def test_a_ball_flies_from_the_foot_and_does_not_come_back_from_the_other_side():
    ball = {"мяч": {"rows": ["WW", "WW"], "paints": {"W": "yellow"}, "at": [4, 0]}}
    kick = _shot([STAND, {"leg1": [3, 3], "at": {"мяч": [5, 1]}, "beats": 0.5}, {"beats": 1, "at": {"мяч": [16, 9]}},
                  {**STAND, "at": {"мяч": []}}], things=ball, flow="swing")
    where = [[column for row in _plain(frame) for column, dot in enumerate(row) if dot == "U"] for frame in kick.frames]
    seen = [max(columns) for columns in where if columns]
    assert seen[0] < seen[-1] == 15 and not where[-1]


def test_a_thing_goes_from_hand_to_hand_and_never_covers_the_hero():
    big = {"торт": {"rows": ["RRRRRRRRRRRR"] * 8, "paints": {"R": "yellow"}, "at": "hand1"}}
    act = film.read({"poses": [STAND, {"arm1": [3, 3]}, {"at": "hand2"}], "things": big})
    assert [thing.path for thing in act.things] == [["hand1", "hand1", "hand2"]]
    assert len(act.things[0].rows) <= 5 and len(act.things[0].rows[0]) <= 7


def test_load_for_two_lies_on_both_and_leaves_room_for_the_people():
    box = {"rows": ["BBBB", *["B..B"] * 4, "BBBB"], "paints": {"B": "gold"}, "at": "shoulders"}
    act = film.read({"poses": WALK, "dancers": 2, "things": {"ящик": box}})
    assert [len(row) for row in act.things[0].rows] == [12] * 4 and "." not in "".join(act.things[0].rows)
    first = _plain(film.shoot(act).frames[0])
    assert "U" in "".join(first[:4]) and sum(row.count("H") + row.count("h") for row in first) > 6


def test_things_never_melt_into_the_clothes():
    """29.12: красные мячи жонглёра в красной рубахе, коричневая балалайка у бурого медведя."""
    ball = {"мяч": {"rows": ["R"], "paints": {"R": "red"}, "at": [4, 0]}}
    act = film.read({"poses": WALK, "look": {"top": "red", "sleeves": "red", "hold1": "sword red"}, "things": ball})
    assert act.look.paints["U"] != puppet.INKS["red"] != act.look.paints["P"]
    kept = film.read({"poses": WALK, "look": {"top": "blue"}, "things": ball})
    assert kept.look.paints["U"] == puppet.INKS["red"]


def test_a_guitar_is_held_and_not_drawn():
    act = film.read({"poses": WALK, "things": {"гитара": {"rows": ["RRRR"], "paints": {"R": "red"}, "at": "hands"}}})
    assert act.look.hold1 == "guitar" and not act.things and act.look.paints["P"] == puppet.INKS["red"]


def test_bellows_follow_the_hands():
    """29.12: гармонь из точек никто не узнал — полоса на животе. Узнают её по мехам."""
    look = {"top": "blue", "sleeves": "blue", "pants": "blue", "hold1": "accordion red white"}
    shut = {**STAND, "face": "front", "arm1": [4.6, 8.6], "arm2": [7.4, 3.4]}
    wide = []
    for frame in _shot([shut, {"arm1": [3.6, 5], "arm2": [8.4, 7]}], look=look).frames:
        rows = [row for row in _plain(frame) if row.count("P") > 1]
        assert any(re.search("P+Q+P+Q+P", row) for row in rows), "крышки, а между ними складки"
        wide.append(max(row.rindex("P") - row.index("P") for row in rows))
    assert min(wide) >= 4 and max(wide) >= min(wide) + 3


def test_a_drum_is_on_the_belly_and_a_stick_is_in_every_hand():
    drum = {"барабан": {"rows": ["RRRR", "WWWW"], "paints": {"R": "red", "W": "white"}, "at": [3, 4]}}
    up = {**STAND, "face": "front", "arm1": [3.4, 0.8], "arm2": [8.6, 11.2]}
    act = film.read({"poses": [up, {"arm1": [4, 8.4], "arm2": [8, 3.6]}], "things": drum,
                     "look": {"top": "blue", "hold1": "stick brown 5", "hold2": "stick brown 5"}})
    assert (act.look.hold1, act.look.hold2, act.things, act.look.paints["P"]) == ("drum", "", [], puppet.INKS["red"])
    raised = _plain(film.shoot(act).frames[0])
    sticks = [x for row in raised[:8] for x, dot in enumerate(row) if dot == "p"]
    assert max(sticks) - min(sticks) > 8 and sum(row.count("P") for row in raised) == 12


def test_an_axe_written_twice_is_held_once_and_a_thrown_one_flies_alone():
    """29.12: топор и в наряде, и в вещах — робот рубил дрова двумя."""
    axe = {"топор": {"rows": ["GG", ".B"], "paints": {"G": "red", "B": "brown"}, "at": "hand1"}}
    look = {"top": "blue", "hold1": "axe gray 5"}
    kept = film.read({"poses": WALK, "look": look, "things": axe})
    assert not kept.things and (kept.look.hold1, kept.look.reach1) == ("axe", 5)
    assert kept.look.paints["p"] == puppet.INKS["gray"]
    alone = film.read({"poses": WALK, "look": {"top": "blue"}, "things": axe})
    assert not alone.things and alone.look.hold1 == "axe" and alone.look.paints["p"] == puppet.INKS["red"]
    thrown = film.read({"poses": [STAND, {"arm1": [3, 3], "at": {"топор": [12, 6]}}], "look": look, "things": axe})
    assert thrown.look.hold1 == "" and thrown.things[0].path == ["hand1", [(12.0, 6.0)]]


@pytest.mark.parametrize("hold", ["axe gray 9", "sword gray 9", "rope red", "flag red 7"])
def test_what_is_over_the_head_is_drawn_shorter_and_not_the_man_smaller(hold):
    """29.12: робот занёс топор — и вышел вполовину меньше себя."""
    raised = {**STAND, "arm1": [11.5, 12], "arm2": [0.5, 12], "hold1": 12}
    swing = [raised, {"body": 2, "arm1": [4.5, 3], "hold1": 3}, {"arm1": [9, 9], "hold1": 9}]
    shot = _shot(swing, look={"hold1": hold})
    first = _plain(shot.frames[0])
    assert next(row for row, dots in enumerate(first) if "A" in dots) <= 5, "голова высоко"
    assert all(set("Pp") & set("".join(_plain(frame))) for frame in shot.frames), "а вещь видна"


def test_a_thing_in_the_hand_is_moved_to_stay_on_the_screen():
    box = {"подарок": {"rows": ["RRRRRR", "RRRRRR"], "paints": {"R": "gold"}, "at": "hands"}}
    shot = _shot([{**STAND, "arm1": [12, 12], "arm2": [12, 12]}, {"arm1": [3, 3], "arm2": [3, 3]}], things=box)
    assert all("".join(_plain(frame)).count("U") == 12 for frame in shot.frames)


# ------------------------------------------------------------------ наряд


def test_clothes_are_understood_by_other_names_too():
    """Модель пишет, как это зовут в жизни: папаха, кинжал, серебро."""
    look = puppet.dressed({"hat": "papakha black", "hold1": "dagger silver", "top": "navy", "belt": "red"})
    assert (look.hat, look.hold1, look.belt) == ("ushanka", "sword", True)
    assert look.paints["P"] == puppet.INKS["gray"] and look.paints["S"] == puppet.INKS["blue"]
    known = {*puppet.INKS, *puppet.HATS, *puppet.HOLDS}
    assert set(puppet._ALSO.values()) <= known and not set(puppet._ALSO) & known


def test_what_the_puppet_does_not_know_is_still_seen():
    """29.12: снежок в руке снеговика вышел палкой, а незнакомой шапки не было вовсе."""
    look = puppet.dressed({"hat": "budenovka red", "hold1": "snowball white", "top": "blue"})
    assert (look.hat, look.hold1, look.reach1) == ("helmet", "stick", 1) and look.paints["B"] == puppet.INKS["red"]
    assert puppet.dressed({"hold1": "spoon gray 3"}).reach1 == 3
    assert puppet.dressed({"hat": "black sunglasses"}).hat == "" and puppet.dressed({"hat": "black sunglasses"}).glasses
    for nothing in ({}, dict.fromkeys(("hat", "hold1", "beard", "tail"), "none"), {"hat": None}):
        look = puppet.dressed(nothing)
        assert not (look.hat or look.hold1 or look.beard or look.tail), nothing


def test_belt_is_seen_from_every_side():
    for face in puppet.FACES:
        shot = _shot([{**STAND, "face": face}, {"body": 2}], look={"belt": "red", "top": "white"})
        assert all(_plain(frame) and "b" in "".join(_plain(frame)) for frame in shot.frames), face


# ------------------------------------------------------------------ краски и объём


def test_volume_is_three_tones_at_most_and_thin_parts_stay_flat():
    shot = _shot([STAND, {"arm1": [3, 3], "leg1": [4, 6]}], look={"top": "red", "pants": "blue"})
    letters = set("".join("".join(frame) for frame in shot.frames)) - {"."}
    for letter in {chr(ord(one) % 0x100) for one in letters}:
        assert len([one for one in letters if ord(one) % 0x100 == ord(letter)]) <= 3
    assert "S" in letters and chr(ord("S") + 0x100) not in letters  # рука в одну точку
    leg, light, dark = (shot.paints[chr(ord("L") + more)] for more in (0, 0x100, 0x200))
    assert sum(light) > sum(leg) > sum(dark)


def test_black_clothes_are_a_silhouette_with_a_light_behind():
    shot = _shot(WALK, look={"top": "black", "pants": "black", "shoes": "black"})
    assert shot.black and shot.paints["T"] == shot.paints["L"] == (0, 0, 0) != shot.paints["H"]
    assert not _shot(WALK, look={"top": "black", "pants": "blue"}).black


def test_rim_keeps_the_puppet_apart_from_the_background():
    act = film.read({"poses": WALK})
    plain, rimmed = film.shoot(act), film.shoot(act, rim=True)
    assert "#" not in "".join(plain.frames[0]) and rimmed.paints["#"] == (0, 0, 0)
    for bare, dressed in zip(plain.frames[0], rimmed.frames[0]):
        assert bare == dressed.replace("#", ".")


def test_shadow_is_under_the_feet_and_smaller_in_the_air():
    def shaded(**sheet) -> film.Film:
        return film.shoot(film.read(sheet), 14, True, True)

    walk = shaded(poses=WALK, moves="forward")
    for frame, dark in zip(walk.frames, walk.shade, strict=True):
        assert {column for column, dot in enumerate(_plain(frame)[-1]) if dot in "Ff"} <= {
            column for column, dot in enumerate(dark) if dot == "#"}, "идёт вместе с ногами"
    jump = shaded(poses=[STAND, {"up": 4, "arm1": [3, 3]}, STAND])
    wide = {bool(frame[-1].strip(".#")): dark.count("#") for frame, dark in zip(jump.frames, jump.shade)}
    assert 0 < wide[False] < wide[True] and jump.shadow("shade").count("bitmap") == len(jump.frames)
    assert not film.shoot(film.read({"poses": WALK})).shade, "на чёрном тени не бывает"


# ------------------------------------------------------------------ лист от модели бывает любым


@pytest.mark.parametrize("sheet", [
    {}, {"poses": []}, {"poses": [STAND]}, {"poses": "нет"}, {"poses": [STAND, STAND], "things": {"мяч": {"rows": []}}},
    {"poses": [STAND, STAND], "things": {"мяч": {"rows": ["W" * 20], "paints": {"W": "white"}}}},
    {"poses": [STAND, STAND], "things": {"мяч": {"rows": ["W"], "paints": {"W": "#ffffff"}}}},
    {"poses": [STAND, STAND], "things": {"мяч": {"rows": ["W"], "paints": ["white"]}}},
])
def test_what_cannot_be_played_is_explained_to_the_model(sheet):
    with pytest.raises(film.SheetError, match="[а-я]"):
        film.read(sheet)


def test_nonsense_in_the_numbers_does_not_break_the_shooting():
    wild = {"face": "вверх", "body": "прямо", "head": None, "arm1": "вперёд", "arm2": [1e9], "leg1": [None, "x"],
            "leg2": 6, "toe": "обе", "up": 1e9, "beats": -3, "go": "inf", "hold1": float("nan"), "at": 5}
    shot = _shot([wild, STAND, wild], look="чёрный костюм", tempo="быстро", flow=1, moves=[], dancers="два", pair=None)
    assert len(shot.frames) > 1 and all(len(row) == 16 for frame in shot.frames for row in frame)


def test_remarks_are_words_for_the_model():
    told = film.faults(film.read({"poses": [{**STAND, "leg1": [6, 3]}, {**STAND, "arm1": [3, 6]}]}))
    assert any("колено leg1" in one for one in told) and any("локоть arm1" in one for one in told)
    assert "движения не видно" in film.faults(film.read({"poses": [STAND, STAND]}))[-1]


# ------------------------------------------------------------------ отдельной программой


def _run(order: dict) -> dict:
    done = subprocess.run([sys.executable, "-X", "utf8", film.__file__], input=json.dumps(order).encode(),
                          capture_output=True, timeout=60)
    assert not done.returncode, done.stderr.decode()
    return json.loads(done.stdout)


def test_the_program_sends_the_film_the_poses_and_the_remarks():
    told = _run({"act": {"poses": WALK}, "screen": {"tall": 14, "rim": True, "shade": True}})
    shot = film.Film.told(told["film"])
    assert shot == film.shoot(film.read({"poses": WALK}), 14, True, True)
    assert told["strip"].startswith("iVBOR") and told["faults"] == []
    assert "poses" in _run({"act": {"poses": []}, "screen": {}})["trouble"]
