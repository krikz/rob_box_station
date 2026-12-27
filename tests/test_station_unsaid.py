"""Недосказанное: что осталось от фразы, звали ли колонку и чем её просят продолжить."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_unsaid as unsaid  # noqa: E402

WAKE = ("игорёк", "игорек")
OWN = "Только не открывай, внучек, никому после полуночи. Никому."


@pytest.mark.parametrize("said, sure, clear", [
    ("продолжай", True, True), ("Ну, продолжай, пожалуйста!", True, True), ("рассказывай дальше", True, True),
    ("Досказывай сказку.", True, True), ("продолжить рассказывать", True, True), ("дальше", False, True),
    ("что было дальше?", False, True), ("а дальше", False, True), ("дальше по улице", False, False),
    ("продолжай в том же духе", False, False), ("расскажи сказку", False, False), ("", False, False)])
def test_words_that_ask_to_go_on(said, sure, clear):
    assert (unsaid.told_to_go_on(said, False), unsaid.told_to_go_on(said, True)) == (sure, clear)


@pytest.mark.parametrize("seconds, left", [
    (0.0, "Раз! Два, три… «Ёлочка, гори!» И она загорелась."), (0.8, "Два, три… «Ёлочка, гори!» И она загорелась."),
    (2.3, "И она загорелась."), (60.0, "И она загорелась.")])
def test_speaks_from_the_beginning_of_the_sentence(seconds, left):
    assert unsaid.left_of("Раз! Два, три… «Ёлочка, гори!» И она загорелась.", seconds) == left


def test_first_words_are_at_least_so_long():
    line = "Раз. Два. Три четыре пять. Вышел зайчик погулять."
    assert unsaid.split(line, 8) == ("Раз. Два.", "Три четыре пять. Вышел зайчик погулять.")
    assert unsaid.split(line, 500) == (line, "") and unsaid.split("", 8) == ("", "")


@pytest.mark.parametrize("text, ear, called", [
    ("Игорёк, тише", False, True), ("я игорек выключи выключи радио", True, True), ("Игорёк", True, True),
    ("чек выведи на лампу часы", True, True), ("Ігорьок", False, True), ("Кошелёк", True, True),
    ("выведи на лампу часы", True, True),  # имя расслышало только своё ухо
    ("", True, False), ("你看看。", True, False), ("кто его так себе представляет", False, False),
    ("никому после полуночи никому", True, False), ("угу", True, False)])
def test_who_was_really_called(text, ear, called):
    """27.12: за именем, которое колонке послышалось, шли иероглифы, тишина или разговор не с ней."""
    assert unsaid.really_called(text, ear, WAKE, OWN) is called


def test_what_was_cut_is_kept_for_ten_minutes():
    now = [0.0]
    kept = unsaid.Unsaid(lambda: now[0])
    assert not kept.fresh() and kept.take()[0] == []
    kept.keep([(OWN, "Б", ""), ("Сейчас нарисую.", None, "lamp_draw"), ("Кто там?", "А", "")], 5.0, True)
    assert kept.fresh() and kept.line == OWN
    assert kept.take() == ([("Никому.", "Б", ""), ("Кто там?", "А", "")], True) and not kept.fresh()
    kept.keep([(OWN, "Б", "")], 0.0, False)
    kept.keep([("Сейчас нарисую.", None, "lamp_draw")], 0.0, False)  # прервали служебное — сказка ещё ждёт
    now[0] = 599.0
    assert kept.fresh() and not kept.fresh(within=60.0)
    now[0] = 601.0
    assert not kept.fresh() and kept.take()[0] == []
    kept.keep([(OWN, "Б", "")], 0.0, False)
    kept.forget()
    assert not kept.fresh()
