"""Bluetooth-музыка (хендофф 09.11): пульт и сопряжение решает код, не модель.

Живого BlueZ здесь нет — проверяется разбор фразы, отказ длинной фразы без телефона и то, что хост
при старте зовёт постановку имени «Игорёк» (имя слетает с перезагрузкой колонки).
"""

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_bt as bt  # noqa: E402
import station_host as sh  # noqa: E402


def test_match_pair_play_and_pause():
    assert bt.match_command("включи блютуз") == "pair"
    assert bt.match_command("подключи телефон") == "pair"
    assert bt.match_command("найди bluetooth") == "pair"
    assert bt.match_command("поставь на паузу") == "pause"
    assert bt.match_command("выключи музыку") == "pause"
    assert bt.match_command("продолжи") == "play"
    assert bt.match_command("включи музыку") == "play"


def test_match_next_and_previous():
    assert bt.match_command("следующий") == "next"
    assert bt.match_command("дальше") == "next"
    assert bt.match_command("другой трек") == "next"
    assert bt.match_command("предыдущий") == "previous"
    assert bt.match_command("назад") == "previous"


def test_talk_is_not_a_player_command():
    assert bt.match_command("который час") is None
    assert bt.match_command("расскажи анекдот") is None
    assert bt.match_command("") is None


class _Bt(bt.BtMedia):
    """Без D-Bus: плеер есть или нет, ``control``/``pair`` пишут действие."""

    def __init__(self, has_player: bool = True) -> None:
        super().__init__(log=lambda _msg: None)
        self._has_player = has_player
        self.actions = []

    async def player(self):
        return "/org/bluez/hci0/dev_00/player0" if self._has_player else None

    async def control(self, action: str) -> str:
        self.actions.append(action)
        return {"next": "Следующий.", "previous": "Предыдущий.", "pause": "Пауза.", "play": "Продолжаю."}[action]

    async def pair(self) -> str:
        self.actions.append("pair")
        return "paired"


def test_long_talk_is_not_a_remote_even_if_a_word_matches():
    """«дальше» в длинной фразе — разговор, не пульт (граница в ``handle``, не в разборе)."""
    media = _Bt()
    assert bt.match_command("а дальше что было в этой истории") == "next"
    assert asyncio.run(media.handle("а дальше что было в этой истории")) is None
    assert media.actions == []
    assert asyncio.run(media.handle("дальше")) == "Следующий."
    assert media.actions == ["next"]


def test_short_command_without_phone_does_not_pretend_to_play():
    media = _Bt(has_player=False)
    assert asyncio.run(media.handle("дальше")) is None
    assert asyncio.run(media.handle("пауза")) is None
    assert media.actions == []
    assert asyncio.run(media.handle("включи блютуз")) == "paired"
    assert media.actions == ["pair"]


def test_music_without_phone_is_answered_by_code_not_by_the_model():
    """23.12 «включи музыку» без телефона уходила модели, и та говорила «Включаю», хотя играть нечего."""
    class NoPhone(bt.BtMedia):
        async def player(self):
            return None

    media = NoPhone(log=print)
    for ask in ("Включи музыку.", "выключи музыку"):
        answer = asyncio.run(media.handle(ask))
        assert "не подключён" in answer and "«Игорёк, включи блютуз»" in answer
    assert asyncio.run(media.handle("продолжай")) is None  # о музыке ни слова — это разговор с моделью


def test_yo_is_folded_before_match():
    assert bt.match_command("Включи Блютуз.") == "pair"
    assert bt.match_command("следующая песня") == "next"


def test_alias_is_igorek_and_host_sets_it_on_start():
    """09.11 после перезагрузки колонка снова звалась «Яндекс Лайт» — имя ставится при каждом старте."""
    assert bt.ALIAS == "Игорёк"
    source = Path(sh.__file__).read_text(encoding="utf-8")
    start = source.index("async def serve")
    end = source.index("\nasync def ", start + 1)
    body = source[start:end]
    assert "ensure_alias()" in body
    assert "watch_connections" in body


class _Phone(bt.BtMedia):
    """Телефон, про который BlueZ говорит вот это."""

    def __init__(self, status: str = "", **track) -> None:
        super().__init__(log=lambda _msg: None)
        self._told = {"Status": types.SimpleNamespace(value=status), "Track": types.SimpleNamespace(
            value={name: types.SimpleNamespace(value=text) for name, text in track.items()})}

    async def player(self):
        return "/org/bluez/hci0/dev_00/player0" if self._told["Status"].value else None

    async def _props(self, path, iface):
        async def call_get_all(_iface):
            return self._told
        return types.SimpleNamespace(call_get_all=call_get_all), iface


@pytest.mark.parametrize("status, on, did, took", [
    ("playing", True, ["pause"], True), ("paused", True, [], False), ("", True, [], False), ("paused", False, ["play"], True)],
    ids=["играет", "на паузе", "телефона нет", "продолжить"])
def test_phone_music_gives_way_to_the_speaker(status, on, did, took):
    """Полночь: отсчёт на полной громкости утонул бы в музыке с телефона. Не играл — потом и не включаем."""
    phone, done = _Phone(status), []

    async def control(action: str) -> str:
        done.append(action)
        return ""

    phone.control = control
    assert asyncio.run(phone.give_way(on)) is took and done == did


def test_what_the_phone_plays():
    for phone, track in ((_Phone("playing", Artist="Кино", Title="Группа крови"), "Кино — Группа крови"),
                         (_Phone("playing", Artist="", Title="Запись 5"), "Запись 5"), (_Phone("playing"), ""),
                         (_Phone("paused", Artist="Кино", Title="Группа крови"), ""), (_Phone(), "")):
        assert asyncio.run(phone.track()) == track
