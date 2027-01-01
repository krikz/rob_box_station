"""«Контакт»: буква открывается за слово хором, колонка мешает в меру, а пока играют без неё — молчит."""
import asyncio
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_contact as sc  # noqa: E402
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402
from station_offline import PHRASES  # noqa: E402
from station_words import same, words_of  # noqa: E402

WORDS = Path(__file__).resolve().parents[1] / "assets" / "contact.txt"
PLANE = "самолёт = летает над облаками"


class _Luck(random.Random):
    """Загадано то, что назвали; дальше — первое из списка."""

    def __init__(self, *drawn) -> None:
        super().__init__(0)
        self.drawn = list(drawn)

    def choice(self, items):
        return self.drawn.pop(0) if self.drawn else items[0]


@pytest.fixture
def table(monkeypatch):
    """Партия: фраза за фразой; на «думаю» — то, что надумала."""
    monkeypatch.setattr(sc, "GUESSES", 0.0)

    def play(*drawn, guess=lambda clue, letters, heard="": ""):
        games = sg.Games(lambda line: games.log.append(line), luck=_Luck(*drawn or (PLANE,)), contact=WORDS, guess=guess)
        games.log = []

        def say(text, called=False):
            reply = games.answered(text, called) or games.asked(text)
            return reply.later() if reply and reply.later else reply

        games.say = say
        return games

    return play


def _contact(games, word: str) -> sg.Reply:
    """Объяснили, крикнули, сказали хором."""
    games.say("это такая штука на колёсах, у неё руль")
    assert games.say("Контакт!").say in PHRASES["game_count"]
    return games.say(word)


@pytest.mark.parametrize("text", ["играем в контакт", "Давай поиграем в контакт!", "давай сыграем ВКонтакте", "игра контакт",
                                  "а давай в игру контакт поиграем" , "сыграем с нами в контакт пожалуйста"])
def test_the_game_is_asked_for(table, text):
    games = table()
    if text == "а давай в игру контакт поиграем":
        assert games.say(text) is None, "так её не просят: пусть разберёт модель"
        return
    reply = games.say(text)
    assert reply.say.startswith("Загадал слово на «С»!") and reply.show == "letter С" and reply.asks
    assert "самол" not in reply.say and games.patience() == sc.PATIENCE_S


@pytest.mark.parametrize("text", ["зайди вконтакте", "дай контакт Маши", "запиши контакт", "что такое контакт"])
def test_it_is_not_about_the_game(text):
    assert not sc.asked(text)


def test_a_letter_for_every_contact(table):
    games = table()
    games.say("играем в контакт")
    assert games.say("Это с рулём, на нём катаются дети").say == "Кто понял? Кричите «контакт»!"
    assert games.say("Контакт!").say == "Раз, два, три!"
    reply = games.say("Самокат!")
    assert reply == sg.Reply("Есть контакт: «самокат»! Открываю букву. Теперь у вас «СА».", "letter А", asks=True)
    assert _contact(games, "сапог сапог").say.endswith("«САМ».")  # хор облако слышит и дважды
    assert _contact(games, "Самовар").say.endswith("«САМО».")
    reply = games.say("это самолёт?")
    assert reply == sg.Reply("Да! Я загадал слово «самолёт». Победа ваша! Контактов — три.", "won")
    assert not games.patience() and games.say("это самолёт") is None


def test_the_second_game_goes_without_the_rules(table):
    games = table(PLANE, "барабан = по нему бьют палочками")
    games.say("играем в контакт")
    games.say("сдаёмся")
    assert games.say("ещё раз").say == "Загадал новое. Первая буква — «Б». Объясняйте!"


def test_while_they_play_without_her_she_keeps_silent(table):
    games = table()
    games.say("играем в контакт")
    games.say("на нём ездят по двору")
    for chat in ("ну такое, с двумя колёсами", "а, я поняла, кажется", "ой"):
        reply = games.say(chat)
        assert reply.say == "" and reply.asks and games.asking()
    assert "слушаю дальше" in games.log[-1]
    _contact(games, "самокат")
    assert games.say("а это зверь с большими ушами").say == "", "напоминать, что кричать, надо один раз"


def test_contact_is_heard_even_if_the_clue_was_not(table):
    games = table()
    games.say("играем в контакт")
    assert games.say("есть контакт").say in PHRASES["game_count"]
    assert "«СА»" in games.say("раз два три сумка").say


@pytest.mark.parametrize("said", ["Контракт!", "в контакте", "контакты", "вконтакте"])
def test_the_shout_is_known_as_the_cloud_hears_it(said):
    assert sc.shouted(words_of(said)) and not sc.shouted(words_of("он контактный, как кот"[:3]))


def test_different_words_are_not_a_contact(table):
    games = table()
    games.say("играем в контакт")
    reply = _contact(games, "самокат сумка")
    assert "разные" in reply.say and "«С»" in reply.say
    assert "«СА»" in _contact(games, "самокат").say, "ни одно из них не сгорело"


