"""«Угадай флаг»: флаг на лампе, страна — голосом, судит код."""
import asyncio
import random
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_flag_game as fg  # noqa: E402
import station_flags  # noqa: E402
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402

BOOK = ROOT / "assets" / "lamp" / "flags.txt"
FLAGS = {flag.code: flag for flag in station_flags.flags(BOOK)}


class _Luck(random.Random):
    """Флаги по списку кодов; кончился — любой."""

    def __init__(self, codes) -> None:
        super().__init__(0)
        self.codes = list(codes)

    def choice(self, items):
        code = self.codes.pop(0) if self.codes else ""
        return next((flag for flag in items if flag.code == code), None) or super().choice(items)


def _game(*codes, lamp: bool = True):
    games = sg.Games(lambda line: None, luck=_Luck(codes), flags=BOOK, lamp=lambda: lamp,
                     pictures=ROOT / "assets" / "pictures.txt")
    games.say = lambda text: games.answered(text) or games.asked(text)
    return games


@pytest.mark.parametrize("text", [
    "угадай флаг", "давай играть во флаги", "играем в угадай флаг", "загадай мне флаг", "викторина про флаги",
    "хочу угадывать флаги", "угадай страну по флагу", "поиграем со мной во флаги мира"])
def test_game_is_asked_for(text):
    reply = _game("jp").say(text)
    assert reply.show == "flag jp" and reply.asks and "Япони" not in reply.say


@pytest.mark.parametrize("text", [
    "покажи флаг", "нарисуй флаг Японии", "покажи на лампе флаги", "какой флаг у Японии", "загадай число"])
def test_other_requests_do_not_start_it(text):
    assert not fg.asked(text)


@pytest.mark.parametrize("answer", ["Япония", "это Япония!", "наверное, флаг Японии", "японский"])
def test_right_answer_brings_the_next_flag(answer):
    games = _game("jp", "br")
    games.say("угадай флаг")
    reply = games.say(answer)
    assert "Япония!" in reply.say and reply.show == "flag br" and games.asking()


@pytest.mark.parametrize("answer", ["Америка", "США", "Соединённые Штаты", "американский"])
def test_country_is_known_by_any_of_its_names(answer):
    games = _game("us", "br")
    games.say("угадай флаг")
    assert games.say(answer).show == "flag br"


def test_wrong_country_is_named_and_hints_follow():
    games = _game("jp", "br")
    games.say("угадай флаг")
    first = games.say("Китай")
    assert "флаг Китая" in first.say and first.asks and not first.show
    assert "«Я»" in games.say("Корея").say
    third = games.say("не знаю, Вьетнам")  # третий промах — ответ
    assert "Это Япония!" in third.say and third.show == "flag br"


def test_hints_go_from_the_letter_to_the_answer():
    games = _game("jp")
    games.say("угадай флаг")
    assert [games.say("подскажи").say for _ in range(3)] == [
        "Начинается на букву «Я».", "Начало такое: «Япо…»", "Могу сказать: скажи «сдаюсь»."]


@pytest.mark.parametrize("text", ["сдаюсь", "не знаю", "дальше", "следующий"])
def test_giving_up_tells_the_country(text):
    games = _game("jp", "br")
    games.say("угадай флаг")
    reply = games.say(text)
    assert "Это Япония!" in reply.say and reply.show == "flag br"


def test_flag_can_be_shown_again():
    games = _game("jp")
    games.say("угадай флаг")
    assert games.say("покажи ещё раз").show == "flag jp"
    assert games.answered("включи музыку") is None and games.answered("покажи музыку") is None
    assert games.answered("покажи снова").show == "flag jp"


def test_score_at_the_end():
    games = _game("jp", "br", "ru", "fr")
    games.say("угадай флаг")
    for country in ("Япония", "Бразилия"):
        games.say(country)
    games.say("не знаю")
    reply = games.say("всё, хватит")  # последний, на который не отвечали, не в счёт
    assert reply == sg.Reply("Это Франция. Флагов было три, угадано — два.", "won") and not games.asking()
    assert games.answered("Франция") is None


