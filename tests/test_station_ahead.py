"""Запас: что скачано, пока была сеть, звучит без неё, а памяти колонке хватает."""
import io
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_ahead as ahead  # noqa: E402
import station_media as media  # noqa: E402

FILE = bytes(range(256)) * 4400  # мегабайт с небольшим, и по байту видно место
PLENTY = 200 << 20


class _Answer(io.BytesIO):
    def __init__(self, body: bytes, status: int, length: int) -> None:
        super().__init__(body)
        self.status, self.headers = status, {"Content-Length": str(length)} if length else {}

    def read1(self, size: int = -1) -> bytes:
        return super().read(size)


class _Net:
    """Сеть и сервер: ``down`` — связи нет, ``until`` — на каком байте она рвётся, ``ranges`` — отдаёт ли с середины."""

    def __init__(self, files: dict) -> None:
        self.files, self.down, self.until, self.ranges, self.asked = files, False, 10**9, True, []

    def fetch(self, url: str, start: int = 0, **_given) -> _Answer:
        self.asked.append((url, start))
        if self.down:
            raise media.Offline("нет сети")
        if url not in self.files:
            raise media.Gone(f"404 {url}")
        whole = self.files[url]
        if start > len(whole):
            raise media.TooFar("416")
        if start >= self.until:
            raise media.Offline("нет сети")
        begin = start if self.ranges else 0
        body = whole[begin:min(len(whole), max(begin, self.until))]
        return _Answer(body, 206 if begin else 200, len(whole) - begin)


@pytest.fixture(autouse=True)
def _in_a_hurry(monkeypatch):
    monkeypatch.setattr(ahead, "RETRY_S", 0.01)
    monkeypatch.setattr(ahead, "BREATH_S", 0.0)


def _until(happened, seconds: float = 5.0) -> bool:
    ends = time.monotonic() + seconds
    while not happened() and time.monotonic() < ends:
        time.sleep(0.002)
    return bool(happened())


def _all_of(load: ahead.Load) -> bytes:
    out, ends = b"", time.monotonic() + 10
    while (data := load.take(50_000, 0.05)) != b"" and time.monotonic() < ends:
        out += data or b""
    return out


def test_stock_gives_back_what_it_took_and_the_memory_too():
    stock, sent = ahead.Stock(), FILE[:700_000]
    for at in range(0, len(sent), 16_384):
        stock.put(sent[at:at + 16_384])
    assert stock.held == len(sent) and len(stock._pieces) == 3
    first = stock.take(100_000, 0)
    assert first == sent[:100_000] and stock.held == len(sent) - 100_000
    taken = first
    while stock.held:
        taken += stock.take(1 << 16, 0)
    assert taken == sent and not stock._pieces
    assert stock.take(1, 0) is None
    stock.end()
    assert stock.take(1, 0) == b""


def test_closed_stock_lets_everybody_go():
    stock, got = ahead.Stock(), []
    waiter = threading.Thread(target=lambda: got.append(stock.take(10, 30)))
    waiter.start()
    time.sleep(0.02)
    stock.close()
    waiter.join(5)
    assert got == [b""] and not waiter.is_alive()
    stock.put(b"later")
    assert not stock.held


@pytest.mark.parametrize("start", [0, 300_001])
@pytest.mark.parametrize("ranges", [True, False])
def test_file_comes_whole_though_the_net_breaks(start, ranges):
    net = _Net({"a": FILE})
    net.ranges, net.until = ranges, 500_000
    load = ahead.Load("a", start, lambda line: None, net.fetch)
    assert _until(lambda: load.lost) and load.held == 500_000 - start and not load.whole
    assert load.take(10, 0) == FILE[start:start + 10] and not load.dry
    net.until = 10**9
    assert _all_of(load) == FILE[start + 10:] and load.whole and not load.lost
    assert load.size == len(FILE) and load.trouble == ""


def test_in_a_dead_zone_what_is_loaded_is_heard_and_then_it_is_dry():
    net, told = _Net({"a": FILE}), []
    net.until = 200_000
    load = ahead.Load("a", 0, told.append, net.fetch)
    assert _until(lambda: load.lost)
    heard = b""
    while data := load.take(70_000, 0.01):
        heard += data
    assert heard == FILE[:200_000] and load.dry
    tries = len(net.asked)
    assert _until(lambda: len(net.asked) > tries + 5)  # пробует и дальше
    assert len(told) == 2, "а в журнале — обрыв и сколько впрок, не по строке на попытку"
    net.until = 10**9
    assert _until(lambda: not load.dry) and "сеть вернулась" in told[-1]
    load.close()


def test_server_that_gave_nothing_is_not_asked_twice_to_be_sure():
    """Не пришло ни байта — ждать нечего: пусть включат другую передачу."""
    net, told = _Net({"a": FILE}), []
    net.down = True
    load = ahead.Load("a", 0, told.append, net.fetch)
    assert _until(lambda: load.dry) and _until(lambda: len(told) == 2) and "сети нет" in told[1]
    load.close()


