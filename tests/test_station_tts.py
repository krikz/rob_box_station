"""Голос не молчит: MiniMax не отвечает — ту же фразу говорит Яндекс."""
import asyncio
import contextlib
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
import station_tts as tts  # noqa: E402
import station_whisper  # noqa: E402


@pytest.fixture(autouse=True)
def _impatient(monkeypatch):
    monkeypatch.setattr(tts, "PATIENCE_S", 0.05)
    monkeypatch.setattr(tts, "HASTE_S", 0.02)


class _Singer:
    """Голос на проверку: через сколько зазвучит, чем откажет; помнит, звали ли его и отпустили ли."""

    def __init__(self, name: str, delay: float = 0.0, error: str = "", pieces: tuple = (b"1", b"2")) -> None:
        self.name, self.delay, self.error, self.pieces = name, delay, error, pieces
        self.called = self.dropped = False

    async def stream(self, *args, **settings):
        self.called = True
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.dropped = True
            raise
        if self.error:
            raise OSError(self.error)
        for piece in self.pieces:
            yield tts.Piece(self.name.encode() + piece if piece else b"")


def _speech(*singers: _Singer, voices=None) -> list:
    async def collect() -> list:
        speech = (voices or tts.Voices(lambda line: None)).speech([(singer.name, singer.stream) for singer in singers])
        return [piece.samples async for piece in speech]

    return asyncio.run(collect())


def test_usual_voice_speaks_and_the_spare_is_not_asked():
    usual, spare = _Singer("M"), _Singer("Y")
    assert _speech(usual, spare) == [b"M1", b"M2"] and not spare.called


def test_spare_speaks_when_the_usual_voice_is_silent():
    usual, spare = _Singer("M", delay=5), _Singer("Y")
    assert _speech(usual, spare) == [b"Y1", b"Y2"]
    assert usual.dropped  # опоздавшего не дожидаемся


def test_usual_voice_wins_if_it_wakes_up_first():
    usual, spare = _Singer("M", delay=0.1), _Singer("Y", delay=5)
    assert _speech(usual, spare) == [b"M1", b"M2"] and spare.dropped


@pytest.mark.parametrize("usual", [
    _Singer("M", error="ConnectTimeout"), _Singer("M", pieces=(b"",)), _Singer("M", pieces=())],
    ids=["отказал", "кончил без звука", "пусто"])
def test_refusal_is_not_waited_out(usual, monkeypatch):
    monkeypatch.setattr(tts, "PATIENCE_S", 30)
    assert _speech(usual, _Singer("Y")) == [b"Y1", b"Y2"]


def test_after_a_delay_the_spare_is_asked_sooner_and_then_as_usual():
    """MiniMax тормозит полосами: опоздал — следующую фразу его ждём меньше, успел — снова как всегда."""
    voices = tts.Voices(lambda line: None)
    usual, late = voices.patience, _Singer("M", delay=0.12)
    assert _speech(late, _Singer("Y", delay=5), voices=voices) == [b"M1", b"M2"] and voices.patience == tts.HASTE_S
    assert _speech(late, _Singer("Y"), voices=voices) == [b"Y1", b"Y2"] and voices.patience == tts.HASTE_S
    assert _speech(_Singer("M"), _Singer("Y"), voices=voices) == [b"M1", b"M2"] and voices.patience == usual


def test_on_the_road_the_voice_is_waited_for(monkeypatch):
    """В машине первый звук идёт дольше, а чужой голос посреди сказки хуже секунды тишины."""
    pace = tts.station_net.Pace()
    pace.note(0.5)
    monkeypatch.setattr(tts.station_net, "PACE", pace)
    monkeypatch.setattr(tts, "AHEAD_S", 0.4)
    assert _speech(_Singer("M", delay=0.15), _Singer("Y")) == [b"M1", b"M2"]
    assert _speech(_Singer("M", delay=5), _Singer("Y")) == [b"Y1", b"Y2"]


def test_nobody_speaks():
    with pytest.raises(OSError, match="первый"):
        _speech(_Singer("M", error="первый"), _Singer("Y", error="второй"))


