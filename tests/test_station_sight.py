"""Снимок из статьи: то самое имя — и снимок, а нет — пусто. Картинка, которую прислали: что на ней и что о ней
спросили. Сети здесь нет."""

import json
import sys
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from station_company import TRAITS  # noqa: E402
from station_sight import Sitter, address, asks, called, photo_of, seen  # noqa: E402

JPEG, PNG, SOURCE = b"\xff\xd8\xff\xe0photo", b"\x89PNG\r\n\x1a\n", "https://upload.wikimedia.org/thumb/400px-lighthouse"
#: Так отвечает зрячая модель: человеку, художнику и близко ли снято.
CAT = "Кот сидит на заборе.\nDraw a gray tabby cat sitting on a fence, green eyes.\nwhole"
MAN = "Line 1: Мужчина говорит по телефону\nLine 2: Worried man, black hair, holding a beige phone.\nLine 3: Face"
PAIR = "Пара гуляет под дождём.\nA man and a woman walk in the rain.\ngroup"
WHO = 'Sure: ```json\n[{"who": "man", "hat": "cap", "hat_color": "red"}, {"who": "woman", "hair": "long"}]\n```'


def _wiki(page: dict, picture: bytes = JPEG):
    """Википедия, в которой одна страница: что спросили — в ``asked``."""
    asked = []

    def fetch(url: str) -> bytes:
        asked.append(url)
        return picture if url == SOURCE else json.dumps({"query": {"pages": [page]}}).encode()

    fetch.asked = asked
    return fetch


@pytest.mark.parametrize("picture, kind", [(JPEG, "image/jpeg"), (PNG, "image/png")])
def test_photo_of_the_article(picture, kind):
    wiki = _wiki({"title": "Маяк", "thumbnail": {"source": SOURCE}}, picture)
    assert photo_of("Маяк", wiki) == (kind, picture)
    asked = parse_qs(urlsplit(wiki.asked[0]).query)
    assert asked["titles"] == ["Маяк"] and asked["redirects"] == ["1"], "«Александрийская башня» приведёт к нему же"


@pytest.mark.parametrize("page", [
    {"title": "Ёж в сапогах", "missing": True}, {"title": "Маяк"},
    {"title": "Мир", "pageprops": {"disambiguation": ""}, "thumbnail": {"source": SOURCE}}])
def test_no_article_no_photo(page):
    """Похожую статью не ищем: ёж в сапогах — это не кот в сапогах."""
    assert photo_of(page["title"], _wiki(page)) == ("", b"")


def test_drawing_of_an_unknown_kind_is_not_a_photo():
    assert photo_of("Маяк", _wiki({"title": "Маяк", "thumbnail": {"source": SOURCE}}, b"<svg/>")) == ("", b"")


# ------------------------------------------------------------------ картинку прислали


class _Eyes:
    """Зрячая модель: что ответит по очереди. Вместо ответа может быть и сбой."""

    def __init__(self, *answers) -> None:
        self.answers, self.asked, self.log = list(answers), [], []

    def __call__(self, path: str, body: dict, within: float) -> dict:
        assert path == "coding_plan/vlm" and 0 < within <= 20
        self.asked.append(body)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"content": answer}

    def see(self, words: str = "", picture: bytes = JPEG):
        return seen(picture, words, self, self.log.append)


def test_picture_is_told_to_a_person_and_to_the_artist():
    cat = _Eyes(CAT)
    told = cat.see()
    assert told.line == "кот сидит на заборе" and told.look.endswith("sitting on a fence, green eyes")
    assert told.sitter == Sitter(address(JPEG), face=False) and cat.asked[0]["image_url"] == address(JPEG)
    assert _Eyes(MAN).see() == (
        "мужчина говорит по телефону", "Worried man, black hair, holding a beige phone", Sitter(address(JPEG), face=True))


def test_there_is_no_example_to_repeat():
    """Замер 31.12: с примером ответа модель на трёх снимках из четырнадцати вернула его — «рыжий кот на заборе» вместо
    ретривера, кролика с афиши и серой кошки."""
    eyes = _Eyes(CAT)
    eyes.see()
    assert not any("а" <= letter <= "я" for letter in eyes.asked[0]["prompt"].lower())


@pytest.mark.parametrize("words, told", [
    ("только ёлку", "«только ёлку»"), ("нарисуй это на нашей лампе", "«нарисуй это»"), ("на лампу!", None), ("", None)])
def test_what_is_written_under_the_picture_helps_to_choose(words, told):
    """«На лампе» из подписи зрячая модель поняла так, что кот на лампе и сидит (замер 31.12)."""
    eyes = _Eyes(CAT)
    eyes.see(words)
    asked = eyes.asked[0]["prompt"]
    assert ("The person who sent it wrote" in asked) is bool(told) and (told or "") in asked and "ламп" not in asked


def test_question_about_the_picture_is_answered():
    eyes = _Eyes("Это **попугай-ара**,\nскорее всего красный.")
    told = eyes.see("кто это?")
    assert told == ("Это попугай-ара, скорее всего красный.", "", None), "без разметки: чат её не поймёт"
    assert "«кто это?»" in eyes.asked[0]["prompt"] and "Line 1" not in eyes.asked[0]["prompt"]


@pytest.mark.parametrize("words, question", [
    ("что это", True), ("Кто это такой?", True), ("а какая это порода", True), ("сколько тут калорий", True),
    ("нравится?", True), ("чья это машина", True), ("что тут нарисовано?", True),
    ("", False), ("нарисуешь?", False), ("можно такое на лампу?", False), ("рисуй!", False), ("пусть танцует", False),
    ("что-нибудь новогоднее", False), ("это мой кот Барсик", False), ("какой-нибудь зимний фон", False)])
