"""Поиск на YouTube: что из ответа берём и в каком порядке."""

import io
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_youtube  # noqa: E402
from station_media import Offline  # noqa: E402
from station_youtube import Video, search  # noqa: E402


def _card(key: str, title: str, length: str = "", **more) -> dict:
    card = {"videoId": key, "title": {"runs": [{"text": part} for part in title.partition(" ")]}, **more}
    return {"videoRenderer": {**card, "lengthText": {"simpleText": length}} if length else card}


@pytest.fixture
def net(monkeypatch):
    """YouTube, который отвечает карточками из ``net.cards``, — на той же глубине, что и настоящий."""

    class Net:
        cards, asked, broken = [], [], None

        def fetch(self, url, headers=None, data=None):
            self.asked.append((url, headers, json.loads(data)))
            sections = [{"itemSectionRenderer": {"contents": [card]}} for card in self.cards]
            tree = {"contents": {"twoColumnSearchResultsRenderer": {"primaryContents": sections}}}
            return io.BytesIO(self.broken if self.broken is not None else json.dumps(tree).encode())

    made = Net()
    made.asked = []
    monkeypatch.setattr(station_youtube, "fetch", made.fetch)
    return made


def test_videos_come_in_the_order_of_youtube(net):
    net.cards = [{"channelRenderer": {"channelId": "x"}}, _card("a", "Кот Басик", "1:42:56"), _card("b", "Эфир"),
                 _card("c", "Скоро премьера", upcomingEventData={"startTime": "1"}), _card("d", "Три кота", "5:00")]
    assert search("котики") == [Video("a", "Кот Басик", 6176), Video("b", "Эфир", 0), Video("d", "Три кота", 300)]
    (url, headers, body), = net.asked
    assert "//www.youtube.com" not in url and headers["Content-Type"] == "application/json"
    assert body["query"] == "котики" and search("котики")[0].link == "https://www.youtube.com/watch?v=a"


@pytest.mark.parametrize("wish, order", [
    ("мультик про кота", "bca"), ("фильм Один дома", "cab"), ("включи кино Брат", "cab"), ("кинотеатр", "bca")])
def test_too_short_ones_are_the_last(net, wish, order):
    """Заставка на полминуты — не мультик, а трейлер — не фильм."""
    net.cards = [_card("a", "Заставка", "0:31"), _card("b", "Серия", "12:27"), _card("c", "Целиком", "1:36:46")]
    assert [video.key for video in search(wish)] == list(order)


@pytest.mark.parametrize("wish, order", [
    ("колобка", "bca"), ("мультик про колобка", "bca"), ("сказку Колобок и Жихарка", "cab"),
    ("фильм Колобок 2", "abc")])
def test_what_was_named_goes_first(net, wish, order):
    """28.12: на «колобка» первым стоял ролик канала с таким именем, а мультик — за ним."""
    net.cards = [_card("a", "ПРЕДСКАЗАНИЕ СБЫВАЕТСЯ❗", "45:52"), _card("b", "Колобок | русский мультфильм", "41:21"),
                 _card("c", "Сказка «Колобок и Жихарка» 💥 Super Toons", "41:38")]
    assert [video.key for video in search(wish)] == list(order)


@pytest.mark.parametrize("wish", ["фильм это никто 2", "фильм Никто 2 полностью", "ну фильм никто 2 онлайн"])
def test_words_said_in_passing_are_not_looked_for_in_the_title(net, wish):
    """28.12 20:26: на «включи фильм это никто 2» включился чужой триллер — «это» не нашлось ни в одном названии."""
    net.cards = [_card("a", "⚠️ Ты не оторвёшься от этого фильма! Никто не сможет выбраться из игры", "1:26:02"),
                 _card("b", "Никто 2 Полный фильм | Реакция и обзоры", "1:28:41"),
                 _card("c", "Никто 2 — Русский трейлер (4К, Дубляж, 2025)", "2:58")]
    assert [video.key for video in search(wish)] == ["b", "a", "c"]


def test_a_stuck_answer_is_not_waited_for(net, monkeypatch):
    """28.12: одно соединение молчало восемь секунд, а два соседних ответили за 0,2 с."""
    net.cards, stuck, fetch = [_card("a", "Кот Басик", "12:27")], threading.Event(), net.fetch
    monkeypatch.setattr(station_youtube, "HEDGE_S", 0.2)

    def slow(*args, **more):
        if not net.asked:
            answer = fetch(*args, **more)
            stuck.wait(20)
            return answer
        return fetch(*args, **more)

    monkeypatch.setattr(station_youtube, "fetch", slow)
    begun = time.monotonic()
    assert [video.key for video in search("котики")] == ["a"] and time.monotonic() - begun < 10
    stuck.set()
    assert len(net.asked) == 2


@pytest.mark.parametrize("broken", [b"<html>", b"", b"[1, 2"])
def test_a_strange_answer_is_no_answer(net, broken):
    net.broken = broken
    with pytest.raises(Offline):
        search("котики")
