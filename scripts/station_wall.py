"""Танец на рамке Игортрета: те же позы хореографа, что и для лампы, но на 64×64 точках.

Кукла та же (:mod:`station_puppet`), а точек у неё вшестнадцатеро больше: руки и ноги едут плавно, у каждой части есть
контур и объём, у лица — глаза с бликом и улыбка. За спиной свет, под ногами пол, снег или танцпол — по листу режиссёра.

Считает и показывает отдельная программа (:func:`main`): у колонки и без того есть дела, а кадры уходят двадцать раз в
секунду. Рамка берёт их из сети (DDP, UDP-порт 4048; GOODWORKRINKZ/igortret, «Кино с компьютера»): кончились — в ней
снова лицо, а слова, картинка или жест, о которых попросили рамку, сильнее кино, и показ на этом кончается."""

from __future__ import annotations

import colorsys
import json
import math
import signal
import socket
import struct
import sys
import threading
import time
import urllib.request
from typing import Callable, NamedTuple

import station_film
from station_dots import epx
from station_puppet import Page, near, silhouette

#: Рамка, во сколько раз она подробнее лампы, сколько кадров шлём в секунду и сколько их в круге, с.
SIDE, ZOOM, FPS, _LAP_S = 64, 4, 20, 7
#: Рядов лампы до пола и ряд рамки, на котором стоят: ниже — сам пол.
_TALL, FLOOR = 15, 59
#: Контур частей тела, рот и блик в глазу: этих букв нет ни у куклы, ни у вещей.
_EDGE, _MOUTH, _SPARK = "#", "@", "*"
_OWN = {_EDGE: (2, 2, 6), _MOUTH: (120, 20, 24), _SPARK: (235, 235, 245)}
#: Объём: на сколько светлее край к свету, на сколько темнее край от него и на сколько оттенков делим.
_LIGHT, _SHADE, _TONES = 0.2, 0.55, 8


# ------------------------------------------------------------------ кукла крупно


class Fine(Page):
    """Лист рамки: место рисунка — с точностью до точки, ступеньки скошены (EPX), у каждой части тёмный контур."""

    _ready: dict = {}

    def _edged(self, body: dict) -> None:
        """Нарисовать часть с контуром. По своей же краске его не ведём: иначе рука рвётся в локте."""
        for (x, y), paint in body.items():
            for spot in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if spot not in body and self.dots.get(spot) != paint:
                    self.dots[spot] = _EDGE
        self.dots.update(body)

    def limb(self, one: tuple, two: tuple, thick: tuple, paint: str) -> None:
        under, self.dots = self.dots, {}
        super().limb(one, two, thick, paint)
        body, self.dots = self.dots, under
        self._edged(body)

    def dot(self, spot: tuple, paint: str) -> None:
        """Кисть руки круглая, а носок ботинка и скакалка — без просветов."""
        left, top = (near(part * self.zoom) for part in spot)
        corners = {(0, 0), (3, 0), (0, 3), (3, 3)} if paint in "HhG" else ()
        self._edged({(left + x, top + y): paint for y in range(4) for x in range(4) if (x, y) not in corners})

    def stamp(self, spot: tuple, rows: list, middle: list) -> None:
        key = tuple(rows)
        if key not in self._ready:
            self._ready[key] = epx(epx(rows))
        left, top = (near((there - here) * self.zoom) for there, here in zip(spot, middle))
        body = {(left + x, top + y): dot for y, row in enumerate(self._ready[key]) for x, dot in enumerate(row)
                if dot != "."}
        self._edged(body)
        self._alive(body)

    def _alive(self, body: dict) -> None:
        """Блик в каждом глазу, а кто смотрит на нас, тот улыбается."""
        eyes = sorted(spot for spot, dot in body.items() if dot == "E")
        if not eyes:
            return
        left, right = eyes[0][0], eyes[-1][0]
        for side in {left, right - 3} if right - left > 7 else {left}:
            high = min(y for x, y in eyes if side <= x < side + 4)
            self.dots[side + 1, high + 1] = _SPARK
        if right - left > 7:
            middle, low = (left + right + 1) // 2, max(y for _, y in eyes) + 2
            smile = {(middle + x, low + (-3 < x < 2)) for x in range(-3, 3)}
            self.dots.update((spot, _MOUTH) for spot in smile if body.get(spot) in ("H", "R"))


