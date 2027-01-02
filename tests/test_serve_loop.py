"""Цикл хоста (``serve``) на ленте вместо микрофона: что сказано, пока колонка занята, — доходит или нет.

23.12 на ``10.1.1.13``: «Игорёк… включи музыку». После имени человек переводит дух, 0,8 с тишины кончают фразу, и ход
«без слов» идёт над одним именем. Просьба в это время уже лежит в очереди микрофона, а конец хода очередь чистил:
из девяти таких просьб целиком дошла одна. Здесь тот же порядок событий, но без звука, сети и ``arecord``: кадры и
часы — ленты, распознавание и ход — подставные, VAD, кнопки и сбор примеров — настоящие.
"""

import array
import asyncio
import contextlib
import json
import queue
import sys
import threading
import time
import types
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_alarm  # noqa: E402
import station_bell  # noqa: E402
import station_bt  # noqa: E402
import station_ear  # noqa: E402
import station_games  # noqa: E402
import station_hearing  # noqa: E402
import station_host as sh  # noqa: E402
import station_media_ask  # noqa: E402
import station_nap  # noqa: E402
import station_netwatch  # noqa: E402
import station_pending  # noqa: E402
import station_stand  # noqa: E402
import station_stt  # noqa: E402
import station_unsaid  # noqa: E402
import station_update  # noqa: E402
import station_zoo  # noqa: E402

QUIET, LOUD = 20, 3000  # уровень кадра: комната и голос рядом с колонкой
NOISE = 340  # шум, который VAD ещё берёт за фразу: медиана пика у 65 ложных «имён» на записях колонки 23.12 — 344
CLICK = (1070, 324, 63, 598, 270, 202)  # свой щелчок «услышал», каким его пишет микрофон колонки: замер 23.12
NOT_TO_US: list = []  # итог хода над фразой без имени


class _TapeOver(Exception):
    """Лента кончилась: настоящий микрофон ждал бы дальше, тест на этом заканчивается."""