def test_they_own_up_and_the_letter_is_closed(table):
    """Два разных слова разом облако слышит одним: верим игрокам."""
    games = table()
    games.say("играем в контакт")
    assert "«СА»" in _contact(games, "самогонки").say
    reply = games.say("нет, у нас были разные слова")
    assert reply == sg.Reply("Спасибо за честность! Закрываю букву, снова «С».", "letter С", asks=True)
    assert "«СА»" in _contact(games, "сумка").say
    games.say("у неё хобот и большие уши")
    assert "«СА»" in games.say("не совпало").say, "признаются сразу после буквы, а не через ход"


def test_the_word_was_not_heard(table):
    games = table()
    games.say("играем в контакт")
    again = _contact(games, "лиса")
    assert "Ещё раз хором" in again.say and again.hot, "и слушать сразу, как договорит"
    assert "другое слово" in games.say("эээ").say
    assert "«СА»" in _contact(games, "собака").say


def test_first_letters_are_lost_in_the_chorus(table):
    """Живая проба 1.01.2027: хором «гриб» облако услышало как «рыб», «голова» — как «алава». Объяснение помогает."""
    asked = []
    games = table("город = большой, там много улиц", guess=lambda *told: asked.append(told) or "голова")
    games.say("играем в контакт")
    games.say("ею думают, на ней растут волосы")
    games.say("контакт")
    assert games.say("Алава").say == "Есть контакт: «голова»! Открываю букву. Теперь у вас «ГО»."
    assert asked == [("ею думают, на ней растут волосы", "Г")], "догадалась, пока считала: второй раз не спрашивали"
    games.say("это где много машин")
    games.say("контакт")
    assert "Не расслышал" in games.say("мама").say, "а тут и с объяснением не понять"
    games = table(PLANE, guess=lambda *told: "самолет")
    games.say("играем в контакт")
    assert "Победа ваша" in _contact(games, "амалёт").say


def test_word_heard_almost_right_is_named_right(table):
    """Хором «река» пришла как «рега»: повторять за облаком незачем."""
    games = table("робот = железный и умный", guess=lambda *told: "река")
    games.say("играем в контакт")
    games.say("широкая, течёт к морю, контакт!")
    assert games.say("Рега").say.startswith("Есть контакт: «река»!")
    games.say("это цветок с шипами")
    games.say("контакт")
    assert games.say("Роза").say.startswith("Есть контакт: «роза»!"), "не похоже на догадку — верим тому, что слышно"


def test_they_went_on_explaining_instead(table):
    games = table()
    games.say("играем в контакт")
    games.say("контакт")
    assert games.say("ой, нет, это такое большое и серое, с хоботом").say == "Кто понял? Кричите «контакт»!"
    assert games.say("контакт").hot


def test_the_same_word_twice(table):
    games = table()
    games.say("играем в контакт")
    _contact(games, "сапог")
    assert _contact(games, "сапоги").say == "Слово «сапоги» уже было. Ещё на «СА»!"


def test_nobody_understood(table):
    games = table()
    games.say("играем в контакт")
    games.say("это такое зелёное и шуршит")
    assert games.say("никто не понял").say == "Тогда другое слово на «С»."
    games.say("у него хвост и усы, ловит мышей")
    assert games.say("нет").say == "Тогда другое слово на «С»."


def test_she_interferes_but_not_at_once(table, monkeypatch):
    monkeypatch.setattr(sc, "GUESSES", 1.0)
    asked = []
    games = table(guess=lambda *told: asked.append(told) or "самокат")
    monkeypatch.setattr(sc, "GUESSES", 1.0)
    games.say("играем в контакт")
    assert "Кто понял" in games.say("он железный, на нём варят чай").say and not asked, "первое объяснение не трогает"
    games.say("никто")
    reply = games.say("на нём катаются дети")
    assert reply.say == "Стойте, я догадался! Это «самокат»?" and asked == [("на нём катаются дети", "С")]
    assert games.say("да").say == "Ха! Тогда другое слово на «С»."
    assert games.say("его надевают на ногу").say == "", "и сразу после своей догадки — тоже"
    assert "уже было" in [games.say("контакт"), games.say("самокат")][1].say


def test_she_was_wrong(table, monkeypatch):
    games = table(guess=lambda *told: "сундук")
    monkeypatch.setattr(sc, "GUESSES", 1.0)
    games.say("играем в контакт")
    games.say("в нём хранят клад")
    games.say("никто")
    games.say("туда складывают вещи")
    assert games.say("нет, не угадал").say == "Эх, мимо. Кто понял?"
    assert games.say("контакт").say in PHRASES["game_count"]


@pytest.mark.parametrize("word", ["", "самолет", "самолеты"])
def test_she_does_not_name_her_own_word(table, monkeypatch, word):
    games = table(guess=lambda *told: word)
    monkeypatch.setattr(sc, "GUESSES", 1.0)
    games.say("играем в контакт")
    games.say("это с крыльями")
    games.say("никто")
    assert games.say("летает выше птиц").say == ""


