"""Игра в города: последняя буква, что уже было, подсказка, счёт — и чтобы другие просьбы ходом не считались."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_cities as sc  # noqa: E402
import station_dice  # noqa: E402
import station_games as sg  # noqa: E402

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
    reply = table.say("не знаю")
    assert re.fullmatch(r"На «.» есть [\w -]+\. Хорошая игра! У тебя пять городов, у меня шесть\.", reply.say)
    assert reply.show == "won" and not reply.asks and table.answered("Анапа") is None


def test_enough_at_once(table):
    table.say("давай играть в города")
    assert table.say("хватит") == sg.Reply("Хорошо, в другой раз.")


def test_station_has_nothing_to_say(table, tmp_path):
    few = tmp_path / "cities.txt"
    few.write_text("# два\nМосква\n\nАнапа\n", encoding="utf-8")
    game = sc.Cities(few, sg.Reply, choose=lambda names: names[0])
    game.begin()
    reply = game.take(sg.Said("Анапа"))
    assert reply == sg.Reply("На «А» я больше ничего не знаю. Победа твоя! У тебя один город, у меня один.", "won")
    assert game.over


@pytest.mark.parametrize("text", ["какая погода в Сочи", "погода в Анапе", "включи свет", "расскажи про Астрахань",
                                  "который час",
                                  "поставь таймер на пять минут"])
def test_other_requests_are_not_a_move(table, text):
    table.say("давай играть в города")
    assert table.answered(text) is None
    assert table.answered("Абракадабринск") is None, "говорили о другом — незнакомое слово уже не о городах"
    assert table.answered("Анапа").asks


def test_menu_leads_to_the_cities(table):
    assert "города" in table.say("давай поиграем").say
    assert table.say("в города").show == "letter А"


def test_no_list_no_game(tmp_path):
    games = sg.Games(lambda line: None, cities=tmp_path / "cities.txt")
    assert games.asked("давай играть в города") is None
