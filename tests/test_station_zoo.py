"""«Угадай животное»: таблица без противоречий, любого зверя из неё колонка находит, нового — запоминает."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_games as sg  # noqa: E402
import station_zoo as sz  # noqa: E402
from station_offline import PHRASES, sentences  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ZOO = sz.Zoo(ROOT, judged=lambda text: "", named=lambda text: "")
ANSWERS = {"+": "да", "-": "нет", "~": "иногда"}


class _First(random.Random):
    def choice(self, items):
        return items[0]


@pytest.fixture
def table(tmp_path):
    """Игра со всей таблицей. ``judge`` — что скажет модель: слова из вопроса → ответ."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/zoo.txt").write_bytes((ROOT / "assets/zoo.txt").read_bytes())

    def sit(luck=None, **told):
        told = {key.replace("_", " "): answer for key, answer in told.items()}

        def model(text):
            return next((answer for key, answer in told.items() if key in text.lower()), "")

        zoo = sz.Zoo(tmp_path, judged=model, named=model)
        games = sg.Games(lambda line: None, luck=luck or _First(), zoo=zoo)

        def say(text, called=False):
            reply = games.answered(text, called) or games.asked(text)
            return reply.later() if reply and reply.later else reply

        games.say, games.zoo = say, zoo
        return games

    return sit


def _answer(zoo, name, question):
    """Как ответил бы тот, кто загадал ``name`` и думает, как таблица."""
    marks = next(marks for one, marks in zoo.questions if question.endswith(one))
    return ANSWERS[marks.get(name, "-")]


def _guess(games, name, begin="угадай животное"):
    """Сыграть до догадки: последняя фраза колонки и сколько ходов."""
    games.say(begin)
    reply, rounds = games.say("загадал"), 1
    while "Ура" not in reply.say and "Кто это был" not in reply.say:
        asked = reply.say
        about = asked.rpartition("Это ")[2].rstrip("?")
        reply = games.say("да" if about == name else "нет" if about in games.zoo.names else _answer(games.zoo, name, asked))
        rounds += 1
    return reply, rounds


def test_table_is_whole():
    lines = (ROOT / "assets/zoo.txt").read_text(encoding="utf-8").splitlines()
    names = [one.strip() for name, others in ZOO.names.items() for one in (name, *others)]
    assert len(names) == len(set(names)) and len(ZOO.known) > 40
    for question, marks in ZOO.questions:
        assert question.endswith("?") and "+" in marks.values() and len(question) < 60, question
        assert set(marks) <= set(ZOO.names), (question, set(marks) - set(ZOO.names))
    told = [(line[0], name.strip()) for line in lines if line[:2] in ("+ ", "~ ") for name in line[2:].split(",")]
    assert len(told) == sum(len(marks) for _question, marks in ZOO.questions), "зверь в одном вопросе дважды"
    asks = [(" ".join(gist), marks) for gist, marks in ZOO._asks]
    for number, (gist, marks) in enumerate(asks):
        same = [other for other, others in asks[:number] if others is not marks and sz.alike(gist.split(), other.split())]
        assert gist and not same, f"{gist} — то же, что {same}, а вопросы разные"


@pytest.mark.parametrize("text", [
    "угадай животное", "отгадай моё животное", "угадывай зверя", "давай я загадаю животное, а ты отгадаешь",
    "мы будем загадывать зверей, а ты угадывай", "давай поиграем в угадай животное", "давай сыграем в угадай животное"])
def test_child_will_think_of_one(text):
    assert sz.asked(text) is sz.Seek


@pytest.mark.parametrize("text", [
    "Угадай, кого я загадал!", "угадай кого мы загадали", "угадай кого загадала мама", "угадай кто я", "я загадал животное, угадай",
    "я загадала зверушку", "Загадал зверя, спрашивай", "загадали животное", "мама загадала зверя, угадывай",
    "ну всё, загадал, спрашивай", "сказал зверя спрашивает"])
def test_child_has_one_in_mind(table, text):
    """1.01, в первый же вечер: «Загадал зверя, Игорёк, спрашивай». Зверь уже есть — спрашивать сразу."""
    games = table()
    reply = games.say(text)
    before, _, question = reply.say.partition("не знаю. ")
    assert before == "Отвечай: да, нет или " and question in {one for one, _marks in games.zoo.questions} and reply.asks
    assert games.say("да").say != question


def test_second_party_begins_as_usual(table):
    games = table(random.Random(6))
    games.say("загадал зверя, спрашивай")
    games.say("сдавайся")
    games.say("кошка")
    assert games.say("давай ещё").say == "Загадывай нового зверя. Готово?"