def test_removed_file_and_a_file_that_became_shorter():
    net = _Net({"a": FILE})
    gone = ahead.Load("b", 0, lambda line: None, net.fetch)
    assert _all_of(gone) == b"" and gone.trouble == "gone" and len(net.asked) == 1
    short = ahead.Load("a", len(FILE) + 1, lambda line: None, net.fetch)
    assert _all_of(short) == b"" and short.past and not short.trouble


class _Kitchen:
    """Кладовая с подставной сетью и памятью."""

    def __init__(self, monkeypatch, free: int = PLENTY, **files) -> None:
        self.net, self.free, self.now = _Net(files), free, 0.0
        monkeypatch.setattr(ahead, "MOST", 2 << 20)
        self.larder = ahead.Larder(lambda line: None, self.net.fetch, lambda: self.free, self._clock)

    def _clock(self) -> float:
        self.now += 2.0  # память спрашиваем каждый раз
        return self.now

    @property
    def urls(self) -> list:
        return list(self.larder._loads)


FOLLOWING = [("b", 0), ("c", 0), ("d", 0)]


def test_next_ones_are_loaded_one_after_another_while_there_is_room(monkeypatch):
    """Места — на неполных два файла: второй докачается, когда дослушают первый, и только за ним — третий."""
    kitchen = _Kitchen(monkeypatch, a=FILE, b=FILE, c=FILE, d=FILE)
    first = kitchen.larder.open("a", 0)
    assert _until(lambda: first.whole)
    kitchen.larder.provide(FOLLOWING)
    assert kitchen.urls == ["a", "b"]
    second = kitchen.larder._loads["b"]
    assert _until(lambda: second.held >= (2 << 20) - len(FILE))
    kitchen.larder.provide(FOLLOWING)
    assert kitchen.urls == ["a", "b"] and not second.whole
    assert _all_of(first) == FILE and _until(lambda: second.whole)
    kitchen.larder.provide(FOLLOWING)
    assert kitchen.urls == ["a", "b", "c"]
    assert kitchen.larder.open("b", 0) is second and kitchen.urls == ["b", "c"] and first._stock.closed
    kitchen.net.down = True
    assert _all_of(second) == FILE  # сети нет, а следующий выпуск — вот он
    kitchen.larder.clear()
    assert not kitchen.urls


def test_record_is_counted_from_its_first_byte_though_it_is_not_in_the_list_yet(monkeypatch):
    """Поток записи стартует раньше, чем она попала в список: до того не качает, иначе памяти уйдёт больше отпущенной."""
    kitchen = _Kitchen(monkeypatch, a=FILE, b=FILE)
    first = kitchen.larder.open("a", 0)
    assert _until(lambda: first.whole)
    begin = kitchen.larder._load

    def begin_slowly(url, at):
        load = begin(url, at)
        time.sleep(0.2)
        return load

    monkeypatch.setattr(kitchen.larder, "_load", begin_slowly)
    kitchen.larder.provide(FOLLOWING)
    second = kitchen.larder._loads["b"]
    assert _until(lambda: second.held >= (2 << 20) - len(FILE)) and not second.whole
    kitchen.larder.clear()


def test_removed_episode_does_not_stop_the_rest(monkeypatch):
    kitchen = _Kitchen(monkeypatch, a=FILE[:1000], c=FILE[:1000])
    first = kitchen.larder.open("a", 0)
    assert _until(lambda: first.whole)
    kitchen.larder.provide(FOLLOWING)
    assert _until(lambda: kitchen.larder._loads["b"].trouble == "gone")
    kitchen.larder.provide(FOLLOWING)
    assert kitchen.urls == ["a", "b", "c"]


def test_memory_belongs_to_the_station(monkeypatch):
    """Памяти мало — звучащему всё равно полмегабайта, как и раньше, а следующих нет."""
    kitchen = _Kitchen(monkeypatch, free=1 << 20, a=FILE, b=FILE)
    first = kitchen.larder.open("a", 0)
    assert _until(lambda: first.held >= ahead.LEAST)
    time.sleep(0.05)
    assert first.held <= ahead.LEAST + 16_384 and not first.whole
    kitchen.free = PLENTY
    assert _until(lambda: first.whole)
    kitchen.free = 1 << 20
    kitchen.larder.provide(FOLLOWING)
    assert kitchen.urls == ["a"]


def test_same_file_from_another_place_is_loaded_anew(monkeypatch):
    kitchen = _Kitchen(monkeypatch, a=FILE)
    first = kitchen.larder.open("a", 0)
    first.take(10, 1)
    again = kitchen.larder.open("a", 0)
    assert again is not first and first._stock.closed  # начало уже отдано
    assert kitchen.larder.open("a", 500).start == 500 and len(kitchen.urls) == 1


def test_free_memory_is_a_number_of_bytes():
    free = ahead.free_memory()
    assert free > 1 << 20 if sys.platform == "linux" else free == 0
