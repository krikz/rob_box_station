"""Имя поверх своего голоса: кто слушает, пока колонка звучит, и что остаётся от просьбы."""
import os
import queue
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
import station_over  # noqa: E402

HUM, NAME = b"\x01\x00" * (sh.FRAME_IN // 2), b"\x02\x00" * (sh.FRAME_IN // 2)


class _Ear:
    """Слышит имя, если оно было в последней секунде; секунда тишины разом стирает и её."""

    def __init__(self) -> None:
        self.fed: list = []

    def hear(self, frame: bytes) -> dict:
        self.fed = [] if len(frame) == 2 * 16000 else [*self.fed, frame][-33:]
        return {"igorek": 0.97 if NAME in self.fed else 0.01}


def _over(**given) -> tuple:
    calls: list = []
    over = station_over.Over(_Ear(), lambda heard: "igorek" if heard["igorek"] > 0.9 else "",
                             lambda word, frames: calls.append((word, frames)))
    for name, value in given.items():
        setattr(over, name, value)
    return over, calls


def _play(over, *frames) -> None:
    for number, frame in enumerate(frames):
        over(frame, float(number))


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


def test_own_name_in_own_mouth_is_not_a_call():
    over, calls = _over(deaf=True)
    _play(over, HUM, NAME, HUM)
    assert calls == []


@pytest.mark.parametrize("heard, ringing, word", [
    ({"igorek": 0.7, "stop": 0.9}, False, "igorek"), ({"igorek": 0.5, "stop": 0.9}, False, ""),
    ({"igorek": 0.5, "stop": 0.55}, True, "stop"), ({"igorek": 0.5, "stop": 0.4}, True, "")])
def test_bare_stop_is_for_the_bell_only(heard, ringing, word):
    """«Стоп» по телевизору рассказ не обрывает, а будильник останавливает и без имени."""
    assert station_over.word_for_me(heard, sh.WAKE_WORDS, ringing) == word


@pytest.mark.parametrize("text, hush", [
    ("хватит", True), ("Стоп!", True), ("ну всё, замолчи", True), ("хватит уже рассказывать", True), ("тихо", True),
    ("перестань, пожалуйста", True), ("хватит ли молока", False), ("сделай тише", False), ("всё", False),
    ("стоп таймер", False), ("расскажи про тишину", False), ("", False)])
def test_what_is_a_request_to_be_quiet(text, hush):
    assert station_over.told_to_hush(text) is hush


@pytest.fixture
def mic() -> sh.Mic:
    """Микрофон без ``arecord``: кадры даёт тест."""
    mic = object.__new__(sh.Mic)
    mic.q, mic.echo, mic.user_muted, mic.tap = queue.Queue(maxsize=1000), "echo", False, None
    mic._released, mic._muted = False, False
    return mic


def _queued(mic: sh.Mic) -> list:
    return [mic.q.get_nowait() for _ in range(mic.q.qsize())]


def test_request_said_over_the_voice_reaches_the_queue_whole(mic):
    mic.over = station_over.Over(_Ear(), lambda heard: "igorek" if heard["igorek"] > 0.9 else "",
                                 lambda word, frames: mic.catch(frames))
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


@pytest.mark.parametrize("echo, listens", [("echo", True), ("", False)])
def test_without_the_program_own_voice_is_not_listened_to(mic, echo, listens):
    heard: list = []
    mic.echo, mic.over = echo, lambda frame, at: heard.append(frame)
    mic.muted = True
    mic._take(NAME, 0.0)
    assert bool(heard) is listens and mic.q.empty()


@pytest.mark.skipif(os.name == "nt", reason="программы — скрипты с #!")
def test_microphone_reads_through_the_program_and_falls_back_without_it(monkeypatch, tmp_path):
    """Звук идёт через ``echo``. Не открылся опорный канал — колонка слышит без неё, а не молчит."""
    def tool(path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    tool(tmp_path / "assets/echo/echo", "import sys\nwhile data := sys.stdin.buffer.read(5760):\n"
         "    sys.stdout.buffer.write(data[:960])\n    sys.stdout.flush()\n")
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
    assert mic.frame() == b"\x06" * sh.FRAME_IN
    mic.close()

    (tmp_path / "broken").touch()
    mic = sh.Mic()
    until = time.time() + 20
    assert mic.frame() == b"\x01" * sh.FRAME_IN and time.time() < until
    assert mic.echo == "" and any("без него" in line for line in lines)
    mic.close()