class Pose(NamedTuple):
    """Кадр танца: куски рядов (место в байтах и точки) и тень — её середина и половина ширины."""

    pieces: list
    shadow: tuple


class Dance(NamedTuple):
    """Танец: кадры, сколько точек пола уходит под ногами к каждому и за круг, и нужен ли свет: танцор в чёрном."""

    poses: list
    shifts: list
    lap: int
    black: bool


def _runs(line: list) -> list:
    """Для каждой точки ряда: какая она по счёту в куске своей краски и сколько их в нём."""
    out, start = [], 0
    for place in range(1, len(line) + 1):
        if place == len(line) or line[place] != line[start]:
            out += [(at, place - start) for at in range(place - start)]
            start = place
    return out


def _pieces(dots: dict, paints: dict, tones: dict) -> list:
    """Точки кадра → куски рядов уже с объёмом: свет падает сверху и слева. ``tones`` — оттенки, которые уже считали."""
    left, right = min(x for x, _ in dots), max(x for x, _ in dots)
    top, low = min(y for _, y in dots), max(y for _, y in dots)
    rows = [[dots.get((x, y), "") for x in range(left, right + 1)] for y in range(top, low + 1)]
    skin = {"E": "H", _MOUTH: "H", _SPARK: "H"}  # глаз и рот лица не делят
    plain = [[skin.get(dot, dot) for dot in row] for row in rows]
    across, along = [_runs(row) for row in plain], [_runs(list(column)) for column in zip(*plain)]
    pieces = []
    for y, row in enumerate(rows):
        start, colours = 0, bytearray()
        for x, dot in enumerate([*row, ""]):
            if not dot:
                if colours:
                    pieces.append((3 * (SIDE * (top + y) + left + start), bytes(colours)))
                start, colours = x + 1, bytearray()
                continue
            place, size = min(across[y][x], along[x][y], key=lambda run: run[1])
            flat = size < 3 or dot in skin or dot == _EDGE
            key = dot, _TONES // 2 if flat else place * _TONES // (size - 1)
            if key not in tones:
                tones[key] = _toned(paints[dot], key[1])
            colours += tones[key]
    return pieces


def _toned(rgb: tuple, tone: int) -> bytes:
    share = 2 * tone / _TONES - 1  # от -1, самый светлый край, до 1
    return bytes(round(part + (255 - part) * _LIGHT * -share) if share < 0 else round(part * (1 - _SHADE * share))
                 for part in rgb)


def shoot(act: station_film.Act) -> Dance:
    """Танец из поз хореографа."""
    take = station_film.taken(act, _TALL, FPS, FPS * _LAP_S, ZOOM, Fine)
    paints, tones, poses = {**(silhouette(act.look.paints) if act.look.black else act.look.paints), **_OWN}, {}, []
    for number, layers in enumerate(take.layers):
        dots = {(x, y): paint for (x, y), paint in take.placed(number, SIDE, FLOOR).items() if 0 <= x < SIDE}
        high = max(y for _, y in layers.cast.dots)  # ноль — на полу, меньше — в воздухе
        feet = [x + take.middle for x, y in layers.cast.dots if y > high - 2 * ZOOM]
        poses.append(Pose(_pieces(dots, paints, tones), (
            (min(feet) + max(feet)) / 2, max(2.0, (max(feet) - min(feet)) / 2 + 2 + high / 3))))
    return Dance(poses, take.shifts, take.lap, act.look.black)


# ------------------------------------------------------------------ сцена

