"""Сжатая речь: звучит с первого куска, отказ облака слышен его словами, а сломается разбор — речь пойдёт несжатой."""
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_mp3  # noqa: E402
from station_mp3 import BITS, SLOW_BITS, Mp3  # noqa: E402
from station_tts import Piece  # noqa: E402

#: Вместо ``voice speech``: частота, а дальше каждый байт «MP3» — отсчёт. Буква X — поломка на этом месте, а точки —
#: метка: звука в ней нет.
PROGRAM = """
import os, sys
began = False
while data := os.read(0, 4096):
    if b"X" in data:
        sys.exit(1)
    data = data.strip(b".")
    if not data:
        continue
    os.write(1, b"" if began else (24000).to_bytes(4, "little"))
    began = True
    os.write(1, bytes(value for byte in data for value in (byte, 0)))
sys.exit(0 if began else 1)
"""


@pytest.fixture
def mp3(tmp_path):
    lines = []
    unpacker = Mp3(tmp_path, lines.append)
    assert not unpacker.able and "несжатую" in lines.pop(), "программы нет"
    unpacker._command, unpacker.able, unpacker.lines = (sys.executable, "-c", PROGRAM), True, lines
    return unpacker


def _heard(mp3, stream) -> list:
    async def collect() -> list:
        return [piece async for piece in mp3.sound(stream)]

    return asyncio.run(collect())


async def _cloud(*pieces, error=None):
    for piece in pieces:
        yield piece if isinstance(piece, Piece) else Piece(piece, 24000)
    if error:
        raise error


def _samples(pieces: list) -> bytes:
    return b"".join(piece.samples for piece in pieces)


def test_speech_is_unpacked(mp3):
    told = _heard(mp3, _cloud(b"abc", b"", b"de", Piece(b"", 24000, "stop")))
    assert _samples(told) == b"a\0b\0c\0d\0e\0" and {piece.sample_rate for piece in told} == {24000}
    assert all(len(piece.samples) % 2 == 0 and not piece.finish_reason for piece in told)


def test_the_first_piece_sounds_while_the_rest_is_on_the_way(mp3):
    rest = asyncio.Event()

    async def slow_cloud():
        yield Piece(b"ab", 24000)
        await rest.wait()
        yield Piece(b"c", 24000)

    async def talk() -> bytes:
        speech = mp3.sound(slow_cloud())
        first = await asyncio.wait_for(anext(speech), 20)
        assert not rest.is_set()
        rest.set()
        return first.samples + b"".join([piece.samples async for piece in speech])

    assert asyncio.run(talk()) == b"a\0b\0c\0"


def test_refusal_of_the_cloud_is_told_in_its_words(mp3):
    with pytest.raises(OSError, match="ConnectTimeout"):
        _heard(mp3, _cloud(error=OSError("ConnectTimeout")))
    with pytest.raises(RuntimeError, match="без звука"):
        _heard(mp3, _cloud(Piece(b"", 24000, "stop")))
    assert mp3.able and not mp3.lines, "облако молчит — разбор ни при чём"


def test_torn_speech_says_so(mp3):
    *told, last = _heard(mp3, _cloud(b"ab", Piece(b"", 24000, "error")))
    assert _samples(told) == b"a\0b\0" and last.finish_reason == "error"
    with pytest.raises(OSError, match="туннель"):
        _heard(mp3, _cloud(b"ab", error=OSError("туннель")))


def test_a_link_lost_at_the_first_bytes_is_not_the_fault_of_mp3(mp3):
    """Дошла одна метка, звука ещё не было: фразу просят заново, и снова сжатой."""
    with pytest.raises(RuntimeError, match="без звука"):
        _heard(mp3, _cloud(b"....", Piece(b"", 24000, "error")))
    assert mp3.able and not mp3.lines


def test_the_program_that_fell_in_the_middle_is_a_torn_phrase(mp3):
    async def cloud():
        yield Piece(b"ab", 24000)
        await asyncio.sleep(0.5)  # первый кусок прозвучал, на втором программа падает
        yield Piece(b"X", 24000)

    *told, last = _heard(mp3, cloud())
    assert _samples(told) == b"a\0b\0" and last.finish_reason == "error"


def test_what_cannot_be_unpacked_is_asked_plain_next_time(mp3):
    with pytest.raises(RuntimeError, match="MP3"):
        _heard(mp3, _cloud(b"X", b"ab" * 200000))
    assert not mp3.able and "несжатую" in mp3.lines[0]


def test_the_program_is_gone(mp3, tmp_path):
    mp3._command = (str(tmp_path / "нет"), "speech")
    with pytest.raises(RuntimeError, match="MP3"):
        _heard(mp3, _cloud(b"ab"))
    assert not mp3.able


def test_who_is_not_listened_to_is_let_go(mp3, monkeypatch):
    """Кнопка посреди фразы: программа снята, облако отпущено."""
    started, released = [], []
    start = asyncio.create_subprocess_exec

    async def noted(*command, **how):
        started.append(await start(*command, **how))
        return started[0]

    async def endless_cloud():
        try:
            while True:
                yield Piece(b"ab", 24000)
                await asyncio.sleep(0.01)
        finally:
            released.append(True)

    async def talk() -> None:
        async def listen():
            async for _piece in mp3.sound(endless_cloud()):
                heard.set()

        heard = asyncio.Event()
        listener = asyncio.ensure_future(listen())
        await asyncio.wait_for(heard.wait(), 20)
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener
        assert started[0].returncode is not None and released

    monkeypatch.setattr(asyncio, "create_subprocess_exec", noted)
    asyncio.run(talk())


def test_on_a_slow_link_the_speech_is_lighter(mp3, monkeypatch):
    pace = station_mp3.station_net.Pace()
    monkeypatch.setattr(station_mp3.station_net, "PACE", pace)
    assert mp3.bits == BITS
    pace.note(0.5)
    assert mp3.bits == SLOW_BITS


@pytest.mark.parametrize("answer, able", [
    (subprocess.CompletedProcess((), 0, (24000).to_bytes(4, "little") + bytes(1152), b""), True),
    (subprocess.CompletedProcess((), 1, b"", "voice: voice open | pack".encode()), False),  # прежняя программа
    (subprocess.TimeoutExpired("voice", 5), False), (OSError("Exec format error"), False)])
def test_the_program_is_tried_at_the_start(tmp_path, monkeypatch, answer, able):
    def run(command, input, **_how):  # noqa: A002  (имя — как у subprocess)
        assert command[1] == "speech" and input == station_mp3.SILENCE
        if isinstance(answer, Exception):
            raise answer
        return answer

    (tmp_path / "assets/voice").mkdir(parents=True)
    (tmp_path / "assets/voice/voice").write_bytes(b"")
    monkeypatch.setattr(station_mp3.subprocess, "run", run)
    assert Mp3(tmp_path, print).able is able
