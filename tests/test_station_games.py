"""Игры голосом: правила держит код, лишних слов за ход не принимает."""
import asyncio
import random
import sys
import threading
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_book  # noqa: E402
import station_chimera  # noqa: E402
import station_dice as sd  # noqa: E402
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402
import station_zoo  # noqa: E402
from station_offline import sentences  # noqa: E402


class _Luck(random.Random):
    """Случай по списку: что назвали, то и выпадет."""

    def __init__(self, *drawn) -> None:
        super().__init__(0)
        self.drawn = list(drawn)

    def randint(self, low, high):
        return self.drawn.pop(0) if self.drawn else super().randint(low, high)

    def choice(self, items):
        return self.drawn.pop(0) if self.drawn else super().choice(items)


@pytest.fixture
def table():
    """Игры и фраза за фразой, как их отдаёт хост: сначала ход, потом новая игра."""
    now = [0.0]

    def play(*drawn):
        games = sg.Games(lambda line: None, clock=lambda: now[0], luck=_Luck(*drawn))
        games.say = lambda text: games.answered(text) or games.asked(text)
        games.wait = lambda seconds: now.__setitem__(0, now[0] + seconds)
        return games

    return play


# ------------------------------------------------------------------ угадай число


@pytest.mark.parametrize("text", ["загадай число", "давай сыграем в угадай число", "поиграем в числа",
                                  "я буду угадывать",
                                  "загадай мне какое-нибудь число", "Загадай число от одного до ста!",
                                  "а давай ты загадаешь число, а я буду угадывать"])
def test_station_thinks_of_a_number_and_does_not_tell_it(table, text):
    """29.12 модель: «Пусть будет сорок семь. Загадал!»"""
    games = table(47)
    reply = games.say(text)
    assert "от одного до ста" in reply.say and "сорок" not in reply.say and games.asking() and not games.asking()


@pytest.mark.parametrize("text", ["загадай цифру", "я задумаю цифру, а ты попробуй её отгадать"])
def test_figure_is_not_a_number(table, text):
    said = table().say(text).say
    assert "от нуля до девяти" in said or said.endswith("Четыре?")


def test_number_is_guessed(table):
    games = table(47)
    games.say("загадай число")
    for guess, hint in (("пятьдесят пять", "меньше"), ("может быть, двадцать?", "больше"), ("это 44",
                                                                                            "Горячо! Чуть больше"),
                        ("наверное 48", "Горячо! Чуть меньше")):
        reply = games.say(guess)
        assert reply.asks and (hint in reply.say.lower() or hint in reply.say or "бери" in reply.say)
    reply = games.say("сорок семь")
    assert reply[:2] == ("Верно! Это сорок семь. Попыток — пять.", "won") and not games.asking()
    assert games.answered("сорок семь") is None  # игра кончилась


def test_quick_guess_is_praised_and_hint_helps(table):
    games = table(8)
    assert "от одного до десяти" in games.say("загадай число от 1 до 10").say
    assert games.say("подскажи").say == "Оно чётное."
    assert "чутьё" in games.say("восемь").say


@pytest.mark.parametrize("text", ["сдаюсь", "не знаю", "хватит", "надоело"])
def test_giving_up_tells_the_number(table, text):
    games = table(47)
    games.say("загадай число")
    reply = games.say(text)
    assert reply.say == "Это было сорок семь." and not reply.asks and games.answered("сорок") is None


@pytest.mark.parametrize("start, text, said", [
    ("загадай число", "давай сорок", "Горячо"), ("загадай число", "ну, скажи сорок", "Горячо"),
    ("загадай число", "ой, наверно, сорок", "Горячо"), ("загадай число", "мне кажется, что это сорок", "Горячо"),
    ("загадай число", "а если сорок?", "Горячо"), ("загадай число", "хочу сорок, пожалуйста", "Горячо"),
    ("я загадал число", "давай больше", "Семьдесят пять?"), ("я загадал число", "неа, меньше", "Двадцать пять?"),
    ("я загадал число", "угу", "угадал"), ("я загадал число", "конечно!", "угадал"),
    ("камень ножницы бумага", "давай ножницы", "У меня"), ("камень ножницы бумага", "хочу бумагу", "У меня")])
