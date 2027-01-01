"""Рисунок → точки: фон ушёл, силуэт и глаза остались, а зрячая модель получает картинку, на которой их видно."""

import base64
import json
import math
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_lux as lux  # noqa: E402
from station_dots import SIZES, WALL, figure, flat, head, sheet, wall, walls  # noqa: E402
from station_jpeg import Raster, quarter  # noqa: E402

HERO = (ROOT / "tests" / "data" / "hero.jpg").read_bytes()
MAGENTA, GREEN, BLACK, WHITE = (255, 30, 150), (40, 170, 60), (8, 8, 8), (245, 245, 245)


def _canvas(back: tuple, *blocks) -> Raster:
    """Картинка 64×64 из прямоугольников: слева, сверху, справа, снизу и краска."""
    rows = [[back] * 64 for _ in range(64)]
    for left, top, right, bottom, colour in blocks:
        for row in rows[top:bottom]:
            row[left:right] = [colour] * (right - left)
    return Raster(64, 64, bytes(part for row in rows for dot in row for part in dot))


def _big(picture: Raster) -> lux.Drawing:
    return lux.figure_of(f"hero|герой|{figure(picture)}").big


def test_hero_is_drawn_in_four_sizes():
    sizes = lux.figure_of(f"hero|робот|{figure(quarter(HERO))}").sizes
    assert len(sizes) == len(SIZES)
    for drawing, (high, wide) in zip(sizes, SIZES):
        assert len(drawing.rows) <= high and len(drawing.rows[0]) <= wide
        assert len(set(map(len, drawing.rows))) == 1


def test_the_biggest_keeps_the_eyes_and_the_gap_between_the_legs():
    drawing = lux.figure_of(f"hero|робот|{figure(quarter(HERO))}").big
    assert "".join(drawing.rows).count("o") == 2 and drawing.alive, "зрачки на месте, и герой моргает"
    legs = drawing.rows[-3].strip(".")
    assert ".." in legs, "между ногами фон, а не пурпурное пятно"
    assert not any(red > 2 * green and blue > 2 * green for red, green, blue in drawing.colours), "и нигде его нет"
    assert (16, 24, 66) in drawing.colours, "чёрные сапоги видно: они тёмно-синие"


def _ball(back: tuple = MAGENTA) -> Raster:
    """Зелёный шар: слева сверху свет, справа снизу тень."""
    rows = []
    for y in range(64):
        for x in range(64):
            light = max(0.0, min(1.0, 1 - math.dist((x, y), (22, 20)) / 42))
            rows.append((round(20 + 60 * light), round(70 + 185 * light), round(20 + 50 * light))
                        if math.dist((x, y), (32, 32)) < 26 else back)
    return Raster(64, 64, bytes(part for dot in rows for part in dot))


def test_big_drawing_has_light_and_shade():
    """31.12: самовар и рука робота выходили одинаковыми плоскими пятнами."""
    sizes = lux.figure_of(f"hero|шар|{figure(_ball())}").sizes
    big, tiny = sizes[-1], sizes[0]
    lit, dark = (big.colours[ord(big.rows[row][column]) - 65] for row, column in ((3, 4), (11, 10)))
    assert lit[1] > 2 * dark[1], "слева сверху светлее, чем справа снизу"
    assert 5 < len(big.colours) <= 24 and max(map(max, big.colours)) == 255, "а самое светлое горит в полную силу"
    assert len(tiny.colours) < len(big.colours), "в крошке тень — уже шум"
    assert not any(red > green for red, green, _ in big.colours), "краска края — без фона"


def test_eye_is_seen_among_the_shades():
    """Средняя краска клетки с глазом уже не чёрная, но темнее всех вокруг — глаз на месте и моргает."""
    picture = _canvas(MAGENTA, (8, 8, 56, 56, (200, 160, 90)), (18, 18, 23, 23, BLACK), (39, 18, 44, 23, BLACK))
    drawing = _big(picture)
    assert len(lux._spots(drawing.rows)) == 2 and drawing.alive


def test_nose_of_a_flat_drawing_is_not_mixed_with_the_face():
    """31.12: у снеговика с картинки нос-морковка в одну точку, и средняя краска клетки её съедала."""
    snowman = _canvas(MAGENTA, (12, 4, 52, 60, WHITE), (29, 18, 32, 21, (250, 120, 10)))

    def carrots(line: str) -> list:
        return [colour for colour in lux.figure_of(f"hero|снеговик|{line}").big.colours if colour[0] > 4 * colour[2]]

    assert carrots(flat(snowman)) and not carrots(figure(snowman))
    ball = lux.figure_of(f"hero|шар|{flat(_ball())}").big
    assert len(ball.colours) <= 10, "а света и тени нет"


def test_head_takes_every_row_of_the_lamp():
    """Голова крупно стоит на срезе шеи: ряд под кайму сверху ей не нужен. Кто поменьше — как у всех."""
    neck = _canvas(MAGENTA, (12, 2, 48, 40, GREEN), (20, 40, 40, 64, GREEN), (20, 12, 27, 19, BLACK))
    sizes = lux.figure_of(f"hero|пони|{head(neck)}").sizes
    assert [drawing.rows for drawing in sizes[:-1]] == [
        drawing.rows for drawing in lux.figure_of(f"hero|пони|{flat(neck)}").sizes]
    assert 14 < len(sizes[-1].rows) <= 16 and len(sizes[-1].rows[0]) <= 14 and sizes[-1].alive


