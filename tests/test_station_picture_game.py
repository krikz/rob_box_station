"""«Угадай картинку»: рисунок на лампе открывается по клеткам, что на нём — говорят голосом, судит код."""
import asyncio
import random
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402
import station_lamp_ask  # noqa: E402
import station_light  # noqa: E402
import station_lux as lux  # noqa: E402
import station_picture_game as pg  # noqa: E402

BOOK, FIGURES = ROOT / "assets" / "pictures.txt", ROOT / "assets" / "lamp" / "figures.txt"
ALL = {picture.name: picture for picture in pg.pictures(BOOK)}


class _Luck(random.Random):
    """Картинки по списку имён; кончился — любая."""

    def __init__(self, names) -> None:
        super().__init__(0)
        self.names = list(names)

    def choice(self, items):
        name = self.names.pop(0) if self.names else ""
        return next((one for one in items if getattr(one, "name", "") == name), None) or super().choice(items)


class _Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


def _game(*names, lamp: bool = True):
    clock = _Clock()
    games = sg.Games(lambda line: None, clock=clock, luck=_Luck(names), pictures=BOOK, lamp=lambda: lamp,
                     flags=ROOT / "assets" / "lamp" / "flags.txt")
    games.say = lambda text: games.answered(text) or games.asked(text)
    games.time = clock
    return games


def _started(*names):
    games = _game(*names)
    games.say("угадай картинку")
    games.time.now += pg.Pictures.quick_s
    return games


@pytest.mark.parametrize("text", [
    "угадай картинку", "давай угадывать картинки", "загадай картинку", "загадай нам картинку на лампе", "поиграем в картинки",
    "играем в угадай картинку", "угадай, что на картинке", "поиграем на лампе", "давай поиграем с лампой",
    "поставь на лампе игры", "поставь на лампе игру", "включи лампу про игры", "включи игру на лампе", "игры на лампе"])
def test_game_is_asked_for(text):
    """И «поставь на лампе игры» — ею: 2.01.2027 лампа вместо игры нарисовала геймпад."""
    reply = _game("слон").say(text)
    assert reply.show == "picture слон" and reply.asks and "слон" not in reply.say
    assert station_lamp_ask.asked(text) is None


@pytest.mark.parametrize("text", [
    "покажи картинку", "нарисуй картинку на лампе", "нарисуй на лампе игру в футбол", "включи лампу", "угадай флаг",
    "угадай мелодию", "что на картинке", "загадай загадку", "поиграем в города", "включи игру престолов"])
def test_other_requests_do_not_start_it(text):
    assert not pg.asked(text)


@pytest.mark.parametrize("answer", ["Слон!", "это слон", "наверное, это большой слон", "слонёнок", "там слоник сидит"])
def test_right_answer_shows_it_whole_and_brings_the_next(answer):
    games = _started("слон", "ракета")
    reply = games.say(answer)
    assert "Это слон!" in reply.say and reply.show == "picture ракета|слон" and games.asking()
    assert pg.WORDS.quick not in reply.say


def test_quick_answer_is_praised():
    games = _game("слон", "ракета")
    games.say("угадай картинку")
    assert pg.WORDS.quick in games.say("слон").say


@pytest.mark.parametrize("answer", ["птица", "это какая-то птица"])
def test_nearly_right_is_told_so(answer):
    games = _started("попугай", "ракета")
    reply = games.say(answer)
    assert reply.say in pg._NEARLY and reply.asks and not reply.show
    assert "Это попугай!" in games.say("попугай").say


def test_wrong_answers_end_with_the_right_one():
    games = _started("слон", "ракета")
    said = [games.say(answer) for answer in ("кошка", "дом", "диван", "нос", "солнце")]
    assert all(reply.say in pg.WORDS.miss and not reply.show and reply.asks for reply in said[:-1])
    assert "Это слон!" in said[-1].say and said[-1].show == "picture ракета|слон"


def test_hints_go_from_the_kind_to_the_answer():
    games = _started("слон")
    assert [games.say("подскажи").say for _ in range(3)] == [
        "Это животное.", "Начинается на букву «С».", "Могу сказать ответ: скажи «сдаюсь»."]


