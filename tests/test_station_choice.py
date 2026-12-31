"""«Найди подкаст про Китай» — три варианта, и дальше разговор: «второй», «ещё», «расскажи про первый»."""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_choice as sc  # noqa: E402
import station_media as media  # noqa: E402
from station_media import PODCAST, RADIO, TALE, Offline, Show  # noqa: E402

SHELF = """\
Лаовайкаст|1|https://a/1|жизнь в Китае глазами старожилов|китай,культура,китайский язык|все|беседа|4
Китайский с нуля|2|https://a/2|слова и фразы для начинающих|китайский язык,уроки китайского|все|уроки|4
Диалоги на китайском|3|https://a/3|диалоги с носителем|китайский язык,диалоги|все|уроки|4
Китайская палочка|4|https://a/4|обычаи и праздники Китая|китай,традиции,китайский язык|все|беседа|3
Просто космос|5|https://a/5|о планетах и звёздах|космос,астрономия|все|лекция|5
Полка|6|https://a/6|редакторы говорят о книгах|книги,литература|все|беседа|5
Кинопоиск|7|https://a/7|о том, как снимают кино|кино,фильмы|все|беседа|5
Веснушка|8|https://a/8|истории о девочке и чайнике|сказки,дети|дети|сказки|4
"""
RADIO_KIT = """\
Релакс ФМ|http://b/1|спокойная тихая|спокойная музыка
Радио Рекорд, Рекорд|http://b/2|электронная танцевальная|бодрая танцевальная музыка
Вести ФМ|http://b/3|новости|новости весь день
"""
WORLD = """\
Токио Сити Поп|http://b/4|япония японская поп|японский сити-поп
Сакура|http://b/5|япония японская спокойная|тихая японская музыка
"""


class _Room:
    """Колонка, которая предлагает: что включила, чего искала в сети; ``clock`` — часы."""

    def __init__(self, folder: Path) -> None:
        for name, text in (("shelf.txt", SHELF), ("radio.txt", RADIO_KIT), ("world.txt", WORLD)):
            (folder / name).write_text(text, encoding="utf-8")
        self.played, self.searched, self.apple, self.now = [], [], [], 100.0
        self.choice = sc.Choice(folder, lambda line: None, self._play, lambda what: f"ищу {what}", self._search,
                                self._latest, lambda: self.now)

    def _play(self, show: Show, others: list) -> str:
        self.played.append((show.title, len(others)))
        return f"Включаю «{show.title}»."

    def _search(self, words: str) -> list:
        self.searched.append(words)
        if self.apple is None:
            raise Offline("нет сети")
        return self.apple

    def _latest(self, show: Show) -> list:
        if self.apple is None:
            raise Offline("нет сети")
        return ["Урок один", "Урок два"]

    def say(self, *phrases: str) -> str:
        """Сказать фразы подряд; ответ — на последнюю, а не о том она — ``"—"``."""
        told = ""
        for phrase in phrases:
            wish = self.choice.asked(phrase)
            told = self.choice.do(wish) if wish else "—"
        return told


@pytest.fixture
def room(tmp_path, monkeypatch) -> _Room:
    monkeypatch.setattr(sc.random, "choice", lambda ways: ways[0])
    monkeypatch.setattr(sc.random, "shuffle", lambda rows: None)
    return _Room(tmp_path)


@pytest.mark.parametrize("phrase, kind, what", [
    ("найди подкаст про китайский язык", PODCAST, "китайский язык"),
    ("Подбери мне подкасты о космосе", PODCAST, "космосе"),
    ("посоветуй какой-нибудь интересный подкаст", PODCAST, ""), ("есть подкасты про рыбалку?", PODCAST, "рыбалку"),
    ("а какие есть подкасты про историю", PODCAST, "историю"), ("поищи исторические подкасты", PODCAST, "исторические"),
    ("предложи радио поспокойнее", RADIO, "поспокойнее"), ("посоветуй японское радио", RADIO, "японское"),
    ("какие станции есть с джазом", RADIO, "с джазом"), ("посоветуй сказку для дочки", TALE, "для дочки"),
    ("найди подкаст для детей про животных", PODCAST, "для детей про животных"),
    ("что послушать?", "", ""), ("что можно послушать в дороге", "", "в дороге"), ("что посоветуешь послушать", "", ""),
    ("посоветуй что-нибудь послушать про космос", "", "про космос"),
    ("найди что-нибудь послушать детям", "", "детям"), ("посоветуй что-нибудь на ужин", None, ""),
    ("включи подкаст про космос", None, ""), ("включи радио джаз", None, ""), ("найди маму", None, ""),
    ("найди рецепт блинов", None, ""), ("какая погода", None, ""), ("посоветуй фильм", None, ""),
    ("что посоветуешь на ужин", None, ""), ("радио погромче", None, ""), ("какие новости", None, ""),
])
def test_what_is_a_request_to_offer(room, phrase, kind, what):
    """«Включи» включает сразу, а «найди» рецепт или маму — не к проигрывателю."""
    wish = room.choice.asked(phrase)
    assert (wish and (wish.kind, wish.what)) == (None if kind is None else (kind, what))


def test_three_are_named_and_the_second_is_played(room):
    said = room.say("найди подкаст про китайский язык")
    assert said.splitlines() == [
        "Первый — «Китайский с нуля»: слова и фразы для начинающих.",
        "Второй — «Диалоги на китайском»: диалоги с носителем.",
        "Третий — «Лаовайкаст»: жизнь в Китае глазами старожилов.", "Какой включить?"]
    assert room.choice.asking() and not room.choice.asking() and not room.searched
    assert room.say("давай второй") == "Включаю «Диалоги на китайском»."
    assert room.played == [("Диалоги на китайском", 3)] and room.say("второй") == "—"


