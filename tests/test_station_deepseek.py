"""Вопрос модели вне разговора: ответ получен — соединение закрыто; одно место отказало — спрошено второе."""

import asyncio
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_deepseek  # noqa: E402

HERE, THERE = "https://api.minimax.io/v1", "https://api.deepseek.com"


class _Provider:
    """Модель ядра. ``refuse`` — какие адреса сейчас отказывают, ``hang`` — какие пишут ответ без конца."""

    made: list = []
    refuse: tuple = ()
    hang: tuple = ()
    _ALWAYS_BODY = {"thinking": {"type": "disabled"}}

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float) -> None:
        self.asked, self.closed, self.where = [], False, (base_url, api_key, model)
        _Provider.made.append(self)

    async def complete(self, messages, settings, silence_s, again):
        self.asked, self.settings = [message.content for message in messages], settings
        self.patience = silence_s, again
        if self.where[0] in self.refuse:
            raise ConnectionError(self.where[0])
        if self.where[0] in self.hang:
            await asyncio.sleep(30)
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
    monkeypatch.setenv("MINIMAX_API_KEY", "подписка")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "счёт")
    monkeypatch.setattr(_Provider, "refuse", ())
    monkeypatch.setattr(_Provider, "hang", ())
    _Provider.made.clear()


def test_connection_is_closed_after_the_answer():
    """26.12: незакрытый клиент убирала сборка мусора в чужом цикле, и журнал получал «Event loop is closed»."""
    ask = station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9)
    assert ask("вопрос") == "ответ"
    (made,) = _Provider.made
    assert made.asked == ["правила", "вопрос"] and made.closed
    assert made.where == (HERE, "подписка", "DeepSeek-Flash")


def test_no_money_here_is_asked_there(monkeypatch):
    """28.12 счёт DeepSeek опустел посреди дня, и лампа перестала рисовать."""
    ask = station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9)
    monkeypatch.setattr(_Provider, "refuse", (HERE,))
    assert ask("вопрос") == "ответ"
    assert [made.where for made in _Provider.made][1] == (THERE, "счёт", "deepseek-flash")
    monkeypatch.setattr(_Provider, "refuse", (HERE, THERE))
    with pytest.raises(ConnectionError, match=THERE):
        ask("вопрос")
    assert len(_Provider.made) == 4 and all(made.closed for made in _Provider.made)


def test_the_whole_answer_has_its_time_too(monkeypatch):
    """Молчащего замечает ядро, а кто пишет без конца, того обрывает срок ответа."""
    monkeypatch.setattr(_Provider, "hang", (HERE,))
    assert station_deepseek.asker("правила", timeout=0.05, temperature=0, max_tokens=9)("вопрос") == "ответ"
    first, second = _Provider.made
    assert first.closed and second.where[0] == THERE
    assert second.patience == (station_deepseek.station_net.SILENT_S, station_deepseek.station_net.till_again)


def test_thinks_only_when_asked_to():
    """Ядро рассуждения выключает в каждом запросе, а картине они нужны; разговор при этом не должен задуматься тоже."""
    station_deepseek.asker("правила", timeout=1, max_tokens=9, thinking=True)("вопрос")
    station_deepseek.asker("правила", timeout=1, temperature=0.7, max_tokens=9)("вопрос")
    thoughtful, quick = _Provider.made
    assert thoughtful._ALWAYS_BODY["thinking"] == {"type": "enabled"} and thoughtful.settings.temperature is None
    assert quick._ALWAYS_BODY["thinking"] == {"type": "disabled"} and quick.settings.temperature == 0.7


def test_one_key_is_enough_and_no_key_is_nobody_to_ask(monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", " ")
    station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9)("вопрос")
    assert [made.where[0] for made in _Provider.made] == [THERE]
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert station_deepseek.asker("правила", timeout=1, temperature=0, max_tokens=9) is None


def test_a_brain_for_the_chain(monkeypatch):
    """Имя у места своё: откажет одно — ядро пять минут не ходит к нему, а не ко второму."""
    core = ModuleType("rob_box_harness.providers.deepseek")
    core.build_deepseek_provider = lambda **how: SimpleNamespace(name="deepseek", how=how,
                                                                 _inner=SimpleNamespace(name="deepseek"))
    for name, module in (("rob_box_harness", ModuleType("rob_box_harness")),
                         ("rob_box_harness.providers", ModuleType("rob_box_harness.providers")),
                         ("rob_box_harness.providers.deepseek", core)):
        monkeypatch.setitem(sys.modules, name, module)
    assert station_deepseek.brain("deepseek") is None and station_deepseek.brain("minimax") is None
    made = station_deepseek.brain("deepseek-minimax")
    assert made.how == {"api_key": "подписка", "base_url": HERE, "model": "DeepSeek-Flash", "sdk_max_retries": 0}
    assert made.name == made._inner.name == "deepseek-minimax"
    monkeypatch.delenv("MINIMAX_API_KEY")  # ключ DeepSeek чужому облаку не показываем
    with pytest.raises(RuntimeError, match="MINIMAX_API_KEY"):
        station_deepseek.brain("deepseek-minimax")