@pytest.mark.parametrize("text", ["сдаюсь", "не знаю", "дальше", "следующую", "давай следующую картинку", "покажи другую"])
def test_giving_up_tells_what_it_was(text):
    games = _started("слон", "ракета")
    reply = games.say(text)
    assert "Это слон!" in reply.say and reply.show == "picture ракета|слон"


def test_picture_is_shown_from_the_start_again():
    games = _started("слон")
    assert games.say("покажи ещё раз").show == "picture слон"
    assert games.answered("включи музыку") is None and games.answered("покажи музыку") is None


@pytest.mark.parametrize("text", [
    "нарисуй слона", "какая завтра погода в Москве", "расскажи сказку", "поставь таймер на пять минут", "нет", ""])
def test_other_talk_is_not_an_answer(text):
    """И после него ждут только верного ответа: за столом говорят и о своём."""
    games = _started("слон", "ракета")
    assert games.answered(text) is None and games.answered("кошка") is None
    assert games.answered("слон").show == "picture ракета|слон"


def test_lamp_in_a_phrase_is_not_the_bulb_in_the_picture():
    games = _started("лампочка", "ракета")
    assert "Это лампочка!" not in (games.answered("что там на лампе") or sg.Reply("")).say
    assert "Это лампочка!" in games.answered("это лампа").say


def test_score_at_the_end():
    games = _started("слон", "ракета", "дом", "якорь")
    for name in ("слон", "ракета"):
        games.say(name)
    games.say("не знаю")
    reply = games.say("всё, хватит")  # последняя, на которую не отвечали, не в счёт
    assert reply.say == "Это якорь! Картинок было три, угадано — две." and reply.show == "won" and not games.asking()
    assert games.answered("якорь") is None


def test_stop_at_once_shows_the_answer():
    reply = _started("слон").say("хватит")
    assert reply == sg.Reply("Это слон! Хорошо, хватит картинок.", "figure слон")


def test_pictures_do_not_repeat_and_come_to_an_end():
    games = _game()
    reply, seen = games.say("угадай картинку"), []
    while reply.show.startswith("picture "):
        seen.append(reply.show.removeprefix("picture ").partition("|")[0])
        reply = games.say(seen[-1])
    assert len(seen) == len(set(seen)) == len(ALL) and pg.WORDS.dry in reply.say and reply.show == "won"


@pytest.mark.parametrize("name", ALL)
def test_every_picture_is_drawn_and_answered(name):
    """У каждой есть рисунок, подсказка и ответы, а «почти» не совпадает ни с одним из них."""
    picture = ALL[name]
    assert lux.figure_called(FIGURES, name) and picture.tip.endswith(".")
    for answer in (name, *picture.others):
        assert f"Это {name}!" in _started(name).say(answer).say, answer
    for answer in picture.near:
        assert _started(name).say(answer).say in pg._NEARLY, answer


# ------------------------------------------------------------------ без интернета


def test_own_ear_knows_what_to_expect():
    expected = dict((phrase, meaning) for meaning, phrase in _started("попугай").expects())
    assert expected["попугайчик"] == sg.station_riddles.RIGHT and expected["птица"] == "near"
    assert expected["ежик"] == "ёж" and expected["не знаю"] == "give" and expected["стоп"] == "stop"


def test_only_what_is_voiced_is_played_without_the_net():
    """Слова ложатся по порядку: сначала игры, за ними — картинки. Хватает дюжины; дальше неё не заходим."""
    games = _game("якорь")
    lines = [*games.drawn().values()]
    there = set(lines[:lines.index([*ALL.values()][pg.ENOUGH - 1].told) + 1])
    games.ready = lambda text: bool(text) and all(
        one in there for one in re.findall(r"[^\s.!?][^.!?]*[.!?]+", text))
    reply, seen = games.say("угадай картинку"), []
    while reply.show.startswith("picture "):
        assert games.ready(reply.say) or reply.brief and games.ready(reply.brief), reply
        seen.append(reply.show.removeprefix("picture ").partition("|")[0])
        reply = games.say(seen[-1])
    assert seen and set(seen) == set([*ALL][:pg.ENOUGH])
    games.ready = lambda text: False
    assert games.say("угадай картинку").say in sg.PHRASES["not_learnt"] and not games.on()


