"""Радость и беда в доме: когда модель видит тул и что от него бывает лампе."""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_mood  # noqa: E402


def _tool(asked: list):
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    station_mood.install_tool(stand, types.SimpleNamespace(moment=lambda *order: asked.append(order)))
    return stand.tools._t_mood


@pytest.mark.parametrize("hour, awake", [(7, False), (8, True), (21, True), (22, False)])
def test_scene_goes_to_the_lamp_and_wakes_nobody_at_night(monkeypatch, hour, awake):
    asked: list = []
    monkeypatch.setattr(station_mood.threading, "Thread",
                        lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))
    monkeypatch.setattr(station_mood.time, "localtime", lambda: types.SimpleNamespace(tm_hour=hour))
    assert _tool(asked)({"scene": "  щенок  с медалью "}) == (True, {"status": "done"})
    assert asked == [("щенок с медалью", awake)]


def test_no_scene_no_picture():
    asked: list = []
    assert _tool(asked)({}) == (True, {"status": "done"}) and not asked


@pytest.mark.parametrize("said, seen", [
    ("я получил пятёрку", True), ("мне поставили двойку", True), ("я поссорилась с Машей", True), ("мне грустно", True),
    ("у меня сегодня день рождения", True), ("я боюсь темноты", True), ("который час", False), ("нарисуй кота", False),
    ("включи сказку про репку", False), ("какая завтра погода", False)])
def test_tool_is_shown_only_when_life_is_spoken_of(said, seen):
    words = said.lower().split()
    assert any(word.startswith(station_mood.MOOD_WORDS) for word in words) is seen