def test_hint_letters_rules_and_the_end(table):
    games = table()
    games.say("играем в контакт")
    _contact(games, "самокат")
    assert games.say("подскажи").say == "Моё слово: летает над облаками. Начинается на «СА»."
    assert games.say("какая у нас буква?").say == games.say("какие буквы открыты", True).say == "Открыто «СА»."
    assert "не называет" in games.say("а как играть?").say
    assert games.say("это сапог?").say == "Нет, у меня другое слово." and games.say("сумка").say == ""
    assert games.say("хватит") == sg.Reply("Я загадал слово «самолёт». Контактов — один.")
    assert games.answered("сумка") is None


def test_other_requests_are_not_a_move(table):
    games = table()
    games.say("играем в контакт")
    assert games.say("включи музыку погромче") is None
    assert games.say("контакт").say in PHRASES["game_count"], "поговорили о другом — и сыграли дальше"
    games.say("сумка")
    assert games.say("какая погода завтра", True) is None, "по имени — это вопрос"


def test_the_whole_word_is_open(table):
    games = table("сок = его выжимают из яблок")
    games.say("играем в контакт")
    assert "«СО»" in _contact(games, "сумка").say
    last = _contact(games, "сокол")
    assert last.show == "won" and "всё слово открыто: «сок»" in last.say


def test_words_are_fit_for_the_game():
    """Загаданное знает ребёнок, подсказка его не называет, и первых букв хватит на игру."""
    rows = [line.split(" = ") for line in WORDS.read_text(encoding="utf-8").splitlines() if line and line[0] != "#"]
    words = [word for word, _hint in rows]
    assert len(words) == len(set(words)) > 60 and all(word.isalpha() and word.islower() and len(word) > 4 for word in words)
    for word, hint in rows:
        assert hint[0].islower() and hint[-1] not in ".!" and len(hint) < 70
        assert not any(same(words_of(word)[0], one) for one in words_of(hint)), (word, hint)


@pytest.mark.parametrize("answer, word", [("самокат", "самокат"), ("Самокат.", "самокат"), ("нет", ""), ("это самокат", ""),
                                          ("лодка", ""), (OSError("связь"), "")])
def test_the_model_only_guesses(monkeypatch, answer, word):
    def think(question):
        assert "«СА»" in question and "на нём катаются" in question
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(sc.station_deepseek, "asker", lambda *_args, **_given: think)
    assert sc.guesser()("на нём катаются", "СА") == word
    monkeypatch.setattr(sc.station_deepseek, "asker", lambda *_args, **_given: None)
    assert sc.guesser()("на нём катаются", "СА") == sc.guesser()("на нём катаются", "СА", "амокат") == ""


@pytest.mark.parametrize("heard, word, fits, could", [
    ("алава", "голова", False, True), ("рыб", "гриб", False, True), ("кайф", "карта", False, True),
    ("рега", "река", True, True), ("конь", "кот", True, True), ("самакат", "самокат", True, True),
    ("роза", "рыба", True, False), ("санки", "самокат", True, False), ("лиса", "гора", False, False),
    ("мама", "голова", False, False), ("эээ", "гриб", False, False)])
def test_what_was_heard_must_sound_alike(heard, word, fits, could):
    """Модель по объяснению знает, что должны были сказать. Сказали не то — это не контакт."""
    assert sc.alike(heard, word, fits) is could


# ------------------------------------------------------------------ в разговоре


def _live(said: list, shown: list) -> SimpleNamespace:
    async def drain():
        said.append("…")

    return SimpleNamespace(_ring=SimpleNamespace(set=shown.append), silent=False, earcon=lambda: said.append("щёлк"),
                           answer=lambda asked, words: said.append(words), drain=drain, light=None, games=None,
                           closely=lambda: said.append("вплотную"))


def test_a_quiet_move_makes_no_sound():
    said, shown = [], []
    live = _live(said, shown)
    assert asyncio.run(sh.play_move(live, "ну такое", sg.Reply("", asks=True)))
    assert live.silent and not said and not shown


def test_a_move_thought_over_is_told_when_it_is_ready():
    said, shown = [], []
    live = _live(said, shown)
    move = sg.Reply("", asks=True, later=lambda: sg.Reply("Это «самокат»?", asks=True))
    assert asyncio.run(sh.play_move(live, "на нём катаются", move))
    assert said == ["щёлк", "Это «самокат»?", "…"] and shown == ["think"] and not live.silent


def test_after_the_count_she_listens_at_once():
    """«Три!» — и кричат вплотную: ждать эхо и чистить очередь микрофона нельзя, начало слова пропадёт."""
    said, shown = [], []
    assert asyncio.run(sh.play_move(_live(said, shown), "контакт", sg.Reply("Раз, два, три!", asks=True, hot=True)))
    assert said == ["вплотную", "щёлк", "Раз, два, три!", "…"]

    class _Mic:
        muted, caught, flushed = True, False, 0

        def flush(self):
            self.flushed += 1

    voice, mic = object.__new__(sh.Voice), _Mic()
    voice.hot = True
    asyncio.run(voice._listen_again(mic))
    assert (mic.muted, mic.caught, mic.flushed, voice.hot) == (False, True, 0, False)
    mic = _Mic()
    asyncio.run(voice._listen_again(mic))
    assert (mic.muted, mic.caught, mic.flushed) == (False, False, 1), "следующую фразу — как обычно"