@pytest.mark.parametrize("text", [
    "загадай животное", "Загадай нам какое-нибудь животное!", "загадай зверя, а мы будем угадывать", "загадай животное а я угадаю",
    "давай ты загадаешь животное", "загадай мне зверушку"])
def test_speaker_has_one_in_mind(text):
    assert sz.asked(text) is sz.Hide


@pytest.mark.parametrize("text", [
    "загадай загадку про животных", "угадай число", "загадай число", "угадай флаг", "какое животное самое быстрое",
    "расскажи про животных", "нарисуй животное", "включи звуки животных", "угадай песню", "кто я", "ты загадал животное",
    "загадал число, угадывай", "мама сказала спросить", "угадай кто пришёл", "загадал желание"])
def test_not_about_the_game(text):
    assert sz.asked(text) is None


def test_every_known_beast_is_found(table):
    """Кто отвечает, как таблица, того колонка угадывает — и не за двадцать вопросов."""
    rounds = []
    for name in ZOO.names:
        reply, took = _guess(table(random.Random(7)), name)
        assert reply.say.startswith(f"Ура, угадал! Это {name}.") and reply.show == f"figure {name}", name
        rounds.append(took)
    assert sorted(rounds)[len(rounds) // 2] < 14, sorted(rounds)


def test_the_beginning(table):
    games = table()
    reply = games.say("угадай животное")
    assert "Загадай животное" in reply.say and reply.asks and games.patience() == sz.PATIENCE_S
    assert games.say("подожди").say == "Жду. Загадаешь — скажи «готово»."
    assert "вслух" in games.say("жирафа").say
    assert games.say("всё, загадал").say in {question for question, _marks in games.zoo.questions}


@pytest.mark.parametrize("text, mark", [
    ("да", "+"), ("ага", "+"), ("умеет", "+"), ("в Африке", "+"), ("нет", "-"), ("не живёт", "-"), ("да нет", "-"),
    ("не знаю", "?"), ("иногда", "~"), ("не всегда", "~"), ("наверное", "~"), ("может быть", "~"), ("наверное да", "+"),
    ("он большой", ""), ("мороженое", "")])
def test_answers_as_they_are_said(text, mark):
    assert sz.answer_of(sz.words_of(text), "Оно живёт в Африке?") == mark


def test_neither_yes_nor_no(table):
    games = table()
    games.say("угадай животное")
    question = games.say("готово").say
    assert games.say("оно большое").say == f"Можно ответить: да, нет или не знаю. {question}"
    assert games.say("повтори").say == question
    assert games.say("включи музыку") is None and games.say("сделай потише") is None


def test_mistaken_answer_is_taken_back(table):
    games = table()
    games.say("угадай животное")
    first = games.say("готово").say
    second = games.say("да").say
    assert second != first and games.say("ой, я ошибся").say == f"Хорошо, ещё раз. {first}"
    games.say("нет")
    told = {games.zoo.questions[number][0]: mark for number, mark in games._game._told.items()}
    assert told == {first: "-"}


def _spoken(reply, lines) -> list:
    """Что прозвучит без сети: всё по предложениям — или короткое, если чего-то впрок не озвучено."""
    whole = sentences(reply.say)
    return whole if set(whole) <= lines else sentences(reply.brief)


@pytest.mark.parametrize("seed", range(40))
def test_it_is_played_without_the_internet(table, seed):
    """Отвечают только тем, что узнаёт своё ухо, — и всё, что колонка скажет, озвучено впрок. Модель молчит."""
    luck = random.Random(seed)
    games, lines = table(random.Random(seed)), set(ZOO.lines().values())
    reply, moves = games.say(luck.choice(["угадай животное", "загадал зверя, спрашивай"])), 0
    while reply.asks and moves < 300:
        assert _spoken(reply, lines) and set(_spoken(reply, lines)) <= lines, reply
        meaning, phrase = luck.choice(sorted(games.expects()))
        if meaning in ("stop", "give", "no") and luck.random() < 0.7:  # а то и до догадки не дойдёт
            continue
        reply, moves = games.say(phrase), moves + 1
        assert reply, phrase
    assert set(_spoken(reply, lines)) <= lines


@pytest.mark.parametrize("before, state", [
    ([], sz._ON_READY), (["готово"], sz._ON_QUESTION), (["готово", "сдавайся"], sz._SECRETS),
    (["готово", "сдавайся", "секрет"], sz._ON_MORE)])
def test_every_answer_the_ear_knows_is_understood(table, before, state):
    for meaning, phrase in state:
        games = table()
        for said in ("угадай животное", *before):
            asked = games.say(said).say
        assert (meaning, phrase) in games.expects()
        told = games.say(phrase)
        assert told and (told.say == asked) is (meaning == "again"), phrase
        assert sz._SAY_IT not in told.say or meaning == "back", phrase  # возвращаться ещё некуда
        if meaning in ("yes", "no", "half") and state is sz._ON_QUESTION:
            assert [*games._game._told.values()] == [{"yes": "+", "no": "-", "half": "~"}[meaning]], phrase


def test_guess_is_judged_by_ear(table):
    for meaning, phrase in sz._ON_GUESS:
        games = table()
        reply = games.say("загадал зверя, спрашивай")
        while games.expects() is not sz._ON_GUESS:
            reply = games.say(_answer(games.zoo, "жираф", reply.say))
        told = games.say(phrase).say
        assert ("Ура" in told) is (meaning == "yes") and ("Хорошо" in told) is (meaning == "stop"), phrase


def test_beast_is_named_by_ear(table):
    games = table()
    for said in ("угадай животное", "готово", "сдавайся"):
        games.say(said)
    names = dict(games.expects())
    assert set(names) == {*games.zoo.names, "secret"} and ("кошка", "котенок") in games.expects()
    assert all(games.zoo.find(phrase.split()) == name for name, phrase in games.zoo.called())


def test_what_is_voiced_ahead():
    lines = ZOO.lines()
    assert 300 < len(lines) < 400 and len(set(lines.values())) == len(lines)
    assert all(key.startswith(sz.AHEAD) and len(line) < 70 for key, line in lines.items())
    assert {"Это белый медведь?", "Мимо!", "Вопросов — двенадцать.", "Загадал?"} <= set(lines.values())


def test_gives_up_and_knows_it(table):
    """Сдалась, а зверь-то знакомый."""
    games = table(random.Random(3))
    games.say("угадай животное")
    games.say("готово")
    reply = games.say("сдаёшься?")
    assert reply.say == "Сдаюсь! Кто это был?"
    reply = games.say("это был пингвин")
    assert reply.say == "Пингвин! Знаю такого, а не догадался. Ещё раз?" and reply.show == "figure пингвин"


def test_what_it_thought(table):
    games = table()
    games.say("угадай животное")
    reply = games.say("готово")
    while not any(reply.say.endswith(question) and marks.get("заяц") == "+" for question, marks in games.zoo.questions):
        reply = games.say("не знаю")
    thought = reply.say[:-1]
    games.say("нет")
    assert games.say("это заяц").say.startswith(f"Заяц! Знаю такого, а не догадался. А я думал: {thought[0].lower()}{thought[1:]}.")


def test_unknown_beast_is_remembered(table):
    """Вомбата в таблице нет: назвали — запомнила, и в другой раз угадала. После перезапуска — тоже."""
    games = table(random.Random(1), вомбат="вомбат")
    answers = {"У него четыре ноги?": "да", "У него есть шерсть?": "да", "Оно живёт в норе?": "да", "Оно живёт в Австралии?": "да"}

    def play(games):
        games.say("угадай животное")
        reply = games.say("готово")
        while "Кто это был" not in reply.say and "Ура" not in reply.say:
            question = reply.say.rpartition(". ")[2].rpartition("! ")[2]
            reply = games.say("да" if question == "Это вомбат?" else answers.get(question, "нет"))
        return reply

    assert play(games).say.endswith("Сдаюсь! Кто это был?")
    reply = games.say("это был вомбат")
    assert reply.say.startswith("Вомбат! Такого я не знал. Запомню, в другой раз угадаю.") and reply.show == "figure вомбат"
    assert "вомбат" in games.zoo.names
    assert play(table(random.Random(2))).say.startswith("Ура, угадал! Это вомбат.")


@pytest.mark.parametrize("named, told", [("нет", "Такого зверя я не знаю. Ещё раз?"), ("", "Связь подвела. Скажи ещё раз: кто это был?"),
                                         ("утконос", "Утконос! Знаю такого, а не догадался. Ещё раз?")])
def test_who_it_was_is_not_clear(table, named, told):
    games = table(абырвалг=named)
    games.say("угадай животное")
    games.say("готово")
    games.say("сдавайся")
    assert games.say("абырвалг").say == told
    assert "абырвалг" not in games.zoo.names


def test_party_after_party(table):
    games = table(random.Random(4))
    _guess(games, "кошка")
    assert games.say("давай").say == "Загадывай нового зверя. Готово?"
    games.say("готово")
    assert games.say("хватит").say == "Зверей было два, угадано — один."
    assert games.say("спасибо") is None and not games.patience()


def test_wrong_guess_and_the_right_name_at_once(table):
    """«Это кошка?» — «Нет, это рысь!»"""
    games = table()
    games.say("угадай животное")
    reply = games.say("готово")
    while not reply.say.endswith("Это кошка?"):
        reply = games.say(_answer(games.zoo, "кошка", reply.say))
    assert games.say("нет, это рысь").say.startswith("Рысь! Знаю такого, а не догадался.")


def test_it_gives_up_after_four_misses(table):
    games = table(random.Random(2))
    games.say("угадай животное")
    reply, missed = games.say("готово"), 0
    while "Кто это был" not in reply.say:
        guess = reply.say.rpartition("Это ")[2].rstrip("?") in games.zoo.names
        missed += guess
        reply = games.say("нет" if guess else _answer(games.zoo, "жираф", reply.say))
    assert missed == sz.MISSES and reply.say == "Мимо. Сдаюсь! Кто это был?"
    assert games.say("не скажу").say == "Хорошо, пусть будет секрет. Ещё раз?"


def test_she_has_one_in_mind(table):
    games = table(живёт_дома="да", лает="нет", белая="иногда", пошли_обедать="мимо", собака="нет")
    reply = games.say("загадай животное")
    assert reply.say == "Загадал животное! Спрашивай, а я отвечу: да или нет. Угадаешь, кто это?" and reply.asks
    assert games.say("она живёт дома?").say in PHRASES["game_yes"]
    assert games.say("она лает").say in PHRASES["game_no"]
    assert games.say("она белая").say == "Бывает и так, и так."
    assert games.say("пошли обедать").say == "" and games.patience() == sz.PATIENCE_S
    assert "«да» или «нет»" in games.say("где она живёт").say
    assert games.say("это собака?").say == "Нет, это не собака."
    reply = games.say("это кошка!")
    assert reply.say == "Верно, это кошка! Вопросов — пять. Ещё раз?" and reply.show == "figure кошка"


@pytest.mark.parametrize("name, question, told", [
    ("сова", "он летает?", "да"), ("сова", "а оно умеет летать", "да"), ("кошка", "у неё есть рога", "нет"),
    ("ёж", "он колючий?", "да"), ("слон", "он живёт в Африке", "да"), ("слон", "серый", "да"), ("кошка", "она рыжая?", "иногда"),
    ("акула", "он живёт в воде", "да"), ("кошка", "это домашнее животное", "да"), ("заяц", "у него длинные уши", "да"),
    ("пингвин", "он не летает?", ""), ("кошка", "она говорит мяу", ""), ("кошка", "это", "")])
def test_plain_questions_need_no_model(name, question, told):
    assert ZOO.knows(name, sz.words_of(question)) == told


def test_answer_from_the_table_is_at_once(table):
    games = table()
    games.say("загадай животное")
    reply = games.answered("у неё есть рога?")
    assert reply.later is None and reply.say in PHRASES["game_no"] and reply.asks


def test_almost(table):
    games = table(медведь="да")
    games.say("загадай животное")
    games._game.name = "белый медведь"
    assert games.say("медведь").say == "Тепло! А кто именно?"
    assert games.say("белого медведя").say.startswith("Верно, это белый медведь!")


def test_hints_and_giving_up(table):
    games = table()
    games.say("загадай животное")
    hints = [games.say("подскажи").say for _ in range(5)]
    assert hints[-1] == "Начинается на «К»." and all(hint[-1] == "." for hint in hints) and len(set(hints)) == 5
    assert "сдаюсь" in games.say("подскажи").say
    assert games.say("сдаёмся") == sg.Reply("Это кошка! Ещё раз?", "figure кошка", asks=True)
    assert games.say("нет, хватит").say == "Хорошо, в другой раз."


def test_judge_did_not_answer(table):
    games = table()
    games.say("загадай животное")
    assert games.say("оно говорит мяу").say == "Связь подвела. Повтори вопрос."
    assert games.say("включи музыку") is None


def test_from_the_menu(table):
    games = table()
    assert "твоё животное" in games.say("давай поиграем").say
    assert "вслух не говори" in games.say("в животных").say
    games = table()
    games.say("давай поиграем")
    assert "Загадал животное" in games.say("загадай животное").say


def test_old_release_without_the_table(tmp_path):
    zoo = sz.Zoo(tmp_path, log=lambda line: None, judged=lambda text: "", named=lambda text: "")
    assert sg.Games(lambda line: None, zoo=zoo).asked("угадай животное") is None