def test_move_is_heard_among_other_words(table, start, text, said):
    """Дети говорят не «сорок», а «ну давай сорок»: такое уходило модели, а она загаданного числа не знает."""
    games = table(42) if "загадай" in start else table("камень")
    games.say(start)
    assert said in games.answered(text).say


def test_answer_is_awaited_longer_than_any_other_word(table):
    """Срок ответа без имени — двенадцать секунд, а думают и минуту: число колонка узнает и тогда, но не «не знаю»."""
    games = table(47)
    assert games.late() == ()
    games.say("загадай число от одного до десяти")
    assert [phrase for _number, phrase in games.late()][:3] == ["один", "два", "три"] and len(games.late()) == 10
    games.wait(sg.LATE_S + 1)
    assert games.late() == () != games.expects()
    games.say("я загадал число")
    assert games.late() == (), "«да» и «больше» говорят и не ей"


@pytest.mark.parametrize("text", [
    "поставь таймер на пять минут", "сделай громкость пятьдесят", "разбуди меня в семь", "двадцать или тридцать",
    "сколько будет пять на пять", "расскажи сказку", "", "давай через пять минут", "мне пять лет", "хочу пять конфет"])
def test_other_requests_are_not_a_move(table, text):
    """Игра идёт, а просят о другом: ход этого не съест, и игра подождёт."""
    games = table(47)
    games.say("загадай число")
    assert games.answered(text) is None
    assert games.answered("сорок семь").show == "won"


def test_after_other_talk_enough_is_not_about_the_game(table):
    games = table(47)
    games.say("загадай число")
    assert games.answered("расскажи сказку") is None and games.answered("хватит") is None
    assert games.answered("сорок") and games.answered("сдаюсь").say == "Это было сорок семь."


def test_game_is_not_waited_for_ever(table):
    games = table(47)
    games.say("загадай число")
    games.wait(sg.FRESH_S + 1)
    assert games.answered("сорок семь") is None


# ------------------------------------------------------------------ угадывает колонка


@pytest.mark.parametrize("secret", [1, 2, 37, 50, 64, 99, 100])
def test_station_guesses_any_number_in_seven(table, secret):
    games = table()
    reply = games.say("я загадал число")
    while reply.show != "won":
        (number,) = sg.numbers_in(reply.say)
        reply = games.say("да" if number == secret else "больше" if number < secret else "нет, меньше")
    number, tries = sg.numbers_in(reply.say)
    assert number == secret and tries <= 7


@pytest.mark.parametrize("text", ["угадай моё число", "теперь я загадаю", "ты угадывай",
                                  "отгадай число, которое я загадала",
                                  "я загадала число от одного до десяти"])
def test_other_way_round(table, text):
    assert "Отвечай «больше», «меньше» или «да»" in table().say(text).say


def test_answers_that_do_not_agree(table):
    games = table()
    games.say("я загадал число от 1 до 3")
    assert games.say("нет").say == "Больше или меньше?"
    games.say("больше")
    assert games.answered("меньше") is None  # осталось одно число — и она его назвала
    games.say("я загадал число от 1 до 2")
    assert games.say("меньше").say.startswith("Так не бывает")


# ------------------------------------------------------------------ камень, ножницы, бумага


@pytest.mark.parametrize("theirs, mine, point", [
    ("камень", "ножницы", "твоё"), ("ножницы", "бумага", "твоё"), ("бумага", "камень", "твоё"),
    ("камень", "бумага", "моё"), ("ножницы", "камень", "моё"), ("бумагу", "ножницы", "моё"), ("камень", "камень", "")])
def test_who_beats_whom(table, theirs, mine, point):
    games = table(mine)
    assert "Я уже выбрал" in games.say("камень ножницы бумага").say
    said = games.say(theirs).say
    assert mine in said and (f"очко {point}" in said if point else "Ничья" in said)


