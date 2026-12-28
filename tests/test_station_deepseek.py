"""Вопрос модели вне разговора: ответ получен — соединение закрыто."""

import asyncio
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_deepseek  # noqa: E402


class _Provider:
    """Модель ядра."""

    made: list = []
    _ALWAYS_BODY = {"thinking": {"type": "disabled"}}

    def __init__(self, api_key: str, timeout: float) -> None:
        self.asked, self.closed = [], False
        _Provider.made.append(self)

    async def complete(self, messages, settings):
        self.asked, self.settings = [message.content for message in messages], settings
        if self.asked[-1] == "сбой":
            raise ConnectionError("нет сети")
        return SimpleNamespace(content="ответ")

    async def aclose(self) -> None:
        asyncio.get_running_loop()  # закрывать надо в том же цикле, где открывали
        self.closed = True


@pytest.fixture(autouse=True)
def core(monkeypatch):
    provider, deepseek = ModuleType("rob_box_llm.provider"), ModuleType("rob_box_llm.providers.deepseek")
    provider.LLMMessage = provider.LLMSettings = SimpleNamespace
    deepseek.DeepSeekProvider = _Provider
    for name, module in (("rob_box_llm", ModuleType("rob_box_llm")), ("rob_box_llm.provider", provider),
                         ("rob_box_llm.providers", ModuleType("rob_box_llm.providers")),
                         ("rob_box_llm.providers.deepseek", deepseek)):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ключ")
    _Provider.made.clear()


def test_connection_is_closed_after_the_answer():
    """26.12: незакрытый клиент убирала сборка мусора в чужом цикле, и журнал получал «Event loop is closed»."""
    ask = station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9)
    assert ask("вопрос") == "ответ"
    assert _Provider.made[0].asked == ["правила", "вопрос"] and _Provider.made[0].closed


def test_connection_is_closed_after_a_failure():
    with pytest.raises(ConnectionError):
        station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9)("сбой")
    assert _Provider.made[0].closed


@pytest.mark.parametrize("waits, trouble, answer", [
    ((60, 0), (), "ответ 2"), ((0.05, 60), (), "ответ 1"), ((0.05, 0), (2,), "ответ 1"),
    ((0.05, 0.1), (1,), "ответ 2")])
def test_silent_cloud_is_asked_again(monkeypatch, waits, trouble, answer):
    """28.12: два запроса из сорока пяти замолчали на три минуты. Спрошено дважды — берём, что придёт первым, а отказ
    одного — не отказ."""
    async def complete(self, messages, settings):
        turn = _Provider.made.index(self) + 1
        await asyncio.sleep(waits[turn - 1])
        if turn in trouble:
            raise ConnectionError(turn)
        return SimpleNamespace(content=f"ответ {turn}")

    monkeypatch.setattr(_Provider, "complete", complete)
    assert station_deepseek.asker("правила", timeout=90, max_tokens=9, again=0.02)("вопрос") == answer
    assert len(_Provider.made) == 2 and all(provider.closed for provider in _Provider.made)


def test_quick_answer_and_quick_refusal_are_not_asked_twice():
    ask = station_deepseek.asker("правила", timeout=1, max_tokens=9, again=5)
    assert ask("вопрос") == "ответ"
    with pytest.raises(ConnectionError):
        ask("сбой")
    assert len(_Provider.made) == 2


def test_thinks_only_when_asked_to():
    """Ядро рассуждения выключает в каждом запросе, а картине они нужны; разговор при этом не должен задуматься тоже."""
    station_deepseek.asker("правила", timeout=1, max_tokens=9, thinking=True)("вопрос")
    station_deepseek.asker("правила", timeout=1, temperature=0.7, max_tokens=9)("вопрос")
    thoughtful, quick = _Provider.made
    assert thoughtful._ALWAYS_BODY["thinking"] == {"type": "enabled"} and thoughtful.settings.temperature is None
    assert quick._ALWAYS_BODY["thinking"] == {"type": "disabled"} and quick.settings.temperature == 0.7


def test_no_key_nobody_to_ask(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", " ")
    assert station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9) is None
