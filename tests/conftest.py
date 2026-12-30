"""Общее для всех тестов."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_net  # noqa: E402


@pytest.fixture(autouse=True)
def pace(monkeypatch) -> "station_net.Pace":
    """Связь у каждого теста своя, поначалу быстрая: что фраза не прошла в одном, другому знать незачем."""
    fresh = station_net.Pace()
    monkeypatch.setattr(station_net, "PACE", fresh)
    return fresh
