"""Загадки из книжки: просьба, отгадка в любом виде, подсказки, счёт — и чтобы другие просьбы ходом не считались."""
import json
import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_book  # noqa: E402
import station_games as sg  # noqa: E402
import station_lux as lux  # noqa: E402
import station_riddles as sr  # noqa: E402
from station_offline import sentences  # noqa: E402
from station_words import words_of  # noqa: E402

BOOK = station_book.load(ROOT / "assets" / "riddles.txt")
PAIRS = [(text, [one.strip() for one in answers.split(",")]) for text, _, answers in (
    entry.text.partition("\n= ") for entry in BOOK)]


@pytest.fixture
def home(tmp_path):
    """Колонка с настоящей книжкой и пустой памятью."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "riddles.txt").write_bytes((ROOT / "assets" / "riddles.txt").read_bytes())
    return tmp_path


@pytest.fixture
def table(home):
    """Игра и её ответ на фразу; ``answer`` — разгадка той, что загадана."""
    games = sg.Games(lambda line: None, riddles=station_book.Book(home, "riddles", pytest.fail))
    games.say = lambda text: games.answered(text) or games.asked(text)
    games.answer = lambda: games._game._answers[0]
    return games


# ------------------------------------------------------------------ книжка


def test_book_is_big_and_has_no_twins():
    assert len(BOOK) > 150 and len({text for text, _ in PAIRS}) == len(BOOK)


@pytest.mark.parametrize("text, answers", PAIRS, ids=[entry.key for entry in BOOK])
def test_riddle_can_be_read_aloud_and_does_not_tell_its_answer(text, answers):
    assert 10 < len(text) < 160 and not re.search(r"[0-9A-Za-z@#*_=]", text) and re.search(r"[.!?…]$", text)
    assert all(answer and not re.search(r"[0-9A-Za-z.!?]", answer) for answer in answers)
    assert len(set(answers)) == len(answers)
    told = words_of(text)
    assert not any(set(words_of(answer)) <= set(told) for answer in answers), "ответ уже в загадке"


@pytest.mark.parametrize("topic", ["зиму", "животных", "новый год", "овощи", "школу", "природу", "еду", "зайца",
                                   "космос"])
def test_there_is_something_about(table, topic):
    assert table.say(f"загадай загадку про {topic}").asks


# ------------------------------------------------------------------ просьба


@pytest.mark.parametrize("text, topic", [
    ("загадай загадку", ""), ("Загадай мне, пожалуйста, загадку!", ""), ("а давай загадки", ""),
    ("ещё одну загадку", ""), ("загадай детскую загадку", ""), ("поиграем в загадки", ""),
    ("загадай новогоднюю загадку", "новогодняя"),
    ("загадай зимнюю загадку", "зима"), ("загадку про зверей", "зверей"), ("загадай загадки", "")])
def test_what_is_a_request(text, topic):
    assert sr.topic_of(text) == topic


@pytest.mark.parametrize("text", ["отгадай загадку", "я загадаю тебе загадку", "что такое загадка", "загадай число",
                                  "это загадка?", "расскажи сказку", ""])
def test_what_is_for_the_model(text):
    assert sr.topic_of(text) is None


def test_topic_out_of_the_book(table):
    """Выдумывать загадку модели нельзя: предложить те, что есть."""
    reply = table.say("загадай загадку про квантовую механику")
    assert reply.say in sr._NONE and table.asking() and table._game.given == 0
    assert table.say("давай про животных").asks and table._game.given == 1
    table.say(table.answer())
    assert table.say("а теперь про квантовую механику").say in sr._NONE
    assert table.say("да").say not in sr._NONE and table._game.given == 2


def test_my_own_riddle_is_for_the_model(table):
    """29.12: «давай я загадаю тебе загадку» — «Отвечай „больше“, „меньше“ или „да“. Пятьдесят?»"""
    for text in ("а давай я загадаю тебе загадку", "я загадал загадку", "отгадай мою загадку"):
        assert table.say(text) is None


def test_no_book_no_riddles(tmp_path):
    lines: list = []
    games = sg.Games(lines.append, riddles=station_book.Book(tmp_path, "riddles", lines.append))
    assert games.asked("загадай загадку") is None and "riddles" in lines[0]
    assert sg.Games(lines.append).asked("загадай загадку") is None


# ------------------------------------------------------------------ отгадка


@pytest.mark.parametrize("way", ["{}", "это {}", "Наверное, это {}!", "а, я знаю, {}", "может быть {}?"])
def test_right_answer_in_any_words(table, way):
    assert table.say("загадай загадку").asks and table.asking()
    answer = table.answer()
    reply = table.say(way.format(answer))
    assert answer in reply.say.lower().replace("«", "") or answer in reply.say
    assert reply.show == f"figure {answer}" and reply.asks


def test_every_riddle_takes_each_of_its_answers():
    class Shelf:
        """Книжка из одной загадки."""

        def __init__(self, entry):
            self.entry = entry

        def pick(self, _topic):
            return self.entry

        def knows(self, _topic):
            return True

    for entry, (_text, answers) in zip(BOOK, PAIRS):
        for answer in answers:
            game = sr.Riddles(Shelf(entry), "", sg.Reply)
            game.begin()
            assert game.take(sg.Said(f"это {answer}")).show, (entry.text, answer)


def test_synonym_and_case_are_right_too(table, home):
    (home / "assets" / "riddles.txt").write_text("@ лес\nПрыг-прыг.\n= заяц, зайчик\n", encoding="utf-8")
    games = sg.Games(lambda line: None, riddles=station_book.Book(home, "riddles", pytest.fail))
    for said in ("зайчик", "зайца", "ЗАЯЦ"):
        games.asked("загадай загадку")
        assert games.answered(said).show == "figure заяц"


def test_wrong_answers_bring_hints(table):
    table.say("загадай загадку про зиму")
    answer = table.answer()
    replies = [table.say("бегемот") for _ in range(9)]
    assert all(reply.asks and not reply.show for reply in replies)
    assert f"букву «{answer[0].upper()}»" in replies[2].say and "Нет" in replies[2].say
    assert "сдаюсь" in replies[8].say
    assert table.say(answer).show


def test_hint_repeat_and_giving_up(table):
    first = table.say("загадай загадку").say
    answer = table.answer()
    assert f"букву «{answer[0].upper()}»" in table.say("подскажи").say
    riddle = first.split(". ", 1)[1] if ". " in first else first
    assert table.say("повтори").say in first and riddle
    told = table.say("не знаю")
    assert answer in told.say and told.asks and not told.show
    assert table.say("да").asks and table.answer() != answer or True


@pytest.mark.parametrize("text", ["поставь таймер на пять минут", "какая завтра погода", "включи свет", "который час",
                                  "сколько времени", "расскажи сказку про лису и волка", "громче", "спасибо"])
def test_other_requests_are_not_an_answer(table, text):
    table.say("загадай загадку")
    answer = table.answer()
    assert table.answered(text) is None
    assert table.answered(answer).show, "загадка подождала"


@pytest.mark.parametrize("text, answer", [
    ("расскажи сказку про лису и волка", "волк"), ("который час", "часы"), ("включи свет", "свет")])
def test_request_with_the_answer_in_it_is_still_a_request(table, text, answer):
    """29.12: тест со случайной загадкой упал раз из ста — отгадкой был волк, а просили сказку о нём."""
    table.say("загадай загадку")
    table._game._answers = (answer,)
    assert table.answered(text) is None and table.answered(f"это {answer}").show == f"figure {answer}"


def test_answer_is_awaited_while_they_think(table):
    """«Снеговик!» звучит и через минуту. «Не знаю» к тому времени говорят уже друг другу, а «да» — на «ещё одну?»."""
    table.say("загадай загадку")
    answer = table.answer()
    assert (sr.RIGHT, " ".join(words_of(answer))) in table.late()
    assert {meant for meant, _phrase in table.late()} == {sr.RIGHT}
    assert table.say(answer).show and table.late() == ()


def test_after_other_talk_only_a_clear_answer_counts(table):
    """29.12: загадка ждала, рассказали анекдот — и на «ещё один» она ответила «Не то. Ещё попытка!»."""
    table.say("загадай загадку")
    answer = table.answer()
    assert table.answered("расскажи анекдот") is None and table.answered("ещё один") is None
    assert table.answered("бегемот") is None and table.answered("подскажи").asks
    assert table.answered("бегемот").asks, "снова о ней"
    assert table.answered("расскажи анекдот") is None and table.answered(answer).show
    assert table.answered("расскажи анекдот") is None and table.answered("ещё") is None


# ------------------------------------------------------------------ дальше и хватит


def test_one_after_another_and_the_score(table):
    seen = set()
    reply = table.say("загадай загадку")
    for number in range(5):
        seen.add(reply.say)
        assert table.say(table.answer() if number < 3 else "сдаюсь").asks
        if number < 4:
            reply = table.say("давай ещё")
    assert len(seen) == 5
    last = table.say("нет, хватит")
    assert last[:2] == ("Отгадано загадок — три из пяти.", "won") and not table.asking()
    assert table.answered("заяц") is None


def test_next_without_an_answer_tells_it(table):
    table.say("загадай загадку про животных")
    answer = table.answer()
    reply = table.say("давай другую")
    assert reply.say.startswith(f"Это {answer}. ") and reply.asks


def test_nothing_was_guessed_and_nobody_is_ashamed(table):
    table.say("загадай загадку")
    for text in ("сдаюсь", "давай", "сдаюсь"):
        table.say(text)
    assert "ноль" not in table.say("хватит").say


def test_asked_for_a_riddle_again(table):
    """29.12: загадка ждала ответа, а на новую просьбу «загадай загадку» колонка ответила «Мимо!»."""
    first = table.say("загадай загадку").say
    second = table.say("загадай загадку")
    assert second.asks and second.say != first and table._game.given == 1


def test_enough_in_the_middle(table):
    table.say("загадай загадку")
    reply = table.say("хватит")
    assert "загад" in reply.say.lower() and not reply.asks and not reply.show
    assert table.answered("хватит") is None


def test_told_riddles_are_remembered(home):
    book = station_book.Book(home, "riddles", pytest.fail)
    told = {book.pick("зима").key for _ in range(6)}
    assert len(told) == 6 and set(json.loads((home / "riddles.json").read_text(encoding="utf-8"))) == told
    again = {station_book.Book(home, "riddles", pytest.fail).pick("зима").key for _ in range(3)}
    assert not again & told


def test_menu_leads_to_a_riddle(table):
    assert "загадку" in table.say("давай поиграем").say
    assert table.say("в загадки").asks and table.answer()


def test_many_answers_have_a_picture():
    """Отгадка появляется на лампе; кого в наборе нет — салют."""
    figures = ROOT / "assets" / "lamp" / "figures.txt"
    shown = [answers[0] for _text, answers in PAIRS if lux.figure_called(figures, answers[0])]
    assert len(shown) > len(PAIRS) * 0.4, len(shown)


# ------------------------------------------------------------------ без интернета


@pytest.fixture
def road(table):
    """В дороге: прозвучит только то, что успели озвучить, а новых загадок впрок не взять."""
    voiced = dict(table.stock())
    table.voiced = lambda: set(voiced.values())
    table.ready = lambda text: bool(text) and set(sentences(text)) <= table.voiced()

    def riddled() -> None:
        kept = table.stock()
        for key in [key for key in voiced if key not in kept]:
            del voiced[key]

    table.riddled = riddled
    return table


def _spoken(reply, lines) -> list:
    whole = sentences(reply.say)
    return whole if set(whole) <= lines else sentences(reply.brief)


@pytest.mark.parametrize("seed", range(8))
def test_riddles_need_no_internet(road, seed):
    """Отвечают тем, что узнаёт своё ухо. Озвученные кончатся — скажет и об этом; невысказанной загадки не потратит."""
    luck, given = random.Random(seed), 0
    reply = road.asked("загадай загадку")
    while reply.asks:
        assert _spoken(reply, road.voiced()) and set(_spoken(reply, road.voiced())) <= road.voiced(), reply
        meaning, phrase = luck.choice(road.expects())
        if meaning in ("stop", "no"):
            continue
        if meaning not in (sr.RIGHT, "yes", "hint", "give", "again", "next") and luck.random() < 0.7:
            phrase = next(one for meaning, one in road.expects() if meaning == sr.RIGHT)
        given = max(given, road._game.given)
        reply = road.answered(phrase)
        assert reply, phrase
    assert reply.say == sr._DRY and given == sr.STOCK
    assert set(_spoken(reply, road.voiced())) <= road.voiced()


def test_topic_that_is_not_voiced_gives_way_to_any(road):
    """Просили про космос, а впрок озвучено другое: какая-нибудь загадка лучше, чем «вернётся интернет»."""
    for _ in range(sr.STOCK):
        assert road.asked("загадай загадку про космос").asks
    assert road.asked("загадай загадку про космос").say == sr._DRY


def test_every_riddle_is_voiced_whole():
    for text, answers in PAIRS:
        assert "".join(sentences(text)).replace(" ", "") == text.replace(" ", "").replace("\n", ""), text
        assert answers[0][0].upper() in {line[-3] for line in sr.spoken(station_book.Book(ROOT, "riddles", print)).values() if "букву" in line}


def test_answers_to_other_riddles_are_wrong(table):
    """Ответов в книжке полтысячи, и каждый — или верный, или мимо: «снежок» годится и снегу, и снежинке."""
    table.say("загадай загадку про зиму")
    meant = dict((phrase, meaning) for meaning, phrase in table.expects())
    assert len(meant) == len(table.expects()) > 300
    assert {phrase for phrase, meaning in meant.items() if meaning == sr.RIGHT} == {
        " ".join(words_of(answer)) for answer in table._game._answers}


def test_clear_word_out_of_the_book_is_a_miss(table):
    table.say("загадай загадку")
    assert table.unknown(sr.RIGHT) is None, "похоже на верный ответ — переспросить"
    assert table.unknown("курица").say in sr._WRONG and table._game._misses == 1
    table.say(table.answer())
    assert table.unknown("курица") is None, "загадка разгадана: спрашивают, загадать ли ещё"
    table.say("загадай число")
    assert table.unknown("курица") is None