class _TapeMic(sh.Mic):
    """Микрофон с ленты: кадры кладёт тест, время записи — время ленты. ``arecord`` и потока качалки нет."""

    def __init__(self) -> None:
        self.q = queue.Queue()
        self.now = 1000.0
        self.heard_at = 0.0
        self._muted = self._released = False
        self.tap, self.fronts = None, [station_hearing.Front("/echo", 1)]
        self.closed = False
        self.waits = lambda: False  # лента кончилась, а в комнате ещё что-то будет: молча ждать

    def record(self, seconds: float, level: int) -> float:
        """Записать кусок ровной громкости; ответ — время, когда он кончился."""
        frame = array.array("h", [level] * (sh.FRAME_IN // 2)).tobytes()
        for _ in range(round(seconds / sh.FRAME_S)):
            self.now += sh.FRAME_S
            self.q.put((self.now, frame))
        return self.now

    def over_voice(self, seconds: float, level: int) -> None:
        """То же, но пока колонка звучит: кадры идут так, как их раздаёт микрофон."""
        frame = array.array("h", [level] * (sh.FRAME_IN // 2)).tobytes()
        for _ in range(round(seconds / sh.FRAME_S)):
            self.now += sh.FRAME_S
            self._take(frame, self.now)

    def phrase(self, seconds: float, level: int = LOUD) -> float:
        """Сказать и замолчать на секунду — этого хватает, чтобы VAD закончил фразу. Ответ — конец речи."""
        spoken = self.record(seconds, level)
        self.record(1.0, QUIET)
        return spoken

    def click(self) -> None:
        """Щёлкнуть, как :func:`station_host.play_click`: звук приходит в микрофон через 0,09 с после запуска."""
        sh._CLICK[:] = [self.now, self.now + 0.232]
        self.record(0.09, QUIET)
        for level in CLICK:
            self.record(sh.FRAME_S, level)
        self.record(1.0, QUIET)

    def frame(self) -> bytes:
        until = time.monotonic() + 5.0
        while self.q.empty() and self.waits() and time.monotonic() < until:
            time.sleep(0.002)
        if self.q.empty():
            raise _TapeOver
        return super().frame()

    def close(self) -> None:
        self.closed = True


class _Ring:
    def __init__(self, mic) -> None:
        self.state = "off"

    def set(self, state: str) -> None:
        self.state = state

    def idle(self) -> None:
        self.state = "off"

    def level(self, volume: int) -> None:
        pass


class _Live:
    """Динамик без звука: конец каждой фразы и сказанное — списками."""

    _ring = call = games = None
    only_ready = False
    #: Какие офлайн-фразы уже озвучены; закрыло ли ядро ход словами «не ответил — повтори».
    voiced, gave_up = (), False

    def __init__(self, stand, voice, mic, ring) -> None:
        self.alarms, self.player = stand.rbx_alarms, getattr(stand, "rbx_player", None)
        self.waiting = False
        self.begun: list = []
        self.said: list = []
        self.unsaid, self.pending = station_unsaid.Unsaid(), station_pending.Pending()
        self.tells = ""  # что звучит, когда прервут
        self.hushes = 0  # сколько раз просили замолчать
        self.wondered: list = []  # о чём спросили судью, ей ли это
        self.to_me = types.SimpleNamespace(wonder=lambda *asked: self.wondered.append(asked))
        self.letters: list = []  # отвечать ли на письма вслух
        self.lines: list = []  # что ответили на письмо
        self.learnt: list = []  # сколько фраз просили озвучить впрок и как их зовут

    def begin(self, t1: float) -> None:
        self.begun.append(t1)

    @contextlib.contextmanager
    def letter(self, aloud: bool, who: str = ""):
        self.letters.append(aloud)
        self.lines = []
        yield self.lines

    def asking(self) -> bool:
        return self.alarms.asking()

    def patience(self) -> float:
        return sh.ANSWER_S

    def hush(self, text: str) -> str:
        return text

    def dress(self, text: str) -> str:
        return text

    def busy(self) -> bool:
        return False

    def stop(self, asked: bool = True) -> None:
        self.hushes += asked
        self.said.append("замолчала")
        if self.tells:
            self.unsaid.keep([(self.tells, None, "")], 0.0, False)

    def go_on(self, mistaken: bool = False) -> bool:
        left = self.unsaid.take()[0]
        self.said += ["дальше, себя не слушая" if mistaken else "дальше"] * len(left)
        return bool(left)

    def earcon(self) -> None:
        pass

    def tone(self, kind: str) -> None:
        self.said.append(kind)

    def speak(self, text: str, key: str = "") -> None:
        self.said.append(text)

    def say_offline(self, key: str) -> None:
        self.said.append(key)

    async def trouble(self, key: str) -> None:
        self.said.append(key)

    def ready(self, key: str) -> bool:
        return key in self.voiced

    def refresh_offline(self, delay: float = 0.0) -> None:
        pass

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass


class _Player:
    """Проигрыватель: что с ним делали. Звучит с самого начала."""

    def __init__(self) -> None:
        self.sounding = self.playing = True
        self.done: list = []

    def hold(self) -> None:
        self.done.append("hold")

    def pause(self) -> None:
        self.playing, self.sounding = False, False
        self.done.append("pause")

    def asked(self, text: str):
        return station_media_ask.asked(text, self.playing)

    def do(self, order) -> str:
        self.done.append((order.do, order.what))
        return "Включаю."


class _Bt:
    phone = None

    def __init__(self, log) -> None:
        pass

    async def player(self):
        return self.phone

    async def ensure_alias(self) -> None:
        pass

    async def watch_connections(self, on_change) -> None:
        pass

    async def handle(self, rest: str) -> str:
        return ""

    async def give_way(self, on: bool) -> bool:
        return False


class _Room:
    """Комната с колонкой: кто что сказал, что из этого распознано и что дошло до хода.

    ``recognise`` и ``turn`` — очереди шагов «(итог, что происходит в комнате, пока это идёт)»."""

    def __init__(self) -> None:
        self.mic = _TapeMic()
        self.live: "_Live | None" = None
        self.recognise: list = []
        self.turn: list = []
        self.stand: "types.SimpleNamespace | None" = None
        self.error = ""  # чем отказало распознавание; пусто — работает
        self.alarms: "station_alarm.Alarms | None" = None
        self.bell: dict = {}  # что цикл дал звонку
        self.hears: dict = {}  # что слышит своё ухо; пусто — его нет
        self.named_above = QUIET  # в звуке громче этого
        self.phrases: list = []  # длина каждой фразы, ушедшей в распознавание, с
        self.rushed: list = []  # какие из них колонке спешно: спросить оба облака сразу
        self.heard: list = []  # текст каждого хода
        self.times: list = []  # когда звучала фраза каждого хода: начало и конец
        self.forgotten: list = []  # до какого времени сказанное не колонке — уже не просьба
        self.guard = types.SimpleNamespace(lost=False, run=_nothing, look=_nothing)  # сторож связи

    def hear(self, pcm: bytes, rush: bool) -> station_stt.Heard:
        self.phrases.append(len(pcm) / 2 / sh.RATE)
        self.rushed.append(rush)
        text, meanwhile = self.recognise.pop(0)
        meanwhile()
        return station_stt.Heard(text, "yandex", self.error)

    async def take_turn(self, text: str, began: float, ended: float) -> station_stand.Turn:
        self.heard.append(text)
        self.times.append((began, ended))
        said, meanwhile = self.turn.pop(0)
        meanwhile()
        return station_stand.Turn(said is not NOT_TO_US, "no_wake", said)


def _nothing() -> None:
    pass


def _nothing_said(line: str) -> None:
    pass


async def _done(*args, **kwargs) -> None:
    pass


class _Ear:
    """Своё ухо: что ему слышится и насколько громким должен быть звук (по умолчанию — громче комнаты), решает тест.
    Судит о последней секунде."""

    def __init__(self, room) -> None:
        self.room, self.levels = room, []

    def hear(self, frame: bytes) -> dict:
        self.levels = [*self.levels, max(array.array("h", frame))][-33:]
        named = max(self.levels) > self.room.named_above
        return self.room.hears if named else dict.fromkeys(self.room.hears, 0.01)


class _Bell:
    """Звонок, который не звонит: кто звонит, решает тест."""

    def __init__(self, room, *args, **given) -> None:
        room.bell.update(given)

    async def run(self) -> None:
        pass


@pytest.fixture
def room(monkeypatch, tmp_path) -> _Room:
    """Всё, что ``serve`` поднимает до цикла, — подставное: устройства, сеть, Bluetooth, страница настроек."""
    room = _Room()
    log = types.SimpleNamespace(window=lambda: [], tokens=lambda: 0)
    room.alarms = station_alarm.Alarms(tmp_path, _nothing_said)
    stand = types.SimpleNamespace(rbx_reporter=None, rbx_alarms=room.alarms, engine=types.SimpleNamespace(log=log),
                                  hear=room.take_turn, close=_nothing, rbx_lines=[],
                                  backlog=types.SimpleNamespace(note_addressed=room.forgotten.append))
    room.stand = stand

    def live(*args) -> _Live:
        room.live = _Live(*args)
        return room.live

    monkeypatch.setenv("RBX_HFP", "0")
    monkeypatch.delenv("RBX_MIC_FIFO", raising=False)
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "KWS_DIR", tmp_path / "kws")
    monkeypatch.setattr(sh, "_CLICK", [0.0, 0.0])
    monkeypatch.setattr(sh, "Mic", lambda: room.mic)
    monkeypatch.setattr(sh, "Ring", _Ring)
    monkeypatch.setattr(sh, "LiveOut", live)
    monkeypatch.setattr(sh, "make_stand", lambda args: stand)
    monkeypatch.setattr(sh, "install_phone_tool", lambda *args: None)
    monkeypatch.setattr(sh, "Keys", lambda *args: None)
    monkeypatch.setattr(sh, "start_setup", _done)
    monkeypatch.setattr(sh, "announce_start", lambda *args: None)
    monkeypatch.setattr(station_ear, "Ear", lambda *args, **given: _Ear(room))
    monkeypatch.setattr(station_bell, "Bell", lambda *args, **given: _Bell(room, *args, **given))
    monkeypatch.setattr(station_bt, "BtMedia", _Bt)
    monkeypatch.setattr(station_netwatch, "Guard", lambda log: room.guard)
    monkeypatch.setattr(station_update, "Updater", lambda *args: types.SimpleNamespace(current=lambda: "v0.0.0"))
    return room


def _serve(room: _Room) -> None:
    """Прокрутить цикл до конца ленты."""
    voice = types.SimpleNamespace(hear=room.hear, synth_pcm=None, lines=lambda: [])
    with pytest.raises(_TapeOver):
        asyncio.run(asyncio.wait_for(sh.serve(voice, None), 20))
    assert room.mic.closed


def test_request_said_right_after_the_name_is_heard(room):
    """«Игорёк… включи музыку»: просьба сказана, пока распознаётся имя, — она доходит и целиком."""
    def ask() -> None:
        room.mic.record(0.3, QUIET)
        room.mic.phrase(1.8)

    room.recognise = [("Игорёк", ask), ("Включи музыку", _nothing)]
    room.turn = [([], _nothing), (["Включаю."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.6)

    _serve(room)

    assert room.heard == ["Игорёк", "Игорёк, Включи музыку"]
    assert room.phrases[1] >= 1.8  # с начала, а не с середины


def test_request_that_outlasts_the_nameless_turn_is_not_cut(room):
    """Человек начал просьбу до конца хода над именем, а договорил после: начало не выброшено."""
    room.recognise = [("Игорёк", lambda: room.mic.record(1.2, LOUD)), ("Мой любимый цвет зелёный", _nothing)]
    room.turn = [([], lambda: room.mic.phrase(1.2)), (["Запомнил."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.6)

    _serve(room)

    assert room.heard == ["Игорёк", "Игорёк, Мой любимый цвет зелёный"]
    assert room.phrases[1] >= 2.4


@pytest.mark.parametrize("silence, before", [(1.2, False), (30.0, True)], ids=["говорят дальше", "замолчали"])
def test_name_after_a_talk_waits_for_the_request(room, monkeypatch, silence, before):
    """Рядом говорили, потом «Игорёк…». Скажут дальше — просьба это, а не обрывок разговора (26.12 на него колонка и
    отвечала, а подкаст, о котором её попросили, пропал). Замолчали — просьбу сказали до имени."""
    monkeypatch.setattr(sh, "NAME_PAUSE_S", 0.3)

    def name() -> None:
        room.mic.record(silence, QUIET)
        if not before:
            room.mic.phrase(1.8)

    room.recognise = [("Который час", _nothing), ("Игорёк", name), ("Включи подкаст", _nothing)]
    room.turn = [(NOT_TO_US, _nothing), ([], _nothing), (["Включаю."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    called = room.mic.phrase(0.6) + sh.END_SILENCE_S

    _serve(room)

    assert room.heard == ["Который час", "Игорёк"] + ([] if before else ["Игорёк, Включи подкаст"])
    assert room.forgotten == [pytest.approx(called - (sh.BEFORE_NAME_S if before else 0), abs=0.1)]


@pytest.mark.parametrize("gate, asked", [("1", 0), ("0", 1)])
def test_talk_in_which_the_name_is_not_heard_stays_home(room, monkeypatch, gate, asked):
    """#7270: до облака чужой разговор не доходит, а не только до ответа."""
    monkeypatch.setenv("RBX_EAR_GATE", gate)
    room.hears, room.turn = {"igorek": 0.03}, [(NOT_TO_US, _nothing)]
    _say(room, "Купи по дороге молока")
    _serve(room)
    assert len(room.phrases) == len(room.heard) == asked and room.live.said == []


@pytest.mark.parametrize("goes_on", [False, True], ids=["замолчали", "говорят дальше"])
def test_request_said_before_the_name_is_recognised_when_it_is_called(room, monkeypatch, goes_on):
    """«Который час… Игорёк!»: просьба осталась дома, а имя прозвучало — тогда её и распознают. Скажут просьбу после
    имени — сказанное до него так и остаётся дома."""
    monkeypatch.setattr(sh, "NAME_PAUSE_S", 0.3)
    room.hears, room.named_above = {"igorek": 0.97}, LOUD

    def name() -> None:
        room.mic.record(1.2 if goes_on else 30.0, QUIET)
        if goes_on:
            room.mic.phrase(1.8)

    room.recognise = [("Игорёк", name), ("Включи подкаст" if goes_on else "Который час", _nothing)]
    room.turn = [([], _nothing), (["Включаю."], _nothing)] if goes_on else [
        (NOT_TO_US, _nothing), (["Полдень."], _nothing)]
    room.mic.record(1.0, QUIET)
    asked = room.mic.phrase(1.5)
    called = room.mic.phrase(0.6, LOUD + 500)

    _serve(room)

    assert room.heard == (["Игорёк", "Игорёк, Включи подкаст"] if goes_on else ["Который час", "Игорёк"])
    assert len(room.phrases) == 2
    if not goes_on:  # ядру — когда она звучала на самом деле, и что она ещё не стара
        assert room.times[0] == (pytest.approx(asked - 1.5, abs=0.3), pytest.approx(asked + sh.END_SILENCE_S, abs=0.1))
        assert room.forgotten == [pytest.approx(called + sh.END_SILENCE_S - sh.BEFORE_NAME_S, abs=0.1)]


def test_name_long_after_a_talk_is_only_a_name(room, monkeypatch):
    """Говорили минуту назад — не о том и речь: просьбы ждём сразу, без паузы."""
    monkeypatch.setattr(sh, "NAME_PAUSE_S", 60.0)  # ждал бы — лента встала бы
    room.recognise = [("Купи молока", _nothing), ("Игорёк", _nothing), ("Включи музыку", _nothing)]
    room.turn = [(NOT_TO_US, _nothing), ([], _nothing), (["Включаю."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    room.mic.record(60.0, QUIET)
    called = room.mic.phrase(0.6) + sh.END_SILENCE_S
    asked = room.mic.record(1.5, LOUD)
    room.mic.record(1.0, QUIET)

    _serve(room)

    assert room.heard == ["Купи молока", "Игорёк", "Игорёк, Включи музыку"]
    assert room.forgotten == [pytest.approx(called, abs=0.1)]
    began, ended = room.times[2]  # ядру — когда просьба звучала на самом деле
    assert ended == pytest.approx(asked + sh.END_SILENCE_S, abs=0.1) and began == pytest.approx(asked - 1.5, abs=0.2)


def test_request_after_noise_is_heard(room):
    """Хлопнула дверь, в распознавании пусто; человек заговорил, пока облако разбирало хлопок, — его слышно."""
    room.recognise = [("", lambda: room.mic.phrase(1.5)), ("Игорёк, как дела?", _nothing)]
    room.turn = [(["Хорошо."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.4)

    _serve(room)

    assert room.heard == ["Игорёк, как дела?"]


def test_breath_after_the_name_does_not_split_the_request(room):
    """«Игорёк… включи музыку» с паузой в полсекунды: облако спрошено уже в ней, но верен ответ на целую фразу."""
    room.hears = {"igorek": 0.97}
    room.recognise = [("Игорёк", _nothing), ("Игорёк, включи музыку", _nothing)]
    room.turn = [(["Включаю."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.record(0.6, LOUD)
    room.mic.record(0.5, QUIET)
    room.mic.phrase(1.2)

    _serve(room)

    assert room.heard == ["Игорёк, включи музыку"] and room.rushed == [True, True]
    assert room.phrases[0] < 2 < room.phrases[1]  # с секундой тишины до имени


@pytest.mark.parametrize("request_said, turns", [("Игорёк, а про кота?", 1), ("Игорёк, хватит", 0)])
def test_name_said_over_the_answer_stops_it_and_the_request_is_heard(room, request_said, turns):
    """Колонка рассказывает, а ей говорят «Игорёк, …»: она замолкает, и просьба слышна целиком, с имени. «Хватит» —
    это и всё, что от неё хотели: ни ответа, ни восьми секунд ожидания просьбы без имени."""
    def interrupt() -> None:
        room.hears = {"igorek": 0.97}
        room.mic.muted = True
        room.mic.over_voice(1.0, QUIET)
        room.mic.over_voice(1.2, LOUD)  # имя и начало просьбы — ещё поверх рассказа
        room.mic.flush()
        room.mic.muted = False
        room.mic.phrase(0.5)

    room.recognise = [("Игорёк, расскажи сказку", _nothing), (request_said, _nothing)]
    room.turn = [(["Жил-был пёс…"], interrupt), (["Жил-был кот…"], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert room.heard == ["Игорёк, расскажи сказку", request_said][:1 + turns]
    assert "замолчала" in room.live.said and room.phrases[-1] >= 1.7 and not room.mic.caught
    assert room.live.hushes == 1 - turns  # назвали по имени — ещё не «хватит»


def _tale(room: _Room, over: float, after: float = 0.0) -> None:
    """Сказка, посреди которой колонке слышится имя: ``over`` секунд звука поверх её голоса и ``after`` — уже без."""
    def tell() -> None:
        room.live.tells, room.hears = "Никому не открывай. Кто там?", {"igorek": 0.97}
        room.mic.muted = True
        room.mic.over_voice(1.0, QUIET)
        room.mic.over_voice(over, LOUD)
        room.mic.muted, room.hears = False, {"igorek": 0.03}
        room.mic.record(after, LOUD)
        room.mic.record(1.0, QUIET)

    room.recognise = [("Игорёк, расскажи сказку", _nothing)]
    room.turn = [(["Жил-был пёс…"], tell)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)


@pytest.mark.parametrize("text", ["", "你看看。", "не открывай никому"])
def test_name_that_was_only_fancied_does_not_end_the_tale(room, text):
    """27.12, полная громкость: колонка услышала своё имя в своей же сказке и замолчала, а на шум ответила."""
    _tale(room, 0.6, after=0.6)
    room.recognise.append((text, _nothing))
    _serve(room)
    assert room.live.said[-2:] == ["замолчала", "дальше, себя не слушая"] and room.heard == ["Игорёк, расскажи сказку"]


def test_nobody_speaks_after_the_name_so_the_tale_goes_on(room, monkeypatch):
    monkeypatch.setattr(sh, "DOUBT_S", 0.05)
    _tale(room, 0.1)
    room.mic.record(3.0, QUIET)
    room.recognise.append(("", _nothing))
    frame = room.mic.frame

    def wait_for_the_tale() -> bytes:
        until = time.time() + 5
        while room.mic.q.empty() and "замолчала" in room.live.said[-1:] and time.time() < until:
            time.sleep(0.01)
        return frame()

    room.mic.frame = wait_for_the_tale
    _serve(room)
    assert room.live.said[-2:] == ["замолчала", "дальше, себя не слушая"]


def test_quieter_in_the_middle_of_a_tale_does_not_end_it(room, monkeypatch):
    monkeypatch.setitem(sh.STATION_STATE, "volume", 205)
    _tale(room, 1.2, after=0.5)
    room.recognise.append(("Игорёк, тише", _nothing))
    room.turn.append((["Говорю тише."], lambda: sh.STATION_STATE.update(volume=180)))
    _serve(room)
    assert room.heard[-1] == "Игорёк, тише" and room.live.said[-2:] == ["замолчала", "дальше"]


def test_fancied_name_over_the_radio_does_not_bring_an_old_tale_back(room):
    room.stand.rbx_player = _Player()
    _tale(room, 0.6, after=0.6)
    tell = room.turn[0][1]

    def play() -> None:
        room.live.unsaid.keep([("Старая сказка.", None, "")], 0.0, False)
        room.live.unsaid.at -= 60
        tell()
        room.live.tells = ""  # звучит не она, а передача

    room.turn = [(["Включаю."], play)]
    room.recognise.append(("", _nothing))
    _serve(room)
    assert room.live.said[-1] == "замолчала" and room.live.unsaid.fresh()


@pytest.mark.parametrize("strict, said", [(False, ["замолчала"]), (True, ["замолчала", "button_only"])])
def test_stop_said_over_the_ringing_bell_stops_it(room, strict, said):
    """«Стоп» прямо поверх мелодии, а не в паузе между кругами. Имени не надо, и в облако ничего не идёт. Просили
    замолкать только от кнопки — колонка так и ответит и зазвонит дальше."""
    room.hears = {"stop": 0.97}

    def ring() -> None:
        _ring(room, strict)
        room.mic.muted = True
        room.mic.over_voice(0.6, LOUD)
        room.mic.muted = False

    room.turn = [([], ring)]
    _say(room, "Игорёк")
    _serve(room)
    assert bool(room.alarms.ringing) is strict and room.live.said[-len(said):] == said and len(room.phrases) == 1
    assert room.live.hushes


@pytest.mark.parametrize("word, now, hushed, volume", [
    ("стоп", "", True, 205), ("хватит", "", True, 205), ("громче", "", False, 230), ("тише", "", False, 180),
    ("дальше", "", False, 205), ("стоп", "deaf", False, 205), ("тише", "rings", True, 205)])
def test_factory_word_over_the_answer_needs_no_name(room, monkeypatch, word, now, hushed, volume):
    """«Стоп» и «громче» поверх рассказа слышит прошивка: ни имени, ни облака. Свои же слова колонка не слушает. А
    звонку «тише» — то же, что «хватит»: убавлять его, чтобы проспать, незачем."""
    listener: dict = {}
    monkeypatch.setattr(station_hearing, "Words", lambda program, said, log: listener.update(said=said))
    monkeypatch.setattr(sh.subprocess, "run", lambda *args, **given: None)
    monkeypatch.setattr(sh, "click", _nothing)
    monkeypatch.setitem(sh.STATION_STATE, "volume", 205)
    room.mic.fronts = [station_hearing.Front("/hearing", 3)]

    def tell() -> None:
        if now == "rings":
            _ring(room)
        room.mic.muted, room.mic.over.deaf = True, now == "deaf"
        listener["said"](word)
        room.mic.muted = False

    room.recognise = [("Игорёк, расскажи сказку", _nothing)]
    room.turn = [(["Жил-был пёс…"], tell)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert ("замолчала" in room.live.said) is hushed and sh.STATION_STATE["volume"] == volume
    assert len(room.phrases) == 1


@pytest.mark.parametrize("asked, done", [
    ("Игорёк, который час?", ["hold"]), ("Игорёк, дальше", ["hold", ("next", "")]),
    ("Игорёк, хватит", ["hold", "pause"])])
def test_name_said_over_a_podcast_makes_it_wait(room, asked, done):
    """Назвали — передача замолкает и ждёт; что с ней дальше, решает просьба. Закрывая хост, место запоминаем."""
    room.hears = {"igorek": 0.97}
    room.stand.rbx_player = player = _Player()

    def call() -> None:
        room.mic.media = True
        room.mic.over_voice(0.6, LOUD)
        room.mic.media = False
        room.mic.phrase(1.0)

    room.recognise = [("Игорёк, расскажи сказку", _nothing), (asked, _nothing)]
    room.turn = [(["Жил-был пёс…"], call), (["Полдень."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert player.done == [*done, "pause"]


def test_factory_word_pauses_a_podcast(room, monkeypatch):
    listener: dict = {}
    monkeypatch.setattr(station_hearing, "Words", lambda program, said, log: listener.update(said=said))
    room.mic.fronts = [station_hearing.Front("/hearing", 3)]
    room.stand.rbx_player = player = _Player()

    def tell() -> None:
        room.mic.over.deaf = True  # колонка только что назвала себя — но звучит уже не она
        room.mic.media = True
        listener["said"]("пауза")

    room.recognise = [("Игорёк, расскажи сказку", _nothing)]
    room.turn = [(["Жил-был пёс…"], tell)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert player.done == ["pause", "pause"]


@pytest.mark.parametrize("asked, phone, done", [
    ("Игорёк, включи подкаст про космос", None, [("start", "космос")]),
    ("Игорёк, включи музыку", None, [("start", "")]), ("Игорёк, включи музыку", "/org/bluez/player0", [])])
def test_podcast_is_turned_on_without_the_model(room, monkeypatch, asked, phone, done):
    """Телефон подключён — «включи музыку» относится к нему."""
    monkeypatch.setattr(_Bt, "phone", phone)
    room.stand.rbx_player = player = _Player()
    room.recognise = [(asked, _nothing)]
    room.turn = [([], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert player.done == [*done, "pause"] and len(room.heard) == (0 if done else 1)


def test_podcast_goes_on_only_when_nobody_talks(room):
    room.stand.rbx_player = player = _Player()
    states: list = []

    def look() -> None:
        states.append(("ход", player.quiet()))

    room.recognise = [("Игорёк, как дела?", look)]
    room.turn = [(["Хорошо."], look)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    frame = room.mic.frame

    def heard() -> bytes:
        if len(states) == 2:
            states.append(("тишина", player.quiet()))
        return frame()

    room.mic.frame = heard

    _serve(room)

    assert states == [("ход", False), ("ход", False), ("тишина", True)] and player.mic is room.mic


def test_own_voice_after_an_answer_is_not_heard(room):
    """Ход со словами: в очереди микрофона голос самой колонки — он не фраза и в распознавание не идёт."""
    room.recognise = [("Игорёк, как дела?", _nothing)]
    room.turn = [(["Хорошо."], lambda: room.mic.phrase(1.5))]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert room.heard == ["Игорёк, как дела?"] and len(room.phrases) == 1


def test_own_click_left_in_the_queue_is_not_a_phrase(room):
    """После хода без слов очередь не чистится — и свой щелчок «услышал» остаётся в ней. Фразу из очереди колонка
    читает позже, чем она записана, поэтому щелчок узнаётся по времени записи, а не по «сейчас»."""
    def click_then_ask() -> None:
        room.mic.click()
        room.mic.phrase(1.5)

    room.recognise = [("Игорёк", _nothing), ("Включи музыку", _nothing)]
    room.turn = [([], click_then_ask), (["Включаю."], _nothing)]
    room.mic.record(12.0, QUIET)  # порог VAD опускается к шуму комнаты за секунды: раньше щелчок ниже порога
    room.mic.phrase(0.6)

    _serve(room)

    assert room.heard == ["Игорёк", "Игорёк, Включи музыку"]
    assert len(room.phrases) == 2 and room.phrases[1] >= 1.5


def test_short_request_under_the_click_is_not_lost(room):
    """23.12 на колонке: «включи музыку» (1,26 с) началась за 0,34 с до щелчка «услышал» — и пропала: по прежней
    рамке она сошла за сам щелчок."""
    def ask() -> None:
        started = room.mic.now - 5 * sh.FRAME_S  # фраза VAD начинается пятью тихими кадрами до речи
        sh._CLICK[:] = [started + 0.34, started + 0.34 + 0.232]
        room.mic.phrase(0.3)

    room.recognise = [("Игорёк", _nothing), ("Включи музыку", _nothing)]
    room.turn = [([], ask), (["Включаю."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.6)

    _serve(room)

    assert room.heard == ["Игорёк", "Игорёк, Включи музыку"]
    assert room.phrases[1] == pytest.approx(1.26 - 0.5, abs=0.04)  # та самая фраза; спрошена ещё в паузе


@pytest.mark.parametrize("error, answer", [("", "heard"), ("offline", "no_net")])
@pytest.mark.parametrize("level, name, called", [(LOUD, 0.97, True), (NOISE, 0.97, False), (LOUD, 0.3, False)])
def test_name_heard_only_by_own_model_must_be_louder_than_the_room(
        room, monkeypatch, level, name, called, error, answer):
    """Облако слов не дало (или не ответило), а своя модель уверена, что это имя. Голосу колонка отвечает — «Слушаю»
    или «нет интернета», — шуму комнаты нет: за имя модель принимает и его. Громкий стук именем не назван — тоже нет."""
    room.hears = {"igorek": name}
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_net")
    room.error = error
    room.recognise = [("", _nothing)]
    room.mic.record(12.0, QUIET)  # порог VAD опускается к шуму комнаты за секунды
    room.mic.record(0.6, level)
    room.mic.record(1.0, QUIET)

    _serve(room)

    assert len(room.phrases) == 1  # фраза была в обоих случаях
    assert room.live.said == ([answer] if called else [])


@pytest.mark.parametrize("name, trouble, asked, said", [
    (0.3, "no_internet", 0, []), (0.97, "no_internet", 0, ["no_internet"]), (0.97, "", 1, ["heard"])])
def test_without_the_internet_the_cloud_is_not_waited_for(room, monkeypatch, name, trouble, asked, said):
    """27.12: Wi-Fi был, а интернета в нём нет. Каждый шум ждал облако по 15–20 с, очередь стояла — колонка «висла».
    Теперь шум туда не идёт, а позвали — ответ сразу. Вернулся интернет, а сторож ещё не заметил, — как обычно."""
    checked: list = []  # проверка сама ждёт до двух секунд: шум её не стоит
    room.hears, room.guard.lost = {"igorek": name}, True
    monkeypatch.setattr(sh, "net_trouble", lambda: checked.append(name) or trouble)
    room.recognise = [("", _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.6)
    _serve(room)
    assert len(room.phrases) == asked and room.live.said == said and len(checked) == (name > 0.5)


@pytest.mark.parametrize("name, letters, heard", [
    (0.1, True, [f"{sh.WAKE_WORDS[0]}, Как дела?"]), (0.1, None, []),
    (0.3, True, [f"{sh.WAKE_WORDS[0]}, Как дела?"]), (0.3, None, ["Как дела?"]), (0.3, False, []), (0.02, True, [])],
    ids=["слышно буквами", "и буквами нет", "облако имени не записало", "решает облако", "ясно слышно другое", "имени нет"])
def test_name_drowned_by_the_road_gets_a_second_opinion(room, monkeypatch, name, letters, heard):
    """В гуле ухо слышит имя на 0,1 — и просьба оставалась дома, а облако писало её без имени. Буквы слышат его и там. А
    ясно слышно другое — облаку об этом разговоре знать незачем."""
    given: list = []
    monkeypatch.setattr(sh.station_phrases, "called", lambda base, pcm, log: given.append(len(pcm) / 2 / sh.RATE) or letters)
    room.hears = {"igorek": name}
    room.recognise, room.turn = [("Как дела?", _nothing)], [(["Отлично."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(4.0)
    _serve(room)
    assert room.heard == heard and len(room.phrases) == len(heard)
    assert given == [3.2] * (name > 0.05)  # имя — в начале фразы


@pytest.mark.parametrize("letters, heard", [
    (True, f"{sh.WAKE_WORDS[0]}, рисуй игры на лампе"), (False, "Верёвка, рисуй игры на лампе")],
                         ids=["буквы слышат имя", "и буквы не слышат"])
def test_name_the_cloud_wrote_wrong_is_read_by_letters(room, monkeypatch, letters, heard):
    """2.01: «Игорёк, рисуй игры» облако записало «Верёвка рисуй…», и просьба пропала, а буквами было ясно: «игорек рисуй»."""
    given: list = []
    monkeypatch.setattr(sh.station_phrases, "called", lambda base, pcm, log: given.append(len(pcm) / 2 / sh.RATE) or letters)
    room.hears = {"igorek": 0.7}
    room.recognise, room.turn = [("Верёвка, рисуй игры на лампе", _nothing)], [(["Рисую."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(4.0)
    _serve(room)
    assert room.heard == [heard] and given == [3.2]


@pytest.mark.parametrize("name, lost, asked, turns", [(0.97, False, 3, 1), (0.3, False, 1, 0), (0.97, True, 1, 0)],
                         ids=["звали", "не звали", "интернета нет"])
def test_phrase_that_got_lost_on_the_way_is_sent_again(room, monkeypatch, name, lost, asked, turns):
    """30.12 в машине каждая вторая просьба не доходила до облака, и повторять её приходилось человеку."""
    room.hears, room.error = {"igorek": name}, "offline"
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet" if lost else "")
    room.recognise = [("", lambda: setattr(room.guard, "lost", lost)), ("", _nothing),
                      ("Игорёк, как дела", lambda: setattr(room, "error", ""))]
    room.turn = [(["Отлично."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    _serve(room)
    assert len(room.phrases) == asked and len(room.heard) == turns
    assert room.live.said == ["thinking"] * (asked > 1) + ["no_internet"] * lost


def test_what_own_ear_has_understood_is_not_sent_again(room, monkeypatch):
    """«Какой расход» не дошло до облака, а своё ухо разобрало: ответ сразу, без двадцати секунд попыток."""
    done: list = []

    async def deed(wishes, mute, *others) -> bool:
        done.append((wishes, mute))
        return True

    room.hears, room.error, room.recognise = {"igorek": 0.97}, "offline", [("", _nothing)]
    monkeypatch.setattr(sh, "net_trouble", lambda: "")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: ("какой расход",))
    monkeypatch.setattr(sh, "own_deed", deed)
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    _serve(room)
    assert done == [(("какой расход",), False)] and not room.live.said and len(room.phrases) == 1


@pytest.mark.parametrize("lost", [True, False], ids=["интернета нет", "связь медленная"])
def test_request_after_a_pause_is_heard_without_the_cloud(room, monkeypatch, lost):
    """«Игорёк!» — вдох — «какой расход?». С сетью колонка ждала просьбу, а без сети говорила «интернета нет» поверх неё."""
    done, clicks, wishes = [], [], [sh.station_phrases.ALONE, ("какой расход",)]

    async def deed(wish, mute, *others) -> bool:
        if wish == sh.station_phrases.ALONE:
            return await real_deed(wish, mute, *others)
        done.append(wish)
        return True

    real_deed = sh.own_deed
    monkeypatch.setattr(sh, "own_deed", deed)
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    monkeypatch.setattr(sh.station_net.Pace, "slow", True)
    monkeypatch.setattr(sh.station_own_words, "asked", lambda *given, **more: wishes.pop(0))
    monkeypatch.setattr(_Live, "earcon", lambda self: clicks.append(len(done)))
    room.hears, room.guard.lost = {"igorek": 0.97}, lost
    room.recognise = [("", lambda: time.sleep(0.2)), ("", lambda: time.sleep(0.2))]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.6)
    room.mic.phrase(1.5)
    _serve(room)
    assert done == [("какой расход",)] and clicks == [0] and not wishes and room.live.said == []


@pytest.mark.parametrize("slow_net", [False, True], ids=["облако молчит", "связь медленная"])
@pytest.mark.parametrize("wish, able, asked, said", [
    (("какой расход",), True, [("какой расход",)], []),  # облако ещё думает, а ответ уже прозвучал
    (("следующий",), False, [("следующий",)], ["Отлично."]),  # без облака не сделать: ждём его, а второй раз не пробуем
    ((), True, [], ["Отлично."]),
], ids=["сделано", "не вышло", "не разобрать"])
def test_own_ear_does_not_wait_for_a_slow_cloud(room, monkeypatch, wish, able, asked, said, slow_net):
    """30.12 на трассе: «расход покажи» облако разбирало пятнадцать секунд. На медленной связи ухо спрашивают сразу."""
    done, heard = [], threading.Event()

    async def deed(wishes, mute, *others) -> bool:
        done.append(wishes)
        heard.set()
        return able

    def slow() -> None:
        heard.wait(5.0 if wish else 0.1)
        time.sleep(0.05 if able and wish else 0)

    room.hears, room.recognise = {"igorek": 0.97}, [("Игорёк, как дела", slow)]
    room.turn = [([], lambda: room.live.speak("Отлично."))]
    monkeypatch.setattr(sh, "OWN_S", 60.0 if slow_net else 0.02)
    monkeypatch.setattr(sh.station_net.Pace, "slow", slow_net)
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log, skip, hasty: hasty and wish)
    monkeypatch.setattr(sh, "own_deed", deed)
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    _serve(room)
    assert done == asked and room.live.said == said and len(room.phrases) == 1
    kept = [json.loads(line) for line in (sh.KWS_DIR / "index.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row["text"], row.get("own")) for row in kept] == ([("", wish[0])] if not said else [("Игорёк, как дела", None)])


@pytest.mark.parametrize("here, skipped", [
    (True, frozenset()), (False, sh.station_own_words.CAR), (None, sh.station_own_words.CAR)],
    ids=["едем", "дома", "машины нет"])
def test_words_about_the_car_wait_for_the_cloud_at_home(room, monkeypatch, here, skipped):
    """«Какая температура на улице» дома, а облако задумалось: ответ о двигателе был бы невпопад."""
    asked: list = []
    car = None if here is None else types.SimpleNamespace(here=here, start=_nothing, asked=lambda _text: None)
    monkeypatch.setattr(_Live, "car", car, raising=False)
    monkeypatch.setattr(sh, "OWN_S", 0.0)
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log, skip, hasty: asked.append(skip) or ())
    room.hears = {"igorek": 0.97}
    room.recognise, room.turn = [("Игорёк, как дела", lambda: time.sleep(0.1))], [([], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    _serve(room)
    assert asked == [skipped] and len(room.heard) == 1


def test_phrase_is_not_sent_again_forever(room, monkeypatch):
    room.hears, room.error = {"igorek": 0.97}, "offline"
    monkeypatch.setattr(sh, "net_trouble", lambda: "")
    now = [0.0]
    monkeypatch.setattr(sh, "steady", lambda: now[0])
    room.recognise = [("", lambda: now.__setitem__(0, now[0] + 8)) for _ in range(9)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    _serve(room)
    assert len(room.phrases) == 4 and room.live.said == ["thinking", "stt_fail"]


@pytest.fixture
def road(room, monkeypatch) -> _Room:
    """Дорога: колонку позвали, а интернета как раз нет. Вернётся он, едва она об этом скажет."""

    async def trouble(live, key: str) -> None:
        live.said.append(key)
        room.guard.lost = False

    room.hears, room.guard.lost = {"igorek": 0.97}, True
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda *given: ())
    monkeypatch.setattr(station_pending, "LOOK_S", 0.0)
    monkeypatch.setattr(station_pending, "AGAIN_S", 0.0)
    monkeypatch.setattr(_Live, "trouble", trouble)
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    return room


@pytest.mark.parametrize("voiced, said", [(("will_answer",), "will_answer"), ((), "no_internet")],
                         ids=["фраза готова", "ещё не озвучена"])
def test_request_that_missed_the_net_is_answered_when_it_is_back(road, monkeypatch, voiced, said):
    """30.12 в машине: пять просьб подряд пропали, а интернет каждый раз возвращался через несколько секунд."""
    monkeypatch.setattr(_Live, "voiced", voiced)
    road.recognise = [("Игорёк, какая погода", _nothing)]
    road.turn = [(["Снег."], lambda: road.live.speak("Снег."))]
    road.mic.waits = lambda: road.live.pending.wish or not road.heard
    _serve(road)
    assert road.heard == ["Игорёк, какая погода"] and road.live.said == [said, "answers_now", "Снег."]


def test_answer_without_a_voice_is_told_when_the_net_is_back(road, monkeypatch):
    """Ответ уже есть, пропала связь, пока его озвучивали: ни распознавать, ни думать второй раз не нужно."""
    kept = station_pending.Wish(line="Снег.", voice="дед")

    def speak_as(live, line: str, voice: str) -> None:
        live.said.append((line, voice))
        live.pending.told(line)

    monkeypatch.setattr(_Live, "speak_as", speak_as, raising=False)
    monkeypatch.setattr(sh, "unanswered", _done)
    road.guard.lost = False
    road.recognise = [("Игорёк, какая погода", _nothing)]
    road.turn = [(["Снег."], lambda: road.live.pending.keep(kept))]
    road.mic.waits = lambda: road.live.pending.wish or not road.heard
    _serve(road)
    assert road.live.said == ["answers_now", ("Снег.", "дед")] and len(road.heard) == len(road.phrases) == 1


@pytest.mark.parametrize("text", ["", "а я ему и говорю", "Игорёк."], ids=["шум", "не ей", "одно имя"])
def test_phrase_without_a_request_is_not_answered_later(road, text):
    road.hears = {"igorek": 0.7}
    road.recognise = [(text, _nothing)]
    road.mic.waits = lambda: road.live.pending.wish or road.recognise
    _serve(road)
    assert not road.heard and road.live.said == ["no_internet"]


def test_request_said_again_is_answered_once(road, monkeypatch):
    """Не дождался и попросил ещё раз, а связь уже есть: отвечать на прежнюю просьбу незачем."""
    repeated: list = []

    def again() -> bool:
        if not repeated:
            repeated.append(road.mic.phrase(1.5))
        return False

    monkeypatch.setattr(station_pending, "LOOK_S", 60.0)
    road.recognise, road.turn = [("Игорёк, какая погода", _nothing)], [(["Снег."], _nothing)]
    road.mic.waits = again
    _serve(road)
    assert len(road.heard) == 1 and not road.live.pending.wish


def test_request_waits_while_somebody_is_talking(road, monkeypatch):
    """Связь вернулась, пока человек говорит: сперва выслушать его — может, просит о том же."""
    asked: list = []
    silent = property(lambda _vad: asked.append("смотрит") or len(asked) > 30, lambda _vad, _still: None)
    monkeypatch.setattr(sh.Vad, "idle", silent, raising=False)
    road.recognise = [("Игорёк, какая погода", lambda: asked.append("распознала"))]
    road.turn = [(["Снег."], _nothing)]
    road.mic.waits = lambda: road.live.pending.wish or not road.heard
    _serve(road)
    assert asked.index("распознала") >= 30 and len(road.heard) == 1


def test_model_that_missed_the_net_is_asked_again_with_the_same_words(road, monkeypatch):
    """Фразу распознали, а связь пропала посреди хода: второй раз распознавать нечего, и срок у просьбы прежний."""
    past = types.SimpleNamespace(_turns={"7": None}, said=lambda *given, **more: None, window=lambda: [],
                                 tokens=lambda: 0)
    road.stand.engine.log = past
    monkeypatch.setattr(_Live, "offline", types.SimpleNamespace(text=lambda key: key), raising=False)
    monkeypatch.setattr(_Live, "voiced", ("will_answer",))
    road.guard.lost, tries = False, []

    def broken() -> None:
        tries.append(1)
        raise ConnectionError("связь оборвалась")

    road.recognise = [("Игорёк, какая погода", _nothing)]
    road.turn = [([], broken), ([], broken), (["Снег."], _nothing)]
    road.mic.waits = lambda: road.live.pending.wish or len(road.heard) < 3
    _serve(road)
    assert road.heard == ["Игорёк, какая погода"] * 3 and len(road.phrases) == 1 and not road.live.pending.wish
    assert road.live.said == ["will_answer", "answers_now"] * 2


@pytest.mark.parametrize("name, wish, done", [
    (0.4, ("какой расход",), [("какой расход",)]), (0.4, (), []), (0.2, ("какой расход",), [])],
    ids=["слово ясное", "слова нет", "и имени нет"])
@pytest.mark.parametrize("lost", [True, False], ids=["интернета нет", "облако молчит"])
def test_name_drowned_by_the_road_is_believed_when_the_word_is_clear(room, monkeypatch, name, wish, done, lost):
    """Гул в 6 дБ под голосом — и имя слышно в 58 фразах из 90, а хотя бы слабо — в 76. Слабому имени одному не верим:
    им бывает и чужая речь, — но вместе с ясным «расходом» это просьба."""
    did: list = []

    async def deed(wishes, mute, *others) -> bool:
        did.append(wishes)
        return True

    room.hears, room.guard.lost = {"igorek": name}, lost
    monkeypatch.setattr(sh, "OWN_S", 0.0)
    monkeypatch.setattr(sh.station_own_words, "asked",
                        lambda base, pcm, own, log, *skip, hasty=True, drowned: hasty and drowned and wish)
    monkeypatch.setattr(sh, "own_deed", deed)
    room.recognise = [("да нет, не надо", lambda: time.sleep(0.2))]
    room.turn = [(NOT_TO_US, _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)
    _serve(room)
    assert did == done and not room.live.said


@pytest.mark.parametrize("times, said", [
    (1, ["thinking", "Снег."]), (2, ["thinking", "llm_fail"])], ids=["запнулась раз", "молчит"])
def test_model_that_stumbled_is_asked_again_without_bothering_the_person(road, monkeypatch, times, said):
    """Ядро закрывает такой ход словами «deepseek не ответил — повтори, пожалуйста»: повторяет теперь колонка."""
    road.guard.lost = False
    monkeypatch.setattr(sh, "net_trouble", lambda: "")

    def stumbled() -> None:
        road.live.gave_up = True

    road.recognise = [("Игорёк, какая погода", _nothing)]
    road.turn = [(["…"], stumbled)] * times + [(["Снег."], lambda: road.live.speak("Снег."))]
    road.mic.waits = lambda: road.live.pending.wish or len(road.heard) < 2
    _serve(road)
    assert road.heard == ["Игорёк, какая погода"] * 2 and road.live.said == said and len(road.phrases) == 1


GO_ON = sh.station_own_words.MEANT["prodolzhai"]


@pytest.mark.parametrize("name, heard, wish, done, said", [
    (0.97, "", GO_ON, [("resume", "", False)], ["Включаю."]),
    (0.97, "", ("следующий",), [], ["no_internet"]),  # передачи нет — переключать нечего, а модель не спросить
    (0.97, "", (), [], ["no_internet"]),
    (0.2, "", GO_ON, [], []),  # колонку не звали
    (0.97, "Игорёк, привет", GO_ON, [], ["Привет!"]),  # облако ответило: своё ухо не спрашивают
])
def test_own_ear_understands_a_request_without_the_cloud(room, monkeypatch, name, heard, wish, done, said):
    """30.12, дорога без интернета: на «продолжай» колонка отвечала «интернет пропал», хотя подкаст был скачан."""
    player = _Player()
    player.playing = player.sounding = False
    player.can_resume = lambda order: True
    player.do = lambda order: player.done.append((order.do, order.what, not room.live.only_ready)) or "Включаю."
    room.stand.rbx_player = player
    room.hears, room.guard.lost = {"igorek": name}, not heard
    monkeypatch.setattr(sh, "net_trouble", lambda: "" if heard else "no_internet")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: wish)
    room.recognise, room.turn = [(heard, _nothing)], [(["Привет!"], lambda: room.live.speak("Привет!"))]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.2)
    _serve(room)
    assert [deed for deed in player.done if deed != "pause"] == done and room.live.said == said


@pytest.fixture
def zoo(room, monkeypatch):
    """«Загадал зверя, спрашивай» сказано без интернета. ``zoo(*ответы)`` — что своё ухо услышит дальше: фраза и насколько
    ей верить; ``lost`` — вернулся ли интернет. Ответ — ходы игры: что сказали и говорить ли только озвученное впрок."""
    moves: list = []
    games = station_games.Games(_nothing_said, zoo=station_zoo.Zoo(ROOT, judged=lambda text: "", named=lambda text: ""))
    answered = games.answered
    monkeypatch.setattr(games, "answered", lambda text, called=False: (
        moves.append((text, room.live.only_ready)) if games.on() else None) or answered(text, called))
    monkeypatch.setattr(_Live, "games", games)
    monkeypatch.setattr(_Live, "asking", lambda live: games.asking())
    monkeypatch.setattr(_Live, "patience", lambda live: games.patience())
    monkeypatch.setattr(_Live, "sayable", lambda live, text: True, raising=False)
    monkeypatch.setattr(_Live, "learn", lambda live, lines, ahead: live.learnt.append((len(lines), ahead)), raising=False)
    monkeypatch.setattr(_Live, "answer", lambda live, asked, said: live.said.append(said), raising=False)
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    begins = iter([("загадал зверя спрашивай", "угадай животное")])
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: next(begins, ()))

    def play(*heard, lost: bool = True) -> list:
        answers = iter(heard)

        def picked(base, pcm, rows, log, twice):
            assert twice == room.guard.lost or not room.guard.lost, "облака нет — ухо слушает дважды"
            phrase, worth, *letters = next(answers)
            assert not phrase or phrase in {one for _meaning, one in rows}
            return sh.station_phrases.Heard(phrase and "да", phrase, worth, 9.0, *(letters or [phrase])) if phrase else None

        monkeypatch.setattr(sh.station_phrases, "picked", picked)
        room.hears, room.guard.lost = {"igorek": 0.97}, True
        room.mic.record(1.0, QUIET)
        room.mic.phrase(1.2)
        _then_say(room, *["…"] * len(heard))
        ended = room.mic.flush

        def unnamed() -> None:
            room.hears, room.guard.lost = {"igorek": 0.03}, lost  # дальше колонку по имени не зовут
            ended()

        room.mic.flush = unnamed
        _serve(room)
        return moves

    return play


def test_game_goes_on_without_the_internet(room, zoo):
    """1.01, машина: четыре просьбы поиграть — и на каждую «интернета нет»."""
    assert zoo(("да", -0.3), ("не знаю", -2.0)) == [("да", True), ("не знаю", True)]
    assert len(room.live.said) == 3 and room.live.said[0].startswith("Отвечай: да, нет или не знаю.")
    assert room.phrases == [] and room.heard == [], "ни облака, ни модели"
    (many, ahead), riddles, voices, claims, towns, drawn = room.live.learnt
    assert many > 500 and ahead == station_zoo.AHEAD and riddles == (0, sh.station_riddles.AHEAD)
    assert voices == (0, sh.station_cry_game.AHEAD) and claims == (0, sh.station_belief.AHEAD)
    assert towns == (0, sh.station_cities.AHEAD), "городов без списка нет, а со списком — после всего, что берут в дорогу"
    assert drawn == (0, sh.station_picture_game.AHEAD), "лампы нет — нет и картинок"


def test_answer_that_was_not_heard_is_asked_for_once(room, zoo):
    """В машине шумит: «не расслышал» на каждый шорох хуже молчания, а «отвечу, когда вернётся связь» — не об игре."""
    assert zoo(("", 0.0), ("да", -3.5), ("да", -0.2), ("", 0.0)) == [("да", True)]
    assert [said for said in room.live.said if said == "not_heard"] == ["not_heard"] * 2
    assert room.live.said[1] == "not_heard" != room.live.said[2] and not room.live.pending.wish


@pytest.mark.parametrize("lost, slow", [(True, False), (False, True), (False, False)],
                         ids=["интернета нет", "связь медленная", "облако не отвечает"])
@pytest.mark.parametrize("level", [LOUD, NOISE])
def test_bump_on_the_road_is_not_an_answer(room, zoo, monkeypatch, level, lost, slow):
    """Гул машины и сам начинает «фразу». Ни буквы в ней нет — и «не расслышал» говорить не о чем: ребёнок ещё думает. Ответ
    его начался сразу за кочкой, пока её разбирали, — и доходит целиком. А сказанный под кочку ждут заново: его повторят."""
    expect, waits = sh.expect_answer, []
    monkeypatch.setattr(sh, "expect_answer", lambda *asked: waits.append(asked) or expect(*asked))
    monkeypatch.setattr(sh, "INSIST_S", 0.0)
    monkeypatch.setattr(type(sh.station_net.PACE), "slow", slow)
    room.recognise, room.error = [("", lambda: monkeypatch.setattr(sh, "net_trouble", lambda: ""))], "offline"
    phrase, levels = room.mic.phrase, iter([(LOUD,), (level, LOUD), ()])
    monkeypatch.setattr(room.mic, "phrase", lambda seconds: [phrase(seconds, loud) for loud in next(levels)])
    assert zoo(("да", -150.0, ""), ("да", -0.3), lost=lost) == [("да", lost)]
    assert len(room.live.said) == 2 and "not_heard" not in room.live.said and not room.live.pending.wish
    assert len(waits) == 2 + (lost or slow)


def test_noise_instead_of_an_answer_is_told_about_once(room, zoo, monkeypatch):
    """Трижды подряд что-то звучит, а слов не слышно: молчащую колонку сочтут глухой. Сказала — и снова ждёт молча."""
    bump, phrase = ("да", -150.0, ""), room.mic.phrase
    levels = iter([(LOUD,), (LOUD,) * 3, (LOUD,) * 3, ()])
    monkeypatch.setattr(room.mic, "phrase", lambda seconds: [phrase(seconds, loud) for loud in next(levels, ())])
    assert zoo(bump, bump, bump, bump, bump, ("да", -0.3)) == [("да", True)]
    assert room.live.said[1] == "noisy" and room.live.said.count("noisy") == 1 and len(room.live.said) == 3


@pytest.mark.parametrize("asked", ["ты готов в дорогу?", "ты готов ехать?", "что ты умеешь без интернета?"])
def test_it_tells_whether_it_is_ready_for_the_road(room, monkeypatch, asked):
    """Слова игр ложатся впрок полчаса, а уезжают когда придётся. Отвечает код: модель об этом не знает."""
    monkeypatch.setattr(_Live, "games", station_games.Games(_nothing_said))
    monkeypatch.setattr(_Live, "learn", lambda live, lines, ahead="": None, raising=False)
    monkeypatch.setattr(_Live, "offline", types.SimpleNamespace(laid=lambda kind: (set(), {f"{kind}1"}), tight=False), raising=False)
    monkeypatch.setattr(_Live, "answer", lambda live, asked, said: live.said.append(said), raising=False)
    _say(room, f"Игорёк, {asked}")
    _serve(room)
    assert room.live.said == ["Ещё не совсем: побудь на связи пару минут, озвучу остальное."] and room.heard == []


@pytest.mark.parametrize("slow", [True, False])
def test_time_is_told_at_once_when_the_network_is_slow(room, monkeypatch, slow):
    """2.01, горы: «Игорёк, время сколько» — и семь секунд тишины, пока модель думала. Ответ всё это время лежал готовым."""
    deeds: list = []
    monkeypatch.setattr(type(sh.station_net.PACE), "slow", slow)
    monkeypatch.setattr(sh.station_clock, "right", lambda: True)
    monkeypatch.setattr(_Live, "did", lambda live, *deed: deeds.append(deed), raising=False)
    room.turn = [(["Девять ноль шесть."], _nothing)]
    _say(room, "Игорёк, время сколько")
    _serve(room)
    assert len(room.heard) == (not slow) and len(deeds) == slow
    if slow:
        assert [said.split("-")[0] for said in room.live.said] == ["hours", "hours"] and deeds[0][3].startswith("Сейчас ")


def test_game_is_chosen_without_the_internet(room, zoo, monkeypatch):
    """«Давай поиграем» — «Во что?» — «Кубик», и ни облака, ни модели: 2.01 слов этих своё ухо не ждало, и на них звучало
    «интернета нет»."""
    begins = iter([("давай поиграем",)])
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: next(begins, ()))
    assert zoo(("кубик", -0.3)) == [("кубик", True)]
    assert room.live.said[0].startswith("Пока интернета нет, можно так") or room.live.said[0].startswith("Давай! Могу")
    assert room.live.said[1].startswith(("Выпало", "На кубике")) and room.phrases == []


def test_answer_said_again_is_trusted_more(room, zoo):
    """Попросила повторить — следующие слова почти наверняка ответ. На новый вопрос — снова с обычной строгостью."""
    assert zoo(("да", -2.5), ("да", -2.5), ("да", -2.5)) == [("да", True)]
    assert [said == "not_heard" for said in room.live.said] == [False, True, False, True]


def test_beast_it_does_not_know_ends_the_party(room, zoo):
    """Загадали чебурашку, а интернета нет: имя не разобрать ни с первого раза, ни со второго. «Курочка» вместо него — хуже,
    чем «такого не знаю», а молчать и слушать сорок секунд — тоже."""
    assert zoo(("сдавайся", -0.3), ("курочка", -2.3), ("курочка", -2.3), ("да", -0.3)) == [("сдавайся", True), ("да", True)]
    assert room.live.said[1:3] == ["Сдаюсь! Кто это был?", "not_heard"]
    assert room.live.said[3].startswith("Такого зверя я не знаю. ")
    assert room.live.said[4] == "Загадывай нового зверя. Готово?"


@pytest.mark.parametrize("word, said", [
    (("курица", -0.1), ["Мимо!"]), (("right", -0.1), ["not_heard"]), (("курица", -0.9), ["not_heard"]), (None, ["not_heard"])],
    ids=["ясно, но мимо", "похоже на верный", "невнятно", "ничего"])
def test_clear_word_in_a_riddle_is_an_answer(monkeypatch, word, said):
    """«Трактор» ухо услышало ясно, а среди ответов его нет: это мимо, а не «не расслышал»."""
    told: list = []
    games = types.SimpleNamespace(unknown=lambda meant: None if meant == "right" else station_games.Reply("Мимо!", asks=True),
                                  puzzled=lambda: True, stumped=lambda: None)
    live = types.SimpleNamespace(games=games, speak=told.append, say_offline=told.append, sayable=lambda text: True, drain=_done,
                                 patience=lambda: 30.0, _ring=None)
    monkeypatch.setattr(sh, "expect_answer", lambda buttons, ring, wait: told.append(wait))
    heard = word and sh.station_phrases.Heard(word[0], "курица", -2.5 + 1.5 * word[1], 0.3, "трактор", -2.5)
    asyncio.run(sh.asked_again(live, None, heard))
    assert told == [*said, 30.0]


@pytest.mark.parametrize("worth, cloud, moves", [
    (-0.3, "дача", "да"), (-1.9, "нет, конечно", "нет, конечно"), (-1.9, "", "да"), (-1.9, "Дэ", "да"), (-2.5, "Дэ", "Дэ"),
    (-1.9, "У него есть крылья", "У него есть крылья")],
    ids=["ухо уверено", "ухо сомневается", "и облако молчит", "облако не поняло", "не понял никто", "сказали другое"])
def test_own_ear_answers_before_the_cloud(room, zoo, worth, cloud, moves):
    """С интернетом «да» и «нет» тоже узнаёт своё ухо: ждать облака незачем. Сомневается — решит облако, если услышало то, чего
    игра и ждёт: 2.01 «ёж» в загадке пришёл из него как «Йош», и колонка ответила «не то»."""
    room.recognise, room.error = [(cloud, _nothing)], "" if cloud else "offline"
    assert zoo(("да", worth), lost=False) == [(moves, False)]


@pytest.mark.parametrize("word, step", [("louder", sh.VOL_STEP), ("quieter", -sh.VOL_STEP)])
def test_volume_is_turned_without_the_cloud(room, monkeypatch, word, step):
    turned: list = []
    monkeypatch.setattr(sh.Buttons, "louder", lambda buttons, by: turned.append(by))
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    room.hears, room.guard.lost = {"igorek": 0.97, word: 0.9}, True
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.2)
    _serve(room)
    assert turned == [step] and room.live.said == []


@pytest.mark.parametrize("wish, turned, said, waits", [
    (("сделай погромче", "громче"), [sh.VOL_STEP], [], 0), (("слишком громко", "тише"), [-sh.VOL_STEP], [], 0),
    (("ты тут", "ты здесь"), [], ["heard"], 1),  # «слушаю» — и ждать, что скажут
    ((sh.station_phrases.WHO,), [], ["who_to_call"], 1), ((sh.station_phrases.NOBODY,), [], ["nobody_to_call"], 0),
    (("молодец", "спасибо"), [], [], 0),  # дела в этом нет, но и «нет интернета» тут ни к чему
])
def test_words_for_which_there_is_no_deed_are_answered_too(room, monkeypatch, wish, turned, said, waits):
    steps, armed = [], []
    arm = sh.Buttons.arm
    monkeypatch.setattr(sh.Buttons, "louder", lambda buttons, by: steps.append(by))
    monkeypatch.setattr(sh.Buttons, "arm", lambda buttons, ring: armed.append(ring) or arm(buttons, ring))
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: wish)
    room.hears, room.guard.lost = {"igorek": 0.97}, True
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.2)
    _serve(room)
    assert steps == turned and room.live.said == said and len(armed) == waits


@pytest.mark.parametrize("wish, right, ready, said", [
    (("сколько времени", "который час"), True, True, ["hours-h7", "hours-m5"]),
    (("какое сейчас число", "какое сегодня число"), True, True, ["hours-d3", "hours-n31", "hours-y12"]),
    (("сколько времени", "который час"), False, True, ["no_time"]),  # без розетки часы стояли
    (("сколько времени", "который час"), True, False, ["no_internet"])])  # ещё не озвучено
def test_the_hour_is_told_without_the_internet(room, monkeypatch, wish, right, ready, said):
    now = types.SimpleNamespace(now=lambda: datetime(2026, 12, 31, 7, 5))
    monkeypatch.setattr(sh, "datetime", now)
    monkeypatch.setattr(sh.station_clock, "right", lambda: right)
    monkeypatch.setattr(_Live, "ready", lambda live, key: ready, raising=False)
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: wish)
    room.hears, room.guard.lost = {"igorek": 0.97}, True
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.2)
    _serve(room)
    assert room.live.said == said


@pytest.mark.parametrize("wish, voiced, said", [
    (("засеки двадцать минут", "поставь таймер на двадцать минут"), False, ["timer_set"]),
    (("поставь таймер на минуту",), True, []),  # ответ прозвучал сам
    (("громкость на сорок", "громкость сорок"), False, ["done"]), (("какой расход",), False, [])])
def test_deed_is_confirmed_though_its_answer_cannot_be_voiced(room, monkeypatch, wish, voiced, said):
    """«Таймер на двадцать минут поставил» без интернета не озвучить, а молча поставленный таймер — всё равно что нет."""
    async def done(text, live, *others) -> bool:
        live.unvoiced = not voiced
        return True

    monkeypatch.setattr(sh, "code_command", done)
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: wish)
    room.hears, room.guard.lost = {"igorek": 0.97}, True
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.2)
    _serve(room)
    assert room.live.said == said


def test_beast_cries_without_the_cloud(room, monkeypatch):
    """Крики лежат на колонке, а просьбу о них узнаёт ядро, до которого без интернета дело не доходит."""
    cried: list = []
    tools = types.SimpleNamespace(_t_chimera_perform=cried.append)
    monkeypatch.setattr(_Live, "_stand", types.SimpleNamespace(tools=tools), raising=False)
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_internet")
    monkeypatch.setattr(sh.station_own_words, "asked", lambda base, pcm, own, log: ("как воет волк", "изобрази волка"))
    room.hears, room.guard.lost = {"igorek": 0.97}, True
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.2)
    _serve(room)
    assert cried == [{"creature": "волк", "text": "как воет волк"}] and not room.live.said


@pytest.mark.parametrize("name, turns", [(0.95, 1), (0.3, 0)])
def test_request_is_heard_though_the_cloud_lost_the_name(room, name, turns):
    """25.12: «Чек выведи на лампу часы» — имя слышала только своя модель, колонка молчала, и человек звал снова."""
    room.hears = {"igorek": name}
    room.turn = [(["Вывожу."] if turns else [], _nothing)]
    _say(room, "Чек выведи на лампу часы")
    _serve(room)
    assert room.heard == [f"{sh.WAKE_WORDS[0]}, выведи на лампу часы" if turns else "Чек выведи на лампу часы"]
    assert len(list(sh.KWS_DIR.glob("miss/*.wav"))) == turns  # промах облака — на нём модель и учится


@pytest.mark.parametrize("name, ringing, rushed", [(0.97, False, True), (0.3, False, False), (0.03, True, True)])
def test_both_clouds_are_asked_at_once_only_when_the_speaker_was_called(room, name, ringing, rushed):
    """25.12: ухо стало отвечать раньше распознавания, и второе облако спрашивали по следам прошлой фразы — ответ
    ждали 2,2–2,9 с вместо 0,6–0,9. Второе — платное: на разговор в комнате его сразу не зовут."""
    room.hears = {"igorek": name}
    if ringing:
        _ring(room)
    room.turn = [([], _nothing)]
    _say(room, "как дела")
    _serve(room)
    assert room.rushed == [rushed]


def _then_say(room: _Room, *texts: str) -> None:
    """Следующие фразы, каждая — когда ход кончился: сказанное при нём из очереди микрофона вычищено."""
    flush, later = room.mic.flush, list(texts)

    def ended() -> None:
        flush()
        if later:
            _say(room, later.pop(0))

    room.mic.flush = ended


@pytest.mark.parametrize("who_asks", ["модель", "код"])
def test_answer_to_a_question_needs_no_name(room, who_asks):
    """«Поставь будильник» — «На какое время?» — «На семь»: звать колонку ещё раз не надо. Но только один раз."""
    def ask() -> None:
        if who_asks == "модель":
            room.stand.rbx_asked = True
        else:
            room.alarms.ask("На какое время?")

    room.turn = [(["На какое время?"], ask), (["Поставил."], _nothing), ([], _nothing)]
    _say(room, "Игорёк, поставь будильник")
    _then_say(room, "На семь утра", "Пойдём ужинать")
    _serve(room)
    assert room.heard == ["Игорёк, поставь будильник", "Игорёк, На семь утра", "Пойдём ужинать"]
    assert room.rushed == [False, True, False]  # ответа колонка ждёт — и облако спрашивает сразу второе
    assert not list(sh.KWS_DIR.glob("miss/*.wav"))  # имя подставил код: ответ — не промах распознавания имени


@pytest.mark.parametrize("pause, cloud, taken", [(10.0, 0.0, True), (3.0, 15.0, True), (12.5, 0.0, False)],
                         ids=["заговорил вовремя, а договорил позже", "облако слушало долго", "заговорил позже"])
def test_answer_is_taken_if_it_was_begun_in_time(room, monkeypatch, pause, cloud, taken):
    """Ответа без имени колонка ждёт двенадцать секунд, а облако в машине слушает и по пятнадцать (30.12): ответ, сказанный
    вовремя, приходил уже после срока и считался чужим разговором."""
    arm, left = sh.Buttons.arm, ["На семь утра"]

    def asked(buttons, ring=None, seconds: float = sh.ARM_S) -> None:
        arm(buttons, ring, seconds)
        if left:
            room.recognise.append((left.pop(), lambda: room.mic.record(cloud, QUIET)))
            room.mic.record(pause, QUIET)
            room.mic.phrase(3.0)

    monkeypatch.setattr(sh, "steady", lambda: room.mic.now)
    monkeypatch.setattr(sh.Buttons, "arm", asked)
    room.turn = [(["На какое время?"], lambda: setattr(room.stand, "rbx_asked", True)), (["Поставил."], _nothing)]
    _say(room, "Игорёк, поставь будильник")
    _serve(room)
    assert room.heard[1:] == ["Игорёк, На семь утра" if taken else "На семь утра"]


@pytest.mark.parametrize("meant, worth, taken", [
    ("right", -2.0, True), ("right", -2.5, False), ("70", -1.0, True), ("70", -2.0, False), ("stop", -0.1, False)])
def test_late_answer_is_believed_by_what_it_is(monkeypatch, meant, worth, taken):
    """Отгадку в разговоре случайно не скажут, и хватит похожего: «хлеб» в гуле машины — «этохлет». А числа говорят на каждом
    шагу — им нужна ясность."""
    rows = (("right", "хлеб"), ("70", "семьдесят"), ("stop", "хватит"))
    live = types.SimpleNamespace(games=types.SimpleNamespace(late=lambda: rows[:2], expects=lambda: rows))
    said = sh.station_phrases.Heard(meant, dict(rows)[meant], worth, 9.0, dict(rows)[meant])
    monkeypatch.setattr(sh.station_phrases, "picked", lambda *given: said)
    assert asyncio.run(sh.late_answer(live, b"")) == (said if taken else None)


@pytest.mark.parametrize("word, worth, taken", [("семьдесят", -0.3, True), ("семьдесят", -2.0, False), ("не знаю", -0.1, False)],
                         ids=["число", "невнятно", "не число"])
def test_right_word_is_taken_long_after_the_question(room, monkeypatch, word, worth, taken):
    """Думают и дольше двенадцати секунд, а рядом говорят и о другом: колонка узнаёт только ответ, прочее остаётся дома."""
    arm, games, lines = sh.Buttons.arm, station_games.Games(_nothing_said), []

    def asked(buttons, ring=None, seconds: float = sh.ARM_S) -> None:
        arm(buttons, ring, seconds)
        if room.hears["igorek"] > 0.5:
            room.hears = {"igorek": 0.03}
            room.mic.record(20.0, QUIET)
            room.mic.phrase(1.0)

    def picked(base, pcm, rows, log, twice):
        log("о чём говорили рядом")
        return sh.station_phrases.Heard("70" if word == "семьдесят" else "stop", word, worth, 9.0, word)

    monkeypatch.setattr(sh, "log", lines.append)
    monkeypatch.setattr(sh, "steady", lambda: room.mic.now)
    monkeypatch.setattr(sh.Buttons, "arm", asked)
    monkeypatch.setattr(sh.station_phrases, "picked", picked)
    monkeypatch.setattr(_Live, "games", games)
    monkeypatch.setattr(_Live, "asking", lambda live: games.asking())
    monkeypatch.setattr(_Live, "learn", lambda live, lines, ahead: None, raising=False)
    monkeypatch.setattr(_Live, "answer", lambda live, asked, said: live.said.append(said), raising=False)
    room.hears = {"igorek": 0.97}
    _say(room, "Игорёк, загадай число")
    _serve(room)
    assert len(room.live.said) == 1 + taken and len(room.phrases) == 1, "ответ узнало своё ухо, облаку его не слышать"
    assert ("👂 отгадка без имени: «семьдесят» -0.30, отрыв 9.00" in lines) == taken and "о чём говорили рядом" not in lines


@pytest.mark.parametrize("talking, state", [(True, "listen"), (False, "off")])
def test_ring_does_not_go_out_in_the_middle_of_an_answer(monkeypatch, talking, state):
    """Кольцо говорит «слушаю», пока колонка ждёт ответа. Срок вышел, а человек ещё говорит — она слушает."""
    now = [100.0]
    monkeypatch.setattr(sh, "steady", lambda: now[0])

    async def wait() -> str:
        ring = _Ring(None)
        buttons = sh.Buttons(types.SimpleNamespace(), ring, types.SimpleNamespace())
        buttons.talking = lambda: talking
        buttons.arm(seconds=0.01)
        now[0] += 1.0
        await asyncio.sleep(0.05)
        return ring.state

    assert asyncio.run(wait()) == state


def test_judge_is_asked_when_words_are_taken_without_the_name(room):
    """31.12: имя послышалось в чужом разговоре, и колонка в него влезла. А после её вопроса за ответ сойдёт любая фраза."""
    room.hears = {"igorek": 0.97}
    room.turn = [(["О ком вы?"], lambda: setattr(room.stand, "rbx_asked", True)), (["Ясно."], _nothing), ([], _nothing)]
    _say(room, "Вчера мы видели зайца")
    _then_say(room, "Передай соль", "Игорёк, который час")
    _serve(room)
    assert room.live.wondered == [("Вчера мы видели зайца", False), ("Передай соль", True)]


def test_question_asked_without_the_model_needs_no_name_either(room, monkeypatch):
    """«Пропылесось» — «Запустить?» — «Да»: спросил код, модель о пылесосе не знает."""
    async def code(text: str, *_rest) -> bool:
        if "пропылесось" in text:
            room.alarms.ask("Запустить пылесос?")
        room.live.said.append(text)
        return True

    monkeypatch.setattr(sh, "safe_code_command", code)
    _say(room, "Игорёк, пропылесось")
    _then_say(room, "Да", "Пойдём ужинать")
    _serve(room)
    assert room.live.said == ["Игорёк, пропылесось", "Игорёк, Да", "Пойдём ужинать"]


def _ring(room: _Room, strict: bool = False) -> None:
    room.alarms.ringing = (station_alarm.Alarm("timer", "для пиццы", span=600, button=strict),)


def _say(room: _Room, text: str, heard=_nothing) -> None:
    room.recognise.append((text, heard))
    room.mic.record(1.0, QUIET)
    room.mic.phrase(0.8)


@pytest.mark.parametrize("answer, said", [("Стоп!", []), ("ещё пять минут", ["Хорошо, ещё пять минут."])])
def test_ringing_bell_is_answered_without_the_name(room, answer, said):
    _ring(room)
    _say(room, answer)
    _serve(room)
    assert room.alarms.ringing == () and room.live.said == said and room.heard == []
    assert len(room.alarms.items) == len(said)  # отложенный звонок поставлен заново


def test_without_a_bell_the_same_words_need_the_name(room):
    room.turn = [([], _nothing)]
    _say(room, "Стоп!")
    _serve(room)
    assert room.heard == ["Стоп!"]  # имя подставлять некому: решит ядро


def test_talk_in_the_room_does_not_stop_the_bell(room):
    """Телевизор в паузе между кругами: слова не к колонке, звонок продолжается."""
    _ring(room)
    room.turn = [([], _nothing)]
    _say(room, "и тут он говорит")
    _serve(room)
    assert room.alarms.ringing and room.heard == ["и тут он говорит"]


def test_any_request_to_the_speaker_stops_the_bell(room):
    _ring(room)
    room.turn = [(["Хорошо."], _nothing)]
    _say(room, "Игорёк, как дела?")
    _serve(room)
    assert room.alarms.ringing == () and room.heard == ["Игорёк, как дела?"]


def test_bell_knows_when_a_person_is_talking(room):
    """Пока фразу говорят и разбирают, новому кругу звонка рано."""
    talking = []
    _ring(room)
    _say(room, "стоп", lambda: talking.append(room.bell["heard"]()))
    _serve(room)
    assert talking == [True]


@pytest.mark.parametrize("word, prob, level, stopped", [
    ("stop", 0.9, LOUD, True), ("igorek", 0.9, LOUD, True), ("stop", 0.6, LOUD, False), ("stop", 0.9, NOISE, False),
    ("louder", 0.99, LOUD, False)])
def test_bell_is_stopped_by_voice_without_the_internet(room, monkeypatch, word, prob, level, stopped):
    """Облака нет — «стоп» и имя слышит своя модель; шёпот и шум комнаты за них не сходят."""
    room.hears = {word: prob}
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_net")
    monkeypatch.setattr(sh, "NAME_EARLY", 2.0)  # не о том, как колонка отвечает на имя
    room.error = "offline"
    _ring(room)
    room.recognise = [("", _nothing)]
    room.mic.record(12.0, QUIET)
    room.mic.record(0.8, level)
    room.mic.record(1.0, QUIET)
    _serve(room)
    assert (room.alarms.ringing == ()) is stopped and room.live.said == []


def test_strict_alarm_answers_stop_without_the_internet_too(room, monkeypatch):
    room.hears, room.error, room.recognise = {"stop": 0.9}, "offline", [("", _nothing)]
    monkeypatch.setattr(sh, "net_trouble", lambda: "no_net")
    _ring(room, strict=True)
    room.mic.record(1.0, QUIET)
    room.mic.record(0.8, LOUD)
    room.mic.record(1.0, QUIET)
    _serve(room)
    assert room.alarms.ringing and room.live.said == ["button_only"]


def test_delay_is_counted_from_the_end_of_speech(room):
    """«От конца фразы до звука» — от записи конца фразы: просьба пролежала в очереди, и это тоже ожидание."""
    ends: list = []
    room.recognise = [("Игорёк", lambda: ends.append(room.mic.phrase(1.8))), ("Включи музыку", _nothing)]
    room.turn = [([], _nothing), (["Включаю."], _nothing)]
    room.mic.record(1.0, QUIET)
    ends.insert(0, room.mic.phrase(0.6))

    _serve(room)

    assert room.live.begun == [pytest.approx(end + sh.END_SILENCE_S, abs=0.1) for end in ends]


def test_letter_from_the_page_is_answered_between_the_words(room):
    """Написали на странице: ждать, пока в комнате кто-нибудь заговорит, незачем. Сказанное тем временем не теряется."""
    answers = []

    async def write(text: str, aloud: bool) -> None:
        answers.append(await room.live.page.say(text, aloud))

    def send() -> None:
        for text, aloud in (("расскажи про китов", False), ("а про слонов", True)):
            asyncio.ensure_future(write(text, aloud))
        room.mic.record(0.5, QUIET)
        room.mic.phrase(1.5)

    room.recognise = [("Хорошая погода", _nothing), ("Игорёк, спасибо", _nothing)]
    room.turn = [(NOT_TO_US, send), (["Киты поют."], lambda: room.live.lines.append("Киты поют.")),
                 ([], _nothing), (["Пожалуйста."], _nothing)]
    room.mic.record(1.0, QUIET)
    room.mic.phrase(1.5)

    _serve(room)

    assert room.heard == ["Хорошая погода", "Игорёк, расскажи про китов", "Игорёк, а про слонов", "Игорёк, спасибо"]
    assert room.live.letters == [False, True] and answers == ["Киты поют.", "Готово."]


# ------------------------------------------------------------------ сон: «Игорёк, усни»

@pytest.fixture
def asleep(room, monkeypatch) -> _Room:
    """Спит ещё час. Ухо слышит имя в каждой фразе, а слов сама колонка не разбирает."""
    monkeypatch.setenv(station_nap.SETTING, f"{time.time() + 3600:.0f}")
    monkeypatch.setattr(station_nap, "_EXPLAINED", [float("-inf")])
    monkeypatch.setattr(sh, "save_setting", lambda name, value, personal=False: monkeypatch.setenv(name, value))
    monkeypatch.setattr(sh.station_own_words, "asked", lambda *given, **more: ())
    room.hears = {"igorek": 0.97}
    return room


def test_it_falls_asleep_and_answers_nobody(room, monkeypatch, asleep):
    """31.12 «Игорёк, усни» — и модель пообещала «слушать буду тихо». Теперь спит: играть перестала, а на просьбу
    говорит, что спит, — один раз, сколько бы ни звали."""
    monkeypatch.setenv(station_nap.SETTING, "")
    room.stand.rbx_player = player = _Player()
    _say(room, "Игорёк, усни")
    _then_say(room, "Игорёк, который час", "Игорёк, расскажи сказку")
    _serve(room)
    assert station_nap.on() and player.done[0] == "pause"
    assert room.live.said == ["замолчала", "nap", "nap_hint"] and room.heard == []


@pytest.mark.parametrize("name, asked", [(0.03, 0), (0.3, 0), (0.97, 1)], ids=["не зовут", "послышалось", "зовут"])
def test_talk_beside_the_sleeper_stays_home(asleep, monkeypatch, name, asked):
    """Говорят рядом со спящей: облаку об этом знать незачем, а послышалось имя — слова всё равно не к ней."""
    monkeypatch.setattr(sh.station_phrases, "called", lambda *given: False)
    asleep.hears = {"igorek": name}
    monkeypatch.setattr(sh.station_name, "SURE", 2.0)  # имени нет и в тексте
    _say(asleep, "а я ему и говорю")
    _serve(asleep)
    assert len(asleep.phrases) == asked and asleep.live.said == asleep.heard == [] and station_nap.on()


def test_it_is_woken_by_name_and_then_listens(asleep):
    asleep.turn = [(["Полдень."], _nothing)]
    _say(asleep, "Игорёк, проснись!", lambda: setattr(asleep, "hears", {"igorek": 0.03}))
    _then_say(asleep, "Который час")
    _serve(asleep)
    assert asleep.live.said == ["nap_over"] and asleep.heard == ["Игорёк, Который час"] and not station_nap.on()


def test_breath_after_the_name_does_not_let_it_sleep_on(asleep):
    """«Игорёк!» — вдох — «Проснись!»: имени во второй фразе нет, а сказана она всё равно ей."""
    def breathe() -> None:
        asleep.hears = {"igorek": 0.03}
        asleep.mic.phrase(0.8)

    asleep.recognise = [("Игорёк!", breathe), ("Проснись!", _nothing)]
    asleep.mic.record(1.0, QUIET)
    asleep.mic.phrase(0.6)
    _serve(asleep)
    assert asleep.live.said == ["nap_over"] and not station_nap.on()


def test_after_it_told_how_to_wake_it_no_name_is_needed(asleep):
    """«Игорёк, какая погода?» — «Я сплю. Чтобы разбудить…» — «Проснись!»."""
    _say(asleep, "Игорёк, какая погода", lambda: setattr(asleep, "hears", {"igorek": 0.03}))
    _then_say(asleep, "Проснись!")
    _serve(asleep)
    assert asleep.live.said == ["nap_hint", "nap_over"] and not station_nap.on()


def test_talk_after_the_call_is_not_listened_to_for_ever(asleep, monkeypatch):
    """Позвали, раздумали и говорят о своём: без имени колонка слушает двенадцать секунд, а не весь вечер."""
    monkeypatch.setattr(station_nap, "explains", lambda now: False)
    asleep.recognise = [("Игорёк", lambda: setattr(asleep, "hears", {"igorek": 0.03}))]
    asleep.recognise += [("а я ему и говорю", _nothing)] * 9
    asleep.mic.record(1.0, QUIET)
    asleep.mic.phrase(0.6)
    for _ in range(9):
        asleep.mic.phrase(3.0)
    _serve(asleep)
    assert len(asleep.phrases) <= 5 and asleep.live.said == []  # имя и то, что началось в эти двенадцать секунд


@pytest.mark.parametrize("pause, said", [(0.0, ["nap_hint"]), (30.0, [])], ids=["зовут снова", "позвали и раздумали"])
def test_called_twice_it_says_that_it_sleeps(asleep, pause, said):
    """Одно имя — может, сейчас скажут «проснись». Позвали снова — объяснить: молчащая колонка кажется сломанной."""
    def again() -> None:
        asleep.mic.record(pause, QUIET)
        asleep.mic.phrase(0.6)

    asleep.recognise = [("Игорёк", again), ("Игорёк", _nothing)]
    asleep.mic.record(1.0, QUIET)
    asleep.mic.phrase(0.6)
    _serve(asleep)
    assert asleep.live.said == said and station_nap.on()


def test_what_was_asked_together_with_waking_is_done(asleep):
    asleep.stand.rbx_player = player = _Player()
    _say(asleep, "Игорёк, проснись и включи подкаст про космос")
    _serve(asleep)
    assert player.done[0] == ("start", "космос") and asleep.heard == [] and "nap_over" not in asleep.live.said


def test_good_morning_wakes_it_and_is_answered(asleep):
    asleep.turn = [(["Доброе утро!"], _nothing)]
    _say(asleep, "Игорёк, доброе утро")
    _serve(asleep)
    assert asleep.heard == ["Игорёк, доброе утро"] and not station_nap.on()


@pytest.mark.parametrize("wish, times, said", [
    (("проснись",), 1, ["nap_over"]), (("какой расход",), 1, ["nap_hint"]), ((), 1, []), ((), 2, ["nap_hint"])],
    ids=["проснись", "просят о другом", "не разобрать", "зовут снова"])
@pytest.mark.parametrize("lost", [True, False], ids=["интернета нет", "облако не ответило"])
def test_it_is_woken_without_the_internet(asleep, monkeypatch, wish, times, said, lost):
    """В дороге: «проснись» слышит своё ухо. Слов не разобрало — позовут второй раз, и она скажет, как её будить."""
    asleep.guard.lost, asleep.error, asleep.recognise = lost, "offline", [("", _nothing)] * times
    monkeypatch.setattr(sh.station_own_words, "asked", lambda *given, **more: wish)
    asleep.mic.record(1.0, QUIET)
    for _ in range(times):
        asleep.mic.phrase(1.5)
    _serve(asleep)
    assert asleep.live.said == said and station_nap.on() is (said != ["nap_over"])
    assert len(asleep.phrases) == (0 if lost or station_nap.roused(*wish or ("",)) is not None else times)


def test_the_name_of_its_own_is_known_only_to_the_cloud(asleep, monkeypatch):
    """Колонку зовут не Игорьком: имени своё ухо не знает, и «проснись» ищет облако."""
    monkeypatch.setattr(sh, "WAKE_WORDS", ["маша"])
    _say(asleep, "Маша, проснись")
    _serve(asleep)
    assert asleep.live.said == ["nap_over"] and len(asleep.phrases) == 1


@pytest.mark.parametrize("kind, wakes", [("alarm", True), ("timer", False)])
def test_alarm_rings_for_the_sleeper_too(asleep, monkeypatch, kind, wakes):
    """Звонят и спящей, и «стоп» звонку говорят без имени. Будильник будит и её, а таймер на плите — нет."""
    monkeypatch.setattr(sh, "ring_volume", lambda on: None)
    asleep.hears = {"igorek": 0.03}
    asleep.alarms.ringing = (station_alarm.Alarm(kind, "", at=time.time(), span=600),)

    def heard() -> None:
        asleep.bell["loud"](True)

    _say(asleep, "Стоп!", heard)
    _serve(asleep)
    assert asleep.alarms.ringing == () and station_nap.on() is not wakes


def test_letter_is_answered_by_the_sleeper(asleep, monkeypatch):
    """Пишут с телефона — это не рядом с ней: ответ текстом никого не разбудит. И разбудить её можно так же."""
    answers = []

    async def write(*texts: str) -> None:
        for text in texts:
            answers.append(await asleep.live.page.say(text, False))

    monkeypatch.setattr(sh, "announce_start", lambda *_args: asyncio.ensure_future(write("который час", "проснись")))
    asleep.turn = [(["Полдень."], lambda: asleep.live.lines.append("Полдень."))]
    asleep.mic.waits = lambda: len(answers) < 2
    _serve(asleep)
    assert asleep.heard == ["Игорёк, который час"] and answers == ["Полдень.", "Готово."] and not station_nap.on()


def test_noise_goes_on_while_it_sleeps(asleep):
    """«Включи шум дождя и усни». Имя поверх шума — он замолкает, чтобы расслышать; не будят — звучит дальше."""
    asleep.stand.rbx_player = player = _Player()

    def over() -> None:
        asleep.mic.media = True
        asleep.mic.over_voice(0.6, LOUD)
        asleep.mic.media = False
        asleep.mic.phrase(1.0)

    asleep.recognise = [("а я ему и говорю", over), ("Игорёк, который час", _nothing)]
    asleep.mic.record(1.0, QUIET)
    asleep.mic.phrase(1.5)
    _serve(asleep)
    assert player.done == ["hold", "pause"] and station_nap.on()  # пауза — уже при выключении
    assert asleep.live.said == ["замолчала", "nap_hint"] and asleep.heard == []
