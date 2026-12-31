"""«Найду — включу сам»: обещанное делается, когда даст связь (``station_promise``)."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_promise import SELDOM_S, SOON_S, Promise  # noqa: E402


class _Road:
    """Дорога: часы идут, когда спят. ``nets`` — когда есть связь, ``works`` — с какой секунды просьба выходит."""

    def __init__(self, works: float = 0.0, nets=lambda now: True, long: float = 3600.0) -> None:
        self.now, self.works, self.nets, self.tries, self.turn = 0.0, works, nets, [], threading.Event()
        self.turn.set()
        self.promise = Promise(self._attempt, lambda: self.nets(self.now), lambda: long, lambda: self.now, self._nap)

    def _nap(self, seconds: float) -> None:
        self.turn.wait(5)
        self.now += seconds
        time.sleep(0.001)

    def _attempt(self, order) -> bool:
        self.tries.append((order, self.now))
        return self.now >= self.works

    def over(self) -> bool:
        until = time.time() + 5
        while self.promise.order is not None and time.time() < until:
            time.sleep(0.002)
        return self.promise.order is None


def test_tries_until_it_works_and_less_and_less_often():
    road = _Road(works=100.0)
    road.promise.give("подкаст")
    assert road.over() and road.tries[-1][1] >= 100
    pauses = [later - sooner for (_, sooner), (_, later) in zip(road.tries, road.tries[1:])]
    assert road.tries[0][1] == SOON_S and pauses == sorted(pauses) and max(pauses) <= SELDOM_S


def test_does_not_bother_anyone_while_there_is_no_net():
    road = _Road(nets=lambda now: now >= 1200)
    road.promise.give("подкаст")
    assert road.over() and len(road.tries) == 1 and 1200 <= road.tries[0][1] < 1210


def test_does_not_keep_it_forever():
    road = _Road(nets=lambda now: False, long=300.0)
    road.promise.give("подкаст")
    assert road.over() and not road.tries and 300 <= road.now < 320 and not road.promise.drop()


@pytest.mark.parametrize("newer", ["", "радио"])
def test_dropped_or_replaced(newer):
    road = _Road(works=10**9)
    road.turn.clear()
    road.promise.give("подкаст")
    assert road.promise.drop() and not road.promise.drop()
    road.works = 0.0
    if newer:
        road.promise.give(newer)
    road.turn.set()
    assert road.over()
    time.sleep(0.02)
    assert [order for order, _ in road.tries] == [newer][:bool(newer)]
