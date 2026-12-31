"""Интернет появился: когда колонка об этом говорит, а когда это не новость."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_back as back  # noqa: E402


def _drive(*there: tuple, until: float = 4000, free=lambda now: True) -> list:
    """Дорога, где интернет есть только в промежутки ``there``: когда колонка сказала, что он появился. ``free`` —
    свободна ли она в эту минуту."""
    clock, told = [0.0], []
    road = back.Back(lambda: clock[0])
    while clock[0] < until:
        clock[0] += 5.0
        road.seen(not any(since <= clock[0] < end for since, end in there))
        if road.news and free(clock[0]):
            road.told()
            told.append(clock[0])
    return told


def test_tells_once_that_the_net_is_here_after_a_long_while():
    """30.12, хозяин в дороге: «чтобы предупреждал, когда у него интернет появится, но не очень часто»."""
    assert _drive((0, 100), (1000, 9000)) == [1000 + back.HOLDS_S]


def test_it_was_not_there_from_the_very_start():
    assert _drive((700, 9000)) == [710]


@pytest.mark.parametrize("there", [
    [(0, 100), (390, 9000)],  # не было меньше пяти минут
    [(0, 9000)],  # был всегда
    [(0, 100), (1000, 1008)],  # мелькнул и пропал
])
def test_short_gaps_and_flickers_are_not_news(there):
    assert not _drive(*there)


def test_flicker_is_not_the_end_of_the_gap():
    """Посёлок проехали за полминуты, по-настоящему интернет появился в следующем: не было его всё это время."""
    assert _drive((0, 100), (300, 308), (500, 9000)) == [510]


def test_villages_one_after_another_are_told_not_more_than_once_in_ten_minutes():
    told = _drive((0, 100), (500, 620), (1000, 1120), (1500, 1620), (2100, 9000))
    assert told == [510, 1510, 2110]


def test_waits_for_a_free_moment_but_does_not_tell_old_news():
    assert _drive((0, 100), (1000, 9000), free=lambda now: now >= 1060) == [1060]
    assert not _drive((0, 100), (1000, 9000), free=lambda now: now >= 1000 + back.NEWS_S + 5)
