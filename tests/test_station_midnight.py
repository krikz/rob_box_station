"""Новогодняя полночь: что звучит, когда и до каких пор. Время — подставное, динамик пишет в список."""

import array
import asyncio
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_midnight as sm  # noqa: E402
from station_offline import OfflinePhrases  # noqa: E402

MIDNIGHT = datetime(2027, 1, 1).timestamp()
#: Десять цифр, «С Новым годом!», крики, салют и последний.
LINES = 10 + 1 + 1 + len(sm._JOY) + 1 + 1


def tone(seconds: float, level: int = 9000) -> bytes:
    return array.array("h", [level, -level] * int(sm.RATE * seconds / 2)).tobytes()


class _Morning(BaseException):
    """Прожили, сколько хотели."""


@pytest.fixture(autouse=True)
def _threads_take_no_time(monkeypatch):
    """Время в доме подставное, а у потока — настоящее: пока он работает, прошли бы часы."""
    async def inline(work, *args):
        return work(*args)

    monkeypatch.setattr(sm.asyncio, "to_thread", inline)


class _Home:
    """Дом в новогоднюю ночь: динамик, лампа, проигрыватель, хор и часы. Секунды — от полуночи."""

    def __init__(self, at: float = -3600.0, mode: str = sm.LOUD, folder: "Path | None" = None) -> None:
        self.at, self.mode = at, mode
        self.stocked: list = []  # что озвучено впрок: секунда, крик и чьим голосом
        self.shelf = folder and OfflinePhrases(folder, lambda line: None, {})
        self.log: list = []
        self.sounds: list = []  # (секунда, что, сколько звучит, можно ли прервать именем)
        self.said: list = []
        self.lit: list = []
        self.sung: list = []
        self.volume: list = []
        self.events: dict = {}
        self.mute: set = set()  # что синтез не осилит
        self.net = self.lamp = self.right = True
        self.asked: list = []  # когда просила интернет, чтобы узнать время
        self.whisper = self.talk = self.call = False
        self.left = 0.0
        self.hushes, self.partying = 0, False
        self.light = types.SimpleNamespace(known=lambda: self.lamp, do=self.show,
                                           fields=types.SimpleNamespace(on=False))
        self.player = types.SimpleNamespace(playing=False, sounding=False, pause=self.wait, do=self.resume)
        self.singer = types.SimpleNamespace(pick=lambda mood: mood, sing=lambda key, *how: (key, how))
        self.lived, self.waits = 0.0, []  # сколько прошло на самом деле: перевод часов сюда не входит; кто чего ждёт
        self.party = sm.Party(
            self, self.log.append, steady=lambda: self.lived, mode=lambda: self.mode, shout=self.shout, loud=self.volume.append,
            quiet=lambda: self.whisper, talking=lambda: self.talk, calling=lambda: self.call,
            clock=lambda: MIDNIGHT + self.at, pause=self.pause, shelf=self.shelf, ahead=self.stock,
            voice=lambda: "надёжный", right=lambda: self.right, blind=self.blind, music=self.music)
        self.phone, self.phone_asked = False, []  # играет ли музыка с телефона и когда её просили уступить и продолжить

    async def music(self, give_way: bool) -> bool:
        self.phone_asked.append((self.at, give_way))
        if self.phone is None:  # блютуз завис
            await asyncio.Event().wait()
        return self.phone

    def blind(self) -> bool:
        self.asked.append(self.at)
        return True

    def clock_told(self, at: float) -> None:
        """Интернет сказал, который час: часы прыгнули."""
        self.at, self.right = at, True

    async def stock(self, line: str, voice: str) -> bytes:
        sound = await self.shout(line)
        self.stocked.append((self.at, line, voice))
        return sound

    def live(self, until: float) -> "_Home":
        self.events[until] = self.leave
        with pytest.raises(_Morning):
            asyncio.run(self.party.run())
        return self

    def leave(self) -> None:
        raise _Morning

    async def pause(self, seconds: float) -> None:
        """Время идёт, только когда ждут все, — до ближайшего из сроков: праздник по слову и сторож часов живут разом."""
        mine, calm = [self.lived + seconds], 0
        self.waits.append(mine)
        try:
            while self.lived < mine[0]:
                await asyncio.sleep(0)
                calm = calm + 1 if mine[0] <= min(wait[0] for wait in self.waits) else 0
                if calm > 2 and self.lived < mine[0]:
                    self.at, self.lived = self.at + mine[0] - self.lived, mine[0]
                    for moment in sorted(moment for moment in self.events if moment <= self.at):
                        self.events.pop(moment)()
        finally:
            self.waits.remove(mine)

    async def shout(self, line: str) -> bytes:
        await self.pause(2.0)
        if not self.net or line in self.mute:
            raise OSError("сеть занята")
        return bytes(4800) + tone(0.5 if line in sm._NUMBERS else 3.0) + bytes(9600)

    def show(self, order) -> str:
        self.lit.append((self.at, order.what))
        self.light.fields.on = True
        return "Показываю."

    def wait(self) -> None:
        self.player.playing = False

    def resume(self, order) -> str:
        self.player.playing = order.do == "resume"
        return ""

    # динамик колонки
    def sound(self, pcm: bytes, what: str, whole: bool = False) -> None:
        self.sounds.append((round(self.at, 2), what, round(len(pcm) / 2 / sm.RATE, 2), whole))
        self.left += len(pcm) / 2 / sm.RATE

    def speak(self, line: str) -> None:
        self.said.append((round(self.at, 2), line))
        self.left += 3.0

    def hold(self, title: str, render) -> None:
        self.sung.append((self.at, title, render))
        self.left += 60.0

    async def drain(self) -> None:
        while self.left > 0:
            step = min(self.left, 0.5)
            self.left -= step
            await self.pause(step)
        self.left = 0.0

    async def play_party(self, over, *clips) -> None:
        for line, key in clips:
            if isinstance(key, bytes):
                self.sound(key, line, whole=True)
            elif key is None:
                self.speak(line)
            else:
                self.hold(line, key)
        while self.left > 0 and not over():
            step = min(self.left, 0.25)
            self.left -= step
            await self.pause(step)
        self.left = 0.0

    def stop(self, asked: bool = True) -> None:
        self.hushes += asked
        self.left = 0.0


