"""Данетки: историю, подсказки и счёт держит код, модель отвечает на вопрос по готовой разгадке."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_book  # noqa: E402
import station_danetki as sd  # noqa: E402
import station_games as sg  # noqa: E402
from station_offline import PHRASES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STORY = """@ дождь
Семья шла под одним зонтиком,
и никто не промок. Почему?
= Дождя не было.
! дождя не было
? Дело не в зонтике.
? Посмотрите на небо."""
OTHER = STORY.replace("Семья шла", "Слон шёл")


class _First(random.Random):
    def choice(self, items):
        return items[0]


@pytest.fixture
def table(tmp_path, monkeypatch):
    """Игра, где судья отвечает по списку; спросили не то, что ждали, — видно в ``asked``."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/danetki.txt").write_text(f"{STORY}\n\n{OTHER}\n", encoding="utf-8")
    monkeypatch.setattr(station_book.random, "choice", lambda items: items[0])

    def play(**answers):
        answers = {question.replace("_", " "): told for question, told in answers.items()}
        asked = []

        def judge(case, before, question):
            asked.append((question, len(before)))
            return answers.get(question, sd.OFF)

        games = sg.Games(lambda line: None, luck=_First(), judge=judge,
                         danetki=station_book.Book(tmp_path, "danetki", lambda line: None))

        def say(text, called=False):
            reply = games.answered(text, called) or games.asked(text)
            return reply.later() if reply and reply.later else reply

        games.say, games.heard = say, asked
        return games

    return play


@pytest.mark.parametrize("text", ["загадай данетку", "Давай играть в данетки!", "расскажи нам ещё одну данетку",
                                  "загадай да нетку", "давай сыграем в данетки", "данетки"])
def test_it_is_asked_for(table, text):
    reply = table().say(text)
    assert reply.say == ("Слушайте. Семья шла под одним зонтиком, и никто не промок. Почему? Спрашивайте, а я отвечу: да, нет "
                         "или неважно.")
    assert reply.asks


@pytest.mark.parametrize("text", ["да нет", "нет", "расскажи анекдот", "загадай загадку", "что такое данетка"])
def test_it_is_not_asked_for(text):
    assert not sd.asked(text)


def test_questions_are_answered_till_the_truth(table):
    games = table(они_бежали="неважно", был_дождь="нет", светило_солнце="да", дождя_не_было="верно")
    games.say("загадай данетку")
    assert games.say("они бежали").say in PHRASES["game_off"] and games.patience() == sd.PATIENCE_S
    assert games.say("был дождь").say in PHRASES["game_no"]
    assert games.say("светило солнце").say in PHRASES["game_yes"]
    reply = games.say("дождя не было")
    assert reply == sg.Reply("Верно! Дождя не было. Вопросов — четыре. Ещё одну?", "won", asks=True)
    assert [before for _question, before in games.heard] == [0, 1, 2, 3], "судья помнит, о чём уже спросили"
    assert games.say("давай ещё").say == "Слушайте. Слон шёл под одним зонтиком, и никто не промок. Почему?"
    assert games.say("хватит").say == "А было так. Дождя не было. Разгадана одна данетка."


def test_who_and_why_are_not_questions_for_yes_and_no(table):
    games = table()
    games.say("загадай данетку")
    for open_one in ("кто они?", "а почему они не промокли", "где это было"):
        assert "«да» или «нет»" in games.say(open_one).say
    assert not games.heard
    assert games.say("кто-нибудь держал над ними крышу?").say and games.say("что-то было над ними?").say
    assert len(games.heard) == 2


def test_players_talk_to_each_other(table):
    games = table(слушай_а_может_поедим="мимо")
    games.say("загадай данетку")
    reply = games.say("слушай а может поедим")
    assert reply.say == "" and reply.asks


def test_hints_story_again_and_giving_up(table):
    games = table()
    games.say("загадай данетку")
    assert games.say("подскажи").say == "Дело не в зонтике."
    assert games.say("ещё подсказку").say == "Посмотрите на небо."
    assert "сдаёмся" in games.say("подскажи", True).say
    assert games.say("повтори историю").say.startswith("Семья шла")
    assert games.say("сдаёмся").say == "Рассказываю. Дождя не было. Ещё одну?"
    assert games.say("нет, хватит") == sg.Reply("Хорошо, в другой раз.")
    assert games.say("был дождь") is None and not games.patience()


def test_enough_in_the_middle(table):
    games = table()
    games.say("загадай данетку")
    assert games.say("хватит").say == "А было так. Дождя не было."


def test_no_is_an_answer_to_nobody(table):
    """«Нет» само по себе игроки говорят друг другу: играть дальше."""
    games = table(нет="мимо")
    games.say("загадай данетку")
    assert games.say("нет").say == "" and games.patience()


def test_the_judge_did_not_answer(table):
    games = table(был_дождь="")
    games.say("загадай данетку")
    assert games.say("был дождь").say == "Связь подвела. Повторите вопрос."
    assert games.say("включи музыку") is None and games.say("какая погода", True) is None


def test_every_case_is_whole():
    cases = [sd.case_of(entry.text) for entry in station_book.load(ROOT / "assets/danetki.txt")]
    assert len(cases) > 20 and len({case.story for case in cases}) == len(cases)
    for case in cases:
        assert len(case.story) < 260 and len(case.hints) == 2 and len(case.point) < 60, case
        assert case.truth.endswith(".") and not case.point.endswith(".") and not any(mark in case.story for mark in "=!")


@pytest.mark.parametrize("answer, told", [("да", "да"), ("Верно.", "верно"), ("нет, не так", "нет"), ("не знаю", ""), ("", ""),
                                          (OSError("связь"), "")])
def test_the_judge_sees_the_truth(monkeypatch, answer, told):
    def think(question):
        assert "Разгадка: Дождя не было." in question and "Суть: дождя не было." in question
        assert "— был ветер — неважно" in question and question.endswith("Игрок говорит: «был дождь»")
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(sd.station_deepseek, "asker", lambda *_args, **_given: think)
    case = sd.case_of(STORY.split("\n", 1)[1])
    assert sd.judge()(case, [("был ветер", "неважно")], "был дождь") == told
    monkeypatch.setattr(sd.station_deepseek, "asker", lambda *_args, **_given: None)
    assert sd.judge()(case, [], "был дождь") == ""