#: Где танцуют (места листа режиссёра): свет за спиной и две краски пола. Нет места — сцена с досками.
_BOARDS = (26, 10, 44), (74, 40, 16), (58, 30, 12)
_PLACES = {
    **dict.fromkeys(("field", "forest", "garden", "mountains"), ((10, 36, 56), (38, 112, 30), (30, 92, 24))),
    **dict.fromkeys(("snow", "slope", "ice"), ((16, 28, 76), (165, 180, 210), (138, 156, 192))),
    **dict.fromkeys(("beach", "desert"), ((18, 52, 84), (186, 146, 78), (162, 126, 66))),
    **dict.fromkeys(("sea", "underwater"), ((6, 42, 84), (22, 84, 154), (14, 62, 122))),
    **dict.fromkeys(("city", "road", "rails", "space", "castle"), ((26, 18, 52), (72, 70, 86), (56, 54, 70))),
    "clouds": ((34, 62, 112), (170, 180, 206), (148, 160, 190)), "lava": ((78, 18, 4), (196, 70, 10), (112, 22, 6)),
}
#: Свет за тем, кто в чёрном.
_GLOW = (140, 56, 200)
#: Что сыплется сверху (погода листа): краски, точек в секунду и сколько их.
_FALLS = {
    "snow": (((225, 230, 245),), 11, 26), "rain": (((70, 110, 190),), 70, 20), "storm": (((70, 110, 190),), 90, 30),
    "confetti": (((255, 60, 60), (255, 200, 40), (60, 200, 90), (70, 130, 255), (230, 80, 220)), 16, 26),
    "fireworks": (((255, 210, 90), (255, 120, 60), (120, 200, 255)), 22, 22),
    "leaves": (((210, 110, 20), (180, 60, 14)), 10, 16), "petals": (((255, 140, 180), (255, 190, 210)), 9, 18),
    "hearts": (((255, 40, 80),), 9, 14),
}
_BULBS = (255, 50, 40), (255, 200, 50), (50, 220, 90), (60, 130, 255)
_BOARD = 11