def test_counts_in_step_with_the_lamp_and_rejoices_for_five_minutes():
    home = _Home().live(3600)
    assert home.lit == [(pytest.approx(-120), "Новогодний отсчёт")]
    (at, what, seconds, whole), *joy, last = home.sounds
    assert at == -10.15 and what.startswith("Десять! Девять!") and what.endswith(sm._CHEER)
    assert (seconds, whole) == (13.0, True)  # десять секунд и крик без тишины по краям: он — ровно в полночь
    assert [line for _, line, _, _ in joy[:2]] == [
        "Наконец-то! Наконец-то он наступил! Две тысячи двадцать седьмой год! Ура!", sm._SALUTE]
    assert {line for _, line, _, _ in joy[2:]} == set(sm._JOY) and last[1] == sm._LAST
    assert 200 < last[0] < 330 and all(later[0] - sooner[0] >= 7 for sooner, later in zip(joy, joy[1:]))
    assert all(whole for *_, whole in joy)  # себя не слушает: своё имя ей слышится и в крике
    assert [(title, how) for _, title, how in home.sung] == [("новогодняя", ((), "", True))]  # хором
    assert home.volume == [True, False] and not home.partying and not home.said
    assert f"🎆 к полуночи готово фраз: {LINES} из {LINES}" in home.log and home.log[-1] == "🎆 с Новым годом!"