def test_question_or_a_wish(words, question):
    assert asks(words) is question


def test_model_is_asked_again():
    """Один вопрос из десяти в плохой час зависает или обрывается, а бывает, что вместо строк приходит пусто."""
    eyes = _Eyes(IncompleteRead(b"{"), "", CAT)
    assert eyes.see().line == "кот сидит на заборе" and len(eyes.asked) == 3
    blind = _Eyes(*[RuntimeError("1026 input new_sensitive")] * 9)
    assert blind.see() == ("", "", None) and len(blind.asked) == 3 and "1026" in blind.log[0]
    assert _Eyes().see(picture=b"%PDF-1.7") == ("", "", None), "не картинка — и спрашивать не о чем"


def test_everybody_in_the_picture_is_told_apart():
    """01.01: селфи вчетвером, а на лампе — «горстка цветных человечков». Спрашиваем о каждом."""
    eyes = _Eyes(PAIR, WHO)
    told = eyes.see()
    assert told.line == "пара гуляет под дождём" and told.sitter == Sitter(address(JPEG), False, (
        {"who": "man", "hat": "cap", "hat_color": "red"}, {"who": "woman", "hair": "long"}))
    first, second = (asked["prompt"] for asked in eyes.asked)
    assert "side by side" in second and "side by side" not in first and "wrote" not in second
    assert all(word in second for words in TRAITS.values() for word in words) and "их 2" in eyes.log[0]


def test_words_choose_who_of_them_to_draw():
    """«Только маму» — одна она и есть."""
    eyes = _Eyes(PAIR, '[{"who": "woman", "top": "red"}]')
    assert eyes.see("только маму, на лампу").sitter.people == ({"who": "woman", "top": "red"},)
    assert "wrote: «только маму,»" in eyes.asked[1]["prompt"] and "list only those" in eyes.asked[1]["prompt"]


@pytest.mark.parametrize("line", ["group", "Line 3: Group.", "**group**"])
def test_group_is_recognized(line):
    assert _Eyes(PAIR.replace("group", line), WHO).see().sitter.people


@pytest.mark.parametrize("answers", [
    (RuntimeError("1002 rate limit"),) * 2, ("I see two people.", "{}"), ("[1, 2]", "[]"), (IncompleteRead(b"["), "нет")])
def test_company_nobody_made_out(answers):
    """Не разобрал, кто из них кто, — нарисуют, как раньше, одной картинкой."""
    eyes = _Eyes(PAIR, *answers)
    told = eyes.see()
    assert told.line == "пара гуляет под дождём" and told.sitter.people == () and not told.sitter.face
    assert len(eyes.asked) == 3


def test_second_look_helps():
    eyes = _Eyes(PAIR, "Простите?", WHO)
    assert len(eyes.see().sitter.people) == 2


def _pixels(eyes, names: list):
    return seen(JPEG, "", eyes, eyes.log.append, lambda: names)


def test_pixel_picture_is_not_described_twice():
    """Точки с неё уже взяты: спрашивать о приметах каждого незачем, и «лицо ли это» — тоже всё равно."""
    eyes = _Eyes(PAIR)
    told = _pixels(eyes, ["розовый медведь", "рыжая кошка"])
    assert told.sitter == Sitter(address(JPEG), False, ("розовый медведь", "рыжая кошка")) and len(eyes.asked) == 1
    assert told.line == "пара гуляет под дождём" and told.look
    assert _pixels(_Eyes(MAN), ["дядя"]).sitter == Sitter(address(JPEG), False, ("дядя",))
    assert _pixels(_Eyes(MAN), []).sitter.face, "не пиксельная — как раньше"


def test_cloud_is_silent_and_the_dots_are_here():
    """Что на картинке, не сказал никто, а нарисовать её можно и так."""
    told = _pixels(_Eyes(*[RuntimeError("1002 rate limit")] * 3), ["рисунок 1"])
    assert told.line == "пиксельный рисунок" and told.look and told.sitter.people == ("рисунок 1",)


@pytest.mark.parametrize("answer, names", [
    ('["Розовый медведь.", "рыжая кошка"]', ["розовый медведь", "рыжая кошка"]),
    ('```json\n["Йо-йо", "кот | в сапогах"]\n```', ["йо-йо", "кот в сапогах"]),
    ('["медведь"]', None), ('["кот", "Кот"]', None), ('["кот", "..."]', None), ("Это медведь.", None),
    (TimeoutError("молчит"), None)])
def test_drawings_get_their_names(answer, names):
    """По имени их потом и поправляют: «убери кошку». Не назвала каждого своим — зовём по порядку."""
    eyes = _Eyes(answer)
    assert called(address(JPEG), 2, eyes, eyes.log.append) == (names or ["рисунок 1", "рисунок 2"])
    assert "2 separate drawings" in eyes.asked[0]["prompt"] and bool(eyes.log) is (names is None)


def test_answer_is_cleaned():
    """Иероглиф посреди русской строки и одна строка вместо трёх — было и такое (31.12)."""
    told = _Eyes("Мужчина держит另一руку за головой").see()
    assert told.line == told.look[:1].lower() + told.look[1:] == "мужчина держит руку за головой"
    assert told.sitter and not told.sitter.face


@pytest.mark.parametrize("picture, kind", [(JPEG, "jpeg"), (PNG, "png"), (b"RIFF\x10\0\0\0WEBPVP8X", "webp")])
def test_address_of_a_picture(picture, kind):
    """Стикер — это webp."""
    assert address(picture).startswith(f"data:image/{kind};base64,") and address(b"<svg/>") == ""
