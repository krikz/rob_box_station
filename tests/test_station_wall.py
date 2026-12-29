"""Танец на рамке: кадры, сцена и показ. Кадры меряем так, как их увидит рамка, — готовыми точками."""

import json
import re
import socket
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_film as film  # noqa: E402
import station_puppet as puppet  # noqa: E402
import station_stage as stage  # noqa: E402
import station_wall as wall  # noqa: E402

RULES = (ROOT / "assets" / "lamp" / "choreographer.txt").read_text(encoding="utf-8")
WALK = [{"leg1": [5, 5.4], "leg2": [6.8, 7], "beats": 0.5}, {"leg1": [6, 6], "leg2": [5.6, 7.6], "beats": 0.5},
        {"leg1": [6.8, 7], "leg2": [5, 5.4], "beats": 0.5}, {"leg1": [5.6, 7.6], "leg2": [6, 6], "beats": 0.5}]
FRONT = [{"face": "front", "arm1": [3, 3], "arm2": [9, 9]}, {"arm1": [1, 1], "arm2": [11, 11]}]
SIDE = wall.SIDE


def _dance(poses: list, **sheet) -> wall.Dance:
    return wall.shoot(film.read({"poses": poses, **sheet}))


def _body(pose: wall.Pose) -> dict:
    """Точки танцора: место на экране → краска."""
    return {(spot // 3 % SIDE + at, spot // 3 // SIDE): tuple(colours[3 * at:3 * at + 3])
            for spot, colours in pose.pieces for at in range(len(colours) // 3)}


# ------------------------------------------------------------------ кадры


def test_every_example_for_the_model_dances_on_the_wall():
    sheets = [json.loads(sheet) for sheet in re.findall(r"^\{.*?\]\}$", RULES.split("ПРИМЕРЫ\n")[1], re.M | re.S)]
    assert len(sheets) == 4
    for sheet in sheets:
        dance = wall.shoot(film.read(sheet))
        assert len(dance.poses) == len(dance.shifts) >= 20, "вдвое плавнее, чем на лампе"
        for number in (0, len(dance.poses) - 1, len(dance.poses)):
            assert len(wall.picture(dance, wall.Scene(), number, 0.0)) == 3 * SIDE * SIDE
        for pose in dance.poses:
            body = _body(pose)
            assert 300 < len(body) < 2600 and all(0 <= x < SIDE and 0 <= y <= wall.FLOOR for x, y in body)


def test_the_puppet_is_drawn_in_detail_and_not_in_large_dots():
    """Просто увеличенный рисунок лампы состоял бы из квадратов 4×4."""
    body = _body(_dance(FRONT).poses[5])
    squares = [len({body.get((left + x, top + y)) for x in range(4) for y in range(4)})
               for left in range(0, SIDE, 4) for top in range(0, SIDE, 4)]
    assert sum(size > 2 for size in squares) > 40


def test_who_looks_at_us_smiles_and_the_eyes_are_alive():
    front, side = (_body(_dance(poses).poses[0]).values() for poses in (FRONT, WALK))
    spark, mouth = (wall._OWN[letter] for letter in (wall._SPARK, wall._MOUTH))
    assert list(front).count(spark) == 2 and list(front).count(mouth) == 6
    assert list(side).count(spark) == 1 and list(side).count(mouth) == 0


def test_volume_is_lighter_from_above_and_darker_from_below():
    light, plain, dark = (sum(wall._toned((200, 100, 50), tone)) for tone in (0, wall._TONES // 2, wall._TONES))
    assert light > plain == 350 > dark


def test_who_walks_stays_and_the_floor_goes():
    dance, scene = _dance(WALK, moves="forward"), wall.Scene()
    assert dance.lap > 16 and 0 < dance.shifts[-1] < dance.lap
    middles = [pose.shadow[0] for pose in dance.poses]
    assert max(middles) - min(middles) < 12
    floors = {wall.picture(dance, scene, number, 0.0)[3 * SIDE * (SIDE - 1):] for number in range(len(dance.poses))}
    assert len(floors) > 5 and len({bytes(scene.at(0.0, 0)[-3 * SIDE:]), bytes(scene.at(5.0, 0)[-3 * SIDE:])}) == 1


def test_shadow_is_smaller_in_the_air():
    jump = _dance([{}, {"up": 4, "arm1": [3, 3]}, {}])
    lowest = [max(y for _, y in _body(pose)) for pose in jump.poses]
    halves = [pose.shadow[1] for pose in jump.poses]
    assert halves[lowest.index(min(lowest))] < halves[lowest.index(max(lowest))]


# ------------------------------------------------------------------ сцена


@pytest.mark.parametrize("place", ["", *stage.PLACES])
@pytest.mark.parametrize("weather", ["", *stage.WEATHER])
def test_every_word_of_the_director_is_a_scene(place, weather):
    scene = wall.Scene(place, weather)
    first, later = (bytes(scene.at(moment, 0)) for moment in (0.0, 1.7))
    assert len(first) == 3 * SIDE * SIDE and 0 < sum(first) / len(first) < 90, "свет за танцором, а не вместо него"
    assert (first != later) is bool(scene.falls or scene.disco or scene.garland)


def test_black_suit_is_seen_against_the_light():
    suit = _dance(WALK, look={"top": "black", "pants": "black"})
    assert suit.black and not _dance(WALK).black
    dark, light = (sum(wall.Scene(black=black).at(0.0, 0)) for black in (False, True))
    assert light > 3 * dark


def test_letters_of_the_wall_are_not_taken_by_the_puppet_or_its_things():
    taken = {*puppet.dressed({}).paints, *film._FREE}
    assert not taken & set(wall._OWN)


# ------------------------------------------------------------------ показ


class _Line:
    """Сеть, которая помнит пакеты."""

    def __init__(self, *_) -> None:
        self.sent = []

    def sendto(self, packet: bytes, where: tuple) -> None:
        self.sent.append((packet, where))


def test_a_frame_goes_in_nine_packets_and_the_last_one_says_so():
    door = wall.Door("10.1.1.60", make=lambda *_: _Line())
    rgb = bytes(range(256)) * 48
    door.show(rgb)
    heads = [struct.unpack(">BBBBIH", packet[:10]) for packet, _ in door._socket.sent]
    assert len(heads) == 9 and {where for _, where in door._socket.sent} == {("10.1.1.60", 4048)}
    assert [head[0] for head in heads] == [0x40] * 8 + [0x41] and [head[1] for head in heads] == list(range(1, 10))
    assert b"".join(packet[10:] for packet, _ in door._socket.sent) == rgb
    assert [head[4] for head in heads] == list(range(0, 12288, 1440)) and heads[-1][5] == 12288 - 8 * 1440


class _Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.parametrize("busy, shown", [(0.0, 40), (0.1, 20)])
def test_dance_keeps_time_and_does_not_run_to_catch_up(busy, shown):
    """Два часа одного времени: танец идёт столько, сколько просили, а отставание не нагоняет бегом."""
    clock, door = _Clock(), wall.Door("10.1.1.60", make=lambda *_: _Line())
    real = door.show
    door.show = lambda rgb: (clock.pause(busy), real(rgb))
    count = wall.perform(_dance(FRONT), wall.Scene(), door, 2.0, lambda: True, clock=clock, pause=clock.pause)
    assert abs(count - shown) <= 1 and len(door._socket.sent) == 9 * count + 3


def test_dance_ends_when_the_frame_is_asked_for_something_else():
    clock, door, left = _Clock(), wall.Door("10.1.1.60", make=lambda *_: _Line()), [True, True, True, False]
    assert wall.perform(_dance(FRONT), wall.Scene(), door, 60, lambda: left.pop(0), clock=clock, pause=clock.pause) == 3
    last = [struct.unpack(">BBBBIH", packet) for packet, _ in door._socket.sent[-3:]]
    assert [(head[0], head[5]) for head in last] == [(0x41, 0)] * 3, "и прощается: лицо вернётся сразу"


@pytest.mark.parametrize("said, going", [(b'{"streaming": true}', True), (b'{"streaming": false}', False),
                                         (b"{", True), (OSError("нет сети"), True)])
def test_silent_frame_is_not_a_reason_to_stop(monkeypatch, said, going):
    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, *_):
            return said

    def opened(url, timeout):
        assert url == "http://10.1.1.60/api/status" and timeout < 5
        if isinstance(said, Exception):
            raise said
        return Answer()

    monkeypatch.setattr(wall.urllib.request, "urlopen", opened)
    assert wall._streams("10.1.1.60") is going


def test_the_program_says_ready_and_dances():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as frame:
        frame.bind(("127.0.0.1", wall.PORT))
        frame.settimeout(20)
        order = {"act": {"poses": FRONT}, "place": "holiday", "weather": "snow", "host": "127.0.0.1", "seconds": 0.5}
        done = subprocess.run([sys.executable, "-X", "utf8", wall.__file__], input=json.dumps(order).encode(),
                              capture_output=True, timeout=60)
        assert done.stdout.strip() == b"ready" and not done.returncode, done.stderr.decode()
        assert struct.unpack(">BBBBIH", frame.recv(2000)[:10]) == (0x40, 1, 0x0B, 1, 0, 1440)
    spoilt = subprocess.run([sys.executable, "-X", "utf8", wall.__file__], input=b'{"act": {}, "host": "127.0.0.1"}',
                            capture_output=True, timeout=60)
    assert spoilt.returncode and not spoilt.stdout and "poses" in spoilt.stderr.decode("utf-8", "replace")
