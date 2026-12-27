"""Звали ли колонку: облако пишет имя как попало, а своя модель слышит само слово.

25.12 на просьбу, где облако вместо «Игорёк» записало «Чек», «Кошелёк», «Серёг» или «Горелок», колонка молчала, и
человек звал её снова — хотя своя модель имя слышала. Решать ей не давали: старая принимала за имя каждую двенадцатую
чужую фразу.
"""
import array
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_name as sn  # noqa: E402

WAKE = ["игорёчек", "игорёк", "игорек"]
VOICE = array.array("h", [1300, -1300] * 32000).tobytes()  # 4 с голоса: медиана пика обращений 23.12 — 1288
NOISE = array.array("h", [340, -340] * 32000).tobytes()  # 4 с шума комнаты: медиана ложных «имён» — 344


def _called(text: str, name: float = 0.0) -> str:
    return sn.called(text, WAKE, name, lambda line: None)


def test_name_in_the_text():
    assert sn.in_text("Игорёк, который час?", WAKE) == "start"
    assert sn.in_text("ну игорек давай", WAKE) == "inside"
    assert sn.in_text("который час", WAKE) == "none"
    assert sn.in_text("", WAKE) == "empty"


@pytest.mark.parametrize("text, name, asked", [
    # созвучие видно и без своей модели
    ("Горек, который час?", 0.0, "игорёчек, который час?"),
    ("И горек, ты здесь?", 0.0, "игорёчек, ты здесь?"),
    ("Ігорьок, говори нормально.", 0.0, "игорёчек, говори нормально."),
    # имя слышно, а облако записало на его месте слово с тем же концом: оно и было именем
    ("Кошелек нарисуй на лампе елочку", 0.6, "игорёчек, нарисуй на лампе елочку"),
    ("Чек выведи на лампу часы", 0.6, "игорёчек, выведи на лампу часы"),
    ("Серёг, подними мне настроение", 0.6, "игорёчек, подними мне настроение"),
    ("Горелок нарисуй гнома.", 0.6, "игорёчек, нарисуй гнома."),
    ("Игорь, иди сюда", 0.6, "игорёчек, иди сюда"),
    ("Чек.", 0.6, "игорёчек,"),
    # имени в тексте нет вовсе: верим только уверенному слуху и просьбу не трогаем
    ("Нарисуй на лампе елочку", sn.SURE, "игорёчек, Нарисуй на лампе елочку"),
])
def test_station_was_called(text, name, asked):
    assert _called(text, name) == asked


@pytest.mark.parametrize("text, name", [
    ("Игорь, иди сюда", 0.0), ("Егорка пришёл", 0.0),  # обычные имена
    ("Кошелёк лежит на столе", 0.3), ("Чек где?", 0.0),  # слово похоже концом, но имя не звучало
    ("Нарисуй на лампе елочку", 0.7), ("который час", sn.HEARD),  # похоже на имя, а в тексте от него ничего
    ("Игорёк, как дела", 0.99), ("ну игорек давай", 0.99), ("", 0.99),  # имя уже есть; текста нет
])
def test_text_stays_as_it_was(text, name):
    assert _called(text, name) == text


def test_the_log_says_why():
    """«Почему она ответила?» — на это отвечает лог: чем её позвали и что записало облако."""
    lines: list = []
    sn.called("Чек выведи часы", WAKE, 0.71, lines.append)
    sn.called("Выведи часы", WAKE, 0.96, lines.append)
    assert lines == ["🔑 имя по звуку и концу слова (0.71): вместо «Чек»", "🔑 имя по звуку (0.96): в тексте его нет"]


def test_own_ear_knows_one_name():
    """Модель выучила «Игорька». Колонку назвали на странице Борисом — на «Игорька» она больше не отзывается."""
    assert sn.in_sound({"igorek": 0.97, "stop": 0.01}, WAKE) == 0.97
    assert sn.in_sound({"igorek": 0.97, "stop": 0.01}, ["борис"]) == 0.0
    assert sn.in_sound({}, WAKE) == 0.0


def test_log_shows_the_word_heard_best():
    assert sn.loudest({"igorek": 0.02, "stop": 0.61}) == "stop 0.61" and sn.loudest({}) == ""


def test_loudness_is_taken_from_the_start_of_the_phrase():
    """Имя — в начале фразы, громкость там же: хлопок в конце тихой фразы имени не подтверждает."""
    assert sn.loud(VOICE) and not sn.loud(NOISE)
    assert not sn.loud(NOISE[: int(sn.RATE * sn.HEAD_S) * 2] + VOICE)


@pytest.mark.parametrize("text, alone", [
    ("Игорёк!", True), ("игорек, игорёк", True), ("Игорёк, который час", False), ("который час", False), ("", False)])
def test_only_the_name(text, alone):
    assert sn.alone(text, WAKE) is alone