class _Client:
    """``httpx.AsyncClient``, которому отвечает тест."""

    def __init__(self, status: int) -> None:
        self.status, self.asked = status, []

    @contextlib.asynccontextmanager
    async def stream(self, method, url, data, headers):
        self.asked.append((method, url, data, headers))

        async def pieces():
            for piece in (b"ab", b"cd"):
                yield piece

        async def body():
            return b'{"error_code":"UNAUTHORIZED"}'

        yield types.SimpleNamespace(status_code=self.status, aiter_bytes=pieces, aread=body)


def test_yandex_is_asked_for_plain_sound(monkeypatch):
    monkeypatch.setenv("RBX_SPEED", "0.8")  # «говори медленнее» — и запасной голос тоже
    client, paid = _Client(200), []
    yandex = tts.Yandex("KEY", "DIR", "filipp", client, paid.append)
    assert _speech(types.SimpleNamespace(name="Y", stream=lambda: yandex.stream("Да."))) == [b"ab", b"cd"]
    assert paid == ["Да."]
    (method, url, form, headers), = client.asked
    assert (method, url, headers) == ("POST", tts.URL, {"Authorization": "Api-Key KEY"})
    assert form == {"text": "Да.", "lang": "ru-RU", "voice": "filipp", "format": "lpcm", "sampleRateHertz": "16000",
                    "speed": "0.8", "folderId": "DIR"}


class _Unpacker:
    """``station_mp3.Mp3``: каждый байт — отсчёт."""

    able, bits = True, 32000

    async def sound(self, stream):
        async for piece in stream:
            yield tts.Piece(b"".join(bytes((byte, 0)) for byte in piece.samples), 48000, piece.finish_reason)


def test_yandex_is_asked_for_mp3_when_it_can_be_unpacked():
    client, unpacker = _Client(200), _Unpacker()
    yandex = tts.Yandex("KEY", "", "filipp", client, mp3=unpacker)

    async def said() -> list:
        return [piece async for piece in yandex.stream("Да.", 0.5)]

    pieces = asyncio.run(said())
    assert [piece.samples for piece in pieces] == [b"0\x001\x00", b"1\x002\x00"]  # ab, cd — вдвое тише
    assert {piece.sample_rate for piece in pieces} == {48000}
    assert client.asked[0][2]["format"] == "mp3" and "sampleRateHertz" not in client.asked[0][2]
    unpacker.able = False  # разбор сломался — следующую просим несжатой
    asyncio.run(said())
    assert client.asked[1][2]["format"] == "lpcm"


def test_speed_and_pitch_go_by_steps_and_stop_at_the_edge(monkeypatch):
    """Три раза «медленнее» — и дальше некуда: слова должны остаться словами. «Нормально» — сразу к обычному."""
    monkeypatch.delenv("RBX_SPEED", raising=False)
    monkeypatch.delenv("RBX_PITCH", raising=False)
    assert (tts.SPEED.now(), tts.PITCH.now()) == (1.0, 0.0)
    for expected in (0.8, 0.6, 0.6):
        monkeypatch.setenv("RBX_SPEED", str(tts.SPEED.moved(-1)))
        assert tts.SPEED.now() == expected
    assert tts.SPEED.moved(1) == 0.8 and tts.SPEED.moved(0) == 1.0
    assert (tts.PITCH.moved(1), tts.PITCH.moved(-1)) == (3.0, -3.0)


@pytest.mark.parametrize("written, speed", [("быстро", 1.0), ("", 1.0), ("9", 1.8), ("-1", 0.6)])
def test_speed_written_by_hand_is_kept_in_reason(monkeypatch, written, speed):
    monkeypatch.setenv("RBX_SPEED", written)
    assert tts.SPEED.now() == speed


def test_yandex_refusal_names_the_reason():
    refused = types.SimpleNamespace(name="Y", stream=lambda: tts.Yandex("K", "", "filipp", _Client(401)).stream("Да."))
    with pytest.raises(RuntimeError, match="HTTP 401.*UNAUTHORIZED"):
        _speech(refused)


def test_no_key_no_spare(monkeypatch):
    monkeypatch.delenv("YANDEX_API_KEY", raising=False)
    assert tts.Yandex.maybe_from_env() is None


