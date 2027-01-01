"""Пиксельная картинка: что на ней клетками, то и на лампе диодами."""

import json
import subprocess
import sys
from math import hypot
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_lux as lux  # noqa: E402
from station_jpeg import Raster  # noqa: E402
from station_pixelart import own  # noqa: E402

DATA = ROOT / "tests" / "data"
PAINTS = {"r": (230, 60, 50), "y": (250, 200, 40), "w": (240, 240, 245), "g": (40, 170, 70), "b": (60, 110, 230),
          "k": (8, 8, 10), "n": (120, 70, 30), "p": (255, 30, 120)}
#: Робот с антенной: чёрные глаза и рот, жёлтый живот. В нём четырнадцать рядов — столько на лампе и займёт.
ROBOT = """\
....yy....
....gg....
.gggggggg.
.gwkggwkg.
.gwkggwkg.
.gggggggg.
.ggkkkkgg.
.gggggggg.
..gggggg..
bbgyyyygbb
b.gyyyyg.b
b.gyyyyg.b
..gg..gg..
..rr..rr..""".split()
GIRL = """\
..kkkkkk..
.kkkkkkkk.
.kkwwwwkk.
.kwwwwwwk.
.kwbwwbwk.
.kwwwwwwk.
.kkwrrwkk.
.kkwwwwkk.
..rrrrrr..
.rrrrrrrr.
w.rrrrrr.w
..rrrrrr..
...w..w...
...b..b...""".split()
WHITE, LILAC, NIGHT = (250, 250, 250), (120, 90, 200), (16, 16, 22)


def _outlined(rows: list) -> list:
    """Тот же рисунок с чёрным контуром."""
    wide = ["." * (len(rows[0]) + 2), *(f".{row}." for row in rows), "." * (len(rows[0]) + 2)]

    def near(top: int, left: int) -> bool:
        return any(0 <= row < len(wide) and 0 <= column < len(wide[0]) and wide[row][column] != "." for row, column in (
            (top - 1, left), (top + 1, left), (top, left - 1), (top, left + 1)))

    return ["".join("k" if dot == "." and near(top, left) else dot for left, dot in enumerate(row))
            for top, row in enumerate(wide)]


def _bigger(rows: list, times: int) -> list:
    return ["".join(dot * times for dot in row) for row in rows for _ in range(times)]


def _speckled(rows: list, paint: str) -> list:
    """Вместо этой краски — клетка через клетку: так мельчают и клетки всей картинки."""
    return ["".join("yn"[(x + y) % 2] if dot == paint else dot for x, dot in enumerate(row)) for y, row in enumerate(rows)]


def _beside(*drawings: list, gap: int = 3) -> list:
    """Рисунки рядом, на одной земле."""
    high = max(map(len, drawings))
    full = [["." * len(one[0])] * (high - len(one)) + one for one in drawings]
    return [("." * gap).join(rows) for rows in zip(*full)]


def _sent(rows: list, pitch: float = 6.3, ground: tuple = WHITE, lit=lambda paint, x, y: paint) -> Raster:
    """Картинка, какой её прочтёт колонка: клетка — ``pitch`` точек, по краям они смешаны с соседними. ``lit`` — что с краской
    сделал экран, с которого её сняли."""
    rows = ["." * (len(rows[0]) + 6)] * 3 + [f"...{row}..." for row in rows] + ["." * (len(rows[0]) + 6)] * 3
    cells = [[PAINTS.get(dot, ground) for dot in row] for row in rows]
    wide, high = int(len(rows[0]) * pitch), int(len(rows) * pitch)

    def shares(place: int) -> list:
        """Какие клетки под точкой и какая доля у каждой."""
        first, last = place / pitch, (place + 1) / pitch
        edge = min(int(last), len(rows[0]) - 1) if int(last) != int(first) else 0
        return [(int(first), (edge - first) * pitch), (edge, (last - edge) * pitch)] if edge else [(int(first), 1)]

    across, dots = [shares(x) for x in range(wide)], bytearray()
    for y in range(high):
        down = [(row, share) for row, share in shares(y) if row < len(rows)]
        for x, columns in enumerate(across):
            paint = [sum(cells[row][column][part] * one * two for row, one in down for column, two in columns)
                     for part in range(3)]
            dots += bytes(min(255, max(0, round(part))) for part in lit(paint, x / wide, y / high))
    return Raster(wide, high, bytes(dots))


