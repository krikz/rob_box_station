"""Звонок: когда звучит, что говорит и когда замолкает. Время — подставное, динамик пишет в список."""

import array
import asyncio
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_alarm  # noqa: E402
import station_bell  # noqa: E402
import station_offline  # noqa: E402

NIGHT = datetime(2026, 12, 25, 23, 0)
WORD = array.array("h", [1000] * 2400).tobytes()  # слово «озвучено»: 0,1 с


class _Room:
    """Комната: колонка звонит, человек в ней что-то говорит в назначенную секунду."""

    def __init__(self, folder: Path) -> None:
        self.at = 0.0
        self.log: list = []
        self.sounds: list = []  # (секунда, громкость, со словами ли)
        self.said: list = []
        self.voiced: list = []
        self.volume: list = []
        self.dawns: list = []
        self.net = self.idle = True
        self.call = self.song = False
        self.answers: dict = {}
        self.left = 0.0
        self.sung: list = []  # (секунда, песня, с какой громкости)
        self.stopped: list = []  # песни, которые оборвали, не начав
        self.singer = types.SimpleNamespace(meant=lambda named: "")
        self.alarms = station_alarm.Alarms(folder, self.log.append, clock=lambda: NIGHT.timestamp() + self.at,
                                           steady=lambda: self.at, singer=self.singer)
        self.offline = types.SimpleNamespace(pcm=lambda key: self.said.append(key) or WORD)
        self.bell = station_bell.Bell(
            self.alarms, self, folder / "lines", self.log.append, synth=self.synth, heard=lambda: not self.idle,
            calling=lambda: self.call, loud=self.volume.append, dawn=self.dawns.append,
            sing=lambda *order: self.sing(*order), clock=lambda: self.at, pause=self.pause)

    async def synth(self, text: str, voice: str) -> bytes:
        if not self.net:
            raise OSError("сети нет")
        self.voiced.append(text)
        return WORD

    async def pause(self, seconds: float) -> None:
        self.at = round(self.at + seconds, 3)
        for moment in [moment for moment in self.answers if moment <= self.at]:
            self.answers.pop(moment)()
        await asyncio.sleep(0)

    # динамик колонки
    def sound(self, pcm: bytes, what: str) -> None:
        chime = max(map(abs, array.array("h", pcm[:48000])))
        self.sounds.append((self.at, round(chime / station_bell._PEAK, 1), len(pcm) > 48000))  # мелодия здесь — секунда
        self.left = len(pcm) / 2 / station_bell.RATE

    async def played(self) -> None:
        left, self.left = self.left, 0.0
        await self.pause(left)

    def sing(self, key: str, gain: float) -> tuple:
        """Песня, которую начали считать: двадцать секунд."""
        return key, types.SimpleNamespace(gain=gain, stop=lambda: self.stopped.append(key))

    def hold(self, title: str, render) -> None:
        self.sung.append((round(self.at + self.left), title, render.gain))
        self.left += 20.0

    drain = played

    def speak(self, text: str) -> None:
        self.said.append(text)

    def performing(self) -> bool:
        return self.song

    def stop(self) -> None:
        self.song = False

    def voice(self) -> str:
        return "голос"

    def listen(self, on: bool) -> None:
        pass

    def say(self, text: str) -> None:
        self.said.append(self.alarms.do(self.alarms.asked(text)))

    def live(self, seconds: float) -> "_Room":
        """Прожить столько секунд."""
        async def go() -> None:
            until = self.at + seconds
            while self.at < until:
                await self.bell.look()
                await self.bell._making  # озвучка идёт в фоне
                await self.pause(0.5)
        asyncio.run(go())
        return self


@pytest.fixture
def room(tmp_path, monkeypatch) -> _Room:
    monkeypatch.setattr(station_bell, "chime", lambda notes: array.array("h", [station_bell._PEAK] * 24000).tobytes())
    return _Room(tmp_path)


