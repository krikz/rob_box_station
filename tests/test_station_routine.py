"""Сценарии: свои слова человека — и несколько дел сразу."""
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_routine import DEEDS_MOST, MOST, Order, Routine, Routines, bare, install_tool, tool_row  # noqa: E402

LEFT = ("погаси свет", "выключи радио", "пропылесось")


@pytest.fixture
def routines(tmp_path) -> Routines:
    mine = Routines(tmp_path, lambda line: None)
    mine.save("я ушёл", list(LEFT))
    return mine


def test_it_is_remembered_and_told_back(tmp_path):
    mine = Routines(tmp_path, lambda line: None)
    said = mine.save("«Я ушёл».", ["Погаси свет.", " выключи  радио", "", "пропылесось"])
    assert said == "Запомнил. Скажешь «я ушёл» — сделаю: погаси свет, выключи радио, пропылесось."
    assert Routines(tmp_path, print).items == mine.items == [Routine("я ушёл", LEFT)]
    assert mine.rows() == [{"words": "я ушёл", "deeds": list(LEFT)}]
    assert mine.do(Order("list")) == "«я ушёл» — погаси свет, выключи радио, пропылесось."


@pytest.mark.parametrize("said, order", [
    ("я ушёл", Order("run", "я ушёл")), ("Ну вот, я ушла!", Order("run", "я ушёл")), ("мы ушли", None),
    ("я ушёл на работу", None), ("ушёл", None), ("", None), ("ну", None),
    ("запусти сценарий «я ушёл»", Order("run", "я ушёл")), ("какие у тебя сценарии?", Order("list")),
    ("сценарии", Order("list")), ("включи сценарий", Order("list")), ("удали все сценарии", Order("forget")),
    ("забудь сценарий я ушёл", Order("forget", "я ушёл")),
    ("забудь сценарий про гостей", Order("forget", "про гостей")),
    ("забудь сценарий", Order("which")), ("сделай сценарий: когда я скажу кино, погаси свет", None),
    ("придумай сценарий мультика", None), ("расскажи сценарий фильма", None), ("забудь про домофон", None)])
def test_his_words_are_understood_by_the_code(routines, said, order):
    assert routines.asked(said) == order


def test_words_of_another_routine_inside_a_running_one_are_just_words(routines):
    routines.running = True
    assert routines.asked("я ушёл") is None


def test_the_same_words_change_the_old_one(routines):
    assert routines.save("я ушла", ["погаси свет"]) == "Поменял. Скажешь «я ушла» — сделаю: погаси свет."
    assert routines.save("я ушёл", ["закрой шторы"], more=True) == (
        "Поменял. Скажешь «я ушла» — сделаю: погаси свет, закрой шторы.")
    assert routines.items == [Routine("я ушла", ("погаси свет", "закрой шторы"))]


@pytest.mark.parametrize("words, deeds, told", [
    ("", ["погаси свет"], "На какие слова?"), ("кино", [], "А что делать на «кино»?"),
    ("Стоп!", ["погаси свет"], "«стоп» мне и так говорят."), ("да", ["погаси свет"], "«да» мне и так говорят."),
    ("раз два три четыре пять шесть семь", ["погаси свет"], "Столько не запомню"),
    ("кино", ["погаси свет"] * (DEEDS_MOST + 1), "Столько не запомню")])
def test_what_cannot_be_remembered(routines, words, deeds, told):
    assert routines.save(words, deeds).startswith(told) and len(routines.items) == 1


def test_there_is_an_end_to_them(routines):
    for number in range(MOST):
        said = routines.save(f"слово{number}", ["погаси свет"])
    assert said.startswith(f"Больше {MOST}") and len(routines.items) == MOST
    assert routines.save("я ушёл", ["погаси свет"]).startswith("Поменял")


def test_forgotten(routines):
    routines.save("спокойной ночи", ["погаси свет"])
    assert routines.do(Order("which")) == (
        "Есть такие: «я ушёл», «спокойной ночи». Скажи, какой забыть: «забудь сценарий …».")
    assert routines.do(Order("forget", "про гостей")).startswith("Сценария «про гостей» нет. Есть такие:")
    assert routines.do(Order("forget", "спокойной ночи")) == "Забыл: «спокойной ночи»."
    routines.save("кино", ["погаси свет"])
    assert routines.do(Order("forget")) == "Забыл 2 сценария." and routines.items == []
    assert routines.do(Order("forget")) == "Сценариев у меня нет."
    assert routines.do(Order("which")).startswith("Сценариев пока нет.")


def test_spoiled_file_is_not_the_end(tmp_path):
    (tmp_path / "routines.json").write_text(json.dumps([{"слова": 1}]), encoding="utf-8")
    log = []
    assert Routines(tmp_path, log.append).items == [] and "не читается" in log[0]


def test_it_can_be_done_by_the_clock(routines):
    """«Каждый день в одиннадцать вечера спокойной ночи»."""
    assert routines.can("я ушёл", "завтра в девять я ушёл") and not routines.can("пропылесось", "")


@pytest.mark.parametrize("said, told", [
    ("Игорёк, запомни: если я говорю спокойной ночи, погаси свет", "Игорёк, если я говорю спокойной ночи, погаси свет"),
    ("Игорёк, запомни, что на слово кино надо погасить свет", "Игорёк, на слово кино надо погасить свет"),
    ("Игорёк, запомни, что код домофона 38", "Игорёк, запомни, что код домофона 38"),
    ("Игорёк, запомни, когда у мамы день рождения", "Игорёк, запомни, когда у мамы день рождения")])
def test_a_routine_is_not_a_fact_about_him(said, told):
    """На «запомни» ядро само пишет память дома: сценарий оказался бы и там."""
    assert bare(said) == told


# ------------------------------------------------------------------ тул модели


@pytest.fixture
def call(routines):
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    install_tool(stand, routines, lambda words: words.lower().removeprefix("игорёк, "))
    return lambda **args: stand.tools._t_routine(args)


def test_the_model_sets_it(routines, call):
    done, outcome = call(do="save", words="Игорёк, спокойной ночи", deeds=["погаси свет", "поставь будильник на семь"])
    assert done and outcome["say"] == (
        "Запомнил. Скажешь «спокойной ночи» — сделаю: погаси свет, поставь будильник на семь.")
    assert call(do="add", words="спокойной ночи", deeds="выключи радио")[1]["say"].startswith("Поменял.")
    assert routines.items[-1].deeds == ("погаси свет", "поставь будильник на семь", "выключи радио")


def test_the_model_tells_and_forgets(routines, call):
    assert call(do="list")[1]["say"].startswith("«я ушёл» —")
    assert call(do="forget")[1]["say"].startswith("Есть такие:") and routines.items  # какой — не сказано
    assert call(do="forget", words="я ушёл")[1]["say"] == "Забыл: «я ушёл»."
    assert call(do="forget_all")[1]["say"] == "Сценариев у меня нет."
    assert call(do="run", words="я ушёл")[0] is False


def test_the_tool_says_what_it_can(call):
    name, text, schema, *_ = tool_row()
    assert name == "routine" and "do not do the deeds" in text
    for do in schema["properties"]["do"]["enum"]:
        assert call(do=do)[0]
