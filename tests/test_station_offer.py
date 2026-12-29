"""Предложила сама — «поискать на телевизоре?» — и поняла «давай»."""
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
from station_offer import FRESH_S, Offer  # noqa: E402

WISH = "включи на телевизоре аудиокнига Война и мир"


@pytest.fixture
def offer():
    now = [100.0]
    made = Offer(clock=lambda: now[0])
    made.wait = lambda seconds: now.__setitem__(0, now[0] + seconds)
    return made


@pytest.mark.parametrize("said", ["да", "давай", "Да, поищи", "ну давай", "хорошо", "включи на телевизоре", "можно",
                                  "а целиком?"])
def test_question_is_answered_in_a_word(offer, said):
    offer.make(WISH, asks=True)
    assert offer.asking() and not offer.asking()  # ждём ответа без имени — один раз
    assert offer.taken(said) == WISH
    assert offer.taken(said) == ""  # согласие одно


@pytest.mark.parametrize("said, taken", [("да", True), ("давай целиком", True), ("включай", True), ("ладно", False),
                                         ("хорошо", False)])
def test_what_was_only_mentioned_is_taken_by_a_clear_yes(offer, said, taken):
    """После «целиком могу на телевизоре» «ладно» — не просьба его включить."""
    offer.make(WISH)
    assert not offer.asking()
    assert bool(offer.taken(said)) == taken


@pytest.mark.parametrize("said", ["нет", "не надо", "включи радио", "да, поставь будильник на семь", ""])
def test_other_words_are_not_a_yes(offer, said):
    offer.make(WISH, asks=True)
    assert offer.taken(said) == ""


def test_after_other_talk_a_bare_yes_is_about_something_else(offer):
    offer.make(WISH, asks=True)
    assert offer.taken("а кто её написал") == ""
    assert offer.taken("да") == ""  # это — на вопрос модели
    assert offer.taken("давай на телевизоре") == WISH


def test_old_offer_is_forgotten(offer):
    offer.make(WISH, asks=True)
    offer.wait(FRESH_S + 1)
    assert offer.taken("давай") == ""


def test_host_says_the_whole_request_for_the_person(offer):
    live = types.SimpleNamespace(offer=offer)
    offer.make(WISH, asks=True)
    assert sh.agreed(live, "давай") == "давай"  # не колонке: имени нет
    assert sh.agreed(live, "Игорёк, давай") == f"{sh.WAKE_WORDS[0]}, {WISH}"
    assert sh.agreed(live, "Игорёк, давай") == "Игорёк, давай"
    assert sh.agreed(types.SimpleNamespace(), "Игорёк, да") == "Игорёк, да"