class _Aplay:
    """Проигрыватель: с какой частотой запущен и что ему отдали."""

    runs: list = []

    def __init__(self, cmd, stdin=None) -> None:
        self.rate, self.heard, self.stdin = int(cmd[cmd.index("-r") + 1]), b"", self
        self.runs.append(self)

    def write(self, data: bytes) -> None:
        self.heard += data

    def close(self) -> None:
        pass

    def wait(self, timeout=None) -> int:
        return 0

    def poll(self) -> int:
        return 0


@pytest.fixture
def voice(monkeypatch):
    """``Voice`` без сети и ядра: оба голоса даёт тест."""
    settings = types.SimpleNamespace(
        TTSFormat=types.SimpleNamespace(PCM="pcm", MP3="mp3"), TTSSettings=lambda **given: given)
    monkeypatch.setitem(sys.modules, "rob_box_llm", types.ModuleType("rob_box_llm"))
    monkeypatch.setitem(sys.modules, "rob_box_llm.tts", settings)
    monkeypatch.setattr(sh.subprocess, "Popen", _Aplay)
    monkeypatch.setattr(sh, "log", lambda line: None)
    _Aplay.runs = []
    voice = object.__new__(sh.Voice)
    voice.proc, voice.cut, voice.voices = None, False, tts.Voices(lambda line: None)
    return voice


def test_answer_is_heard_in_the_spare_voice(voice):
    voice.tts, voice.spare = _Singer("M", error="ConnectTimeout"), _Singer("Y")
    asyncio.run(voice.say("Семь утра."))
    aplay, = _Aplay.runs
    assert aplay.heard == b"Y1Y2" and aplay.rate == tts.RATE


def test_speech_is_asked_packed_and_plain_if_it_cannot_be_unpacked(voice):
    asked = []

    class _MiniMax(_Singer):
        def stream(self, text, settings):
            asked.append((settings["format"], settings.get("bitrate")))
            return super().stream()

    voice.tts, voice.spare, voice.mp3 = _MiniMax("M", pieces=(b"",)), None, _Unpacker()
    voice.tts.synthesize_bytes = None
    asyncio.run(_silent(voice))
    voice.mp3.able = False
    asyncio.run(_silent(voice))
    assert asked == [("mp3", 32000), ("pcm", None)]


async def _silent(voice) -> None:
    """Спросить голос и не дождаться звука."""
    (_name, begin), = voice._speakers("Семь утра.", None)
    with contextlib.suppress(RuntimeError):
        [piece async for piece in begin()]


def _core_voices(monkeypatch):
    registry = types.SimpleNamespace(ROBOT_DEFAULT_PROVIDER="minimax", default_voice_for=lambda provider: "дядя",
                                     gender_of=lambda provider, voice: {"дядя": "male", "тётя": "female"}[voice])
    monkeypatch.setitem(sys.modules, "rob_box_dialog_host", types.SimpleNamespace(tts_voice_registry=registry))


@pytest.mark.parametrize("whose, gender", [("тётя", "female"), (None, "male")])
def test_whisper_is_asked_from_the_voice_that_can(voice, monkeypatch, whose, gender):
    asked = []

    class _MiniMax(_Singer):
        def stream(self, text, settings):
            asked.append(settings)
            return super().stream()

    _core_voices(monkeypatch)
    voice.tts, voice.spare, voice.hushed = _MiniMax("M"), None, True
    asyncio.run(voice.say("Спокойной ночи.", voice=whose))
    assert asked[0].items() >= station_whisper.manner(gender).items() and asked[0]["speed"] == 1.0
    voice.hushed = False
    asyncio.run(voice.say("Доброе утро.", voice=whose))
    assert asked[1]["voice"] == whose and "emotion" not in asked[1]


def test_who_cannot_whisper_speaks_softly(voice, monkeypatch):
    """Готовые фразы записаны вслух, а Яндекс шептать не умеет: пока колонка шепчет, они звучат тише."""
    loud = (1000).to_bytes(2, "little", signed=True) * 3
    soft = (300).to_bytes(2, "little", signed=True) * 3
    assert voice.softly(loud) == loud

    class _Answer:
        status_code = 200

        async def aiter_bytes(self):
            for piece in (loud[:3], loud[3:4], loud[4:]):  # сеть режет, где попало
                yield piece

    @contextlib.asynccontextmanager
    async def ask(*_args, **_given):
        yield _Answer()

    _core_voices(monkeypatch)
    voice.tts, voice.hushed = _Singer("M", error="ConnectTimeout"), True
    voice.spare = tts.Yandex("ключ", "", "filipp", types.SimpleNamespace(stream=ask))
    asyncio.run(voice.say("Спокойной ночи."))
    assert voice.softly(loud) == soft and _Aplay.runs[-1].heard == soft