def test_score_is_kept(table):
    games = table("ножницы", "ножницы", "бумага", "камень")
    games.say("давай в камень, ножницы, бумага")
    assert "Счёт: один — ноль, впереди ты." in games.say("камень").say
    assert "Счёт: два — ноль, впереди ты." in games.say("у меня камень").say
    assert games.say("ещё").say == "Камень, ножницы или бумага?"
    assert "Счёт: два — один, впереди ты." in games.say("камень").say
    assert games.say("нет, хватит")[:2] == ("Счёт: два — один, впереди ты.", "won")


# ------------------------------------------------------------------ кубик, монетка, «во что»


@pytest.mark.parametrize("text, drawn, words, show", [
    ("брось кубик", (4,), "четыре", "dice 4"), ("кубик", (1,), "один", "dice 1"),
    ("подбрось игральный кубик", (6,), "шесть", "dice 6"), ("кинь кости", (3, 5), "Три и пять. Всего — восемь.",
                                                            "dice 3 5"),
    ("брось два кубика", (6, 6), "Всего — двенадцать.", "dice 6 6"), ("брось двадцатигранный кубик", (17,),
                                                                      "семнадцать", ""),
    ("назови случайное число от 1 до 10", (9,), "Девять.", "")])
def test_throw(table, text, drawn, words, show):
    games = table(*drawn)
    reply = games.say(text)
    assert words in reply.say and reply.show == show and not games.asking()


def test_coin_falls_both_ways(table):
    games = table()
    seen = {games.say(text).say for _ in range(20) for text in ("подбрось монетку", "орёл или решка?", "ещё раз")}
    assert seen == {"Орёл!", "Решка!"}


def test_once_more_is_the_same_throw_and_the_same_game(table):
    games = table(2, 5, 47, 47, 12)
    assert "два" in games.say("брось кубик").say and "пять" in games.say("ещё раз").say
    games.say("загадай число")
    games.say("сорок семь")
    assert "от одного до ста" in games.say("давай ещё").say
    games.say("хватит")
    assert games.say("расскажи анекдот") is None and games.say("ещё") is None


@pytest.mark.parametrize("text", ["кубик Рубика", "собери кубики", "сколько граней у кубика", "кости болят",
                                  "монета стоит дорого",
                                  "назови число пи", "загадай желание", "загадай загадку", "включи игру престолов",
                                  "ты играешь в футбол", "поиграй на гитаре", "угадай мелодию", "сыграем в города",
                                  "ещё раз"])
def test_not_a_game(table, text):
    assert table().say(text) is None


@pytest.mark.parametrize("ask", ["давай поиграем", "Поиграй со мной!", "во что поиграем?", "какие игры ты знаешь?",
                                 "сыграем"])
@pytest.mark.parametrize("choice, words", [
    ("в числа", "Угадывай"), ("угадай моё", "Отвечай"), ("камень, ножницы", "Я уже выбрал"), ("кубик", "")])
def test_menu(table, ask, choice, words):
    games = table(5, 5)
    assert "Во что?" in games.say(ask).say and games.asking()
    reply = games.say(choice)
    assert reply and (words in reply.say or words == "Угадывай" and "Какое" in reply.say)


def test_menu_leaves_the_rest_to_the_model(table):
    games = table()
    games.say("давай поиграем")
    assert games.say("в города") is None and games.say("пятьдесят") is None


# ------------------------------------------------------------------ лампа


@pytest.mark.parametrize("number, dots", [(number, number) for number in range(1, 7)])
def test_face_has_as_many_dots(number, dots):
    big, small = "".join(sd.die_rows(number)), "".join(sd.die_rows(number, small=True))
    assert big.count("B") == 4 * dots and small.count("B") == dots and len(big) == 144 and len(small) == 49


