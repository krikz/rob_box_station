"""Радость и беда в доме: когда модель видит тул и что от него бывает лампе и рамке."""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_mood  # noqa: E402


@pytest.fixture(autouse=True)
def _at_once(monkeypatch):
    """Свой поток каждого экрана — здесь по очереди."""
    monkeypatch.setattr(station_mood.threading, "Thread",
                        lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))


def _tool(asked: list, lamp=True, frame=True):
    def screen(name, known):
        return types.SimpleNamespace(known=lambda: known, moment=lambda *order: asked.append((name, *order)))

    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    station_mood.install_tool(stand, None if lamp is None else screen("лампа", lamp), screen("рамка", frame))
    return stand.tools._t_mood


@pytest.mark.parametrize("hour, awake", [(7, False), (8, True), (21, True), (22, False)])
def test_every_screen_plays_along_and_wakes_nobody_at_night(monkeypatch, hour, awake):
    asked: list = []
    monkeypatch.setattr(station_mood.time, "localtime", lambda: types.SimpleNamespace(tm_hour=hour))
    assert _tool(asked)({"feeling": "joy", "scene": "  щенок  с медалью "}) == (True, {"status": "done"})
    assert asked == [("лампа", "щенок с медалью", awake), ("рамка", "joy", awake)]


def test_no_scene_no_picture_and_no_guess_what_it_was():
    asked: list = []
    tool = _tool(asked)
    assert tool({}) == (True, {"status": "done"}) and not asked
    tool({"feeling": "праздник", "scene": "щенок"})
    assert [screen for screen, *_ in asked] == ["лампа"]


@pytest.mark.parametrize("lamp", [None, False])
def test_home_with_a_frame_only(lamp):
    asked: list = []
    _tool(asked, lamp=lamp)({"feeling": "trouble", "scene": "лисёнок греется у костра"})
    assert [(screen, what) for screen, what, _ in asked] == [("рамка", "trouble")]


def test_screens_not_in_this_home_are_left_alone():
    asked: list = []
    _tool(asked, frame=False)({"feeling": "joy", "scene": "щенок"})
    assert [screen for screen, *_ in asked] == ["лампа"]


@pytest.mark.parametrize("said, seen", [
    ("я получил пятёрку", True), ("мне поставили двойку", True), ("я поссорилась с Машей", True), ("мне грустно", True),
    ("у меня сегодня день рождения", True), ("я боюсь темноты", True), ("который час", False), ("нарисуй кота", False),
    ("включи сказку про репку", False), ("какая завтра погода", False)])
def test_tool_is_shown_only_when_life_is_spoken_of(said, seen):
    words = said.lower().split()
    assert any(word.startswith(station_mood.MOOD_WORDS) for word in words) is seen