def test_stop_at_once_is_not_a_defeat():
    games = _game("jp")
    games.say("угадай флаг")
    assert games.say("хватит").say == "Это Япония. Хорошо, хватит флагов."


@pytest.mark.parametrize("text", [
    "включи музыку", "какая столица у Японии", "расскажи сказку", "поставь таймер на пять минут", "нет", ""])
def test_other_talk_is_not_an_answer(text):
    games = _game("jp", "br")
    games.say("угадай флаг")
    assert games.answered(text) is None
    assert games.answered("Япония").show == "flag br"


def test_flags_do_not_repeat_and_come_to_an_end():
    games = _game()
    reply, seen = games.say("угадай флаг"), []
    while reply.show.startswith("flag "):
        seen.append(reply.show.removeprefix("flag "))
        reply = games.say(FLAGS[seen[-1]].country)
    assert len(seen) == len(set(seen)) == fg.KNOWN and set(seen) == set(list(FLAGS)[:fg.KNOWN])
    assert set(seen[:3]) <= set(list(FLAGS)[:16]) and "Флаги кончились" in reply.say and reply.show == "won"


@pytest.mark.parametrize("code", list(FLAGS)[:fg.KNOWN])
def test_every_known_flag_can_be_answered(code):
    games = _game(code)
    games.asked("угадай флаг")
    game = games._game
    game._shown = [FLAGS[code]]
    game._all = [FLAGS[code], *game._all]
    assert FLAGS[code].country in games.say(FLAGS[code].country).say


def test_menu_offers_flags_only_with_a_lamp():
    assert "флаг" in _game("jp").say("давай поиграем").say and "флаг" not in _game(lamp=False).say("давай поиграем").say


@pytest.mark.parametrize("text", ["во флаги", "угадай флаг", "показать флаг", "давай флаги", "флаг"])
def test_flags_are_chosen_from_the_menu(text):
    games = _game("jp")
    games.say("во что поиграем")
    assert games.say(text).show == "flag jp"


def test_flag_of_a_country_is_not_a_choice():
    """После «во что?» попросили флаг Бразилии: это к лампе, а не в игру."""
    games = _game("jp")
    games.say("во что поиграем")
    assert games.say("а флаг Бразилии можешь?") is None


# ------------------------------------------------------------------ лампа


class _Live:
    """Динамик и лампа для одного хода."""

    def __init__(self, games, near) -> None:
        self.games, self.said, self.shown = games, [], []
        self.light = near is not None and types.SimpleNamespace(
            near=lambda: near, known=lambda: True, glimpse=lambda show, wake: self.shown.append((show, wake)))

    def earcon(self) -> None:
        pass

    def answer(self, asked, said) -> None:
        self.said.append(said)

    async def drain(self) -> None:
        pass


@pytest.mark.parametrize("near", [False, None])
def test_no_lamp_no_flags(near):
    """Лампу выключили или её нет вовсе: спрашивать о флаге, которого не видно, нельзя."""
    games = _game("jp")
    live = _Live(games, near)
    assert asyncio.run(sh.play_move(live, "угадай флаг", games.asked("угадай флаг")))
    assert live.said[0] in sh.NO_FLAGS and not live.shown and not games.asking() and games.answered("Япония") is None


def test_flag_is_shown_even_when_the_lamp_was_off_for_the_night(monkeypatch):
    monkeypatch.setattr(sh.station_mood, "awake", lambda: False)
    games = _game("jp")
    live = _Live(games, True)
    asyncio.run(sh.play_move(live, "угадай флаг", games.asked("угадай флаг")))
    for _ in range(100):
        if live.shown:
            break
        asyncio.run(asyncio.sleep(0.01))
    assert live.shown == [("flag jp", True)] and live.said[0] in fg._BEGIN