@pytest.mark.parametrize("answer, title", [
    ("первый", "Китайский с нуля"), ("Номер два, пожалуйста", "Диалоги на китайском"), ("три", "Лаовайкаст"),
    ("последний", "Лаовайкаст"), ("включи диалоги", "Диалоги на китайском"), ("ну давай лаовайкаст", "Лаовайкаст"),
    ("любой", "Китайский с нуля"), ("всё равно", "Китайский с нуля"), ("давай", "Китайский с нуля"),
    ("на твой вкус", "Китайский с нуля")])
def test_answer_in_any_words(room, answer, title):
    room.say("найди подкаст про китайский язык", answer)
    assert room.played == [(title, 3)]


def test_more_until_there_is_nothing(room):
    assert room.say("найди подкаст про китайский язык", "ещё") == (
        "Есть один вариант. «Китайская палочка»: обычаи и праздники Китая. Включить?")
    assert room.say("не то").startswith("Больше ничего похожего нет.") and room.choice.asking()
    assert room.say("ладно") == "Включаю «Китайская палочка»."


def test_one_is_told_about_in_more_words(room):
    told = room.say("найди подкаст про китайский язык", "а расскажи поподробнее про второй")
    assert told == (
        "«Диалоги на китайском»: диалоги с носителем. Последние выпуски: «Урок один» и «Урок два». Включить?")
    room.apple = None
    assert room.say("а что за первый") == "«Китайский с нуля»: слова и фразы для начинающих. Включить?"
    assert room.say("второй") == "Включаю «Диалоги на китайском»."


@pytest.mark.parametrize("then, played", [
    ("ещё", []), ("давай", []), ("включи второй", ["Диалоги на китайском"])])
def test_another_talk_in_between(room, then, played):
    """Заговорили о другом — «ещё» и «давай» уже не о подкастах, а «включи второй» — о них."""
    assert room.say("найди подкаст про китайский язык", "какая погода") == "—"
    room.say(then)
    assert [title for title, _ in room.played] == played


def test_question_does_not_wait_forever(room):
    room.say("найди подкаст про китайский язык")
    room.now += sc.NEAR_S
    assert room.say("второй") == "—"


def test_no_thanks(room):
    assert room.say("посоветуй подкаст", "никакой") == "Хорошо." and room.say("первый") == "—" and not room.played


def test_what_there_is_at_all(room):
    """Перечислять тысячу незачем: вопрос — о теме, и ответ на него понятен без «найди»."""
    assert "Скажи тему" in room.say("какие у тебя есть подкасты?") and room.choice.asking()
    assert room.say("космос") == "Есть один вариант. «Просто космос»: о планетах и звёздах. Включить?"
    assert "Назови страну" in room.say("какие есть радио")
    assert room.say("япония").splitlines()[0] == "Первая — «Токио Сити Поп»: японский сити-поп."


def test_anything_good_is_a_podcast_or_two_and_a_station(room):
    said = room.say("что послушать?")
    assert "радио «Релакс ФМ»: спокойная музыка." in said and len(said.splitlines()) == 4
    assert not set(room.say("что послушать?").split("«")) & {"Просто космос»: о планетах и звёздах.\nВторой — "}


@pytest.mark.parametrize("phrase, title", [("найди радио рекорд", "Радио Рекорд"), ("найди подкаст полка", "Полка")])
def test_called_by_its_name_it_is_played_at_once(room, phrase, title):
    assert room.say(phrase) == f"Включаю «{title}»."


def test_what_is_not_on_the_shelf_is_looked_for(room):
    room.apple = [Show(PODCAST, "Мир рыбалки", "https://c/1", "", 90), Show(PODCAST, "Клёв", "https://c/2", "", 91)]
    assert room.say("найди подкаст про рыбалку").splitlines()[:2] == ["Первый — «Мир рыбалки».", "Второй — «Клёв»."]
    assert room.searched == ["рыбалку"]
    assert room.say("найди подкаст про космос").splitlines()[1] == "Второй — «Мир рыбалки»."  # своих мало — и чужие
    room.apple = None
    assert room.say("найди подкаст про рыбалку").startswith("Такого я не нашёл")
    assert room.say("найди подкаст про космос").startswith("Есть один вариант. «Просто космос»")
    assert room.say("найди радио гренландии") == "ищу гренландии"


def test_model_offers_too(room):
    said = room.choice.suggest("song", "китайский язык")
    assert said.startswith("Первый — «Китайский с нуля»") and "\n" not in said and room.choice.asking()


def test_installation_without_the_world(tmp_path):
    (tmp_path / "radio.txt").write_text(RADIO_KIT, encoding="utf-8")
    assert [show.title for show, _ in media.stations(tmp_path, "")] == ["Релакс ФМ", "Радио Рекорд"]


def test_real_kit_answers_the_road(monkeypatch):
    """Просьбы из машины 30.12 — на настоящей полке."""
    real = types.SimpleNamespace(played=[])
    choice = sc.Choice(ROOT / "assets" / "player", print, lambda show, others: real.played.append(show) or "", str,
                       lambda words: [], lambda show: [])
    for phrase in ("найди подкаст про китайский язык", "подбери подкаст про космос", "найди радио индии",
                   "посоветуй сказку на ночь", "что послушать в дорогу"):
        said = choice.do(choice.asked(phrase))
        assert len(said.splitlines()) == 4 and len(said) < 420, said
    choice.do(choice.asked("третий"))
    assert len(real.played) == 1
