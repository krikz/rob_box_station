"""Фигурки от руки: ``tools/lamp_drawn.txt`` поправили — и набор колонки собран заново."""

import importlib
import importlib.util
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def tool(monkeypatch):
    """Сборщик набора. Картинок он здесь не читает: чем их читают, может и не стоять."""
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    for name in ("numpy", "PIL", "resvg_py"):
        if name not in sys.modules and importlib.util.find_spec(name) is None:
            monkeypatch.setitem(sys.modules, name, mock.MagicMock())
    for name in ("lamp_figures", "lamp_own", "lamp_pixels"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    return importlib.import_module("lamp_figures")


def test_book_holds_what_is_drawn_by_hand(tool):
    lines = (ROOT / "assets/lamp/figures.txt").read_text(encoding="utf-8").splitlines()
    assert tool.redrawn(lines) == lines, "собери набор: python tools/lamp_figures.py --own assets/lamp/figures.txt"


def test_new_figure_comes_first_and_the_old_one_is_redrawn(tool):
    whole = (ROOT / "assets/lamp/figures.txt").read_text(encoding="utf-8").splitlines()
    spoilt = ["|".join([*line.split("|")[:2], "ff0000", "A"]) if line.startswith("goat|") else line for line in whole
              if not line.startswith("nutcracker|")]
    assert sorted(tool.redrawn(spoilt)) == sorted(whole)