def test_no_network_is_told_at_once(voice):
    """Молчат оба — это сеть: ещё три попытки синтеза целиком только тянут молчание."""
    voice.tts, voice.spare = _Singer("M", error="нет сети"), _Singer("Y", error="нет сети")
    voice.tts.synthesize_bytes = None  # позовут — тест упадёт
    with pytest.raises(sh._NoAudioYet):
        asyncio.run(voice.say("Семь утра."))
    assert not _Aplay.runs


# ------------------------------------------------------------------ заранее


def test_speech_is_taken_at_once_and_heard_later():
    """30.12, машина: пока звучит одна фраза сказки, следующая уже здесь, и туннель ей не страшен."""
    singer, called = _Singer("M", pieces=(b"1", b"2", b"3")), []

    async def talk() -> list:
        ahead = tts.Ahead(tts.Voices(print).speech([("M", singer.stream)]))
        ahead.then(lambda: called.append(True))
        assert ahead.fetching and not called
        await asyncio.sleep(0.05)
        assert called and not ahead.fetching and not ahead.failed, "вся речь здесь, хотя её ещё не слушали"
        return [piece.samples async for piece in ahead]

    assert asyncio.run(talk()) == [b"M1", b"M2", b"M3"]


@pytest.mark.parametrize("broken", ["отказ", "обрыв"])
def test_speech_that_did_not_come_is_known_beforehand(broken):
    async def stream():
        if broken == "отказ":
            raise OSError("туннель")
        yield tts.Piece(b"1")
        yield tts.Piece(b"", finish_reason="error")

    async def talk() -> None:
        ahead = tts.Ahead(stream())
        await asyncio.sleep(0.01)
        assert ahead.failed
        if broken == "отказ":
            with pytest.raises(OSError, match="туннель"):
                [piece async for piece in ahead]

    asyncio.run(talk())


def test_dropped_speech_lets_the_singer_go():
    singer = _Singer("M", delay=5)

    async def talk() -> None:
        ahead = tts.Ahead(tts.Voices(print).speech([("M", singer.stream)]))
        await asyncio.sleep(0.01)
        ahead.drop()
        await asyncio.sleep(0.01)

    asyncio.run(talk())
    assert singer.dropped


def test_hero_keeps_his_voice_when_there_is_time():
    """Посреди сказки MiniMax запнулся, и героя договаривал Яндекс. До своей очереди фраза ждёт, и её просят дважды;
    обычного терпения это не меняет."""
    voices, spare = tts.Voices(lambda line: None), _Singer("Y")
    tries = iter((_Singer("M", error="ReadError"), _Singer("M", delay=0.08)))
    usual = voices.patience

    async def talk() -> list:
        speech = voices.speech([("M", lambda: next(tries).stream())] * 2 + [("Y", spare.stream)], patience=0.3)
        return [piece.samples async for piece in speech]

    assert asyncio.run(talk()) == [b"M1", b"M2"] and not spare.called and voices.patience == usual


def test_phrase_made_ahead_is_not_asked_for_again(voice):
    done = []
    voice.tts, voice.spare = _Singer("M"), _Singer("Y")

    async def talk() -> None:
        ahead = voice.ahead("Жили-были.", "дед")
        await asyncio.sleep(0.01)
        voice.tts = _Singer("M")
        await voice.say("Жили-были.", voice="дед", ahead=ahead, fetched=lambda: done.append(True))
        assert not voice.tts.called and done
        broken = tts.Ahead(_Singer("M", error="туннель").stream())
        await asyncio.sleep(0.01)
        await voice.say("Жили-были.", voice="дед", ahead=broken)
        assert voice.tts.called, "заранее не вышло — просим заново"

    asyncio.run(talk())

