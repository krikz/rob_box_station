"""Шапка на герое лампы: сидит на голове, глаз не закрывает и двигается вместе с ним."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_lux as lux  # noqa: E402
from station_wear import HATS, worn  # noqa: E402

BOOK = ROOT / "assets/lamp/figures.txt"


def _eyes(rows: list) -> int:
    return sum(row.count("o") for row in rows)


def _cells(drawing: lux.Drawing, since: int) -> list:
    """Точки, покрашенные красками с этого номера: они у шапки свои."""
    return [(top, left) for top, row in enumerate(drawing.rows) for left, dot in enumerate(row)
            if dot.isupper() and ord(dot) - 65 >= since]


@pytest.mark.parametrize("hat", HATS)
@pytest.mark.parametrize("who", ["кошка", "собака", "медведь", "жираф", "пингвин", "мальчик", "сова", "Игорёк"])
def test_hat_sits_on_the_head(who, hat):
    figure = lux.figure_called(BOOK, who)
    for bare, dressed in zip(figure.sizes, worn(figure, hat).sizes):
        assert {len(row) for row in dressed.rows} == {len(dressed.rows[0])} and len(dressed.colours) <= 26
        assert _eyes(dressed.rows) == _eyes(bare.rows), "шапка съехала на глаза"
        cells = _cells(dressed, len(bare.colours))
        eyes = [(top, left) for top, row in enumerate(dressed.rows) for left, dot in enumerate(row) if dot == "o"]
        assert max(top for top, _ in cells) < min(eyes)[0]
        level = [left for top, left in eyes if top == min(eyes)[0]]
        assert min(left for _, left in cells) <= max(level) and max(left for _, left in cells) >= min(level)
        if bare.step:
            assert [len(row) for row in dressed.step] == [len(row) for row in dressed.rows]
            assert dressed.step[:4] == dressed.rows[:4], "на втором кадре шапка на том же месте"


def test_tail_above_the_ears_is_not_a_head():
    cat = lux.Drawing([(255, 120, 0)], [".......A", "A..A...A", "AAAA...A", "oAoA..A.", "AAAAAAA."])
    dressed = worn(cat, "crown")
    assert all(left < 6 for _, left in _cells(dressed, 1))


def test_who_has_no_eyes_wears_it_on_the_top():
    tree = lux.Drawing([(0, 200, 0)], ["..A..", ".AAA.", "AAAAA"])
    dressed = worn(tree, "santa")
    assert len(dressed.rows) == 6 and dressed.rows[-3:] == ["..A....", ".AAA...", "AAAAA.."]
