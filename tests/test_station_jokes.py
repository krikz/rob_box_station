"""Анекдоты из книжки: на какие слова, о чём и чтобы не по второму разу."""
import asyncio
import json
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_book  # noqa: E402
import station_host as sh  # noqa: E402
import station_jokes as sj  # noqa: E402
from station_words import same  # noqa: E402

BOOK = station_book.load(ROOT / "assets" / "jokes.txt")


@pytest.fixture
def home(tmp_path):
    """Колонка с настоящей книжкой и пустой памятью."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "jokes.txt").write_bytes((ROOT / "assets" / "jokes.txt").read_bytes())
    return tmp_path


@pytest.fixture
def jokes(home):
    return sj.Jokes(home, pytest.fail)


# ------------------------------------------------------------------ книжка


def test_book_is_big_and_has_no_twins():
    assert len(BOOK) > 140 and len({joke.key for joke in BOOK}) == len(BOOK)
    firsts = [" ".join(sj.words_of(joke.text)[:6]) for joke in BOOK]
    assert len(set(firsts)) > len(firsts) - 8  # начинаются похоже только «— Вовочка…» и «— Папа, а правда, что…»


@pytest.mark.parametrize("joke", BOOK, ids=[joke.key for joke in BOOK])
def test_joke_can_be_read_aloud_with_children_around(joke):
    assert len(joke.text) < 420 and not re.search(r"[0-9A-Za-z@#*_]", joke.text)
    assert not re.search(r"\b(?:водк|коньяк|пьян|тещ|еврей|чукч|грузин|негр|блин|черт|дурак|секс|любовни|гроб|труп"
                         r"|путин|президент|коммунист)\w*", joke.text.lower().replace("ё", "е"))
    assert re.search(r"[.!?»…]$", joke.text) and "\n\n" not in joke.text


def test_santa_is_real():
    """Рядом дети: ни один анекдот не выдаёт, кто кладёт подарки."""
    assert not [joke.text for joke in BOOK if "мороз" in " ".join(sj.words_of(joke.text))]


# ------------------------------------------------------------------ просьба


@pytest.mark.parametrize("text", [
    "расскажи анекдот", "Пошути!", "расскажи нам какой-нибудь смешной анекдот, пожалуйста", "анекдот",
    "рассмеши меня", "мне скучно, рассмеши меня",
    "скажи что-нибудь смешное", "давай ещё один анекдот", "хочу услышать новый анекдот", "расскажи шутку",
    "а ну-ка пошути ещё", "расскажи детский анекдот", "анекдот про Вовочку", "расскажи анекдот про программистов"])
def test_joke_is_asked(jokes, text):
    assert jokes.asked(text) in {joke.text for joke in BOOK}


@pytest.mark.parametrize("text", [
    "расскажи сказку", "ещё один", "это анекдот?", "не надо анекдотов", "что такое анекдот",
    "расскажи взрослый анекдот",
    "спой смешную песню", "включи анекдоты", "объясни этот анекдот", "который час", "ты умеешь шутить?",
    "расскажи анекдот про квантовую хромодинамику", "посмешил так посмешил", "включи радио с анекдотами", ""])
def test_the_rest_is_for_others(jokes, text):
    """И то, чего в книжке нет: об этом расскажет модель."""
    assert jokes.asked(text) == ""


@pytest.mark.parametrize("about, word", [
    ("Вовочку", "вовочка"), ("Штирлица", "штирлиц"), ("врачей", "врачи"), ("программистов", "компьютеры"),
    ("кота", "кот"), ("зайца", "зайца"), ("школу", "школа"), ("новый год", "новый"), ("животных", "животные"),
    ("медведя", "медведь"), ("Холмса и Ватсона", "холмс"), ("армию", "армия"), ("студентов", "студенты"),
    ("слона", "слон"), ("семью", "семья"), ("работу", "работа"), ("Чебурашку", "чебурашка")])
def test_joke_about(jokes, about, word):
    told = jokes.asked(f"расскажи анекдот про {about}")
    assert told
    joke = next(joke for joke in BOOK if joke.text == told)
    assert any(same(word, one) for one in joke.about)


# ------------------------------------------------------------------ не по второму разу


def test_nobody_hears_the_same_joke_until_the_book_is_over(jokes):
    told = [jokes.asked("расскажи анекдот") for _ in BOOK]
    assert len(set(told)) == len(BOOK)
    assert [jokes.asked("пошути") for _ in range(5)] == told[:5]  # дальше — с самых давних


def test_restart_does_not_bring_old_jokes_back(home):
    told = {sj.Jokes(home, pytest.fail).asked("анекдот про Штирлица") for _ in range(6)}
    assert len(told) == 6
    assert len(json.loads((home / "jokes.json").read_text(encoding="utf-8"))) == 6


@pytest.mark.parametrize("spoiled", ["", "{", '{"a": 1}', "[1, 2]"])
def test_broken_memory_is_an_empty_one(home, spoiled):
    (home / "jokes.json").write_text(spoiled, encoding="utf-8")
    assert sj.Jokes(home, pytest.fail).asked("пошути")


def test_no_book_no_jokes(tmp_path):
    lines: list = []
    jokes = sj.Jokes(tmp_path, lines.append)
    assert jokes.asked("расскажи анекдот") == "" and len(lines) == 1


# ------------------------------------------------------------------ «ещё один»


@pytest.mark.parametrize("text", ["ещё", "ещё один", "давай ещё", "а ещё один анекдот", "не смешно, давай другой",
                                  "этот я знаю, давай новый", "следующий", "ещё разок", "расскажи ещё один",
                                  "жги дальше", "продолжай", "ха-ха-ха, дальше", "смешно, рассказывай дальше"])
def test_one_more_on_the_same_subject(jokes, text):
    first = jokes.asked("анекдот про Вовочку")
    more = jokes.asked(text)
    assert more and more != first and jokes.asked(text) not in ("", first, more)
    assert any(same("вовочка", word) for word in sj.words_of(next(
        " ".join(joke.about) for joke in BOOK if joke.text == more)))


@pytest.mark.parametrize("text", ["жги дальше", "продолжай", "дальше", "рассказывай", "расскажи ещё"])
def test_go_on_is_about_jokes_only_right_after_one(jokes, text):
    assert jokes.asked(text) == ""


def test_after_other_talk_one_more_is_not_a_joke(home):
    now = [0.0]
    jokes = sj.Jokes(home, pytest.fail, clock=lambda: now[0])
    assert jokes.asked("пошути") and jokes.asked("который час") == "" == jokes.asked("ещё один")
    assert jokes.asked("пошути")
    now[0] += sj.NEAR_S + 1
    assert jokes.asked("ещё один") == ""


# ------------------------------------------------------------------ впрок


def test_stock_is_the_same_until_one_of_it_is_told(home):
    """Озвучка стоит денег и места: после перезапуска запас прежний, а рассказали один — в нём сменился один."""
    first, second = (sj.Jokes(home, pytest.fail) for _ in range(2))
    stock = first.stock()
    assert stock == second.stock() and len(stock) == sj.STOCK and all(key.startswith(sj.AHEAD) for key in stock)
    told = first.asked("расскажи анекдот", lambda text: text in stock.values())
    assert told in stock.values() and told not in first.stock().values()
    assert len(set(first.stock().values()) & set(stock.values())) == sj.STOCK - 1 and first.stock() == sj.Jokes(home, print).stock()


def test_without_the_internet_only_voiced_jokes_are_told(jokes):
    voiced = list(jokes.stock().values())[:2]
    assert {jokes.asked("пошути", voiced.__contains__) for _ in range(2)} == set(voiced)
    assert jokes.asked("пошути", lambda _text: False) == ""


@pytest.mark.parametrize("mute", [False, True], ids=["сеть есть", "сети нет"])
def test_code_tells_it_and_the_model_knows(home, monkeypatch, mute):
    """Анекдот рассказал код, а «объясни» — уже к модели: она его видит. На место рассказанного озвучивается следующий."""
    said, learnt = [], []

    async def drain():
        pass

    book = sj.Jokes(home, pytest.fail)
    voiced = next(iter(book.stock().values()))
    live = types.SimpleNamespace(jokes=book, earcon=lambda: None, drain=drain, only_ready=mute,
                                 offline=types.SimpleNamespace(ready=voiced.__eq__),
                                 answer=lambda asked, told: said.append((asked, told)),
                                 learn=lambda phrases, instead: learnt.append((phrases, instead)))
    monkeypatch.setattr(sh, "log", lambda line: None)
    assert asyncio.run(sh.code_command("Игорёк, расскажи анекдот", live, None, None, None, None))
    assert said[0][0] == "расскажи анекдот" and said[0][1] in ({voiced} if mute else {joke.text for joke in BOOK})
    assert learnt == [(book.stock(), sj.AHEAD)] and said[0][1] not in learnt[0][0].values()
