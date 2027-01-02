"""Игра в города: последняя буква, что уже было, подсказка, счёт — и чтобы другие просьбы ходом не считались."""
import collections
import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_cities as sc  # noqa: E402
import station_dice  # noqa: E402
import station_games as sg  # noqa: E402
import station_phrases as sp  # noqa: E402
from station_offline import sentences  # noqa: E402

CITIES = ROOT / "assets" / "cities.txt"
KNOWN, OTHERS = ([line for line in block.split("\n") if not line.startswith("#")]
                 for block in CITIES.read_text(encoding="utf-8").strip().split("\n\n"))


@pytest.fixture
def table():
    """Игра, в которой колонка начинает с Москвы, а дальше берёт первый подходящий город по списку."""
    games = sg.Games(lambda line: None, cities=CITIES)
    games._luck.choice = lambda names: "Москва" if "Москва" in names and len(names) > 100 else names[0]
    games.say = lambda text: games.answered(text) or games.asked(text)
    return games


# ------------------------------------------------------------------ список


def test_book_of_cities():
    assert len(KNOWN) > 480 and len(OTHERS) > 5000
    everybody = [sc._key(name) for name in [*KNOWN, *OTHERS]]
    assert len(set(everybody)) > len(everybody) - 40
    assert not [name for name in [*KNOWN, *OTHERS] if not re.fullmatch(r"[А-ЯЁ][А-ЯЁа-яё -]+", name)]
    starts = {sc._key(name)[0] for name in [*KNOWN, *OTHERS]}
    assert {sc.last_letter(name) for name in KNOWN} <= starts, "на любой её город есть чем ответить"


@pytest.mark.parametrize("name, letter", [("Казань", "н"), ("Москва", "а"), ("Чебоксары", "р"), ("Нижний", "и"),
                                          ("Орёл", "л"),
                                          ("Йошкар-Ола", "а"), ("Тверь", "р"), ("Мытищи", "и")])
def test_last_letter(name, letter):
    assert sc.last_letter(name) == letter


def test_every_letter_has_a_picture():
    for name in [*KNOWN, *OTHERS]:
        assert station_dice.picture(f"letter {sc.last_letter(name).upper()}"), name


# ------------------------------------------------------------------ просьба


@pytest.mark.parametrize("text", ["давай играть в города", "Поиграем в города?", "в города", "давай в города",
                                  "хочу сыграть в города", "сыграй со мной в города", "играем в города России"])
def test_what_is_a_request(text):
    assert sc.asked(text)


@pytest.mark.parametrize("text", ["какие города в Италии", "расскажи про города", "поехали в города", "играй", "города",
                                  ""])
def test_what_is_not(text):
    assert not sc.asked(text)


# ------------------------------------------------------------------ партия


def test_a_party_by_the_rules(table):
    reply = table.say("давай играть в города")
    assert reply.say.endswith("Москва. Тебе на «А».") and reply.show == "letter А" and table.asking()
    assert "Казань — на «К», а нужно на «А»." == table.say("Казань").say
    reply = table.say("наверное, это Анапа")
    mine = table._game._city
    assert mine in reply.say and mine[0] == "А" and reply.asks and mine != "Анапа"
    assert table.say("Анапа").say.startswith("Анапа уже был. Другой, на «")
    assert f"Мой город — {mine}. Тебе на «" in table.say("на какую букву?").say
    assert f"Мой город — {mine}. Тебе на «" in table.say("а какой город ты назвал?").say


@pytest.mark.parametrize("said, city", [("ростов на дону", "Ростов-на-Дону"), ("Нью-Йорк", "Нью-Йорк"), ("орел",
                                                                                                         "Орёл"),
                                        ("ханты мансийск", "Ханты-Мансийск"), ("екатеринбурк", "Екатеринбург"),
                                        ("мой город Сочи", "Сочи"), ("ну тогда Йошкар-Ола", "Йошкар-Ола")])
