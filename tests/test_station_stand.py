"""Беседа с ядром (``station_stand``): то, что в ней своё и ядра не требует. С настоящим ядром её проверяет
``test_core_contract``."""
import asyncio
import os
import sqlite3
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_stand as ss  # noqa: E402


def test_keys_come_from_the_file_unless_already_set(tmp_path, monkeypatch):
    """Ключ из окружения важнее файла, пустой не берётся, а знаки внутри ключа — его, а не наши."""
    for name in ("RBX_T_PLAIN", "RBX_T_QUOTED", "RBX_T_EMPTY", "RBX_T_EXPORTED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RBX_T_SET", "из окружения")
    keys = tmp_path / ".env"
    keys.write_text("\ufeff# RBX_T_COMMENT=1\nRBX_T_PLAIN=a=b#c\nRBX_T_QUOTED='x y'\nRBX_T_EMPTY=\n"
                    "export RBX_T_EXPORTED=1\nRBX_T_SET=из файла\nпросто строка\n", encoding="utf-8")

    assert ss.read_keys(keys) == 3
    taken = [os.environ.pop(name) for name in ("RBX_T_PLAIN", "RBX_T_QUOTED", "RBX_T_EXPORTED")]
    assert taken == ["a=b#c", "x y", "1"]
    assert os.environ["RBX_T_SET"] == "из окружения" and "RBX_T_EMPTY" not in os.environ
    assert ss.read_keys(tmp_path / "нет такого") == 0


def test_a_day_named_by_a_word_comes_with_its_date():
    """«Вчера» и «завтра» в числа переводит код: модель 2.01.2027 ошиблась на сутки и так и записала."""
    def told(when: datetime) -> str:
        return f"{when:%d.%m.%Y, %H:%M}"

    now = datetime(2027, 1, 2, 9, 16)
    assert ss.moment("Который час?", now, told) == ss.moment("Что на завтрак?", now, told) == "02.01.2027, 09:16"
    assert ss.moment("Запомни: вчера и позавчера катались", now, told) == (
        "02.01.2027, 09:16; позавчера — 31.12.2026; вчера — 01.01.2027")
    assert ss.moment("Что у нас на завтрашнее утро?", now, told) == "02.01.2027, 09:16; завтра — 03.01.2027"


def _facts(path: Path) -> list:
    base = sqlite3.connect(path)
    try:
        return base.execute("SELECT fact, speaker_id FROM voice_facts ORDER BY id").fetchall()
    finally:
        base.close()


def test_facts_of_invented_people_belong_to_the_home(tmp_path):
    """До v0.4 собеседник при каждом запуске был новым человеком: записанное под его номером больше не находилось."""
    path = tmp_path / "memory.db"
    base = sqlite3.connect(path)
    base.execute("CREATE TABLE voice_facts (id INTEGER PRIMARY KEY, fact TEXT, speaker_id TEXT)")
    base.executemany("INSERT INTO voice_facts (fact, speaker_id) VALUES (?, ?)", [
        ("Кота зовут Батон", "36a9d254"), ("Любит чай", "e516c5bc"), ("Общее", None), ("Код — 38", ss.HOME)])
    base.commit()
    base.close()

    assert ss.keep_facts(path) == 3
    assert {speaker for _, speaker in _facts(path)} == {ss.HOME} and len(_facts(path)) == 4
    assert ss.keep_facts(path) == 0  # второй раз возвращать нечего


def test_a_new_speaker_has_nothing_to_return(tmp_path):
    assert ss.keep_facts(tmp_path / "memory.db") == 0
    assert not (tmp_path / "memory.db").exists()  # базу заводит ядро
    sqlite3.connect(tmp_path / "empty.db").close()
    assert ss.keep_facts(tmp_path / "empty.db") == 0


def test_core_is_told_what_was_heard():
    """Реплики отзвучали: ядру — каждая, один раз; оборванные «стопом» — нет."""
    told = []
    engine = types.SimpleNamespace(speech_started=lambda spoken: told.append(spoken),
                                   speech_ended=lambda spoken, length: told.append((spoken, length)))
    speech = ss.Speech()
    first = speech.say("t", 0, "Раз, два, три.", None)
    assert speech.heard_by(engine) == pytest.approx(1.0) and told == [first, (first, 14)]
    speech.say("t", 0, "Четыре.", None)
    ss.Ports(None, speech).cancel_speech(0, "стоп")
    assert speech.heard_by(engine) == 0 and len(told) == 2
    assert speech.said == ["Раз, два, три.", "Четыре."]


