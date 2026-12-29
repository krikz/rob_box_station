"""«Что ты тут делал без меня?»: дела записывает код, а разговоров в дневнике нет."""
import json
import re
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_diary as sd  # noqa: E402
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.at(2026, 12, 28, 20)

    def at(self, *moment) -> None:
        self.now = datetime(*moment).timestamp()

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def diary(tmp_path, clock) -> sd.Diary:
    return sd.Diary(tmp_path, pytest.fail, clock)


@pytest.mark.parametrize("text", [
    "расскажи че он тут делал без меня",  # так спросили 28.12
    "Что ты делал сегодня?", "чем ты занимался весь день", "что ты тут делал, пока меня не было", "что ты делал вчера",
    "как прошёл твой день", "что тут было без нас", "подведи итоги года", "что ты натворил"])
def test_question_about_the_day(diary, text):
    assert diary.answer(text)


@pytest.mark.parametrize("text", [
    "что ты делаешь", "что делал Пушкин в Михайловском", "что было вчера в новостях", "как прошёл матч", "что нового",
    "что мне делать", "что ты сделал с лампой", ""])
def test_other_questions(diary, text):
    assert diary.answer(text) == ""


def test_deeds_of_the_day(diary, clock):
    for name in ("Сердечки", "Флаг Польши", "Бобр", "Ёлочка", "Ядерный гриб"):
        diary.called()
        diary.note("lamp", name)
    diary.note("sang", "«Чижик-пыжик» хором")
    diary.note("played", "радио «Маяк»")
    diary.note("game", "в города")
    diary.note("game", "во флаги")
    diary.note("guest", "Дед Мороз")
    for number in range(3):
        diary.note("joke", f"анекдот {number}")
    diary.called()  # сам вопрос
    assert diary.answer("что ты тут делал без меня?") == (
        "Сегодня меня звали пять раз. На лампе: Ядерный гриб, Ёлочка, Бобр и ещё два. Пел: «Чижик-пыжик» хором. "
        "Включал: радио «Маяк». Играли во флаги и в города. Гости по телефону: Дед Мороз. Рассказал три анекдота.")


def test_evening_lasts_till_dawn(diary, clock):
    """В половине первого ночи «сегодня» — ещё весь вечер, а утром он — уже «вчера»."""
    diary.called()
    diary.note("lamp", "Бобр")
    clock.at(2026, 12, 29, 0, 30)
    diary.called()
    assert "Бобр" in diary.answer("что ты делал сегодня")
    clock.at(2026, 12, 29, 9)
    diary.called()
    assert "Бобр" not in diary.answer("что ты делал сегодня") and "Бобр" in diary.answer("что ты делал вчера")
    assert "Бобр" in diary.answer("чем ты занимался на этой неделе")
    assert diary.answer("подведи итоги года").startswith("С двадцать восьмого декабря меня звали два раза.")


def test_quiet_day_and_a_day_of_talk(diary):
    assert diary.answer("что ты делал") in [line.format(when="Сегодня") for line in sd._NOBODY]
    for _ in range(3):
        diary.called()
    assert diary.answer("что ты делал") == (
        "Сегодня меня звали два раза. Всё больше разговаривали, а разговоров я не записываю.")


def test_same_thing_twice_in_a_row_is_one_deed(diary):
    """Радио замолкает, пока колонка говорит, и начинается снова: это одно и то же радио."""
    diary.called()
    diary.called()
    for _ in range(3):
        diary.note("played", "радио «Маяк»")
    assert diary.answer("что ты делал").count("Маяк") == 1


def test_diary_lives_through_a_restart_and_is_not_endless(tmp_path, clock):
    first = sd.Diary(tmp_path, pytest.fail, clock)
    first.called()
    for number in range(sd.KEPT + 50):
        first.note("lamp", f"рисунок {number}")
    kept = json.loads((tmp_path / "diary.json").read_text(encoding="utf-8"))
    assert len(kept["deeds"]) == sd.KEPT and kept["calls"] == {"2026-12-28": 1}
    second = sd.Diary(tmp_path, pytest.fail, clock)
    second.called()
    assert f"рисунок {sd.KEPT + 49}" in second.answer("что ты делал")


@pytest.mark.parametrize("kept", ["", "[]", "{\"deeds\": null}", "не json"])
def test_broken_file_is_a_new_diary(tmp_path, kept):
    (tmp_path / "diary.json").write_text(kept, encoding="utf-8")
    assert sd.Diary(tmp_path, pytest.fail).answer("что ты делал")


def test_forgotten_with_everything_else(diary, tmp_path):
    diary.called()
    diary.note("lamp", "Бобр")
    diary.forget()
    assert "Бобр" not in (tmp_path / "diary.json").read_text(encoding="utf-8")
    assert "Бобр" not in diary.answer("что ты делал")


# ------------------------------------------------------------------ кто пишет


@pytest.mark.parametrize("asks, name", [
    ("загадай число", "в угадай число"), ("я загадал число", "в угадай число"),
    ("камень ножницы бумага", "в камень-ножницы-бумагу"), ("играем в города", "в города"),
    ("угадай флаг", "во флаги"), ("давай поиграем", ""), ("брось кубик", None)])
def test_games_say_what_is_played(asks, name):
    games, played = sg.Games(lambda line: None, cities=ROOT / "assets" / "cities.txt",
                             flags=ROOT / "assets" / "lamp" / "flags.txt"), []
    games.played = played.append
    assert games.asked(asks) and played == ([] if name is None else [name])


def test_song_is_noted_and_words_of_a_person_are_not(diary):
    live = types.SimpleNamespace(diary=diary)
    sh.LiveOut.hold(live, "«Калинка»", object())
    sh.LiveOut.hold(live, "Химера говорит: Петя, иди есть", object())
    assert [deed[1:] for deed in diary._deeds] == [["sang", "«Калинка»"]]


def test_names_have_no_words_of_people():
    """Вид дела — только из известных: вопросам, письмам и именам в дневнике места нет."""
    source = (ROOT / "scripts" / "station_host.py").read_text(encoding="utf-8")
    kinds = set(re.findall(r"diary\.note\(\"(\w+)\"", source))
    assert kinds == {*sd._KINDS, "joke"}