def test_shadow_on_the_ground_is_the_back():
    """Тень под героем темнее фона и чуть другого оттенка: на лампе она стала бы полоской под ногами."""
    shadow = (40, 104, 72)
    drawing = _big(_canvas(GREEN, (4, 54, 60, 60, shadow), (20, 10, 44, 56, (230, 120, 40))))
    assert not any(green > red for red, green, _ in drawing.colours)


def test_black_on_black_is_an_eye_only_inside():
    """На чёрном фоне чёрное внутри героя — его глаз, а снаружи — фон."""
    drawing = _big(_canvas(BLACK, (12, 8, 52, 56, GREEN), (20, 16, 26, 22, BLACK), (38, 16, 44, 22, BLACK)))
    dots = "".join(drawing.rows)
    assert dots.count("o") >= 2 and "." not in dots


def test_shade_and_folds_of_the_back_are_still_the_back():
    shade, light = (150, 15, 85), (255, 110, 190)
    drawing = _big(_canvas(MAGENTA, (0, 40, 64, 64, shade), (0, 0, 64, 12, light), (20, 16, 44, 60, GREEN)))
    assert set("".join(drawing.rows)) == {"A"} and drawing.colours[0][1] == max(drawing.colours[0])


def test_specks_are_not_the_hero():
    clean = _canvas(MAGENTA, (20, 10, 44, 54, GREEN))
    dusty = _canvas(MAGENTA, (20, 10, 44, 54, GREEN), (2, 2, 5, 5, WHITE), (58, 60, 61, 62, BLACK))
    assert figure(dusty) == figure(clean)


def test_black_hero_glows():
    """Чёрный почти целиком на лампе был бы не виден — он светится синим."""
    drawing = _big(_canvas(MAGENTA, (16, 8, 48, 56, BLACK), (22, 16, 28, 20, WHITE), (36, 16, 42, 20, WHITE)))
    assert max(drawing.colours, key=sum) and (75, 105, 195) in drawing.colours


@pytest.mark.parametrize("back", [MAGENTA, BLACK, WHITE])
def test_nothing_is_drawn(back):
    assert figure(_canvas(back)) == ""


def _opened(png: bytes) -> tuple:
    """Ширина, высота и точки: наш PNG — без фильтров, по строке на ряд."""
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    wide, high = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    start = png.index(b"IDAT")
    lines = zlib.decompress(png[start + 4:start + 4 + int.from_bytes(png[start - 4:start], "big")])
    return wide, high, [lines[(3 * wide + 1) * row + 1:(3 * wide + 1) * (row + 1)] for row in range(high)]


def test_sheet_shows_all_drafts_side_by_side():
    one = figure(_canvas(MAGENTA, (8, 8, 56, 56, GREEN)))
    wide, high, rows = _opened(sheet([one, "", one]))
    assert (wide, high) == (3 * 256 + 4 * 32, 256 + 2 * 32)
    middle = [tuple(rows[high // 2][3 * x:3 * x + 3]) for x in (10, 160, 448, 736)]
    assert middle[0] == (60, 60, 60) and middle[2] == (0, 0, 0), "просвет серый, вместо неудавшегося — чёрное"
    assert middle[1] == middle[3] and middle[1][1] == max(middle[1]) > 100


def test_wall_takes_the_whole_picture():
    """Рамке — вся картина с фоном, 64×64, красками светодиодов: чёрное гаснет, серое темнеет."""
    grey, half = (128, 128, 128), 32
    picture = _canvas(BLACK, (0, 0, half, 64, WHITE), (half, 0, 64, half, grey))
    doubled = Raster(128, 128, b"".join(
        b"".join(picture.dots[3 * (64 * (y // 2) + x // 2):][:3] for x in range(128)) for y in range(128)))
    dots = base64.b64decode(wall(doubled))
    assert dots == base64.b64decode(wall(picture)) and len(dots) == 3 * WALL * WALL
    at = [tuple(dots[3 * (WALL * y + x):][:3]) for x, y in ((5, 5), (50, 5), (50, 50))]
    assert at[0][0] > 230 and 60 < at[1][0] < 90 and max(at[2]) <= 1
    wide, high, rows = _opened(walls([wall(picture)] * 2))
    assert (wide, high) == (2 * 256 + 3 * 32, 256 + 2 * 32)
    assert tuple(rows[32 + 10][3 * (32 + 200):][:3]) == pytest.approx((128, 128, 128), abs=3), "а модель видит экранные"


@pytest.mark.parametrize("into, made", [("figure", figure), ("wall", wall)])
def test_program_answers_with_drawings(into, made):
    question = json.dumps([base64.b64encode(HERO).decode(), base64.b64encode(b"nope").decode()]).encode()
    done = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / "station_dots.py"), into],
                          input=question, capture_output=True, timeout=60, check=True)
    assert json.loads(done.stdout) == [made(quarter(HERO)), ""]
    assert "не JPEG" in done.stderr.decode("utf-8")
