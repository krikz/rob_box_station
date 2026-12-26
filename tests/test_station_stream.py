"""Поток: сеть рвётся, сервер не умеет с середины, звук кончается — а слово не теряется и не повторяется."""
import io
import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_media  # noqa: E402
import station_stream  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="программа — скрипт с #!")
#: Вместо ``player``: каждые 1000 байт потока — кусок звука, заполненный их первым байтом. Начало «X» — не MP3.
PROGRAM = """#!{python}
import sys
passed, any_sound = 0, False
while data := sys.stdin.buffer.read(1000):
    if data[:1] == b"X":
        sys.exit(3)
    passed += len(data)
    sys.stdout.buffer.write(passed.to_bytes(8, "little") + data[:1] * 9600)
    sys.stdout.flush()
    any_sound = True
sys.exit(0 if any_sound else 3)
"""
WHOLE = b"".join(bytes([65 + number]) * 1000 for number in range(6))  # ABCDEF


@pytest.fixture
def program(tmp_path) -> str:
    path = tmp_path / "player"
    path.write_text(PROGRAM.format(python=sys.executable), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


class _Answer(io.BytesIO):
    """Ответ сервера; ``breaks`` — на этом байте соединение рвётся."""

    def __init__(self, body: bytes, status: int = 200, length: bool = True, breaks: int = 0) -> None:
        super().__init__(body)
        self.status, self.breaks = status, breaks
        self.headers = {"Content-Length": str(len(body))} if length else {}

    def read1(self, size: int = -1) -> bytes:
        if self.breaks and self.tell() >= self.breaks:
            raise ConnectionResetError("оборвалось")
        return super().read(min(size, self.breaks - self.tell()) if self.breaks else size)


def _play(program, answers, start: int = 0, endless: bool = False, blocks: int = 99) -> tuple:
    """Что прозвучало — по букве на кусок, — место каждого куска и сам поток. ``answers`` — ответы по порядку."""
    asked: list = []

    def fetch(url, start=0, **given):
        asked.append(start)
        answer = answers.pop(0) if answers else station_media.Offline("нет сети")
        if isinstance(answer, Exception):
            raise answer
        return answer(start) if callable(answer) else answer

    stream = station_stream.Stream(program, "https://x.ru/1.mp3", start, endless, lambda line: None, fetch=fetch)
    sound, places, until = "", [], time.time() + 20
    while len(sound) < blocks and time.time() < until:
        block = stream.read()
        if block == b"":
            break
        if block:
            sound, places = sound + chr(block[8]), [*places, stream.place(block)]
    return sound, places, stream, asked


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch):
    monkeypatch.setattr(station_stream, "time", type("T", (), {"sleep": staticmethod(lambda seconds: None)}))


def test_whole_episode_with_places(program):
    sound, places, stream, _ = _play(program, [_Answer(WHOLE)])
    assert sound == "ABCDEF" and places == [1000, 2000, 3000, 4000, 5000, 6000]
    assert stream.size == 6000 and stream.trouble == ""


def test_from_the_middle(program):
    sound, places, stream, asked = _play(program, [_Answer(WHOLE[4000:], 206)], start=4000)
    assert sound == "EF" and places == [5000, 6000] and stream.size == 6000 and asked == [4000]


def test_server_that_only_knows_the_whole_file(program):
    sound, places, stream, _ = _play(program, [_Answer(WHOLE)], start=4000)
    assert sound == "EF" and places == [5000, 6000] and stream.size == 6000


@pytest.mark.parametrize("breaks", [2500, 0])
def test_broken_connection_goes_on_from_the_same_byte(program, breaks):
    """Соединение оборвалось — с ошибкой или молча, раньше обещанной длины: ни повтора, ни пропуска."""
    first = _Answer(WHOLE, breaks=2500) if breaks else _Answer(WHOLE[:2500])
    first.headers = {"Content-Length": "6000"}
    sound, places, stream, asked = _play(program, [first, lambda start: _Answer(WHOLE[start:], 206)])
    assert asked == [0, 2500] and sound == "ABCDEF" and stream.trouble == ""


def test_no_network_is_told_apart_from_the_end(program):
    sound, _, stream, asked = _play(program, [_Answer(WHOLE, breaks=2000)])
    assert sound == "AB" and stream.trouble == "offline" and len(asked) == 1 + station_stream.FAILURES


def test_not_an_mp3(program):
    sound, _, stream, _ = _play(program, [_Answer(b"X" * 3000)])
    assert sound == "" and stream.trouble == "format"


def test_file_that_became_shorter_is_heard_to_the_end(program):
    sound, _, stream, asked = _play(program, [station_media.TooFar("416")], start=9000)
    assert sound == "" and stream.trouble == "" and asked == [9000]


def test_length_unknown_ends_with_the_connection(program):
    sound, _, stream, _ = _play(program, [_Answer(WHOLE, length=False)])
    assert sound == "ABCDEF" and stream.trouble == ""


def test_radio_has_no_end(program):
    """Эфир оборвался — подключаемся снова, и всегда к тому, что идёт сейчас."""
    sound, _, stream, asked = _play(program, [_Answer(WHOLE[:2000]), _Answer(WHOLE[3000:5000])], endless=True)
    assert sound == "ABDE" and set(asked) == {0} and stream.trouble == "offline"


def test_closed_stream_lets_the_reader_go(program):
    class _Silent(_Answer):
        def read1(self, size: int = -1) -> bytes:
            data = super().read1(size)
            while not data and not self.closed:
                time.sleep(0.01)
            return data

    stream = _play(program, [_Silent(WHOLE)], endless=True, blocks=2)[2]
    assert stream.read(0.05) is not None  # остальное из файла
    stream.close()
    until = time.time() + 5
    while (block := stream.read(0.05)) != b"" and time.time() < until:
        pass
    assert block == b""
