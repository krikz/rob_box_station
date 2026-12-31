"""Первый день: чистая колонка сама говорит, чего ей не хватает и куда зайти."""
import asyncio
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_first  # noqa: E402
import station_host as sh  # noqa: E402
import station_setup as ss  # noqa: E402


def test_address_is_dictated_by_digits():
    said = station_first.lines("10.1.1.13")
    assert "".join(word for word in said if len(word) == 1) == "10.1.1.13" * 2 and said[-1] == "page"
    assert station_first.lines("") == ["hello", "no_wifi"]


def test_every_word_is_voiced():
    """Озвучить на месте нечем: ключа ещё нет."""
    voiced = {path.name for path in (ROOT / "assets" / "first").iterdir()}
    assert voiced == {station_first.file_of(word) for word in station_first.WORDS}
    assert all((ROOT / "assets" / "first" / name).read_bytes().startswith(b"OggS") for name in voiced)


def test_missing_word_does_not_hush_the_rest(tmp_path):
    folder = tmp_path / "assets" / "first"
    folder.mkdir(parents=True)
    (folder / "1.ogg").write_bytes(b"one")
    (folder / "dot.ogg").write_bytes(b"dot")
    assert station_first.sound(tmp_path, ["1", "7", ".", "1"], lambda data: data + b" ") == b"one dot one "


class _Speaker:
    """Чистая колонка: сеть, страница, кнопки — подставные, а что звучит, видно."""

    def __init__(self, monkeypatch, address: str) -> None:
        self.said, self.played, self.address, self.restarted = [], [], address, []
        speaker = self

        class _Page(ss.SettingsServer):
            async def start(self) -> None:
                speaker.page = self

        class _Improv:
            def __init__(self, auth, identify, log, on_wifi) -> None:
                speaker.wifi = on_wifi

            async def start(self) -> None:
                pass

        async def wpa(*_args) -> str:
            return f"wpa_state=COMPLETED\nip_address={speaker.address}\n" if speaker.address else "wpa_state=SCANNING\n"

        async def played(_player, pcm, _deadline, _what) -> None:
            words = speaker.said[-1]
            await asyncio.sleep(0.05)
            speaker.played.append(words)

        def sound(_base, words, _opened) -> bytes:
            speaker.said.append(" ".join(words))
            return b"\x00\x00"

        monkeypatch.setenv("RBX_NET_GUARD", "0")
        for name in ("RBX_WAKE", "RBX_VOLUME", "RBX_LED", "RBX_TZ", "TZ"):
            monkeypatch.setenv(name, sh.os.environ.get(name, ""))
        monkeypatch.setattr(ss, "SettingsServer", _Page)
        monkeypatch.setattr(ss, "Improv", _Improv)
        monkeypatch.setattr(ss, "wpa", wpa)
        monkeypatch.setattr(sh.station_stand, "voices", dict)
        monkeypatch.setattr(sh, "Keys", lambda loop, pressed: setattr(speaker, "press", pressed))
        monkeypatch.setattr(sh, "log", lambda line: None)
        monkeypatch.setattr(sh, "wait_player", played)
        monkeypatch.setattr(sh, "start_anew", lambda: speaker.restarted.append(True))
        monkeypatch.setattr(sh.subprocess, "Popen", lambda *args, **more: None)
        monkeypatch.setattr(sh.subprocess, "run", lambda *args, **more: None)
        monkeypatch.setattr(station_first, "sound", sound)

    def live(self, story) -> list:
        """Включили, дождались первых слов — и дальше ``story``. Ответ — всё, что прозвучало."""
        async def run() -> None:
            host = asyncio.ensure_future(sh.serve_setup_only())
            while not self.said:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            await story(self)
            await asyncio.sleep(0.15)
            host.cancel()

        asyncio.run(run())
        return self.said


async def _nothing(_speaker) -> None:
    pass


def test_a_clean_speaker_is_not_silent(monkeypatch):
    """31.12, «как другому человеку этим пользоваться?»: без ключей она не подавала признаков жизни."""
    (said,) = _Speaker(monkeypatch, "10.1.1.13").live(_nothing)
    assert said.startswith("hello no_keys 1 0 . 1") and said.endswith("page")


def test_a_button_repeats_and_does_not_interrupt(monkeypatch):
    async def story(speaker) -> None:
        for _ in range(3):
            speaker.press(0)
        assert speaker.page.auth.ok()

    first, again = _Speaker(monkeypatch, "10.1.1.13").live(story)
    assert first == again


def test_with_the_page_open_a_button_means_save(monkeypatch):
    """Страницу уже читают — диктовать адрес заново незачем: просили нажать кнопку, её и нажали."""
    async def story(speaker) -> None:
        assert "Хватит одного, MiniMax" in (await speaker.page._handle("GET", "/", b""))[1]
        speaker.press(0)

    assert _Speaker(monkeypatch, "10.1.1.13").live(story)[1:] == ["save"]


@pytest.mark.parametrize("outcome, address, says", [
    (ss.JOINED, "192.168.1.7", "hello no_keys 1 9 2"), (ss.REFUSED, "", "wifi_refused"), (ss.LATER, "", "wifi_later")])
def test_wifi_from_a_phone(monkeypatch, outcome, address, says):
    """Без ключей Wi-Fi с телефона до 31.12 было не вписать вовсе: Improv поднимался только вместе с беседой."""
    monkeypatch.setattr(sh.asyncio, "sleep", _quick(asyncio.sleep))

    async def story(speaker) -> None:
        speaker.address = address
        speaker.wifi(outcome)

    first, then = _Speaker(monkeypatch, "").live(story)
    assert first == "hello no_wifi" and then.startswith(says)


def _quick(sleep):
    """Ждать сеть в тесте незачем."""
    async def nap(seconds: float, *rest):
        await sleep(min(seconds, 0.02) if seconds >= 1 else seconds, *rest)
    return nap


def test_saved_key_interrupts_and_the_page_is_answered_first(monkeypatch):
    """Чистая колонка в контейнере, 31.12: ключ сохранили, пока она ещё говорила, — и она перезапустилась, не ответив
    странице."""
    monkeypatch.setattr(sh.asyncio, "sleep", _quick(asyncio.sleep))

    async def story(speaker) -> None:
        speaker.press(0)
        await asyncio.sleep(0.01)
        assert speaker.page.on_saved({"RBX_VOLUME": "200"}, ["MINIMAX_API_KEY"]) is True and not speaker.restarted
        await asyncio.sleep(0.1)

    speaker = _Speaker(monkeypatch, "10.1.1.13")
    guide, again, saved = speaker.live(story)
    assert (guide, saved) == (again, "saved") and speaker.restarted == [True]
    assert speaker.played == [guide, saved]  # начатое второй раз перебили


def test_a_new_word_interrupts_and_the_same_does_not():
    begun, ended = [], []

    async def play(words: tuple) -> None:
        begun.append(words)
        await asyncio.sleep(0.05)
        ended.append(words)

    async def run() -> None:
        teller = station_first.Teller(play)
        assert teller.say() is teller.say()
        await asyncio.sleep(0.01)
        await asyncio.wait({teller.say("saved")})
        await asyncio.wait({teller.say("saved")})

    asyncio.run(run())
    assert begun == [(), ("saved",), ("saved",)] and ended == [("saved",)] * 2