def test_numbers_stand_each_in_its_own_second():
    count = array.array("h", sm.timeline([tone(0.5), None, tone(1.7)]))
    seconds = [count[sm.RATE * place:sm.RATE * (place + 1)] for place in range(3)]
    assert len(count) == 3 * sm.RATE  # длинный не залезает на соседа
    assert seconds[0][0] and not any(seconds[0][sm.RATE // 2:]) and not any(seconds[1]) and all(seconds[2])


def test_silence_around_a_shout_is_cut():
    assert sm.tight(bytes(4800) + tone(0.5) + bytes(9600)) == tone(0.5)
    assert sm.tight(bytes(4800)) == b""


@pytest.mark.parametrize("ask", ["стоп", "радио", "звонок"])
def test_asked_for_quiet_is_quiet(ask):
    home = _Home()
    home.events[60] = {"стоп": home.stop, "радио": lambda: setattr(home.player, "playing", True),
                       "звонок": lambda: setattr(home, "call", True)}[ask]
    home.live(3600)
    assert home.sounds[-1][0] <= 60 and sm._LAST not in [line for _, line, _, _ in home.sounds]
    assert home.volume == [True, False] and not home.partying and home.log[-1] == "🎆 просили тише"


def test_a_name_that_was_only_misheard_does_not_end_the_party():
    home = _Home()
    home.events[60] = lambda: home.stop(asked=False)
    assert home.live(3600).sounds[-1][1] == sm._LAST


def test_waits_while_someone_talks_to_it():
    home = _Home()
    home.events = {30: lambda: setattr(home, "talk", True), 40: lambda: setattr(home, "talk", False)}
    home.live(3600)
    assert not [at for at, *_ in home.sounds if 30.5 < at < 40]
    home = _Home()
    home.events = {30: lambda: setattr(home, "talk", True)}  # в праздник шумно: разговор может и не кончиться
    assert home.live(3600).sounds[-1][0] > 200


@pytest.mark.parametrize("change, lit", [
    ({"mode": sm.LAMP}, True), ({"mode": sm.OFF}, False), ({"mode": ""}, False), ({"whisper": True}, True),
    ({"call": True}, True), ({"mode": sm.LAMP, "lamp": False}, False)])
def test_silent_unless_asked_to_shout(change, lit):
    home = _Home()
    vars(home).update(change)
    home.live(3600)
    assert not home.sounds and not home.said and not home.volume and bool(home.lit) == lit


def test_no_lamp_no_words_about_it():
    home = _Home()
    home.lamp = False
    assert sm._SALUTE not in [line for _, line, _, _ in home.live(3600).sounds]


def test_without_the_net_it_says_what_it_would_have_shouted():
    home = _Home()
    home.net = False
    home.live(3600)
    assert not home.sounds and home.said[0] == (-0.15, sm._CHEER) and home.said[-1][1] == sm._LAST
    home = _Home()
    home.mute = {"Семь!", sm._CHEER}
    home.live(3600)
    assert home.sounds[0][:3] == (-10.15, " ".join([*sm._NUMBERS, sm._CHEER]), 10.0)  # на месте семи — тишина
    assert home.said == [(-10.15, sm._CHEER)]  # встаёт в очередь за отсчётом: прозвучит в полночь


DAY = 24 * 3600


@pytest.mark.parametrize("comes, goes", [(-9e9, -2 * DAY), (-20 * 3600, -19 * 3600)], ids=["был вначале", "был час"])
def test_cries_voiced_by_day_need_no_net_at_midnight(tmp_path, comes, goes):
    """31.12, проба: интернета нет с вечера — и вместо радости восемнадцать раз на всю громкость «не получается говорить».
    А в деревне, где его раздаёт телефон, так и будет."""
    home = _Home(-3.2 * DAY, folder=tmp_path / "new_year")
    home.net = comes < -DAY * 5
    home.events[comes] = lambda: setattr(home, "net", True)
    home.events[goes] = lambda: setattr(home, "net", False)
    home.live(3600)
    (at, what, seconds, _whole), *joy = home.sounds
    assert at == -10.15 and what.endswith(sm._CHEER) and seconds == pytest.approx(13.0, abs=0.05)
    assert not home.said and joy[-1][1] == sm._LAST and len(joy) > 12
    assert {line for _, line, _ in home.stocked} == set(sm.cries(2027)) and len(home.stocked) == LINES
    assert all(-3 * DAY - 100 < at < goes and voice == "надёжный" for at, _line, voice in home.stocked)
    assert f"🎆 к полуночи готово фраз: {LINES} из {LINES}" in home.log


def _woken_without_net(folder: Path, at: float) -> _Home:
    """Крики лежат впрок, а колонку перевезли и включили без интернета: часы стоят на том, когда её выключили."""
    home = _Home(-DAY, folder=folder / "new_year")
    home.events[-20 * 3600] = home.leave
    with pytest.raises(_Morning):
        asyncio.run(home.party.run())
    again = _Home(at, folder=folder / "new_year")
    again.net = again.right = False
    return again


def test_unsure_of_the_time_it_does_not_shout_at_five_in_the_morning(tmp_path):
    home = _woken_without_net(tmp_path, -7 * 3600).live(3600)
    assert not home.sounds and not home.said and not home.lit and not home.volume
    assert "🎆 часы не сверены: когда полночь, не знаю — молчу" in home.log


@pytest.mark.parametrize("asleep_at, told_at, real, first", [
    (-7 * 3600, -7 * 3600 + 600, -40, -10.15),  # включили за десять минут, интернет — за сорок секунд
    (-900, -300, -40, -10.15),  # погасла незадолго до полуночи, и ждала её по стоявшим часам
    (-7 * 3600, -7 * 3600 + 600, 120, 120), (-900, -300, 120, 120),  # включили в 00:02: остаток пяти минут — наш
    (-7 * 3600, -7 * 3600 + 600, 5 * 3600, None), (-900, -300, 5 * 3600, None),  # уже утро
], ids=["за минуту", "за минуту, ждала", "в 00:02", "в 00:02, ждала", "утро", "утро, ждала"])
def test_clock_that_was_set_right_decides(tmp_path, asleep_at, told_at, real, first):
    home = _woken_without_net(tmp_path, asleep_at)
    home.events[told_at] = lambda: home.clock_told(real)
    home.live(9 * 3600)
    if first is None:
        assert not home.sounds and not home.said and not home.lit
        return
    assert first <= home.sounds[0][0] < first + 6 and sm._CHEER in home.sounds[0][1] and home.lit and not home.said
    assert [line for _, line, _, _ in home.sounds].count(sm._CHEER) == (real > 0) and home.sounds[-1][0] < 300


def _said_happy_new_year(home: _Home, at: float) -> list:
    """«Игорёк, с Новым годом!» без облака."""
    took: list = []
    home.events[at] = lambda: took.append(home.party.at_once())
    return took


def test_guests_have_counted_by_themselves_and_it_joins_at_once(tmp_path):
    """Который час, она не знает — а гости знают. Празднует пять минут и второй раз сама не начинает."""
    home = _woken_without_net(tmp_path, -7 * 3600)
    word = -7 * 3600 + 600
    took = _said_happy_new_year(home, word)
    home.events[word + 400] = lambda: home.clock_told(60)  # интернет появился в 00:01
    home.live(3600)
    (at, first, _, whole), *joy, last = home.sounds
    assert took == [True] and word <= at < word + 6 and first == sm._CHEER and whole
    assert last[1] == sm._LAST and last[0] < word + sm.JOY_S and len(joy) > 8 and home.volume == [True, False]
    assert home.asked == [pytest.approx(-7 * 3600 + sm.BLIND_S, abs=10)]  # раньше, чем начали праздновать
    assert not home.said and "🎆 праздную: попросили" in home.log


def test_a_party_begun_by_word_in_the_evening_does_not_cancel_the_midnight(tmp_path):
    home = _woken_without_net(tmp_path, -7 * 3600)
    _said_happy_new_year(home, -7 * 3600 + 600)
    home.events[-7 * 3600 + 1200] = lambda: home.clock_told(-3600)
    home.live(3600)
    assert home.volume == [True, False] * 2 and home.sounds[-1][1] == sm._LAST
    assert [round(at, 2) for at, what, *_ in home.sounds if what.startswith("Десять!")] == [-10.15]


@pytest.mark.parametrize("change", [{"right": True}, {"mode": sm.LAMP}, {"whisper": True}],
                         ids=["время верное", "кричать не просили", "шёпотом"])
def test_by_word_it_congratulates_briefly_when_the_party_is_not_due(tmp_path, change):
    home = _woken_without_net(tmp_path, -7 * 3600)
    vars(home).update(change)
    took = _said_happy_new_year(home, -6 * 3600)
    home.live(-5 * 3600)
    assert took == [True] and [what for _, what, *_ in home.sounds] == [sm._CHEER] and not home.volume


@pytest.mark.parametrize("at, stocked", [(-60 * DAY, True), (-7 * 3600, False)], ids=["октябрь", "крики не озвучены"])
def test_by_word_there_is_nothing_to_celebrate_with(tmp_path, at, stocked):
    home = _woken_without_net(tmp_path, at) if stocked else _Home(at, folder=tmp_path / "new_year")
    home.net = home.right = False
    took = _said_happy_new_year(home, at + 60)
    home.live(at + 3600)
    assert took == [False] and not home.sounds and not home.said


def test_said_again_in_the_middle_of_the_party_it_just_goes_on(tmp_path):
    home = _woken_without_net(tmp_path, -7 * 3600)
    took = _said_happy_new_year(home, -7 * 3600 + 60)
    home.events[-7 * 3600 + 120] = lambda: took.append(home.party.at_once())
    home.live(-6 * 3600)
    assert took == [True, True] and [what for _, what, *_ in home.sounds].count(sm._CHEER) == 1
    assert not home.asked  # отпраздновали — и время уже ни к чему


@pytest.mark.parametrize("text, now", [
    ("С Новым годом!", True), ("поздравь нас", True), ("Кричи ура", True), ("начинай отсчёт", True),
    ("с Новым годом тебя", False), ("на Новый год поздравь нас громко", False), ("не кричи", False)])
def test_words_that_start_the_party_right_now(text, now):
    assert sm.cheered(text) is now


@pytest.mark.parametrize("at, mode, right, asks", [
    (-10 * 3600, sm.LOUD, False, True), (-10 * 3600, sm.LAMP, False, False), (-10 * 3600, sm.LOUD, True, False),
    (-3 * DAY, sm.LOUD, False, False), (9 * 3600, sm.LOUD, False, False)],
    ids=["канун", "не просили кричать", "время верное", "ещё рано", "праздник прошёл"])
def test_asks_once_for_the_net_to_learn_the_time(at, mode, right, asks):
    home = _Home(at, mode)
    home.net, home.right = False, right
    home.live(at + 3600)
    assert home.asked == ([pytest.approx(at + sm.BLIND_S, abs=10)] if asks else [])


def test_the_net_came_in_time_and_nothing_is_asked():
    home = _Home(-10 * 3600)
    home.right = False
    home.events[-10 * 3600 + 60] = lambda: setattr(home, "right", True)
    assert not home.live(-9 * 3600).asked


@pytest.mark.parametrize("mode", [sm.OFF, sm.LAMP])
def test_nothing_is_voiced_ahead_unless_it_was_asked_to_shout(tmp_path, mode):
    home = _Home(-DAY, mode, tmp_path / "new_year").live(3600)
    assert not home.stocked and not home.sounds and not (tmp_path / "new_year").exists()


def test_after_the_holiday_the_cries_are_gone(tmp_path):
    home = _Home(-DAY, folder=tmp_path / "new_year")
    home.events[3600] = lambda: home.said.append((tmp_path / "new_year").is_dir())
    home.live(2 * DAY)
    assert home.said == [True] and not (tmp_path / "new_year").exists()


@pytest.mark.parametrize("at, begins, first", [(-60, -10.15, "Десять!"), (-4.6, None, None)])
def test_raised_at_the_last_minute_it_still_makes_it(at, begins, first):
    home = _Home(at)
    home.live(3600)
    assert home.lit[0][0] == at  # лампа — сразу
    if first:
        assert home.sounds[0][0] == begins and home.sounds[0][1].startswith(first)
    else:
        assert home.said[0] == (-0.15, sm._CHEER)


def test_late_it_joins_the_count():
    home = _Home(-4.6)
    home.party._voiced = {line: tone(0.5) for line in [*sm._NUMBERS, sm._CHEER]}
    asyncio.run(home.party._count(MIDNIGHT))
    assert home.sounds == [(-4.15, "Четыре! Три! Два! Один! " + sm._CHEER, 4.5, True)]


def test_what_was_playing_waits_and_goes_on():
    home = _Home()
    home.player.playing = True
    home.events[0] = lambda: home.said.append(home.player.playing)
    home.live(3600)
    assert home.said == [False] and home.player.playing
    home = _Home()
    home.player.playing = True
    home.events[60] = home.stop
    assert not home.live(3600).player.playing  # просили тишины


def test_music_from_the_phone_gives_way_to_the_count_and_goes_on_after():
    """Громкость на колонке одна: на полной отсчёт утонул бы в музыке с телефона."""
    home = _Home()
    home.phone = True
    home.live(3600)
    (stopped, first), (went_on, second) = home.phone_asked
    assert (first, second) == (True, False) and -12 < stopped < -10 and went_on > home.sounds[-1][0] > 200
    assert home.sounds[0][0] == -10.15


@pytest.mark.parametrize("phone, stop", [(False, False), (True, True)], ids=["молчал", "просили тишины"])
def test_a_phone_that_need_not_play_is_left_alone(phone, stop):
    home = _Home()
    home.phone = phone
    if stop:
        home.events[60] = home.stop
    home.live(3600)
    assert [give_way for _, give_way in home.phone_asked] == [True]


def test_a_hung_bluetooth_does_not_hold_the_midnight(monkeypatch):
    monkeypatch.setattr(sm, "PHONE_S", 0.05)
    home = _Home()
    home.phone = None
    home.live(3600)
    assert home.sounds[0][0] == -10.15 and home.sounds[-1][1] == sm._LAST
    assert "🎆 музыка с телефона: TimeoutError" in home.log


def test_the_tail_of_what_it_paused_itself_does_not_cancel_the_count():
    """Проигрыватель снимает звук в своём потоке и может ещё ждать сеть: это не человек включил музыку."""
    home = _Home()
    home.player.playing = home.player.sounding = True
    home.events[20] = lambda: setattr(home.player, "sounding", False)
    home.live(3600)
    assert home.sounds[0][:2] == (-10.15, " ".join([*sm._NUMBERS, sm._CHEER])) and home.sounds[-1][1] == sm._LAST


def test_can_be_asked_for_in_the_last_hour_and_happens_once():
    home = _Home(mode=sm.OFF)
    home.events[-600] = lambda: setattr(home, "mode", sm.LOUD)
    home.live(6 * 3600)
    assert [line for _, line, _, _ in home.sounds].count(sm._LAST) == 1 and len(home.lit) == 1


def test_a_broken_lamp_does_not_cancel_the_greeting():
    home = _Home()
    home.light.do = lambda order: 1 / 0
    home.live(3600)
    assert any("без лампы" in line for line in home.log) and home.sounds[-1][1] == sm._LAST


@pytest.mark.parametrize("pcm", [True, False])
def test_stop_just_before_the_first_sound_is_silent(pcm):
    home = _Home()
    home.net = pcm
    home.events[-10.9] = home.stop if pcm else lambda: setattr(home, "whisper", True)
    home.live(3600)
    assert not home.sounds and not home.said and home.volume == [True, False]


@pytest.mark.parametrize("how", ["шёпот", "лампа", "выключено", "радио"])
def test_user_can_take_the_speaker_back_even_while_a_long_sound_is_in_the_queue(how):
    home = _Home()
    released = []

    def volume(up):
        if not up:
            released.append(home.at)

    home.party._loud = volume
    home.events[-4] = {"шёпот": lambda: setattr(home, "whisper", True),
                       "лампа": lambda: setattr(home, "mode", sm.LAMP),
                       "выключено": lambda: setattr(home, "mode", sm.OFF),
                       "радио": lambda: setattr(home.player, "playing", True)}[how]
    home.live(3600)
    assert len(released) == 1 and -4 <= released[0] < -3
    assert not home.said and len(home.sounds) == 1 and not home.partying


def test_stop_waiting_for_the_last_words_does_not_play_them():
    home = _Home(0)
    home.events[2] = home.stop
    asyncio.run(home.party._rejoice(MIDNIGHT + 10, []))
    assert not home.said and not home.sounds and 2 <= home.at < 3


def test_cancel_while_the_song_is_being_prepared_releases_the_render():
    home = _Home()
    released = []

    def sing(*args):
        home.stop()
        return "Хор", types.SimpleNamespace(stop=lambda: released.append(True))

    home.singer.sing = sing
    asyncio.run(home.party._sing())
    assert not home.sung and released == [True]


@pytest.mark.parametrize("failure", [True, False])
def test_the_speaker_is_not_left_busy_if_the_mixer_fails(failure):
    home = _Home(-12)
    calls = []

    def volume(up):
        calls.append(up)
        if up == failure:
            raise OSError("нет регулятора громкости")

    home.party._loud = volume
    with pytest.raises(OSError):
        asyncio.run(home.party._celebrate(MIDNIGHT, []))
    assert not home.partying and calls == [True, False]


@pytest.mark.parametrize("year, words", [
    (2027, "Две тысячи двадцать седьмой"), (2031, "Две тысячи тридцать первый"), (2040, "Новый"), (2101, "Новый")])
def test_year_in_words(year, words):
    assert sm.year_words(year) == words


@pytest.mark.parametrize("text, mode", [
    ("на Новый год поздравь нас громко", sm.LOUD),
    ("в новогоднюю ночь громко нас всех поздравь", sm.LOUD),
    ("поздравь нас с Новым годом в полночь", sm.LOUD),
    ("когда наступит Новый год, кричи ура", sm.LOUD),
    ("тридцать первого покричи нам про Новый год", sm.LOUD),
    ("не кричи на Новый год", sm.LAMP),
    ("в Новый год не поздравь нас громко", sm.LAMP),
    ("в новогоднюю ночь не надо нас поздравлять", sm.LAMP),
    ("на Новый год только салют на лампе", sm.LAMP),
    ("отмени новогоднее поздравление", sm.LAMP),
    ("поздравь маму с Новым годом", ""),
    ("поздравь нас с Новым годом", ""),  # сейчас, а не в полночь
    ("в Новый год поздравь бабушку", ""),
    ("сделай новогоднюю музыку погромче", ""),
    ("что ты будешь делать в новогоднюю ночь", ""),
    ("как поздравить всех на Новый год", ""),
    ("покажи новогодний отсчёт", ""),
    ("в полночь поздравь нас", ""),  # не о Новом годе: это к будильнику
    ("не кричи", "")])
def test_asked_about_that_night(text, mode):
    assert sm.asked(text) == mode


def test_agrees_and_tells_how_to_take_it_back():
    assert "Не кричи на Новый год" in sm.agreed(sm.LOUD, True) and sm.asked("Не кричи на Новый год") == sm.LAMP
    assert "ламп" in sm.agreed(sm.LAMP, True) and "ламп" not in sm.agreed(sm.LAMP, False)


# ------------------------------------------------------------------ сколько осталось


def _countdown(seconds_before: float) -> sm.Countdown:
    return sm.Countdown(clock=lambda: MIDNIGHT - seconds_before)


@pytest.mark.parametrize("text", [
    "сколько осталось до Нового года?", "Сколько до Нового года", "сколько ещё ждать до Нового года",
    "когда Новый год?", "а скоро ли Новый год?", "через сколько наступит Новый год",
    "скажи, сколько времени осталось до Нового года",
    "сколько дней до Нового года?", "сколько дней осталось до Нового года"])
def test_how_long_till_the_new_year(text):
    said = _countdown(2 * 86400 + 10 * 3600 + 27 * 60).asked(text)
    assert "два дня и десять часов" in said.lower() and "Нов" in said


@pytest.mark.parametrize("text, left", [
    ("сколько часов до Нового года", "пятьдесят восемь часов и двадцать семь минут"),
    ("сколько минут осталось до Нового года", "три тысячи пятьсот семь минут"),
    ("сколько секунд до Нового года", "примерно двести десять тысяч секунд")])
def test_in_what_was_asked(text, left):
    assert left in _countdown(2 * 86400 + 10 * 3600 + 27 * 60).asked(text).lower()


@pytest.mark.parametrize("before, left", [
    (86400 * 40, "сорок дней"), (86400 + 60, "один день"), (5 * 3600 + 20 * 60 + 5, "пять часов и двадцать минут"),
    (61, "одна минута и секунда"), (45, "сорок пять секунд")])
def test_the_closer_the_finer(before, left):
    assert left in _countdown(before).asked("сколько до нового года").lower()


def test_hours_after_days_are_about_the_same():
    """29.12: «а часов?» — и модель ответила «до полуночи десять часов двадцать семь минут»."""
    now = [MIDNIGHT - 58 * 3600]
    countdown = sm.Countdown(clock=lambda: now[0])
    assert countdown.asked("а часов?") == "" and countdown.asked("сколько дней до нового года")
    assert "пятьдесят восемь часов" in countdown.asked("а часов?").lower()
    assert "минут" in countdown.asked("а в минутах") and countdown.asked("а сколько это в секундах")
    assert countdown.asked("поставь таймер на пять минут") == "" and countdown.asked("а часов?") == ""
    countdown.asked("сколько дней до нового года")
    now[0] += sm.AFTER_S + 1
    assert countdown.asked("а часов?") == ""


@pytest.mark.parametrize("text", [
    "во сколько наступит Новый год во Владивостоке", "покажи на лампе, сколько осталось до Нового года",
    "сколько осталось", "сколько дней в году", "новый год", "с Новым годом!", "сколько подарков на новый год",
    "сколько осталось до конца", "что ты будешь делать в новый год", "сколько лет новому году"])
def test_other_questions_are_not_about_that(text):
    assert _countdown(3600).asked(text) == ""


def test_first_of_january_is_the_holiday_itself():
    assert _countdown(-3600).asked("когда новый год") == "Новый год уже наступил! С праздником!"


@pytest.mark.parametrize("mode, days, lamp, told", [
    (sm.LOUD, -2, True, "light a salute on the lamp and cheer"), (sm.LOUD, -2, False, "aloud and cheer at full volume"),
    (sm.LAMP, -2, True, "say nothing aloud"), (sm.LAMP, -2, False, ""), (sm.OFF, -2, True, ""), ("", -2, True, ""),
    (sm.LOUD, 0.5, True, ""), (sm.LOUD, -60, True, "")])
def test_the_talk_knows_what_is_arranged_for_midnight(mode, days, lamp, told):
    """После полуночи и летом обещать нечего."""
    line = sm.arranged(mode, MIDNIGHT + days * 86400, lamp)
    assert told in line and bool(line) is bool(told)


@pytest.mark.parametrize("first, mode, then, wish", [
    ("не кричи на Новый год", sm.LAMP, "нет, кричи, мы передумали", sm.LOUD),
    ("не кричи на Новый год", sm.LAMP, "мы передумали", sm.LOUD),
    ("на Новый год поздравь нас громко", sm.LOUD, "нет, не кричи", sm.LAMP),
    ("на Новый год поздравь нас громко", sm.LOUD, "передумали", sm.LAMP),
    ("на Новый год поздравь нас громко", sm.LOUD, "помолчи", ""), ("не кричи на Новый год", sm.LAMP, "громко", ""),
    ("не кричи на Новый год", sm.LAMP, "передумали, включи радио", "")])
def test_people_change_their_minds(first, mode, then, wish):
    """30.12 на «нет, кричи, мы передумали» модель пообещала кричать, а настройка осталась прежней."""
    now = [0.0]
    will = sm.Will(clock=lambda: now[0])
    assert will.asked(then, mode) == "" and will.asked(first, "") == mode and will.asked(then, mode) == wish
    now[0] += 10 * sm.AFTER_S
    assert will.asked(then, mode) == ""


def test_countdown_remembers_what_was_asked_before():
    countdown = _countdown(2 * 86400)
    countdown.asked("а в Токио?")
    assert not countdown.near and countdown.asked("сколько до нового года")
    countdown.asked("а в Токио?")
    assert countdown.near
