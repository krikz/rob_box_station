"""Просьбы о подкасте, радио и книге: что понятно без модели и что — нет."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_media_ask import Order, asked  # noqa: E402


@pytest.mark.parametrize("text, kind, what, topic", [
    ("включи подкаст про искусственный интеллект", "podcast", "искусственный интеллект", True),
    ("Включи подкаст «Запуск завтра»", "podcast", "запуск завтра", False),
    ("включи свежий выпуск Запуск завтра", "podcast", "запуск завтра", False),
    ("поставь последний выпуск подкаста Подлодка", "podcast", "подлодка", False),
    ("хочу послушать подкаст о космосе", "podcast", "космосе", True),
    ("ну включи какой-нибудь подкаст, пожалуйста", "podcast", "", False),
    ("можешь включить подкаст про футбол?", "podcast", "футбол", True),
    ("включи радио джаз", "radio", "джаз", False), ("включи радио", "radio", "", False),
    ("поставь Наше радио", "radio", "наше", False), ("включи радиостанцию Европа Плюс", "radio", "европа плюс", False),
    ("включи станцию Бизнес ФМ", "radio", "бизнес фм", False), ("включи японское радио", "radio", "японское", False),
    ("найди мне радио Голос Кореи", "radio", "голос кореи", False),
    ("включи голос Кореи", "radio", "голос кореи", False), ("включи Голос Америки", "radio", "голос америки", False),
    ("включи музыку", "radio", "", False), ("включи спокойную музыку", "radio", "спокойную", False),
    ("включи какую-нибудь весёлую музыку", "radio", "веселую", False),
    ("включи музыку для сна", "radio", "для сна", False), ("включи советские песни", "radio", "советские", False),
    ("включи аудиокнигу Белые ночи", "book", "белые ночи", False), ("включи книгу Чехова", "book", "чехова", False),
    ("почитай мне книгу", "book", "", False),
    ("включи сказку", "tale", "", False), ("включи сказку про колобка", "tale", "колобка", True),
    ("включи сказку Золушка", "tale", "золушка", False)])
def test_what_to_turn_on(text, kind, what, topic):
    assert asked(text) == Order("start", kind, what, topic)


@pytest.mark.parametrize("text", ["включи джаз", "включи Европу Плюс", "включи огонь", "включи звёздное небо",
                                  "включи голос королевы"])
def test_radio_that_was_not_named_is_a_guess(text):
    """Радио это или лампа, решит список станций (``station_media.known_radio``)."""
    order = asked(text)
    assert order.kind == "radio" and order.guess


@pytest.mark.parametrize("text", [
    "расскажи сказку", "что такое подкаст", "спой песню про кота", "выключи лампу", "который час", "дальше", "пауза",
    "выключи", "выключен", "следующий", "назад", "что играет", "продолжай", "в продаже", "выключись через час", "стоп",
    "громче"])
def test_not_ours_while_nothing_plays(text):
    assert asked(text) is None


@pytest.mark.parametrize("text, do, seconds", [
    ("пауза", "pause", 0), ("поставь на паузу", "pause", 0), ("выключи", "stop", 0), ("хватит читать", "stop", 0),
    ("выключен", "stop", 0), ("в продаже", "resume", 0),  # так облако записало «выключи» и «продолжи»
    ("продолжай", "resume", 0), ("дальше", "next", 0), ("следующий выпуск", "next", 0),
    ("включи следующую главу", "next", 0), ("предыдущая глава", "previous", 0),
    ("другой подкаст", "other", 0), ("другая станция", "other", 0),
    ("назад", "back", 30), ("перемотай на минуту назад", "back", 60), ("вперёд на пять минут", "ahead", 300),
    ("промотай вперёд", "ahead", 30), ("начни сначала", "again", 0), ("что играет", "now", 0),
    ("что это за подкаст", "now", 0), ("сколько осталось", "now", 0), ("как называется эта станция", "now", 0),
    ("выключись через час", "sleep", 3600), ("выключи подкаст через двадцать минут", "sleep", 1200)])
def test_remote_control_while_it_plays(text, do, seconds):
    order = asked(text, near=True)
    assert (order.do, order.seconds) == (do, seconds)


@pytest.mark.parametrize("text", [
    "стоп", "громче", "который час", "расскажи анекдот", "выключи лампу", "поставь таймер на час"])
def test_the_rest_is_not_ours_even_then(text):
    order = asked(text, near=True)
    assert order is None or order.guess


@pytest.mark.parametrize("text, order", [
    ("выключи радио", Order("stop")), ("выключи радио через полчаса", Order("sleep", seconds=1800)),
    ("продолжи подкаст", Order("resume", "podcast")), ("продолжи книгу", Order("resume", "book")),
    ("продолжи слушать", Order("resume"))])
def test_named_things_are_understood_any_time(text, order):
    assert asked(text) == order
