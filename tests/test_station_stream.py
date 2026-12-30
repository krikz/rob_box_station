"""Поток: сеть рвётся, сервер не умеет с середины, звук кончается — а слово не теряется и не повторяется. Радио —
прямой поток, список ссылок или куски HLS, и названия песен внутри."""
import io
import os
import random
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_ahead  # noqa: E402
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
    monkeypatch.setattr(station_ahead, "RETRY_S", 0.01)
    monkeypatch.setattr(station_stream, "time", type("T", (), {
        "sleep": staticmethod(lambda seconds: None), "monotonic": staticmethod(time.monotonic)}))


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
    """Сети нет, а запись не кончилась: звук замер. Появилась сеть — пошёл с того же байта."""
    answers = [_Answer(WHOLE, breaks=2000)]
    sound, _, stream, _ = _play(program, answers, blocks=2)
    until = time.time() + 5
    while not stream.dry and time.time() < until:
        time.sleep(0.01)
    assert sound == "AB" and stream.read(0.05) is None and stream.dry and not stream.trouble
    answers.append(lambda start: _Answer(WHOLE[start:], 206))
    while (block := stream.read()) != b"" and time.time() < until:
        sound += chr(block[8]) if block else ""
    assert sound == "ABCDEF" and stream.whole and not stream.dry


def test_removed_file_is_not_a_lost_net(program):
    """Файла больше нет — это ясно с первого раза. А у радио отказ бывает и от перегрузки: пробуем ещё."""
    gone = [station_media.Gone("404") for _ in range(9)]
    sound, _, stream, asked = _play(program, gone)
    assert sound == "" and stream.trouble == "gone" and len(asked) == 1
    _, _, stream, asked = _play(program, gone, endless=True)
    assert stream.trouble == "offline" and len(asked) == station_stream.FAILURES


def test_barred_station_is_not_asked_again(program):
    """30.12 на медленной связи пять станций, закрытых для нас, спросили по четыре раза."""
    _, _, stream, asked = _play(program, [station_media.Barred("451") for _ in range(9)], endless=True)
    assert stream.trouble == "offline" and len(asked) == 1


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


def test_air_that_is_cut_again_and_again_is_silent(program, monkeypatch):
    """27.12: провайдер пропускал первые килобайты зарубежной станции. Колонка подключалась снова и снова: две секунды
    звука, пятнадцать тишины — без конца."""
    cut = [_Answer(WHOLE, breaks=2000) for _ in range(5)]
    sound, _, stream, asked = _play(program, cut, endless=True)
    assert sound == "AB" * station_stream.CUT and stream.trouble == "offline" and len(asked) == station_stream.CUT
    monkeypatch.setattr(station_stream, "GULP", 1999)  # пришло много — обрыв как обрыв: подключиться снова
    sound, _, stream, asked = _play(program, [_Answer(WHOLE, breaks=2000) for _ in range(5)], endless=True)
    assert sound == "AB" * 5 and len(asked) == 5 + station_stream.FAILURES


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


# ------------------------------------------------------------------ радио


def _air(program, pages, blocks: int = 99) -> tuple:
    """Радио по адресу ``http://x.ru/air``: ``pages`` — адрес → ответы по порядку. Что звучало, поток и куда ходил."""
    asked: list = []

    def fetch(url, start=0, **given):
        asked.append(url)
        answer = pages.get(url) and pages[url].pop(0)
        if not answer:
            raise station_media.Offline(url)
        answer.url = url
        return answer

    stream = station_stream.Stream(program, "http://x.ru/air", 0, True, lambda line: None, fetch=fetch)
    sound, until = "", time.time() + 20
    while len(sound) < blocks and time.time() < until:
        block = stream.read()
        if block == b"":
            break
        sound += chr(block[8]) if block else ""
    return sound, stream, asked


