"""JPEG без Pillow: точки те же, что нарисованы, а чего не прочитать — о том сказано."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from station_jpeg import JpegError, quarter  # noqa: E402

#: Зелёный робот с жёлтым животом и в чёрных сапогах на пурпурном фоне: нарисован для этих тестов, 256×256.
DATA = ROOT / "tests" / "data"
GREEN, YELLOW, BOOTS = (40, 170, 60), (250, 200, 40), (12, 12, 14)


def _dot(picture, x: int, y: int) -> tuple:
    start = 3 * (picture.wide * y + x)
    return tuple(picture.dots[start:start + 3])


def _close(one: tuple, other: tuple) -> bool:
    return all(abs(first - second) <= 4 for first, second in zip(one, other))


# Второй: цвет вдвое реже, свои таблицы и метки. Третий — постепенный, и ширина его — не целое число шагов
@pytest.mark.parametrize("name, side", [("hero.jpg", 64), ("hero_420.jpg", 64), ("hero_progressive.jpg", 62)])
def test_colours_are_the_same_as_painted(name, side):
    picture = quarter((DATA / name).read_bytes())
    assert (picture.wide, picture.high, len(picture.dots)) == (side, side, 3 * side * side)
    assert _close(_dot(picture, 2, 2), (255, 30, 150))
    assert _close(_dot(picture, 32, 10), GREEN) and _close(_dot(picture, 32, 37), YELLOW)
    assert _close(_dot(picture, 21, 57), BOOTS)


def test_halves_of_a_square_differ():
    """От квадрата 8×8 остаётся не одна точка, а четыре: край белка глаза проходит по его середине."""
    picture = quarter((DATA / "hero.jpg").read_bytes())
    assert _close(_dot(picture, 24, 13), (245, 245, 245)) and _close(_dot(picture, 28, 13), GREEN)


def test_grey_picture_is_grey():
    red, green, blue = _dot(quarter((DATA / "hero_grey.jpg").read_bytes()), 32, 37)
    assert red == green == blue and 190 < red < 202


@pytest.mark.parametrize("spoil, why", [
    (lambda data: b"", "не JPEG"), (lambda data: b"\x89PNG" + data, "не JPEG"),
    (lambda data: data[:300], "нет рисунка"), (lambda data: data[:len(data) // 2], "испорчен")])
def test_what_cannot_be_read_is_said(spoil, why):
    with pytest.raises(JpegError, match=why):
        quarter(spoil((DATA / "hero.jpg").read_bytes()))


def test_progressive_is_read_by_its_first_scans():
    """Уточнения не читаем: оборвался файл на них — картинка та же, а раньше — её нет."""
    data = (DATA / "hero_progressive.jpg").read_bytes()
    scans = [place for place in range(len(data) - 1) if data[place:place + 2] == b"\xff\xda"]
    assert len(scans) == 10 and quarter(data[:scans[4]]) == quarter(data)
    with pytest.raises(JpegError, match="испорчен"):
        quarter(data[:scans[0] + 40])