def test_timer_rings_until_stopped(room):
    room.say("таймер на минуту")
    room.answers = {80: lambda: room.say("стоп")}
    room.live(300)
    assert [round(at) for at, _, _ in room.sounds] == [60, 65, 70, 75]  # секунда звона, пауза четыре
    assert [gain for _, gain, _ in room.sounds] == [0.5, 1.0, 1.0, 1.0]
    assert [words for _, _, words in room.sounds] == [True, False, False, True]
    assert room.volume == [True, False] and not room.alarms.ringing
    assert "rings_timer" not in room.said  # свои слова, а не общие: проверка озвученного совпала со звонком


def test_words_are_voiced_in_advance_and_need_no_internet(room, tmp_path):
    room.say("напомни через час выключить суп")
    room.live(1)
    assert room.voiced == ["Напоминаю: выключить суп."]
    room.net = False
    room.answers = {3610: lambda: room.say("спасибо")}
    room.live(3700)
    assert room.sounds[0][2] and room.voiced == ["Напоминаю: выключить суп."]
    assert "rings_reminder" not in room.said
    room.live(70)
    assert not list((tmp_path / "lines").glob("*.ima"))  # сказано — убрано


def test_words_that_could_not_be_voiced_are_common_ones(room):
    room.net = False
    room.say("таймер на минуту для пиццы")
    room.live(61)
    assert room.sounds[0][2] and "rings_timer" in room.said


def test_alarm_starts_softly_and_gives_up(room):
    room.say("разбуди меня через минуту")
    room.live(800)
    gains = [gain for _, gain, _ in room.sounds]
    assert gains[:6] == [0.1, 0.2, 0.4, 0.7, 1.0, 1.0] and set(gains[5:]) == {1.0}
    assert not room.sounds[0][2] and room.sounds[1][2]  # сначала только мелодия
    assert 650 < room.sounds[-1][0] < 670  # десять минут — и хватит
    assert any("никто не ответил" in line for line in room.log)


@pytest.mark.parametrize("pressed, last", [(1500, 1495), (None, 1860)])
def test_strict_alarm_rings_until_a_button(room, pressed, last):
    """«Стоп» ему не указ, а не нажали кнопку за полчаса — дома никого нет."""
    room.say("разбуди меня через минуту, только кнопкой")
    room.answers = {80: lambda: room.say("стоп")}
    if pressed:
        room.answers[pressed] = lambda: room.alarms.heard(button=True)
    room.live(2200)
    assert room.said[1] in station_offline.PHRASES["button_only"]
    assert last - 8 < room.sounds[-1][0] <= last + 8 and not room.alarms.ringing
    assert room.volume == [True] * len(room.sounds) + [False]  # убавили — следующий круг снова громкий


def test_bell_waits_while_a_person_is_talking(room):
    """Микрофон глохнет, пока колонка звонит: заговорил человек — новый круг ждёт конца его слов."""
    room.say("таймер на минуту")
    room.answers = {64: lambda: setattr(room, "idle", False), 70: lambda: room.say("ещё пять минут"),
                    71: lambda: setattr(room, "idle", True), 400: lambda: room.say("стоп")}
    room.live(500)
    assert [round(at) for at, _, _ in room.sounds][:2] == [60, 370]
    assert "Хорошо, ещё пять минут." in room.said


def test_talk_that_never_ends_does_not_hold_the_bell(room):
    room.say("таймер на минуту")
    room.idle = False  # телевизор
    room.live(120)
    assert [round(at) for at, _, _ in room.sounds][:3] == [60, 73, 86]


def test_bell_waits_for_the_end_of_a_call(room):
    room.call = True
    room.say("таймер на минуту")
    room.answers = {90: lambda: setattr(room, "call", False), 95: lambda: setattr(room, "call", True)}
    room.live(120)
    assert [round(at) for at, _, _ in room.sounds] == [90]  # и новый звонок будильник обрывает


def test_song_gives_way_to_the_bell(room):
    room.song = True
    room.say("таймер на минуту")
    room.live(61)
    assert room.sounds and not room.song


def test_second_bell_joins_the_first(room):
    room.say("разбуди меня через минуту")
    room.say("таймер на 70 секунд для чая")
    room.answers = {100: lambda: room.say("стоп")}
    room.live(200)
    assert set(room.voiced) >= {"Таймер для чая: время вышло!"}
    assert room.sounds[-1][0] < 100 and not room.alarms.items