def test_city_is_heard(table, said, city):
    """Дефисы, «ё», лишние слова и одна ослышка."""
    table.say("давай играть в города")
    assert table._game._find(sc.words_of(said)) == city


def test_unknown_city_and_help(table):
    table.say("давай играть в города")
    assert table.say("Абракадабринск").say == "Такого города я не знаю. Другой, на «А»?"
    assert "Скажи «подскажи»" in table.say("Аааск").say
    told = table.say("подскажи").say
    start = re.search("«(.+)…»", told)[1]
    assert any(name.startswith(start) for name in KNOWN)


def test_giving_up_tells_a_city_and_the_score(table):
    table.say("давай играть в города")
    for _ in range(5):
        letter = table._game._letter
        mine = next(name for name in OTHERS if sc._starts(name, letter) and sc.last_letter(name) not in sc._HARD
                    and sc._key(name) not in table._game._used)
        assert table.say(mine).asks
    reply = table.say("сдаюсь")
    assert re.fullmatch(r"На «.» есть [\w -]+\. Хорошая игра! У тебя пять городов, у меня шесть\.", reply.say)
    assert reply.show == "won" and not reply.asks and table.answered("Анапа") is None


def test_does_not_know_is_helped_first(table):
    """«Не знаю» у ребёнка — не «сдаюсь»: сперва подсказать, а игру кончить, когда и это не помогло."""
    table.say("давай играть в города")
    assert table.say("не знаю").say.startswith("Есть такой: «") and table.say("Анапа").asks
    assert table.say("мы не знаем").say.startswith("Есть такой: «")
    assert table.say("всё равно не знаю").say.startswith("На «") and not table.on()


def test_enough_at_once(table):
    table.say("давай играть в города")
    assert table.say("хватит") == sg.Reply("Хорошо, в другой раз.", brief="Хорошо, в другой раз.")


def test_station_has_nothing_to_say(table, tmp_path):
    few = tmp_path / "cities.txt"
    few.write_text("# два\nМосква\n\nАнапа\n", encoding="utf-8")
    game = sc.Cities(few, sg.Reply, choose=lambda names: names[0])
    game.begin()
    reply = game.take(sg.Said("Анапа"))
    assert reply == sg.Reply("На «А» я больше ничего не знаю. Победа твоя! У тебя один город, у меня один.", "won",
                             brief="Больше ничего не знаю. Победа твоя!")
    assert game.over


@pytest.mark.parametrize("text", ["какая погода в Сочи", "погода в Анапе", "включи свет", "расскажи про Астрахань",
                                  "который час",
                                  "поставь таймер на пять минут"])
def test_other_requests_are_not_a_move(table, text):
    table.say("давай играть в города")
    assert table.answered(text) is None
    assert table.answered("Абракадабринск") is None, "говорили о другом — незнакомое слово уже не о городах"
    assert table.answered("Анапа").asks


# ------------------------------------------------------------------ без интернета


def _rare(letter: str) -> str:
    """Город не на слуху, которого в известных нет и под другим именем."""
    return next(name for name in OTHERS if name[0] == letter and sc._key(name) not in {*map(sc._key, KNOWN)})


def _told(reply, voiced: set) -> set:
    """Что прозвучит: сказанное целиком, если всё это озвучено, или короткое."""
    whole = set(sentences(reply.say))
    return whole if whole <= voiced else set(sentences(reply.brief))


