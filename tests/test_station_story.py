"""Сказка, где ребёнок выбирает, что дальше: сцены и голоса держит код, придумывает модель."""
import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402
import station_story as story  # noqa: E402

VOICES = [("дядя", "male"), ("мальчик", "male"), ("тётя", "female")]


class _Writer:
    """Модель: на каждый вопрос — сцена, в которой видно, о чём спросили."""

    def __init__(self, *broken) -> None:
        self.asked, self.broken, self.lock = [], list(broken), threading.Lock()

    def __call__(self, question: str) -> str:
        with self.lock:
            self.asked.append(question)
            trouble = self.broken.pop(0) if self.broken else ""
        if isinstance(trouble, Exception):
            raise trouble
        number = question.rpartition("сцену ")[2].partition(" ")[0]
        chosen = question.rpartition("Ребёнок выбрал: ")[2].partition(".")[0] if "Ребёнок выбрал" in question else "начало"
        last = "последняя" in question
        return trouble or "Вот сцена: " + json.dumps({
            "picture": f"лиса, {chosen}", "heroes": [{"name": "Лиса Алина", "gender": "female"}, {"name": "Ёж", "gender": "male"}],
            "lines": [f"Сцена {number}, {chosen}.", "Лиса: Кто здесь?", "Ёж: Это я, ёж.", "Сурок: И я, сурок."],
            "question": "" if last else "Куда пойдёт Лиса: в пещеру или к реке?",
            "options": [] if last else ["в пещеру", "к реке"]}, ensure_ascii=False)


@pytest.fixture
def table():
    """Игры, где сказку пишет ``_Writer``; ``say`` — как у хоста: ход, потом новая сказка."""
    def play(*broken):
        writer, told = _Writer(*broken), []
        games = sg.Games(told.append, story=lambda topic, reply: story.Story(topic, reply, writer, lambda: VOICES,
                                                                            choose=lambda items: items[0]))
        games.say = lambda text: games.answered(text) or games.tale(text)
        games.writer = writer
        return games

    return play


def _lines(scene) -> list:
    return [line for line, _voice in scene.told]


@pytest.mark.parametrize("text, topic", [
    ("расскажи сказку с выбором", ""),
    ("Расскажи сказку, а я буду выбирать, что дальше", ""),
    ("расскажи сказку где я сам выбираю", ""),
    ("давай сказку, в которой мы решаем, куда идти", ""),
    ("интерактивную сказку про пиратов, пожалуйста", "пиратов"),
    ("расскажи сказку про маленького дракона, а я буду выбирать", "маленького дракона"),
    ("сказку с выбором про кота и мышку", "кота и мышку"),
    ("давай вместе сочиним сказку про ёжика", "ежика"),
    ("сочини со мной сказку", ""),
    ("давай поиграем в сказку", ""),
])
def test_such_a_tale_is_asked_for(text, topic):
    assert story.asked(text) == topic


@pytest.mark.parametrize("text", [
    "расскажи сказку", "расскажи сказку про дракона", "сказку на ночь", "я выбираю синий", "придумай сказку про кота",
    "расскажи сказку про мальчика, который сам выбирал друзей", "давай играть в города", "включи сказку Золушка", ""])
def test_other_tales_and_games_are_not_it(text):
    assert story.asked(text) is None