def _drawing(line: str, size: int = -1) -> lux.Drawing:
    return lux.figure_of(f"shaded|рисунок|{line}").sizes[size]


def _shape(rows: list, dark: str = "kx") -> list:
    """Где горит, а где чёрное."""
    return ["".join("." if dot == "." else "x" if dot in dark else "#" for dot in row) for row in rows]


@pytest.mark.parametrize("pitch", [2.9, 6.3, 14.2])
@pytest.mark.parametrize("ground", [WHITE, LILAC, NIGHT])
def test_every_dot_is_in_its_place(pitch, ground):
    """01.01: «чот он плохо нарисовал пиксельную картинку» — рисовал по рассказу о ней, а точки-то вот они."""
    (line,) = own(_sent(ROBOT, pitch, ground))
    drawn = _drawing(line)
    assert _shape(drawn.rows) == _shape(ROBOT) and not drawn.alive, "где у него глаза, код не знает: пусть не моргает"
    paints = {dot: drawn.colours[ord(drawn.rows[row][column]) - 65] for dot, row, column in (
        ("g", 2, 2), ("y", 10, 4), ("b", 10, 0), ("r", 13, 2))}
    assert max(paints, key=lambda dot: paints[dot][1] - paints[dot][0]) == "g"
    assert paints["b"][2] == max(paints["b"]) and paints["r"][0] == max(paints["r"]) and min(paints["y"][:2]) > 3 * paints["y"][2]


def test_outline_is_left_out():
    """Вокруг рисунка на лампе и так темно, а ряды дороги."""
    assert own(_sent(_outlined(ROBOT))) == own(_sent(ROBOT))


def test_big_drawing_is_made_smaller_dot_by_dot():
    """Клетка вдвое мельче — и на диод их две на две: выходит тот же робот."""
    assert _shape(_drawing(*own(_sent(_bigger(ROBOT, 2), 3.4))).rows) == _shape(ROBOT)


def test_small_eyes_do_not_get_lost():
    """Глаз в одну клетку из четырёх под диодом — всё равно глаз."""
    rows = _speckled(_bigger([row.replace("k", "g").replace("w", "g") for row in ROBOT], 2), "y")
    for row, column in ((7, 6), (7, 13), (13, 9)):
        rows[row] = rows[row][:column] + "k" + rows[row][column + 1:]
    drawn = _drawing(*own(_sent(rows, 3.4)))
    assert [(row, line.index("x")) for row, line in enumerate(drawn.rows) if "x" in line] == [(3, 3), (6, 4)]
    assert sum(line.count("x") for line in drawn.rows) == 3


@pytest.mark.parametrize("drawings", [(ROBOT, GIRL), (GIRL, ROBOT, GIRL), (ROBOT, GIRL, GIRL, ROBOT)])
def test_all_of_them_fit_side_by_side(drawings):
    lines = own(_sent(_beside(*drawings), 3.1))
    assert len(lines) == len(drawings) and {len(line.split("|")) for line in lines} == {6}, "по три размера у каждого"
    lamp = [_drawing(line) for line in lines]
    assert sum(len(one.rows[0]) + 1 for one in lamp) <= 32 and max(len(one.rows) for one in lamp) <= 16
    assert ["girl" if _navy(one) else "robot" for one in lamp] == ["robot" if one is ROBOT else "girl" for one in drawings]
    for size, (high, wide) in enumerate(((9, 10), (14, 14))):
        assert all(len(_drawing(line, size).rows) <= high and len(_drawing(line, size).rows[0]) <= wide for line in lines)