@pytest.mark.parametrize("seed", range(4))
def test_the_game_needs_no_internet(seed):
    """Отвечают только тем, что узнаёт своё ухо, — и каждое слово колонки озвучено впрок. Озвучено не всё — называет то, что
    прозвучит."""
    luck, told = random.Random(seed), []
    games = sg.Games(told.append, clock=lambda: 0.0, luck=random.Random(seed), cities=CITIES)
    lines = [*games.towns().values()]
    voiced = {*lines[:len(lines) if seed % 2 else lines.index(sc.starter(CITIES)) + 1]}
    games.ready = lambda text: bool(text) and set(sentences(text)) <= voiced
    reply, moves, mine = games.asked("давай играть в города"), 0, set()
    while reply.asks and moves < 60:
        assert _told(reply, voiced) and _told(reply, voiced) <= voiced, reply
        mine.add(games._game._city)
        game, rows = games._game, games.expects()
        near = {phrase: meant for meant, phrase in rows if isinstance(meant, sp.Likely) and meant not in ("hint", "again", "stop")}
        assert all(sc._starts(name, game._letter) and game._find(phrase.split()) == name for phrase, name in near.items())
        others = [phrase for meant, phrase in rows if meant not in ("stop", "hint")]
        phrase = luck.choice([*near] if near and luck.random() < 0.8 else others)
        reply, moves = games.answered(phrase), moves + 1
        assert reply, phrase
    assert len(mine) > 10 and _told(reply, voiced) <= voiced


def test_what_the_ear_expects_is_understood_by_the_game(table):
    """Известный город на нужную букву ждут больше прочих; «Москву» назвали только что, «Казань» — не на ту букву."""
    table.say("давай играть в города")
    meant, rare, far = {phrase: meaning for meaning, phrase in table.expects()}, _rare("А"), _rare("К")
    assert isinstance(meant["анапа"], sp.Likely) and isinstance(meant["подскажи"], sp.Likely)
    assert not any(isinstance(meant[phrase], sp.Likely) for phrase in ("москва", "казань", sc._key(rare)))
    assert meant[sc._key(rare)] == rare and sc._key(far) not in meant  # редкий на другую букву скорее послышится, чем прозвучит
    assert {name for name, _phrase in table.late()} == {name for name in KNOWN if name[0] == "А" and len(name) > 4}
    assert all(table._game._find(phrase.split()) for meaning, phrase in table.expects() if meaning not in ("hint", "again", "stop"))
    for phrase, said in (("на какую букву", "Мой город"), ("подскажи", "Есть такой"), ("сдаюсь", "На «А» есть")):
        assert table.say(phrase).say.startswith(said)


def test_strange_city_is_named_a_stranger(table):
    table.say("давай играть в города")
    reply = table.unknown("Оруро")
    assert reply.brief == "Такого города я не знаю. Другой, на «А»?" and table.unknown(sp.Likely("Анапа")) is None


def test_wrong_letter_is_heard_back(table):
    """Ослышалась — пусть слышат, что именно: «Тарту. Нужен город на А»."""
    table.say("давай играть в города")
    table._game._ready = lambda text: text == "Тарту."
    assert table.say("Тарту").brief == "Тарту. Нужен город на «А»."
    assert table.say(_rare("К")).brief == "Нужен город на «А»."


def test_lines_begin_with_the_words_and_go_around_the_letters():
    """Уехали раньше, чем озвучено всё: сесть играть можно, когда есть слова и по нескольку городов на букву."""
    told = [*sc.lines(CITIES).values()]
    enough = told[:told.index(sc.starter(CITIES)) + 1]
    assert 600 < len(told) < 700 and len({*told}) == len(told) and len(enough) < 230
    assert all(key.startswith(sc.AHEAD) for key in sc.lines(CITIES))
    starts = collections.Counter(line[0] for line in enough[-sc.ENOUGH:])
    assert all(starts[letter] >= 4 for letter in "АБВГДЕЗИКЛМНОПРСТУФХЧШ"), starts
    assert {f"Тебе на «{letter}»." for letter in "АИКМНРСТ"} <= {*enough}


def test_menu_leads_to_the_cities(table):
    assert "города" in table.say("давай поиграем").say
    assert table.say("в города").show == "letter А"


def test_no_list_no_game(tmp_path):
    games = sg.Games(lambda line: None, cities=tmp_path / "cities.txt")
    assert games.asked("давай играть в города") is None