def test_pictures_are_programs_for_the_lamp():
    one, two = sd.picture("dice 5"), sd.picture("dice 3 6")
    assert one.count("layer ") == 1 and two.count("layer ") == 2 and 'effect "Кубик"' in one
    eagle, tails = sd.picture("coin 1"), sd.picture("coin 0")
    assert 'effect "Монетка"' in eagle and eagle != tails and sd.picture("won") == ""
    for source in (one, two, eagle, tails):
        widths = {len(row.strip()) for part in source.split('"""')[1::2] for row in part.strip().splitlines()}
        assert len(widths) == 1 and "k < 32; k = k + 16" in source  # ряды ровные, и видно с обеих сторон


# ------------------------------------------------------------------ хост


class _Lamp:
    def __init__(self) -> None:
        self.shown, self.seen = [], threading.Event()

    def known(self):
        return True

    def glimpse(self, show, wake):
        self.shown.append(show)
        self.seen.set()


def _home(table, *drawn):
    said: list = []

    async def drain():
        pass

    live = types.SimpleNamespace(games=table(*drawn), earcon=lambda: None, drain=drain, light=None,
                                 answer=lambda asked, told: said.append(told))
    return live, said


def test_host_makes_the_move_before_anyone_else(table, monkeypatch):
    """«Меньше» — ход, а не громкость и не яркость лампы."""
    live, said = _home(table)
    monkeypatch.setattr(sh, "log", lambda line: None)
    asyncio.run(sh.code_command("Игорёк, я загадал число", live, None, None, None, None))
    live.light = _Lamp()  # спросили бы её — упало бы: ``asked`` у неё нет
    assert asyncio.run(sh.code_command("Игорёк, меньше", live, None, None, None, None))
    assert said[-1] == "Двадцать пять?"


def test_throw_is_shown_on_the_lamp(table, monkeypatch):
    live, said = _home(table, 4)
    live.light = _Lamp()
    monkeypatch.setattr(sh, "log", lambda line: None)
    asyncio.run(sh.play_move(live, "брось кубик", live.games.asked("брось кубик")))
    assert live.light.seen.wait(2) and live.light.shown == ["dice 4"] and "четыре" in said[0]


# ------------------------------------------------------------------ без интернета


def _spoken(reply, lines) -> list:
    """Что прозвучит без сети: всё по предложениям — или короткое, если чего-то впрок не озвучено."""
    whole = sentences(reply.say)
    return whole if set(whole) <= lines else sentences(reply.brief)


@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("text", ["загадай число", "загадай число от одного до десяти", "я загадал число", "камень ножницы бумага",
                                  "брось кубик", "брось два кубика", "подбрось монетку"])
def test_quick_games_need_no_internet(text, seed):
    """Отвечают только тем, что узнаёт своё ухо, — и всё, что колонка скажет, озвучено впрок."""
    luck = random.Random(seed)
    games = sg.Games(lambda line: None, clock=lambda: 0.0, luck=random.Random(seed))
    lines, reply, moves = set(games.lines().values()), games.asked(text), 0
    while reply.asks and moves < 400:
        assert _spoken(reply, lines) and set(_spoken(reply, lines)) <= lines, reply
        meaning, phrase = luck.choice(games.expects())
        if meaning == "stop" and luck.random() < 0.9:
            continue
        reply, moves = games.answered(phrase), moves + 1
        assert reply, phrase
    assert _spoken(reply, lines) and set(_spoken(reply, lines)) <= lines, reply


def test_numbers_the_ear_knows_are_the_same_numbers(table):
    games = table(47)
    games.say("загадай число")
    numbers = [(meaning, phrase) for meaning, phrase in games.expects() if meaning.isdigit()]
    assert len(numbers) == 100 and all(sg.numbers_in(phrase) == [int(meaning)] for meaning, phrase in numbers)
    games.say("загадай число от 0 до 1000")
    assert games.expects() == (), "тысяча чисел — облаку"


