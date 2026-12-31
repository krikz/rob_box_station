"""Настоящая программа ``tunnel`` — через настоящие Xray, sing-box и Hysteria до настоящего сайта. Собирает её
``tools/tunnel/build.sh``, а серверы и эту проверку запускает ``tools/tunnel/servers/compose.yml``."""

import contextlib
import http.client
import json
import os
import random
import re
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = os.environ.get("TUNNEL_RUN", "")
pytestmark = pytest.mark.skipif(not PROGRAM, reason="нет TUNNEL_RUN — программы, собранной tools/tunnel/build.sh")
LINKS = json.loads((ROOT / "tools/tunnel/servers/links.json").read_text(encoding="utf-8"))
AUTHORITY, SITE = "/keys/ca.pem", "site.test"
NOBODY = re.sub(r"@.*", "@11.213.7.{}:443", LINKS["vless"])
#: Больше, чем влезает в любое окно: и туда, и обратно пойдёт кусками.
LOAD = random.Random(1).randbytes(1_500_000).hex().encode()


class Door:
    """Открытая дверь к сайту."""

    def __init__(self, *links: str) -> None:
        self._program = subprocess.Popen([PROGRAM, f"{SITE}:443", AUTHORITY], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True)
        self.port = self.said()["door"]
        self.choose(*links)

    def __enter__(self) -> "Door":
        return self

    def __exit__(self, *_about) -> None:
        self._program.kill()
        self._program.wait()

    def said(self) -> dict:
        return json.loads(self._program.stdout.readline())

    def choose(self, *links: str) -> None:
        self._program.stdin.write("".join(f"{link}\n" for link in (*links, "")))
        self._program.stdin.flush()
        self.ways = self.said()

    def pass_by(self) -> None:
        self._program.stdin.write("-\n")
        self._program.stdin.flush()

    def ask(self, path: str = "/", body: bytes = b"", newest=ssl.TLSVersion.TLSv1_3, within: float = 30) -> bytes:
        """Страница сайта: через дверь, а шифрует и проверяет его — эта сторона, как и колонка."""
        context = ssl.create_default_context(cafile=AUTHORITY)
        context.maximum_version = newest
        plain = socket.create_connection(("127.0.0.1", self.port), timeout=within)
        with contextlib.closing(http.client.HTTPConnection(SITE)) as talk:
            talk.sock = context.wrap_socket(plain, server_hostname=SITE)
            talk.request("POST", path, body)
            answer = talk.getresponse()
            assert answer.status == 200
            return answer.read()

    def memory(self) -> int:
        """Больше стольких килобайт программа не занимала."""
        status = Path(f"/proc/{self._program.pid}/status").read_text(encoding="utf-8")
        return int(re.search(r"VmHWM:\s+(\d+)", status)[1])

    def leave(self) -> int:
        """Колонка перезапустилась: ввод закрыт — программа уходит сама."""
        self._program.stdin.close()
        return self._program.wait(5)


@pytest.fixture(scope="module", autouse=True)
def servers():
    """Серверы поднимаются пару секунд."""
    until = time.monotonic() + 60
    for host, port in {re.search(r"@([\w-]+):(\d+)", link).groups() for link in LINKS.values() if link[:2] != "hy"}:
        while True:
            try:
                socket.create_connection((host, int(port)), timeout=2).close()
                break
            except OSError:
                assert time.monotonic() < until, f"{host}:{port} не поднялся"
                time.sleep(0.3)


@pytest.mark.parametrize("name", LINKS)
def test_nothing_is_lost_on_the_way(name):
    with Door(LINKS[name]) as door:
        assert door.ways == {"ways": 1, "of": 1} and door.ask() == b"site is here"
        assert door.said()["way"] == 0
        assert door.ask("/echo", LOAD) == LOAD
        assert door.ask("/echo", LOAD, ssl.TLSVersion.TLSv1_2) == LOAD
        assert all(door.ask() == b"site is here" for _ in range(5))
        assert door.memory() < 12_000 and door.leave() == 0


@pytest.mark.parametrize("name, spoil, trouble", [
    ("REALITY", ("sid=0a1b2c3d", "sid=ffff"), "reality"), ("REALITY, Vision", ("pbk=eAq6", "pbk=eAq7"), "reality"),
    ("Naive", ("p%40ss", "pass"), "password"), ("Hysteria2", ("secret", "guess"), "password"),
    ("vless, TLS", ("sni=proxy.test", "sni=other.test"), "tls"), ("vless, WebSocket", ("%2Fway", "%2Fno"), "web"),
    ("vless", ("b831", "b832"), "nowhere"), ("vless", ("xray:8001", "11.213.7.200:443"), "silent"),
    ("vless", ("xray:8001", "nobody.test:443"), "silent"), ("vless", ("8001", "8001?type=grpc"), "kind"),
    ("vless", ("b831381d", "b83"), "link")])