def test_child_leads_the_tale_to_its_end(table):
    """Путь называют словами, по счёту или свой. Сцена выбранного готова раньше, чем спросили."""
    games = table()
    first = games.say("расскажи сказку с выбором")
    assert first.asks and not first.scene and "Про кого" in first.say + "Про кого" and games.asking() and games.patience()
    scene = games.say("про лису").scene()
    assert _lines(scene) == ["Сцена 1, начало.", "Кто здесь?", "Это я, ёж.", "И я, сурок.",
                             "Куда пойдёт Лиса: в пещеру или к реке?"]
    assert [voice for _line, voice in scene.told] == ["", "тётя", "дядя", "мальчик", ""]  # сурка модель среди героев забыла
    assert scene.picture == "лиса, начало" and "Сказка про лису." in games.writer.asked[0]
    for number, (text, chosen) in enumerate((("пойдём в пещеру", "в пещеру"), ("2", "к реке"),
                                             ("а давай они полетят на луну", "а давай они полетят на луну"),
                                             ("не знаю, выбери ты", "в пещеру")), 2):
        reply = games.say(text)
        assert reply.asks == (number < story.SCENES)
        scene = reply.scene()
        assert _lines(scene)[0] == f"Сцена {number}, {chosen}." and scene.told[1][1] == "тётя"  # голос у героя один
    assert "сказке конец" in _lines(scene)[-1] and not scene.options and not games.patience()
    assert games.answered("в пещеру") is None and games.asked("ещё раз").say == first.say


def test_both_ways_are_written_while_the_scene_sounds(table):
    games = table()
    games.say("сказку с выбором про лису").scene()
    until = time.monotonic() + 5
    while len(games.writer.asked) < 3 and time.monotonic() < until:
        time.sleep(0.01)
    assert sorted(question.rpartition("выбрал: ")[2].split(".")[0] for question in games.writer.asked[1:]) == [
        "в пещеру", "к реке"]
    assert all("Сцена 1, начало." in question and "Уже говорили: Лиса Алина, Ёж, Сурок." in question
               for question in games.writer.asked[1:3])  # имя у героя одно — и голос один


@pytest.mark.parametrize("text", ["повтори", "повтори варианты", "угу", "ну давай"])
def test_question_is_said_again(table, text):
    games = table()
    games.say("сказку с выбором про лису").scene()
    assert games.say(text) == sg.Reply("Куда пойдёт Лиса: в пещеру или к реке?", asks=True)


@pytest.mark.parametrize("text", ["который час", "включи радио", "сделай потише", "нарисуй лису", "Thank you.",
                                  "расскажи анекдот", "мам а ты не видела где мои варежки я их вчера положил на батарею и нету"])
def test_other_requests_wait_for_no_tale(table, text):
    """О другом — значит, о другом; сказка ждёт, и «хватит» после этого — уже не о ней."""
    games = table()
    games.say("сказку с выбором про лису").scene()
    assert games.say(text) is None and games.answered("хватит") is None
    assert _lines(games.say("в пещеру").scene())[0] == "Сцена 2, в пещеру."


def test_deed_with_a_thing_from_the_tale_is_a_move(table):
    games = table()
    games.say("сказку с выбором про лису").scene()
    assert _lines(games.say("найди ежа").scene())[0] == "Сцена 2, найди ежа."


def test_enough(table):
    games = table()
    games.say("сказку с выбором про лису").scene()
    assert games.say("хватит").say == "Хорошо, доскажем в другой раз." and not games.patience()
    assert games.answered("в пещеру") is None


@pytest.mark.parametrize("text, topic", [("про храброго кота", "храброго кота"), ("давай про пиратов", "пиратов"),
                                         ("не знаю", story.TOPICS[0]), ("русалочка", "русалочка")])
def test_about_whom(table, text, topic):
    games = table()
    games.say("расскажи сказку с выбором")
    games.say(text).scene()
    assert games.writer.asked[0].startswith(f"Сказка про {topic}.")


def test_model_wrote_nonsense_or_kept_silent(table):
    """Не тот JSON — спрашиваем ещё раз; молчит — сказка ждёт на том же месте."""
    games = table("Жила-была лиса.")
    assert _lines(games.say("сказку с выбором про лису").scene())[0] == "Сцена 1, начало."
    games = table(TimeoutError("связь"))
    with pytest.raises(story.Lost):
        games.say("сказку с выбором про лису").scene()
    assert games.patience() and _lines(games.say("в пещеру").scene())[0] == "Сцена 1, в пещеру."