def test_lamp_rises_before_the_bell(room):
    room.say("разбуди меня через полчаса с рассветом")
    room.live(1190)
    assert room.dawns == []
    room.live(600)
    assert room.dawns == [600] and room.sounds == []


def test_song_follows_the_words(room):
    """Сначала тихая мелодия, потом слова и песня; не проснулся — ещё раз и громче."""
    room.say("разбуди меня через минуту песней")
    room.answers = {110: lambda: room.say("стоп")}
    room.live(300)
    assert [(round(at), gain, words) for at, gain, words in room.sounds] == [
        (60, 0.1, False), (65, 0.2, True), (90, 0.4, False), (95, 0.7, True)]
    assert room.sung == [(66, "*", 0.2), (97, "*", 0.7)]
    assert room.volume == [True, False] and not room.stopped


def test_stop_said_before_the_first_note_is_enough(room):
    room.say("разбуди меня через минуту песней")
    begin = room.sing
    room.sing = lambda *order: room.say("стоп") or begin(*order)
    room.live(200)
    assert room.sung == [] and room.stopped == ["*"] and len(room.sounds) == 2


def test_no_song_is_no_reason_to_oversleep(room):
    """Программа пения отказала — будит мелодия, как и без песни."""
    room.say("разбуди меня через минуту песней")
    room.sing = lambda *order: 1 / 0
    room.live(100)
    assert [gain for _, gain, _ in room.sounds[:5]] == [0.1, 0.2, 0.4, 0.7, 1.0]
    assert any("песни не будет: ZeroDivisionError" in line for line in room.log)


def test_missed_reminder_is_told_and_does_not_ring(room, tmp_path):
    room.say("напомни через минуту про суп")
    room.at = 7200
    room.alarms = room.bell._alarms = station_alarm.Alarms(
        tmp_path, room.log.append, clock=lambda: NIGHT.timestamp() + room.at, steady=lambda: room.at)
    room.live(5)
    assert room.sounds == [] and room.said[-1].startswith("Пока я был выключен, пропустил напоминание")


def test_one_broken_bell_does_not_silence_the_rest(room):
    room.say("таймер на минуту")
    room.say("таймер на две минуты")
    broken = iter([OSError("aplay")])
    sound = room.sound

    def once(*args) -> None:
        for error in broken:
            raise error
        sound(*args)

    room.sound = once

    async def go() -> None:
        task = asyncio.ensure_future(room.bell.run())
        while room.at < 125:
            await asyncio.sleep(0)
        task.cancel()

    asyncio.run(go())
    assert any("OSError" in line for line in room.log)
    assert room.sounds and round(room.sounds[0][0]) == 120


def test_chime_sounds_like_a_bell():
    """Затухает, не клиппует и кончается тишиной — щелчка в конце нет."""
    for manner in station_bell.MANNERS.values():
        wave = array.array("h", station_bell.chime(manner.notes))
        assert station_bell._PEAK - 2 < max(map(abs, wave)) <= station_bell._PEAK
        assert max(map(abs, wave[-240:])) < 300 and 1 < len(wave) / station_bell.RATE < 2


def test_a_deed_is_done_in_its_hour_and_does_not_ring(room):
    done: list = []

    async def deed(text: str) -> None:
        done.append((round(room.at // 60), text))
        if "упади" in text:
            raise OSError("нет сети")

    room.bell._deed = deed
    room.alarms.can = lambda text, whole: True
    room.say("через минуту пропылесось")
    room.say("через две минуты упади")
    room.say("через три минуты включи лампу")
    room.live(200)
    assert done == [(1, "пропылесось"), (2, "упади"), (3, "включи лампу")]
    assert room.sounds == [] and room.voiced == [] and any("дело не вышло: OSError" in line for line in room.log)


def test_a_deed_does_not_wait_for_the_bell(room):
    """Таймер звонит, а телевизор пора выключать — одно другому не мешает."""
    done: list = []

    async def deed(text: str) -> None:
        done.append(round(room.at))

    room.bell._deed = deed
    room.alarms.can = lambda text, whole: True
    room.say("таймер на минуту")
    room.say("через 70 секунд выключи телевизор")
    room.answers = {90: lambda: room.say("стоп")}
    room.live(120)
    assert len(done) == 1 and 70 <= done[0] < 77 and room.sounds
