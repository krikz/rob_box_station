"""Чья лента откроется первой: молчит одна — спрошены Apple и следующая передача (``station_feeds``)."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_feeds as feeds  # noqa: E402
from station_media import PODCAST, Gone, Item, Offline, Show  # noqa: E402

ONE, TWO = Show(PODCAST, "Первая", "https://one/feed", apple=1), Show(PODCAST, "Вторая", "https://two/feed")
THREE = Show(PODCAST, "Третья", "https://three/feed")


def _items(show: Show, count: int = 3, server: str = "") -> list:
    return [Item(f"{show.title} {number}", f"https://{server or show.title}/{number}.mp3", f"{show.title}{number}")
            for number in range(count)]


class _Catalogue:
    """``feeds`` и ``apple`` — передача → выпуски, ошибка или ``None``: молчит, пока тест не кончится."""

    def __init__(self) -> None:
        self.feeds, self.apple, self.asked, self.over = {}, {}, [], threading.Event()

    def _answer(self, told):
        if told is None:
            self.over.wait(10)
            raise Offline("молчит")
        if isinstance(told, Exception):
            raise told
        return told

    def items(self, show):
        self.asked.append(show.title)
        for item in self._answer(self.feeds.get(show)):
            if isinstance(item, Exception):
                raise item
            yield item

    def latest(self, show, most):
        self.asked.append(f"Apple {show.title} {most}")
        return self._answer(self.apple.get(show))[:most]


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setattr(feeds, "NEXT_S", 0.05)
    catalogue = _Catalogue()
    now = [1000.0]
    desk = feeds.Feeds(lambda line: None, catalogue, lambda: now[0] + time.monotonic())
    desk.catalogue, desk.now = catalogue, now
    yield desk
    catalogue.over.set()


def test_the_best_one_is_enough(desk):
    desk.catalogue.feeds = {ONE: _items(ONE, 40), TWO: _items(TWO)}
    show, items = desk.first([ONE, TWO])
    assert show == ONE and len(items) == feeds.LOOK and desk.catalogue.asked == ["Первая"]


def test_silent_feed_is_replaced_by_apple(desk):
    """30.12 в машине: лента молчала пятнадцать секунд, а Apple, у которого её и нашли, отвечал сразу."""
    desk.catalogue.feeds, desk.catalogue.apple = {TWO: _items(TWO)}, {ONE: _items(ONE)}
    assert desk.first([ONE, TWO]) == (ONE, _items(ONE))
    assert desk.catalogue.asked == ["Первая", f"Apple Первая {feeds.LOOK}"] and desk.mute("https://one/2.mp3")
    assert desk.first([ONE, TWO])[0] == ONE and desk.catalogue.asked[2:] == [f"Apple Первая {feeds.LOOK}"]
    desk.now[0] += feeds.SILENT_S + 1  # прошёл час: может быть, уже и отвечает
    assert not desk.mute("https://one/feed")


def test_next_show_when_nobody_tells_about_the_first(desk):
    desk.catalogue.feeds = {THREE: _items(THREE)}
    assert desk.first([TWO, THREE])[0] == THREE
    assert desk.first([TWO, THREE])[0] == THREE and desk.catalogue.asked[2:] == ["Третья"]  # молчавшая — в конце


def test_refusal_is_not_silence(desk):
    """«403» от anchor.fm: следующего спрашиваем сразу, а сервер немым не считаем."""
    desk.catalogue.feeds = {TWO: Gone("403 two"), THREE: _items(THREE)}
    began = time.monotonic()
    assert desk.first([TWO, THREE])[0] == THREE and not desk.mute(TWO.link)
    assert time.monotonic() - began < feeds.NEXT_S * 5


def test_sound_on_a_silent_server_is_the_last_choice(desk):
    """Выпуски у Apple есть, а звук лежит там же, где молчит лента."""
    there = _items(ONE, server="one")
    desk.catalogue.feeds, desk.catalogue.apple = {TWO: _items(TWO)}, {ONE: there}
    assert desk.first([ONE, TWO])[0] == TWO
    began = time.monotonic()
    assert desk.first([ONE]) == (ONE, there) and time.monotonic() - began < 1  # других нет — попробуем и этот


def test_others_already_asked_are_waited_for(desk):
    """Поле, 30.12: лента «Космоса» отказала, Apple рассказал о выпусках на том же сервере, а соседа уже спросили."""
    late = threading.Timer(0.2, desk.catalogue.over.set)
    desk.catalogue.feeds = {ONE: Offline("reset"), TWO: None}
    desk.catalogue.apple = {ONE: _items(ONE, server="one"), Show(PODCAST, "Вторая", "https://two/feed", apple=2): []}
    desk.catalogue._answer = lambda told, plain=desk.catalogue._answer: (
        _items(TWO) if told is None and desk.catalogue.over.wait(5) else plain(told))
    late.start()
    assert desk.first([ONE, TWO])[0] == TWO


def test_nothing_to_play_there(desk):
    desk.catalogue.feeds = {TWO: [], THREE: _items(THREE)}
    assert desk.first([TWO, THREE])[0] == THREE and desk.first([TWO]) == (TWO, [])


def test_nobody_answers(desk, monkeypatch):
    desk.catalogue.feeds = {TWO: Offline("two: timed out")}
    with pytest.raises(Offline, match="two: timed out"):
        desk.first([TWO])
    monkeypatch.setattr(feeds, "WITHIN_S", 0.2)
    began = time.monotonic()
    with pytest.raises(Offline, match="ленты молчат"):
        desk.first([TWO, THREE])
    assert time.monotonic() - began < 2


def test_what_came_before_the_break_is_enough(desk):
    desk.catalogue.feeds = {TWO: [*_items(TWO, 2), Offline("оборвалась")]}
    assert desk.first([TWO]) == (TWO, _items(TWO, 2))


def test_all_episodes_or_the_latest_ones(desk):
    desk.catalogue.feeds, desk.catalogue.apple = {TWO: _items(TWO, 300)}, {ONE: _items(ONE, 300)}
    assert len(desk.whole(TWO)) == 300 and len(desk.whole(ONE)) == feeds.MANY