class Scene:
    """Всё, что вокруг танцора. Живёт по часам, а не по кругу танца: снег не дёргается, когда круг начался заново."""

    def __init__(self, place: str = "", weather: str = "", black: bool = False) -> None:
        self.disco, self.garland = place == "disco", place == "holiday"
        self.falls = _FALLS.get(weather) or (_FALLS["snow"] if place in ("snow", "slope") else None)
        wall, light, dark = _PLACES.get(place, _BOARDS)
        wall = _GLOW if black else wall
        self.wall = bytearray()
        for y in range(FLOOR + 1):
            for x in range(SIDE):
                glow = max(0.0, 1 - math.hypot(x - 31.5, y - 33) / 40)
                self.wall += bytes(round(part * glow) for part in wall)
        self.planks = []
        for down in range(SIDE - FLOOR - 1):
            boards = [bytes(round(part * (1 - down / 9)) for part in paint) for paint in (dark, light)]
            self.planks.append(b"".join(boards[(x + 3 * down) // _BOARD % 2] for x in range(SIDE + 2 * _BOARD)))

    def at(self, moment: float, gone: int) -> bytearray:
        """Кадр без танцора. ``gone`` — на сколько точек он ушёл: сам он на месте, едет пол."""
        out = bytearray(self.wall)
        start = 3 * (gone % (2 * _BOARD))
        for row in self.planks:
            out += row[start:start + 3 * SIDE]
        if self.disco:
            self._lights(out, moment)
        if self.garland:
            for number in range(13):
                rgb = _BULBS[number % 4] if (number + int(moment * 2)) % 4 else (60, 40, 10)
                _put(out, 2 + 5 * number, 2 + round(1.6 * math.sin(number * 1.3)), rgb, 2)
        if self.falls:
            paints, pace, many = self.falls
            for number in range(many):
                x = (number * 37 + 3 * math.sin(moment * 0.9 + number)) % SIDE
                y = (number * 23 + moment * pace * (0.8 + number % 5 / 10)) % (FLOOR + 1)
                _put(out, int(x), int(y), paints[number % len(paints)], 1)
        return out

    @staticmethod
    def _lights(out: bytearray, moment: float) -> None:
        """Танцпол: плиты меняют цвет в такт, по стене бегут зайчики от шара."""
        for down in range(FLOOR + 1, SIDE):
            for tile in range(8):
                hue = ((tile + (down - FLOOR) // 3) * 0.29 + int(moment * 2) * 0.17) % 1
                rgb = bytes(round(200 * part * (1 - (down - FLOOR) / 12)) for part in colorsys.hsv_to_rgb(hue, 0.9, 1))
                place = 3 * (SIDE * down + 8 * tile)
                out[place:place + 21] = rgb * 7
        for number in range(22):
            x, y = int(number * 29 + moment * 9) % SIDE, number * 17 % (FLOOR - 6)
            _put(out, x, y, tuple(round(150 * part) for part in colorsys.hsv_to_rgb(number * 0.13 % 1, 0.8, 1)), 1)


def _put(out: bytearray, x: int, y: int, rgb: tuple, size: int) -> None:
    for row in range(y, min(y + size, SIDE)):
        place = 3 * (SIDE * row + x)
        out[place:place + 3 * min(size, SIDE - x)] = bytes(rgb) * min(size, SIDE - x)


def picture(dance: Dance, scene: Scene, number: int, moment: float) -> bytes:
    """Готовый кадр: ``number`` — какой по счёту от начала танца, ``moment`` — который час у сцены."""
    laps, place = divmod(number, len(dance.poses))
    pose, out = dance.poses[place], scene.at(moment, laps * dance.lap + dance.shifts[place])
    middle, half = pose.shadow
    for y in range(FLOOR - 1, FLOOR + 4):
        wide = half * math.sqrt(max(0.0, 1 - ((y - FLOOR - 1) / 3) ** 2))
        start, end = max(0, near(middle - wide)), min(SIDE, near(middle + wide) + 1)
        for spot in range(3 * (SIDE * y + start), 3 * (SIDE * y + end)):
            out[spot] //= 3
    for spot, colours in pose.pieces:
        out[spot:spot + len(colours)] = colours
    return bytes(out)


# ------------------------------------------------------------------ показ

#: DDP: порт, сколько байт кадра в пакете, и сколько раз прощаемся — пакет могут и потерять.
PORT, _PART, _GOODBYES = 4048, 1440, 3
#: Как часто спрашиваем рамку, идёт ли ещё кино, и сколько раз подряд она должна сказать «нет», с.
_ASK_S, _NO_MOST = 3.0, 2


class Door:
    """Сеть до рамки: кадр — девять пакетов, у последнего метка конца."""

    def __init__(self, host: str, make=socket.socket) -> None:
        self._where, self._socket, self._number = (host, PORT), make(socket.AF_INET, socket.SOCK_DGRAM), 0

    def _send(self, part: bytes, offset: int, last: bool) -> None:
        self._number = self._number % 15 + 1
        head = struct.pack(">BBBBIH", 0x40 | last, self._number, 0x0B, 1, offset, len(part))
        self._socket.sendto(head + part, self._where)

    def show(self, rgb: bytes) -> None:
        for offset in range(0, len(rgb), _PART):
            self._send(rgb[offset:offset + _PART], offset, offset + _PART >= len(rgb))

    def goodbye(self) -> None:
        """Кадров больше не будет: лицо вернётся сразу, а не через две с половиной секунды."""
        for _ in range(_GOODBYES):
            self._send(b"", 0, True)


def _streams(host: str) -> bool:
    """Идёт ли на рамке кино, по её же словам. Молчит — считаем, что идёт: сеть могла моргнуть."""
    try:
        with urllib.request.urlopen(f"http://{host}/api/status", timeout=3) as answer:
            return bool(json.load(answer).get("streaming", True))
    except (OSError, ValueError):
        return True


def perform(dance: Dance, scene: Scene, door: Door, seconds: float, going: Callable[[], bool], *,
            clock=time.monotonic, pause=time.sleep) -> int:
    """Танцевать ``seconds`` секунд или пока ``going``. Отдаёт, сколько кадров показано. Задумался процессор — дальше с
    этого места, а не бегом вдогонку."""
    began, number, late = clock(), 0, 0.0
    try:
        while (now := clock() - began) < seconds and going():
            door.show(picture(dance, scene, number, now))
            number += 1
            left = began + late + number / FPS - clock()
            if left > 0:
                pause(left)
            else:
                late -= left
    finally:
        door.goodbye()
    return number


def main() -> None:
    """Отдельная программа: на входе лист движения (``act``), место и погода (``place``, ``weather``), адрес рамки
    (``host``) и сколько танцевать (``seconds``). Пишет ``ready``, когда пошли кадры. Лист не сыграть — почему."""
    order = json.load(sys.stdin.buffer)
    try:
        act = station_film.read(order["act"])
    except station_film.SheetError as exc:
        sys.exit(str(exc))
    dance, over = shoot(act), threading.Event()
    scene = Scene(order.get("place", ""), order.get("weather", ""), dance.black)
    signal.signal(signal.SIGTERM, lambda *_: over.set())

    def watch() -> None:
        """Попросили рамку о другом — кино на ней кончилось, и слать его дальше незачем."""
        quiet = 0
        while quiet < _NO_MOST and not over.wait(_ASK_S):
            quiet = 0 if _streams(order["host"]) else quiet + 1
        over.set()

    threading.Thread(target=watch, daemon=True).start()
    print("ready", flush=True)
    perform(dance, scene, Door(order["host"]), float(order.get("seconds", 60)), lambda: not over.is_set())


if __name__ == "__main__":
    main()
