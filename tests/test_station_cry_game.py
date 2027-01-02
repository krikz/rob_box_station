"""«Угадай, кто кричит»: голос зверя подаёт колонка, имя говорят, судит код."""
import asyncio
import random
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_chimera  # noqa: E402
import station_cry_game as cg  # noqa: E402
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402
import station_phrases as sp  # noqa: E402
import station_picture_game as pg  # noqa: E402
import station_zoo  # noqa: E402
from station_offline import sentences  # noqa: E402

BOOK, CRIES = ROOT / "assets" / "cries.txt", station_chimera.load_cries(ROOT)
ALL = {one.name: one for one in pg.pictures(BOOK)}


class _Luck(random.Random):
    """Звери по списку имён; кончился — любой."""

    def __init__(self, names) -> None:
        super().__init__(0)
        self.names = list(names)

    def choice(self, items):
        if not isinstance(items[0], pg.Picture):
            return super().choice(items)
        name = self.names.pop(0) if self.names else ""
        return next((one for one in items if one.name == name), None) or super().choice(items)


def _game(*names):
    games = sg.Games(lambda line: None, clock=lambda: 0.0, luck=_Luck(names), calls=BOOK, cries=CRIES,
                     zoo=station_zoo.Zoo(ROOT, print, lambda text: "", lambda text: ""))
    games.say = lambda text: games.answered(text) or games.asked(text)
    return games


def _whose(reply) -> str:
    """Чей крик прозвучит."""
    return reply.plays.__self__.creature


@pytest.mark.parametrize("text", [
    "угадай, кто кричит", "угадай, чей голос", "угадай, чей это голос", "угадай зверя по голосу", "угадай животное по звуку",
    "поиграем в голоса зверей", "загадай голос", "давай играть в угадай кто кричит", "угадай, кто это рычит", "угадай голос животного"])
def test_game_is_asked_for(text):
    reply = _game("волк").say(text)
    assert _whose(reply) == "волк" and reply.asks and reply.then == "Кто это?" and "волк" not in reply.say


@pytest.mark.parametrize("text", [
    "угадай животное", "загадай животное", "угадай мелодию", "изобрази волка", "как кричит сова", "чей это голос",
    "поменяй голос", "говори голосом Весельчак", "кто это кричит", "загадай загадку про голос"])
def test_other_requests_do_not_start_it(text):
    assert not cg.asked(text)


@pytest.mark.parametrize("answer", ["Волк!", "это волк", "наверное, волчица", "там волчонок"])
def test_right_answer_is_shown_and_the_next_one_cries(answer):
    games = _game("волк", "сова")
    games.say("угадай кто кричит")
    reply = games.say(answer)
    assert "Это волк!" in reply.say and _whose(reply) == "сова" and reply.show == "figure волк" and games.asking()


def test_nearly_right_is_told_so():
    games = _game("утка")
    games.say("угадай кто кричит")
    assert games.say("какая-то птица").say in pg._NEARLY and "Это утка!" in games.say("утка").say


def test_wrong_one_is_heard_again():
    """Промах — и тот же зверь кричит ещё раз, а умеет он по-разному — иначе."""
    games = _game("сова", "волк")
    first = games.say("угадай кто кричит")
    again = games.say("кошка")
    assert again.say in cg.WORDS.miss and _whose(again) == "сова" and again.plays.__self__.name != first.plays.__self__.name
    assert games.say("повтори").say == "Слушай снова." and not again.show
    said = [games.say(name).say for name in ("корова", "комар", "утка", "мышь")]
    assert "Это сова!" in said[-1] and "Это сова!" not in "".join(said[:-1])


def test_score_at_the_end():
    games = _game("волк", "сова", "комар")
    games.say("угадай кто кричит")
    games.say("волк")
    games.say("не знаю")
    reply = games.say("хватит")
    assert reply.say == "Это комар! Голосов было два, угадано — один." and not reply.plays and not games.asking()


def test_everybody_cries_once():
    games = _game()
    reply, heard = games.say("угадай кто кричит"), []
    while reply.plays:
        heard.append(_whose(reply))
        reply = games.say(heard[-1])
    assert sorted(heard) == sorted(ALL) and cg.WORDS.dry in reply.say and reply.show == "won"


@pytest.mark.parametrize("name", ALL)
def test_every_beast_has_its_cries_and_answers(name):
    beast = ALL[name]
    assert {*beast.cries} <= {cry.name for cry in CRIES if cry.creature == name} and beast.cries and beast.tip.endswith(".")
    for answer in (name, *beast.others):
        games = _game(name)
        games.say("угадай кто кричит")
        assert f"Это {name}!" in games.say(answer).say, answer
    for answer in beast.near:
        games = _game(name)
        games.say("угадай кто кричит")
        assert games.say(answer).say in pg._NEARLY, answer


def test_it_is_played_without_the_net():
    games = _game()
    lines = {*games.voices().values()}
    games.ready = lambda text: bool(text) and set(sentences(text)) <= lines
    reply, luck = games.say("угадай кто кричит"), random.Random(5)
    for _turn in range(60):
        assert games.ready(reply.say) or games.ready(reply.brief), reply
        if not reply.asks:
            break
        meaning, phrase = luck.choice([row for row in games.expects() if row[0] != "stop"])
        reply = games.answered(phrase)
        assert reply, (meaning, phrase)
    games.ready = lambda text: False
    assert games.say("угадай кто кричит").say in sg.PHRASES["not_learnt"] and not games.on()


def test_own_ear_knows_how_it_is_asked_for():
    asks = [phrase for do, phrase in sp.ROWS if do == "golosa"]
    assert asks and all(_game().asked(phrase).plays for phrase in asks)


def test_no_cries_no_game():
    games = sg.Games(lambda line: None, calls=BOOK, cries=())
    assert games.asked("угадай кто кричит") is None and not games.voices()


def test_words_then_the_cry_then_the_question():
    """И отгаданный — на лампе."""
    games, heard, shown = _game("волк", "сова"), [], []

    class Live:
        hushes, light = 0, types.SimpleNamespace(known=lambda: True, glimpse=lambda show, wake: shown.append(show))

        def __init__(self) -> None:
            self.games = games

        def earcon(self) -> None:
            pass

        def answer(self, asked, said) -> None:
            heard.append(said)

        speak = heard.append

        def sound(self, pcm, what) -> None:
            heard.append(len(pcm) > 10000)

        async def drain(self) -> None:
            await asyncio.sleep(0.05)

    asyncio.run(sh.play_move(Live(), "угадай кто кричит", games.say("угадай кто кричит")))
    asyncio.run(sh.play_move(Live(), "волк", games.say("волк")))
    assert heard[0] in cg.WORDS.begin and heard[1:3] == [True, "Кто это?"] and "Это волк!" in heard[3] and heard[4:] == [True, "Кто это?"]
    assert shown == ["figure волк"]