def test_words_are_learnt_only_with_a_lamp():
    lines = [*_game().drawn().values()]
    assert not _game(lamp=False).drawn() and len(lines) == len(set(lines)) and {*pg.NO_LAMP} <= set(lines)
    assert lines[-1] == [*ALL.values()][-1].told


# ------------------------------------------------------------------ лампа


def _cells(source: str) -> list:
    """Клетки занавеса: где и когда открывается."""
    return [(int(x), int(y), float(opens)) for x, y, opens in re.findall(
        r"layer cell\d\d \{\n  use dot\n  scale = 4\n  x = (\d+) \+ k \* 16 - t \* 1\.5\n  y = (\d+)\n.*\n  alpha = clamp\(\(([\d.]+) - t",
        source)]


@pytest.mark.parametrize("told", [None, "ракета"])
def test_curtain_opens_cell_by_cell(told):
    slon, past = lux.figure_called(FIGURES, "слон"), told and lux.figure_called(FIGURES, told)
    source = lux.veiled(slon, past, random.Random(1))
    cells, began = _cells(source), lux.TOLD_S if told else 0.0
    assert {(x, y) for x, y, _ in cells} == {(4 * x, 4 * y) for x in range(4) for y in range(4)}
    times = [opens for _x, _y, opens in cells]
    assert times == sorted(set(times)) and times[0] == began + lux.SHUT_S and times[-1] < began + 40
    assert ("use big_rocket" in source) == bool(told) and source.count("use big_elephant") == 1
    assert source.count("{") == source.count("}") and source.count("layer ") < 64


def test_empty_cells_go_first():
    """Сначала видно, где ничего нет, а середина — последней: иначе гадать не над чем."""
    ladybug = lux.figure_called(FIGURES, "божья коровка")
    cells = _cells(lux.veiled(ladybug, luck=random.Random(2)))
    left, top = lux._still(ladybug.big)
    under = [sum(ladybug.big.rows[y + b - top - 1][x + a - left - 1] != "." for a in range(4) for b in range(4)
                 if 0 <= y + b - top - 1 < len(ladybug.big.rows) and 0 <= x + a - left - 1 < len(ladybug.big.rows[0]))
             for x, y, _ in cells]
    assert under[0] == 0 and [lit // 3 for lit in under] == sorted(lit // 3 for lit in under)


def test_menu_offers_pictures_only_with_a_lamp():
    assert "картинку" in _game("слон").say("давай поиграем").say
    assert "картинку" not in _game(lamp=False).say("давай поиграем").say


@pytest.mark.parametrize("text", ["в картинки", "картинку", "угадай картинку", "давай картинку на лампе"])
def test_pictures_are_chosen_from_the_menu(text):
    games = _game("слон")
    games.say("включи игры")
    assert games.say(text).show == "picture слон"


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
def test_no_lamp_no_pictures(near):
    games = _game("слон")
    live = _Live(games, near)
    assert asyncio.run(sh.play_move(live, "угадай картинку", games.asked("угадай картинку")))
    assert live.said[0] in pg.NO_LAMP and not live.shown and not games.asking() and games.answered("слон") is None


def test_picture_waits_on_the_lamp_while_they_think(monkeypatch):
    """Занавес открывается полминуты, да и подумать надо: прежняя картинка вернётся через минуту с лишним."""
    light, seen = station_light.Light.__new__(station_light.Light), []
    light._figures, light._flags = FIGURES, ROOT / "assets" / "lamp" / "flags.txt"
    monkeypatch.setattr(light, "_visitor", lambda what, wake, stage, seconds: seen.append((what, wake, stage, seconds)))
    monkeypatch.setattr(light, "_put_up", lambda job, picture: seen.append(picture))
    light.glimpse("picture слон|ракета", True)
    what, wake, stage, seconds = seen.pop()
    stage(None)
    assert (what, wake) == ("picture слон|ракета", True) and seconds > 60
    assert seen[0]["line"] == "На лампе — игра." and "use big_elephant" in seen[0]["source"] and "use big_rocket" in seen[0]["source"]