def _navy(drawing: lux.Drawing) -> bool:
    """Есть ли на рисунке чёрные волосы: на лампе они тёмно-синие."""
    return any(max(paint) == paint[2] < 90 for paint in drawing.colours)


def test_black_hair_is_seen():
    """Волосы — не контур: и чёлка на месте, и косы, и ладони, хоть с рукавами и не срослись."""
    drawn = _drawing(*own(_sent(GIRL, ground=LILAC)))
    assert _navy(drawn) and _shape(drawn.rows) == _shape(GIRL, dark="")
    assert _navy(_drawing(*own(_sent(_outlined(GIRL)))))


def test_black_cat_glows():
    """Чёрного на лампе не видно: чёрный весь — светится."""
    cat = """\
k.....k......
kk...kk......
kkkkkkk......
kykkkyk......
kkkkkkk......
kkrrkkk.....k
.kkkkk......k
..kkkkkkkk..k
..kkkkkkkkkkk
..kkkkkkkkk..
..kk.kk.kk...
..kk.kk.kk...""".split()
    drawn = _drawing(*own(_sent(cat)))
    assert _shape(drawn.rows) == _shape(cat, dark="") and len(drawn.colours) == 3


def test_photo_of_a_screen():
    """Чёрное на нём лиловое, а справа сверху — блик. Краски чуть другие, а рисунок тот же."""
    def shot(paint, x, y):
        glare = 90 * max(0.0, x - y)
        return [one * (1 - veil / 255) + veil + glare for one, veil in zip(paint, (55, 38, 88))]

    lines = own(_sent(_beside(_outlined(ROBOT), _outlined(ROBOT)), 3.4, LILAC, shot))
    assert [_shape(_drawing(line).rows) for line in lines] == [_shape(ROBOT)] * 2


def test_equal_brightness_is_not_equal_paint():
    """Розовое на зелёном: яркость одна, а края — вот они."""
    pink, ground = [row.replace("g", "p").replace("b", "p") for row in ROBOT], (95, 180, 130)
    assert _shape(_drawing(*own(_sent(pink, 6.3, ground))).rows) == _shape(ROBOT)


@pytest.mark.parametrize("paint", [
    lambda x, y: 0, lambda x, y: min(255, x + y), lambda x, y: (x * y * 7 + x * 3) % 251,
    lambda x, y: 220 if hypot(x - 70, y - 60) < 40 else 90 + y // 3])
def test_it_is_not_pixel_art(paint):
    """Ровное, плавное, пёстрое и круглое. И слишком маленькое."""
    assert own(Raster(160, 120, bytes(paint(x, y) for y in range(120) for x in range(160) for _ in range(3)))) == []
    assert own(Raster(8, 8, bytes(paint(x, y) for y in range(8) for x in range(8) for _ in range(3)))) == []


def test_what_is_too_much_for_the_lamp_is_for_the_artist():
    """Пятеро рядом и рисунок в шестьдесят рядов — каша: пусть рисует художник."""
    assert own(_sent(_beside(*[ROBOT] * 5), 2.9)) == []
    assert own(_sent(_speckled(_bigger(ROBOT, 4), "g"), 2.9)) == []


def test_program_reads_a_file():
    """Колонка зовёт модуль отдельной программой. В файле двое: постепенный JPEG, каким его шлёт телефон."""
    def ran(data: bytes) -> list:
        done = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / "station_pixelart.py")], input=data,
                              capture_output=True, timeout=60)
        return json.loads(done.stdout)

    robot, girl = ran((DATA / "pixels.jpg").read_bytes())
    assert _shape(_drawing(robot).rows) == _shape(ROBOT) and _navy(_drawing(girl))
    assert ran(b"RIFF\x10\0\0\0WEBPVP8X") == [] == ran(b"")