@pytest.mark.parametrize("meaning, phrase", sg._ON_MENU)
def test_whatever_they_choose_begins(meaning, phrase):
    """«Давай поиграем» — «во что?» — и каждый ответ, который знает своё ухо, что-то начинает."""
    root = Path(__file__).resolve().parents[1]
    games = sg.Games(lambda line: None, riddles=station_book.Book(root, "riddles", pytest.fail),
                     cities=root / "assets" / "cities.txt", zoo=station_zoo.Zoo(root, pytest.fail, lambda text: "", lambda text: ""),
                     pictures=root / "assets" / "pictures.txt", facts=station_book.Book(root, "facts", pytest.fail),
                     calls=root / "assets" / "cries.txt", cries=station_chimera.load_cries(root))
    games._facts._remember = lambda entry: None
    games._riddles._remember = lambda entry: None  # рядом с исходниками памяти не заводим
    menu = games.asked("давай поиграем")
    assert games.expects() == (), "с интернетом просят что угодно: «данетку», «в города» — решает облако"
    games.lost = lambda: True
    assert (meaning, phrase) in games.expects()
    assert set(_spoken(menu._replace(say=""), set())) <= set(games.lines().values())
    move = games.answered(phrase) or games.asked(phrase)
    assert bool(move) is (meaning != "stop"), "«хватит» — молчать, это не игра"


def test_words_of_the_games_are_voiced_once():
    games = sg.Games(lambda line: None)
    lines = games.lines()
    assert 170 < len(lines) < 230 and len(set(lines.values())) == len(lines)
    assert all(key.startswith(station_zoo.AHEAD) for key in lines)
    assert {"Это сорок два.", "Орёл!", "На кубике — шесть.", "Моё больше.", "Бумага накрывает камень — очко твоё."} <= set(lines.values())


@pytest.mark.parametrize("text", ["загадай число", "брось кубик", "камень ножницы бумага", "загадай загадку", "угадай животное",
                                  "давай поиграем", "играем в города"])
def test_game_that_is_not_voiced_yet_says_so(tmp_path, text):
    """Обновилась за завтраком и через десять минут уехала: слова легли не все, а молчать посреди игры хуже, чем не начинать."""
    (tmp_path / "assets").mkdir()
    for name in ("riddles.txt", "zoo.txt", "cities.txt"):
        (tmp_path / "assets" / name).write_bytes((Path(__file__).resolve().parents[1] / "assets" / name).read_bytes())
    games = sg.Games(lambda line: None, riddles=station_book.Book(tmp_path, "riddles", pytest.fail),
                     cities=tmp_path / "assets" / "cities.txt",
                     zoo=station_zoo.Zoo(tmp_path, pytest.fail, lambda text: "", lambda text: ""))
    lines = [*games.lines().values(), *games.stock().values(), *games.towns().values()]
    voiced: set = set()
    voiced.update(sentences(sg.PHRASES["not_learnt"][1]))  # и говорит об этом тем, что уже звучит
    games.ready = lambda said: bool(said) and set(sentences(said)) <= voiced
    assert games.asked(text).say == sg.PHRASES["not_learnt"][1]
    begun = []
    for share in range(11):
        voiced.update(lines[:len(lines) * share // 10])
        reply = games.asked(text)
        begun.append(reply.say not in sg.PHRASES["not_learnt"])
        assert begun[-1] or not games.on(), "не началась — и хода не ждёт"
    assert begun == sorted(begun) and begun[-1] and not begun[0]
    games.ready = lambda said: True
    assert games.asked(text).say not in sg.PHRASES["not_learnt"], "с интернетом впрок озвучивать не обязательно"


def test_beast_named_by_children_is_guessed_when_it_is_voiced(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "zoo.txt").write_bytes((Path(__file__).resolve().parents[1] / "assets" / "zoo.txt").read_bytes())
    zoo = station_zoo.Zoo(tmp_path, pytest.fail, lambda text: "", lambda text: "")
    zoo.learn("вомбат", {})
    assert "вомбат" in zoo.odds({}, set()) and zoo.voiced()
    zoo.ready = lambda text: "вомбат" not in text
    assert "вомбат" not in zoo.odds({}, set()) and "слон" in zoo.odds({}, set()) and zoo.voiced()
