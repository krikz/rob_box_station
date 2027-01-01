"""Сон: просят ли уснуть и до какого часа, будят ли, и что спящая слышит."""

import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_nap as sn  # noqa: E402

EVENING = datetime(2026, 12, 31, 19, 7)
MORNING = datetime(2027, 1, 1, 7)


@pytest.mark.parametrize("text", [
    "усни", "Засни, пожалуйста.", "спи", "ну всё, спи", "ложись спать", "иди спать", "тебе пора спать", "можешь поспать",
    "не слушай нас", "не подслушивай",
])
def test_sleeps_till_the_morning(text):
    """Просили 30.12 и 31.12: «Игорёк, усни»."""
    assert sn.asked(text, EVENING) == (MORNING, "")


@pytest.mark.parametrize("text, until, told", [
    ("усни до утра", MORNING, "в семь утра"), ("поспи на ночь", MORNING, "в семь утра"),
    ("помолчи до завтра", MORNING, "в семь утра"), ("спи до семи утра", MORNING, "в семь утра"),
    ("усни на час", datetime(2026, 12, 31, 20, 7), "через час"),
    ("поспи часок", datetime(2026, 12, 31, 20, 7), "через час"),
    ("помолчи полчаса", datetime(2026, 12, 31, 19, 37), "через полчаса"),
    ("усни минут на двадцать", datetime(2026, 12, 31, 19, 27), "через двадцать минут"),
    ("усни до девяти вечера", datetime(2026, 12, 31, 21), "в девять вечера"),
    ("усни до половины двенадцатого", datetime(2026, 12, 31, 23, 30), "в одиннадцать тридцать вечера"),
    ("спи до обеда", datetime(2027, 1, 1, 12), "в полдень"),
])
def test_sleeps_as_long_as_it_was_told(text, until, told):
    """Час назвали — ответит, каким его поняла: «Проснусь в семь утра»."""
    assert sn.asked(text, EVENING) == (until, told)


@pytest.mark.parametrize("text", [
    "", "пора спать", "дети, ложитесь спать", "усни, моя радость, усни", "спой колыбельную", "спокойной ночи", "не спи",
    "хватит спать", "сколько часов надо спать", "расскажи сказку и усни", "помолчи", "не слушай радио", "усни через час",
    "скажи детям, что пора спать", "до утра", "ты спишь",
])
def test_other_words_do_not_put_it_to_sleep(text):
    assert sn.asked(text, EVENING) is None


def test_neither_a_moment_nor_a_week():
    """В половине седьмого утра «усни» — не о получасе, а «на неделю» — всё равно не дольше суток."""
    dawn = datetime(2027, 1, 1, 6, 30)
    assert sn.asked("усни", dawn).until == datetime(2027, 1, 1, 8, 30)
    assert sn.asked("усни на неделю", EVENING) == (datetime(2027, 1, 1, 19, 7), "через сутки")


@pytest.mark.parametrize("text, first", [
    ("усни", ""), ("погаси свет и усни", "погаси свет"), ("включи шум дождя, а потом усни", "включи шум дождя"),
    ("расскажи сказку про ёжика и спи", "расскажи сказку про ёжика"), ("разбуди меня в семь и ложись спать", "разбуди меня в семь"),
    ("включи белый шум и сам усни", "включи белый шум"), ("расскажи анекдоты усни", "расскажи анекдоты"),
])
def test_what_to_do_before_it_falls_asleep(text, first):
    before, order = sn.parted(text, EVENING)
    assert before == first and order == (MORNING, "")


@pytest.mark.parametrize("text", ["скажи Маше: ложись и спи", "передай детям, чтобы шли в кровать и спи", "спой и станцуй",
                                  "расскажи, как усни и проснись", "включи радио и телевизор", "спой усни, моя радость, усни", ""])
def test_words_about_sleep_for_others_are_not_for_it(text):
    assert sn.parted(text, EVENING) == ("", None)


@pytest.mark.parametrize("text, more", [
    ("проснись", ""), ("Проснись!", ""), ("ну всё, проснись, пожалуйста", ""), ("просыпайся, соня", ""), ("подъём", ""),
    ("вставай", ""), ("пора вставать", ""), ("хватит спать", ""), ("не спи", ""),
    ("проснись и включи радио", "включи радио"), ("проснись, какая завтра погода?", "какая завтра погода"),
    ("Доброе утро", "Доброе утро"), ("С добрым утром, как дела", "С добрым утром, как дела"),
])
def test_what_wakes_it_and_what_else_was_asked(text, more):
    assert sn.roused(text) == more


@pytest.mark.parametrize("text", ["", "который час", "ты спишь", "когда ты проснёшься", "проснулся", "разбуди меня в семь",
                                  "включи радио", "спи"])
def test_other_words_do_not_wake_it(text):
    assert sn.roused(text) is None


def test_it_wakes_up_in_time_by_itself(monkeypatch):
    monkeypatch.setenv(sn.SETTING, f"{MORNING.timestamp():.0f}")
    for now, asleep in ((EVENING, True), (MORNING, False)):
        monkeypatch.setattr(sn.time, "time", lambda now=now: now.timestamp())
        assert sn.on() is asleep and sn.clock() == ("07:00" if asleep else "")


@pytest.mark.parametrize("value", ["", "да", None])
def test_no_setting_no_sleep(monkeypatch, value):
    monkeypatch.delenv(sn.SETTING, raising=False)
    if value is not None:
        monkeypatch.setenv(sn.SETTING, value)
    assert not sn.on() and sn.clock() == ""


def test_it_does_not_explain_itself_to_every_call(monkeypatch):
    monkeypatch.setattr(sn, "_EXPLAINED", [float("-inf")])
    assert [sn.explains(now) for now in (5.0, 10.0, sn.EXPLAIN_S, 5.0 + sn.EXPLAIN_S)] == [True, False, False, True]
    assert sn.lie_down(MORNING) == f"{MORNING.timestamp():.0f}" and sn.explains(700.0)  # уснула снова — и снова объяснит
