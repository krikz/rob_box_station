"""Имя поверх своего голоса: кто слушает, пока колонка звучит, и что остаётся от просьбы."""
import os
import queue
import stat
import struct
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_hearing  # noqa: E402
import station_host as sh  # noqa: E402
import station_over  # noqa: E402

HUM, NAME = b"\x01\x00" * (sh.FRAME_IN // 2), b"\x02\x00" * (sh.FRAME_IN // 2)
ECHO, HEARING = station_hearing.Front("/echo", 1), station_hearing.Front("/hearing", 3)


class _Ear:
    """Слышит имя, если оно было в последней секунде; секунда тишины разом стирает и её."""

    def __init__(self) -> None:
        self.fed: list = []

    def hear(self, frame: bytes) -> dict:
        self.fed = [] if len(frame) == 2 * 16000 else [*self.fed, frame][-33:]
        return {"igorek": 0.97 if NAME in self.fed else 0.01}


def _named(answers: list) -> str:
    return "igorek" if any(heard["igorek"] > 0.9 for heard in answers) else ""


def _over(**given) -> tuple:
    calls: list = []
    over = station_over.Over([_Ear()], _named, lambda word, frames: calls.append((word, frames)))
    for name, value in given.items():
        setattr(over, name, value)
    return over, calls


def _play(over, *frames) -> None:
    for number, frame in enumerate(frames):
        over([frame], float(number))


def test_name_is_told_once_with_the_sound_before_it():
    over, calls = _over()
    _play(over, *[HUM] * 60, NAME, HUM, HUM)
    (word, frames), = calls  # имя ухо помнит ещё секунду, но зовёт им один раз
    assert word == "igorek" and len(frames) == station_over.KEEP
    assert frames[-1] == (60.0, NAME) and frames[0][0] == 60.0 - station_over.KEEP + 1


def test_ear_does_not_bring_the_last_time_with_it():
    """Прошлый раз колонку перебили именем. Она зазвучала снова — ухо начинает с тишины, а не с того имени."""
    over, calls = _over()
    _play(over, HUM, NAME)
    over.fresh = True  # так говорит микрофон, когда колонка снова зазвучала
    _play(over, HUM, HUM)
    assert len(calls) == 1


@pytest.mark.parametrize("channels", [(NAME, HUM), (HUM, NAME)])
def test_either_ear_is_enough(channels):
    """«Без шума» слышно сквозь песню, а повторный зов с того же места — в обработанном канале."""
    over, calls = _over(ears=[_Ear(), _Ear()])
    over([HUM, HUM], 0.0)
    over(list(channels), 1.0)
    assert [word for word, _ in calls] == ["igorek"] and calls[0][1][-1] == (1.0, channels[0])
    assert over.sure == "/".join("0.97" if channel is NAME else "0.01" for channel in channels)


def test_own_name_in_own_mouth_is_not_a_call():
    over, calls = _over(deaf=True)
    _play(over, HUM, NAME, HUM)
    assert calls == []


@pytest.mark.parametrize("stop, ringing, word", [
    (0.85, False, "stop"), (0.7, False, ""), (0.55, True, "stop"), (0.4, True, "")])
def test_bare_stop_must_be_clearer_when_nothing_rings(stop, ringing, word):
    """Под звонок «стоп» ждут, а рассказ похожее слово по телевизору обрывать не должно. Хватит и одного уха."""
    for answers in ([{"igorek": 0.4, "stop": stop}], [{"stop": 0.1}, {"igorek": 0.4, "stop": stop}]):
        assert station_over.word_for_me(answers, sh.WAKE_WORDS, ringing) == word


@pytest.mark.parametrize("names, called", [
    ((0.65,), True), ((0.55,), False), ((0.7, 0.3), False), ((0.85, 0.1), True), ((0.1, 0.55), True),
    ((0.1, 0.45), False)])
def test_ears_are_trusted_differently(names, called):
    """Обработанный канал слышал имя в песнях и сказках до 0,7, «без шума» — никогда (26.12, 16 минут передач вслух)."""
    answers = [{"igorek": name, "stop": 0.0} for name in names]
    assert (station_over.word_for_me(answers, sh.WAKE_WORDS, False) == "igorek") is called


@pytest.mark.parametrize("text, hush", [
    ("хватит", True), ("Стоп!", True), ("ну всё, замолчи", True), ("хватит уже рассказывать", True), ("тихо", True),
    ("перестань, пожалуйста", True), ("хватит ли молока", False), ("сделай тише", False), ("всё", False),
    ("стоп таймер", False), ("расскажи про тишину", False), ("", False)])
def test_what_is_a_request_to_be_quiet(text, hush):
    assert station_over.told_to_hush(text) is hush


@pytest.mark.parametrize("text, off", [
    ("выключись", True), ("Выключайся!", True), ("ну всё, отключись, пожалуйста", True), ("выключи себя", True),
    ("выключи лампу", False), ("выключи", False), ("себя", False), ("выключись через час", False),
    ("отключи пылесос", False), ("хватит", False), ("", False)])
def test_what_is_a_request_to_turn_off(text, off):
    assert station_over.told_to_turn_off(text) is off


@pytest.mark.parametrize("text, anew", [
    ("перезагрузись", True), ("Перезапустись, пожалуйста!", True), ("ну-ка перезагрузи себя", True),
    ("перезапусти колонку", True), ("перезагрузи роутер", False), ("перезапусти сервер", False), ("себя", False),
    ("как перезагрузить айфон", False), ("выключись", False), ("", False)])
def test_what_is_a_request_to_start_anew(text, anew):
    assert station_over.told_to_restart(text) is anew


@pytest.fixture
def mic() -> sh.Mic:
    """Микрофон без ``arecord``: кадры даёт тест."""
    mic = object.__new__(sh.Mic)
    mic.q, mic.fronts, mic.tap = queue.Queue(maxsize=1000), [ECHO], None
    mic._released, mic._muted = False, False
    return mic


def _queued(mic: sh.Mic) -> list:
    return [mic.q.get_nowait() for _ in range(mic.q.qsize())]


def test_request_said_over_the_voice_reaches_the_queue_whole(mic):
    mic.over = station_over.Over([_Ear()], _named, lambda word, frames: mic.catch(frames))
    mic.muted = True
    for number, frame in enumerate((HUM, HUM, NAME, HUM)):
        mic._take(frame, float(number))
    mic.flush()  # своя речь оборвана: хвост её комнаты чистят как всегда
    mic.muted = False
    mic._take(HUM, 4.0)
    assert _queued(mic) == [(0.0, HUM), (1.0, HUM), (2.0, NAME), (3.0, HUM), (4.0, HUM)]
    mic._take(HUM, 5.0)
    mic.muted = True  # просьба не разобрана, а колонка снова зазвучала: прежнее — уже не просьба
    mic.flush()
    assert _queued(mic) == []


@pytest.mark.parametrize("fronts, listens", [([ECHO], True), ([], False)])
def test_without_the_program_own_voice_is_not_listened_to(mic, fronts, listens):
    heard: list = []
    mic.fronts, mic.over = fronts, lambda frames, at: heard.append(frames)
    mic.muted = True
    mic._take(NAME, 0.0)
    assert bool(heard) is listens and mic.q.empty()


def test_podcast_is_heard_through_like_own_voice(mic):
    """Передача глушит микрофон сама по себе: реплика колонки кончилась — а он всё ещё заглушён, и ухо не глухо."""
    over, calls = _over(deaf=True)
    mic.over, mic.media, mic.muted = over, True, True
    mic.muted = False
    assert mic.muted and over.deaf is False and over.fresh
    mic._take(HUM, 0.0)
    mic._take(NAME, 1.0)
    assert [word for word, _ in calls] == ["igorek"] and mic.q.empty()
    mic.media = False
    mic._take(HUM, 2.0)
    assert not mic.muted and _queued(mic) == [(2.0, HUM)]


def _three(*channels) -> bytes:
    """Кадр, где каналы идут вперемешку."""
    return b"".join(struct.pack("<3h", *channels) for _ in range(sh.FRAME_IN // 2))


def test_each_channel_goes_to_its_own_listener(mic):
    """Обработанный — первому уху и в просьбу, «без шума» — второму, все три — заводским словам. Колонка молчит —
    слушать нечего."""
    words: list = []
    over = station_over.Over([_Ear(), _Ear()], lambda answers: "", lambda word, frames: None,
                             words=types.SimpleNamespace(hear=words.append))
    mic.fronts, mic.over, mic.muted = [HEARING], over, True
    mic._take(_three(1, 2, 3), 0.0)
    assert over.kept[0] == (0.0, HUM) and words == [_three(1, 2, 3)]
    assert [ear.fed[-1] for ear in over.ears] == [HUM, NAME]
    mic.muted = False
    mic._take(_three(2, 1, 3), 1.0)
    assert _queued(mic) == [(1.0, NAME)] and len(words) == 1


@pytest.mark.parametrize("speaks, loud", [(True, [300]), (False, [])])
def test_face_on_the_wall_gets_the_loudness_of_the_raw_channel(mic, speaks, loud):
    """В обработанном канале своего голоса уже нет, а губам нужен он."""
    heard: list = []
    mic.fronts, mic.muted = [HEARING], True
    mic.face = types.SimpleNamespace(speaks=speaks, voice=heard.append)
    mic._take(_three(1, 2, 300), 0.0)
    assert heard == loud


def test_light_music_hears_the_room_only_while_the_microphone_is_allowed(mic):
    """Сырой канал, и пока колонка звучит — тоже: чей звук слушать, решает программа. Микрофон выключен или идёт
    телефонный разговор — лампе не достаётся ничего."""
    heard: list = []
    mic.fronts, mic.room, raw = [HEARING], heard.append, struct.pack("<h", 3) * (sh.FRAME_IN // 2)
    mic._take(_three(1, 2, 3), 0.0)
    mic.muted = True
    mic._take(_three(1, 2, 3), 1.0)
    assert heard == [raw, raw]
    mic._cut = True
    mic._take(_three(1, 2, 3), 2.0)
    mic._cut, mic.tap = False, lambda frame: None
    mic._take(_three(1, 2, 3), 3.0)
    assert len(heard) == 2


@pytest.mark.skipif(os.name == "nt", reason="программы — скрипты с #!")
def test_microphone_reads_through_the_program_and_falls_back_without_it(monkeypatch, tmp_path):
    """Звук идёт через ``hearing``, а без неё — через ``echo``. Не открылся опорный канал — колонка слышит и без них."""
    def tool(path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    tool(tmp_path / "assets/echo/echo", "import sys\nwhile data := sys.stdin.buffer.read(5760):\n"
         "    sys.stdout.buffer.write(data[:960])\n    sys.stdout.flush()\n")
    tool(tmp_path / "assets/hearing/hearing", f"import os, sys\nif 'check' in sys.argv:\n    sys.exit(0)\n"
         f"while (data := sys.stdin.buffer.read(5760)) and not os.path.exists({str(tmp_path / 'crashed')!r}):\n"
         "    sys.stdout.buffer.write(b'\\x07\\x07\\x01\\x01\\x02\\x02' * 480)\n    sys.stdout.flush()\n")
    tool(tmp_path / "bin/arecord", "import sys, time\nif 'multi_capture' in sys.argv and "
         f"{str(tmp_path / 'broken')!r} in __import__('glob').glob({str(tmp_path / '*')!r}):\n    sys.exit(1)\n"
         "mark = b'\\x06' if 'multi_capture' in sys.argv else b'\\x01'\n"
         "while True:\n    sys.stdout.buffer.write(mark * 5760)\n    sys.stdout.flush()\n    time.sleep(0.01)\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(sh, "BASE", tmp_path)
    monkeypatch.setattr(sh, "MIC_RETRY_S", 0.01)
    lines: list = []
    monkeypatch.setattr(sh, "log", lines.append)

    mic = sh.Mic()
    assert mic.frame() == b"\x07" * sh.FRAME_IN and [front.channels for front in mic.fronts] == [3, 1]
    (tmp_path / "crashed").touch()  # библиотека прошивки упала
    until = time.time() + 20
    while mic.frame() != b"\x06" * sh.FRAME_IN:
        assert time.time() < until
    assert [front.channels for front in mic.fronts] == [1] and any("через echo" in line for line in lines)
    mic.close()

    (tmp_path / "broken").touch()
    mic = sh.Mic()
    until = time.time() + 20
    assert mic.frame() == b"\x01" * sh.FRAME_IN and time.time() < until
    assert mic.fronts == [] and any("только кнопкой" in line for line in lines)
    mic.close()