def _icy(sound: bytes, step: int, *titles: bytes) -> bytes:
    """Поток, как его отдаёт Icecast: после каждых ``step`` байт — длина и строка с названием, а не менялось — ноль."""
    out = b""
    for number in range(0, len(sound), step):
        text = titles[number // step] if number // step < len(titles) else b""
        text += b"\0" * (-len(text) % 16)
        out += sound[number:number + step] + (bytes([len(text) // 16]) + text if len(sound) >= number + step else b"")
    return out


def test_titles_of_songs_are_taken_out_of_the_sound():
    chance, heard = random.Random(1), []
    sound = bytes(chance.randrange(256) for _ in range(5000))
    air = _icy(sound, 700, "StreamTitle='Кино - Группа крови';StreamUrl='';".encode(), b"",
               "StreamTitle='Сплин -  Орбит';".encode("cp1251"), b"StreamTitle='Don't stop';", b"StreamTitle='';")
    for size in (1, 7, 699, 701, 9000):
        titles, heard, out = station_stream.Titles(700, lambda title: heard.append(title)), [], b""
        for at in range(0, len(air), size):
            out += titles.sound(air[at:at + size])
        assert out == sound and heard == ["Кино - Группа крови", "Сплин - Орбит", "Don't stop", ""], size


def test_what_is_on_the_air(program):
    answer = _Answer(_icy(WHOLE, 2000, "StreamTitle='Кино - Группа крови';".encode()), length=False)
    answer.headers["icy-metaint"] = "2000"
    sound, stream, _ = _air(program, {"http://x.ru/air": [answer]})
    assert sound == "ABCDEF" and stream.title == "Кино - Группа крови"


@pytest.mark.parametrize("text, link", [
    ("[playlist]\nNumberOfEntries=2\nFile1=http://y.ru:80/live\nTitle1=Y\nFile2=http://z.ru/", "http://y.ru:80/live"),
    ("#EXTM3U\r\n#EXTINF:-1,Y\r\nhttps://y.ru/live?a=1\r\n", "https://y.ru/live?a=1"),
    ("\ufeff#EXTM3U\n/live", "http://x.ru/live"), ("http://y.ru/live\n", "http://y.ru/live")])
def test_list_of_links_leads_to_the_stream(program, text, link):
    sound, stream, asked = _air(program, {"http://x.ru/air": [_Answer(text.encode())], link: [_Answer(WHOLE)]})
    assert sound == "ABCDEF" and asked[:2] == ["http://x.ru/air", link]


def test_after_a_break_the_station_itself_is_asked_again(program):
    """Адреса внутри списков живут недолго: по старому станция уже не ответит."""
    lists = [_Answer(f"http://y.ru/{number}\n".encode()) for number in (1, 2)]
    sound, _, asked = _air(program, {
        "http://x.ru/air": lists, "http://y.ru/1": [_Answer(WHOLE[:2000])], "http://y.ru/2": [_Answer(WHOLE[4000:])]})
    assert sound == "ABEF" and asked[:4] == ["http://x.ru/air", "http://y.ru/1", "http://x.ru/air", "http://y.ru/2"]


def test_air_in_parts(program):
    parts = "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXT-X-MEDIA-SEQUENCE:{}\n#EXTINF:1,\n{}\n#EXTINF:1,\n{}\n"
    pages = {"http://x.ru/air": [_Answer(b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=96000\nlow/list.m3u8\n")],
             "http://x.ru/low/list.m3u8": [_Answer(parts.format(5, "5.ts", "6.ts").encode()),
                                           _Answer(parts.format(6, "6.ts", "7.ts").encode() + b"#EXT-X-ENDLIST")],
             **{f"http://x.ru/low/{number}.ts": [_Answer(WHOLE[at * 1000:at * 1000 + 2000])]
                for number, at in ((5, 0), (6, 2), (7, 4))}}
    sound, stream, _ = _air(program, pages)
    assert sound == "ABCDEF" and stream.trouble == ""


@pytest.mark.parametrize("text", [
    "#EXTM3U\n", "http://x.ru/air\n",
    "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n#EXT-X-KEY:METHOD=AES-128,URI=\"k\"\n#EXTINF:1,\n1.ts\n"])
def test_list_that_leads_nowhere_is_not_for_us(program, text):
    sound, stream, asked = _air(program, {"http://x.ru/air": [_Answer(text.encode()) for _ in range(9)]})
    assert sound == "" and stream.trouble == "format" and len(asked) <= station_stream.LISTS


def test_station_that_says_nothing_is_not_waited_for(program, monkeypatch):
    class _Mute(_Answer):
        def read1(self, size: int = -1) -> bytes:
            time.sleep(0.05)
            return b"A"  # тишина: байты идут, а звука из них нет

    monkeypatch.setattr(station_stream, "SILENT_S", 0.5)
    began = time.monotonic()
    sound, stream, _ = _air(program, {"http://x.ru/air": [_Mute(b"")]})
    assert sound == "" and stream.trouble == "offline" and time.monotonic() - began < 10


def test_station_that_has_sounded_may_fall_silent_for_a_while(program, monkeypatch):
    class _Pause(_Answer):
        def read1(self, size: int = -1) -> bytes:
            if self.tell() == 1000:
                time.sleep(1.0)
            return super().read(1000)

    monkeypatch.setattr(station_stream, "SILENT_S", 0.5)
    assert _air(program, {"http://x.ru/air": [_Pause(WHOLE)]})[0] == "ABCDEF"