def test_poem_is_said_line_by_line():
    """Выступление звучит подряд, как обычная речь: владельца у него на колонке нет."""
    speech = ss.Speech()
    ports = ss.Ports(types.SimpleNamespace(provider=lambda: "deepseek"), speech)
    poem = types.SimpleNamespace(segments=("Белеет парус", "одинокий"), voice_per_segment=None)
    assert ports.perform("t7", 0, poem, False) == {"status": "pending"}
    assert speech.said == ["Белеет парус", "одинокий"]
    assert ports.performed == [("t7", 2, "Белеет парус одинокий")]
    assert ports.provider() == "deepseek"  # чего здесь нет, спрашивают у ядра


def test_journal_is_one_whoever_writes():
    journal = ss.Journal()
    journal("ход\nв две строки")
    journal.info("info")
    journal.get_logger().warning("warning")
    assert journal.lines == ["ход", "в две строки", "info", "warning"]


@pytest.fixture
def tools(monkeypatch) -> ss.Tools:
    """Исполнитель тулов без ядра: память, исход и строка о нём — подставные."""
    def module(name: str, **inside) -> None:
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**inside))

    def memory_tool(name: str):
        done = types.SimpleNamespace(success=name != "memory_search", data=None, message="Память занята", error="")
        return lambda node: types.SimpleNamespace(name=name, execute=lambda **args: done)

    memory = types.SimpleNamespace(MemorySaveTool=memory_tool("memory_save"),
                                   MemorySearchTool=memory_tool("memory_search"),
                                   MemoryContextTool=memory_tool("memory_context"))
    module("rob_box_mcp_tools.tools", memory=memory)
    module("rob_box_llm.provider", ToolResult=lambda **result: types.SimpleNamespace(**result))
    module("rob_box_mcp_tools.tool_outcome", tool_outcome_line=lambda tool, done, data, why: f"{tool}: {done} {why}")
    return ss.Tools(types.SimpleNamespace(journal=ss.Journal(), memory=None))


def _call(tools: ss.Tools, name: str, **arguments):
    return asyncio.run(tools.execute(types.SimpleNamespace(id="c1", name=name, arguments=arguments)))


def test_what_nobody_can_do_is_refused(tools):
    refused = _call(tools, "dance")
    assert refused.is_error and refused.data == {"status": "rejected", "reason": "unavailable"}
    assert tools.calls == [("dance", {})] and tools._stand.journal.lines[-1] == "dance: False unavailable"


def test_quick_and_slow_tools_answer_alike(tools):
    """Быстрый обработчик отвечает сразу, долгий — из своего потока: ядру всё равно."""
    def answer(args: dict) -> tuple:
        return True, {"asked": args["what"]}

    tools._t_quick, tools._t_slow = answer, lambda args: asyncio.to_thread(answer, args)
    assert _call(tools, "quick", what="раз").data == {"asked": "раз"}
    assert _call(tools, "slow", what="два").data == {"asked": "два"}


def test_memory_says_why_it_failed(tools):
    assert not _call(tools, "memory_save").is_error
    assert _call(tools, "memory_search").data == {"status": "rejected", "reason": "Память занята"}


def test_clock_that_was_never_set_does_not_make_up_the_time(tools, monkeypatch):
    """Своих часов, которые идут без питания, у колонки нет: до первого ответа сети на них 1970 год."""
    monkeypatch.setattr(ss, "YEAR", 9999)
    told = _call(tools, "get_current_time")
    assert told.is_error and "не сверены" in told.data["reason"]


def test_time_is_told_in_words(tools):
    told = _call(tools, "get_current_time").data
    assert set(told) == {"time", "formatted_time", "iso", "date", "today", "period"}
    assert told["period"] in ss.PARTS_OF_DAY
    assert not any(mark.isdigit() for mark in told["formatted_time"] + told["today"])
