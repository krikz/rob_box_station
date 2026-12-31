"""Часы, которые не прыгают, и время от интернета."""
import email.utils
import http.server
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_clock as sc  # noqa: E402


def test_steady_does_not_jump(monkeypatch):
    """30.12 интернет перевёл часы на сутки вперёд посреди сказки, и сторож глухоты её оборвал."""
    before = sc.steady()
    assert abs(before - time.time()) < 5
    monkeypatch.setattr(sc.time, "time", lambda: before + 83429)
    assert 0 <= sc.steady() - before < 5


class _Net:
    """Серверы: насколько каждый впереди часов колонки; ``None`` — молчит."""

    def __init__(self, *rounds) -> None:
        self.rounds, self.now, self.put, self.naps, self.log = list(rounds), 1000.0, [], [], []
        self.marks = 0

    def ask(self, host: str):
        ahead = self.rounds[0].get(host)
        return None if ahead is None else self.now + ahead

    def nap(self, seconds: float) -> None:
        self.naps.append(seconds)
        self.rounds.pop(0)

    def run(self) -> list:
        sc.keep_right(self.log.append, self.ask, self.put.append, ("a", "b", "c"), self.nap, lambda: self.now, self.mark)
        return self.put

    def mark(self) -> None:
        self.marks += 1


@pytest.mark.parametrize("rounds, put", [
    ([{}, {}, {"a": 83429, "b": 83430}], [84430]),  # интернет появился с третьего раза
    ([{"a": 5000, "b": 83429, "c": 83430}], [84430]),  # один соврал
    ([{"a": 83429}, {"a": 83429.5}], [84429.5]),  # отвечает один — спросить его дважды
    ([{"a": 0.4, "b": -0.3}], []),  # часы и так верны
])
def test_clock_is_set_by_two_who_agree(rounds, put):
    net = _Net(*rounds)
    assert net.run() == put and len(net.naps) == len(rounds) - 1
    assert net.marks == 1 and len(net.log) == 1 and ("поставила" in net.log[0]) is bool(put)


def test_clock_that_cannot_be_set_is_left_alone():
    net, log = _Net({"a": 100, "b": 100}), []

    def refuse(_moment: float) -> None:
        raise PermissionError

    sc.keep_right(log.append, net.ask, refuse, ("a", "b"), net.nap, lambda: net.now, net.mark)
    assert log == ["⏱ часы не перевелись: PermissionError"] and not net.marks


def test_calendar_is_trusted_only_after_the_net_confirmed_it(tmp_path, monkeypatch):
    """Метка в памяти: программу перезапустили — часы по-прежнему верны, выдернули из розетки — уже нет."""
    monkeypatch.setattr(sc, "MARK", tmp_path / "clock.right")
    assert not sc.right()
    net = _Net({"a": 0.1, "b": 0.2})
    sc.keep_right(net.log.append, net.ask, net.put.append, ("a", "b"), net.nap, lambda: net.now)
    assert sc.right()
    monkeypatch.setattr(sc, "MARK", tmp_path / "нет такой папки" / "clock.right")
    sc._mark()  # некуда — не беда
    assert not sc.right()


def test_a_slow_road_to_the_server_does_not_spoil_the_answer(monkeypatch):
    """30.12 в машине: адрес искали по пять секунд, а ответ приходил за полсекунды."""
    passed, said = [100.0], email.utils.formatdate(5000, usegmt=True)

    class _Link:
        def __init__(self, host: str, timeout: float) -> None:
            pass

        def connect(self) -> None:
            passed[0] += 5.0

        def request(self, *_what) -> None:
            passed[0] += 0.6

        def getresponse(self):
            return types.SimpleNamespace(headers={"Date": said})

        def close(self) -> None:
            pass

    monkeypatch.setattr(sc.http.client, "HTTPConnection", _Link)
    monkeypatch.setattr(sc.time, "monotonic", lambda: passed[0])
    assert sc.told("ya.ru") == pytest.approx(5000 + 0.5 + 0.3)


def test_time_is_read_from_any_answer():
    class _Server(http.server.BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            self.send_response(301)
            self.end_headers()

        def log_message(self, *_args) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert abs(sc.told(f"127.0.0.1:{server.server_port}") - time.time()) < 2
    finally:
        server.shutdown()
        server.server_close()
    assert sc.told(f"127.0.0.1:{server.server_port}") is None