def test_why_it_does_not_lead_is_told_in_a_word(name, spoil, trouble):
    assert spoil[0] in LINKS[name]
    with Door(LINKS[name].replace(*spoil)) as door:
        with pytest.raises(OSError):
            door.ask()
        assert door.said()["trouble"] == trouble


def test_dead_servers_are_passed_by(name="REALITY, Vision"):
    """Двое молчат, третий не узнаёт, четвёртый живой. Второй раз — сразу через него."""
    dead = [NOBODY.format(200), NOBODY.format(201), LINKS["Naive"].replace("p%40ss", "pass")]
    with Door(*dead, LINKS[name], LINKS["Hysteria2"]) as door:
        begun = time.monotonic()
        assert door.ask() == b"site is here" and door.said()["way"] == 3
        assert time.monotonic() - begun < 5
        begun = time.monotonic()
        assert door.ask() == b"site is here" and time.monotonic() - begun < 1
        door.choose("ss://чужая", LINKS["Hysteria2"])  # пришла новая подписка: дверь та же, серверы новые
        assert door.ways == {"ways": 1, "of": 2} and door.ask() == b"site is here" and door.said()["way"] == 1


class _Between:
    """Кто-то на дороге к серверу: пропускает столько байт, а дальше соединение стоит. ``came`` — сколько к нему
    приходило."""

    def __init__(self, server: str, lets: int) -> None:
        self._server, self._lets, self.came = server.split(":"), lets, 0
        self._ear = socket.create_server(("127.0.0.1", 0))
        self.place = "127.0.0.1:{}".format(self._ear.getsockname()[1])
        threading.Thread(target=self._meet, daemon=True).start()

    def _meet(self) -> None:
        while True:
            here = self._ear.accept()[0]
            self.came += 1
            there = socket.create_connection(self._server)
            for one, other in ((here, there), (there, here)):
                threading.Thread(target=self._carry, args=(one, other), daemon=True).start()

    def _carry(self, one: socket.socket, other: socket.socket) -> None:
        left = self._lets
        while left > 0 and (piece := one.recv(min(left, 4096))):
            other.sendall(piece)
            left -= len(piece)
        time.sleep(60)  # не закрывает: просто молчит


def _through(name: str, place: str) -> str:
    return re.sub(r"@[\w-]+:\d+", f"@{place}", LINKS[name])


def test_a_server_that_freezes_is_passed_by():
    """Впускает, и рукопожатие проходит, а на пятнадцатом килобайте всё стоит. Так и соревнования он выигрывает."""
    between = _Between("xray:8007", 15_000)
    with Door(_through("REALITY", between.place), LINKS["Naive"]) as door:
        assert door.ask() == b"site is here" and door.said()["way"] == 0
        for _ in range(2):
            with pytest.raises(TimeoutError):
                door.ask("/echo", LOAD, within=2)
        door.pass_by()
        assert door.ask("/echo", LOAD) == LOAD and door.said()["way"] == 1 and between.came == 3


def test_nobody_waits_and_the_race_is_over():
    """Спросивший ушёл — серверы больше не будим: без интернета он приходит каждые четверть минуты."""
    silent = _Between("xray:8001", 0)
    links = [_through("vless", silent.place).replace("b831381d", f"b831{number:04x}") for number in range(20)]
    with Door(*links) as door:
        with pytest.raises(TimeoutError):
            door.ask(within=2)
        came = silent.came
        time.sleep(4)
        assert came == 2 == silent.came


def test_what_set_off_by_the_old_list_says_nothing_about_the_new():
    silent = _Between("xray:8001", 0)
    with Door(_through("vless", silent.place), LINKS["REALITY"]) as door:
        asked = threading.Thread(target=door.ask)
        asked.start()
        time.sleep(0.5)
        door.choose(LINKS["Naive"])
        asked.join()
        assert door.ways == {"ways": 1, "of": 1} and door.ask() == b"site is here"
        assert door.said()["way"] == 0 and door.leave() == 0


def test_every_server_is_dead():
    with Door(NOBODY.format(200), LINKS["Naive"].replace("p%40ss", "pass")) as door:
        with pytest.raises(OSError):
            door.ask()
        assert door.said()["trouble"] in ("silent", "password")
        door.choose()
        assert door.ways == {"ways": 0, "of": 0} and door.said()["trouble"] == "link"
