"""Шёпот: до утра, до «говори нормально» или один ответ."""

import datetime
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_whisper as sw  # noqa: E402


@pytest.mark.parametrize("text", [
    "говори шёпотом", "Говори, пожалуйста, шепотом", "шепчи", "отвечай мне шёпотом", "перейди на шёпот", "давай шёпотом",
    "можешь говорить шёпотом", "включи шёпот", "говори тихим шёпотом", "говори полушёпотом",
])
def test_whisper_every_answer(text):
    assert sw.asked(text) == "on"


@pytest.mark.parametrize("text", [
    "не шепчи", "хватит шептать", "выключи шёпот", "перестань говорить шёпотом", "говори не шёпотом", "говори вслух",
    "хватит шептать, говори вслух",
])
def test_aloud_again(text):
    assert sw.asked(text) == "off"


@pytest.mark.parametrize("text, asked", [
    ("Игорёк, расскажи сказку шёпотом", "Игорёк, расскажи сказку"),
    ("Игорёк, скажи шёпотом спокойной ночи", "Игорёк, скажи спокойной ночи"),
    ("Игорёк, прочитай, пожалуйста, шёпотом стих про ёжика", "Игорёк, прочитай, пожалуйста стих про ёжика"),
])
def test_one_answer_in_a_whisper(text, asked):
    """Слово «шёпотом» дальше не идёт: модель на него убавляла громкость."""
    assert sw.asked(text.removeprefix("Игорёк, ")) == "once" and sw.bare(text) == asked


@pytest.mark.parametrize("text", [
    "", "почему люди говорят шёпотом", "что такое шёпот", "спой шёпотом колыбельную", "расскажи, кто шепчет по ночам",
    "включи подкаст про шёпот", "прочитай вслух стих", "говори медленнее", "говори громче", "который час",
])
def test_other_requests_are_not_about_it(text):
    assert sw.asked(text) == ""


def test_whisper_lasts_until_the_morning(monkeypatch):
    evening = datetime.datetime(2026, 12, 27, 22, 30).timestamp()
    night = datetime.datetime(2026, 12, 28, 3, 0).timestamp()
    morning = datetime.datetime(2026, 12, 28, sw.MORNING_HOUR).timestamp()
    assert sw.morning(evening) == sw.morning(night) == morning
    assert sw.morning(morning) == morning + 24 * 3600
    monkeypatch.setenv(sw.SETTING, f"{morning:.0f}")
    for now, whispers in ((evening, True), (night, True), (morning, False)):
        monkeypatch.setattr(sw.time, "time", lambda now=now: now)
        assert sw.on() is whispers


@pytest.mark.parametrize("value", ["", "да", None])
def test_no_setting_no_whisper(monkeypatch, value):
    monkeypatch.delenv(sw.SETTING, raising=False)
    if value is not None:
        monkeypatch.setenv(sw.SETTING, value)
    assert sw.on() is False


def test_a_man_and_a_woman_whisper():
    assert sw.manner("female")["voice"] != sw.manner("male")["voice"] == sw.manner("неизвестно")["voice"]
    assert {sw.manner(gender)["emotion"] for gender in ("male", "female")} == {"whisper"}