def test_way_that_was_not_written_ahead_is_asked_again(table):
    games = table()
    games.say("сказку с выбором про лису")
    games = table("", OSError("нет сети"), OSError("нет сети"))
    games.say("сказку с выбором про лису").scene()
    assert _lines(games.say("к реке").scene())[0] == "Сцена 2, к реке."


@pytest.mark.parametrize("line, heroes, told", [
    ("Лиса: Кто здесь?", {"Лиса Алина": "female"}, ("Кто здесь?", "тётя")),
    ("ЁЖ: Я!", {"Ёж": "male"}, ("Я!", "дядя")),
    ("Лиса увидела: стоит дом.", {"Лиса": "female"}, ("Лиса увидела: стоит дом.", "")),
    ("Вдруг: бах!", {}, ("Вдруг: бах!", "")),
    ("Было тихо.", {"Ёж": "male"}, ("Было тихо.", "")),
])
def test_whose_line(line, heroes, told):
    tale = story.Story("лису", sg.Reply, None, lambda: VOICES)
    assert tale._line(line, heroes) == told


def test_menu_offers_it(table):
    games = table()
    games.asked("давай поиграем")
    assert games.say("сказку").asks and games.patience()


def test_without_a_model_there_is_no_such_tale():
    games = sg.Games(lambda line: None)
    assert games.tale("расскажи сказку с выбором") is None


class _Live:
    """То, через что колонка рассказывает."""

    _ring = None

    def __init__(self, home: bool = True) -> None:
        self.said, self.shown, self.home = [], [], home
        self._stand = SimpleNamespace(told_at=0.0, ports=SimpleNamespace(
            beasts=lambda perf: {0: "волк"}, cry=lambda beast: self.said.append((f"({beast})", ""))))
        self.light = SimpleNamespace(known=lambda: True, moment=lambda what, wake: self.shown.append(what))

    def at_home(self) -> bool:
        return self.home

    def earcon(self) -> None:
        pass

    def speak(self, line: str) -> None:
        self.said.append((line, ""))

    def speak_as(self, line: str, voice: str) -> None:
        self.said.append((line, voice))

    def say_offline(self, key: str) -> None:
        self.said.append((key, ""))

    async def drain(self) -> None:
        for thread in threading.enumerate():
            if thread is not threading.current_thread() and thread.daemon:
                thread.join(0.2)


SCENE = story.Scene((("Воет волк.", ""), ("Кто там?", "тётя"), ("Куда?", "")), "лиса у пещеры", ("туда", "сюда"), 2)


@pytest.mark.parametrize("home", [True, False])
def test_scene_sounds_by_roles_and_the_lamp_shows_it(monkeypatch, home):
    kept, live = [], _Live(home)
    monkeypatch.setattr(sh, "remember_answer", lambda stand, asked, said: kept.append((asked, said)))
    assert asyncio.run(sh.play_move(live, "в пещеру", sg.Reply("", asks=True, scene=lambda: SCENE)))
    assert live.said == [("Воет волк.", ""), ("(волк)", ""), ("Кто там?", "тётя"), ("Куда?", "")]
    assert live.shown == ["лиса у пещеры"] * home and kept == [("в пещеру", "Воет волк. Кто там? Куда?")]
    assert live._stand.told_at > 0


def test_lost_scene_is_told_about(monkeypatch):
    live = _Live()

    def lost():
        raise story.Lost("TimeoutError")

    assert asyncio.run(sh.play_move(live, "в пещеру", sg.Reply("", asks=True, scene=lost)))
    assert live.said[0][0] in sh.NO_SCENE and not live.shown


def test_slow_scene_is_announced(monkeypatch):
    live = _Live()
    monkeypatch.setattr(sh, "SEARCH_S", 0.01)
    monkeypatch.setattr(sh, "remember_answer", lambda *_: None)

    def slow():
        time.sleep(0.2)
        return SCENE

    asyncio.run(sh.play_move(live, "к реке", sg.Reply("", asks=True, scene=slow)))
    assert live.said[0] == ("thinking", "")
