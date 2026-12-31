"""Дорога до Telegram через сервер по ссылке или подписке: что вписали, каким сервером ходим и что остаётся тайной."""

import base64
import contextlib
import itertools
import json
import queue
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_net  # noqa: E402
import station_tunnel as tn  # noqa: E402
from station_tunnel import Tunnel, Ways  # noqa: E402

VLESS, NAIVE = "vless://AAid@one.example:443?type=ws&path=%2Fway#Первый, быстрый", "naive+https://me:AAkey@two.example"
HYSTERIA, LIST = "hy2://AAkey@three.example:8443/?obfs=salamander#%D0%A2%D1%80%D0%B5%D1%82%D0%B8%D0%B9", (
    "https://host.example/sub/AAkey")


# ------------------------------------------------------------------ что вписали


@pytest.mark.parametrize("written, found", [
    ("", Ways()), (" https://10.1.1.9:8443/ ", Ways(doors=("10.1.1.9:8443",))),
    ("a.example, b.example:8443", Ways(doors=("a.example", "b.example:8443"))),
    ("10.1.1.9:8443 10.1.1.9:8443", Ways(doors=("10.1.1.9:8443",))),
    ("проход дома", None), ("1.1.1.1 2.2.2.2 3.3.3.3 4.4.4.4 5.5.5.5", None),
    (f"{VLESS}\r\n{NAIVE}\r\n{HYSTERIA}\r\n", Ways(links=(VLESS, NAIVE, HYSTERIA))),
    (f"10.1.1.9:8443, {LIST}, {VLESS}", Ways(("10.1.1.9:8443",), (VLESS,), (LIST,))),
    (f"{LIST} 10.1.1.9:8443 {NAIVE} b.example", Ways(("10.1.1.9:8443", "b.example"), (NAIVE,), (LIST,))),
    ("https://host.example/?token=AAkey", Ways(lists=("https://host.example/?token=AAkey",))),
    ("HTTPS://Host.example/Key", Ways(lists=("HTTPS://Host.example/Key",))),
    ("trojan://AAkey@host.example", None), (" ".join(f"{LIST}{number}" for number in range(5)), None)])
def test_ways_as_people_write_them(written, found):
    assert tn.ways(written) == found
    assert not found or tn.ways(str(found)) == found


def test_what_is_shown_has_no_keys_and_is_known_again():
    given = Ways(("10.1.1.9:8443",), (VLESS, NAIVE, HYSTERIA), (LIST,))
    shown = given.shown()
    assert "AA" not in shown and shown.splitlines() == [
        "vless://…@one.example:443#Первый, быстрый", "naive+https://…@two.example",
        "hy2://…@three.example:8443#" + HYSTERIA.partition("#")[2], "https://host.example/…", "10.1.1.9:8443"]
    assert tn.ways(shown, given) == given
    assert tn.ways(shown) is None  # чужого без пароля не угадать


@pytest.mark.parametrize("words, found", [
    (LIST, Ways(lists=(LIST,))), (f"вот тебе: {LIST}", Ways(lists=(LIST,))),
    ("Вот моя подписка: https://host.example/key", Ways(lists=("https://host.example/key",))),
    ("подписка https://host.example/key", Ways(lists=("https://host.example/key",))),
    ("https://sub.host.example/key", Ways(lists=("https://sub.host.example/key",))),
    (f"держи {NAIVE} и {VLESS}", Ways(links=(NAIVE, VLESS))),
    ("https://example.com/news", None), ("включи https://example.com/substack", None), ("погаси лампу", None),
    ("глянь подписку https://example.com/@channel", None), ("есть подписка, https://example.com/a", None),
    ("подписка на журнал", None), ("", None)])
def test_what_is_thrown_to_the_bot(words, found):
    assert tn.thrown(words) == found


@pytest.mark.parametrize("pack", [
    lambda text: text, lambda text: base64.b64encode(text.encode()).decode(),
    lambda text: base64.urlsafe_b64encode(text.encode()).decode().rstrip("="),
    lambda text: base64.encodebytes(text.encode()).decode()])
def test_a_subscription_is_read_however_it_is_packed(pack):
    assert tn.listed(pack(f"{VLESS}\n\n{HYSTERIA}\r\nss://AAkey@four.example\n")) == [
        VLESS, HYSTERIA, "ss://AAkey@four.example"]


@pytest.mark.parametrize("body", ["", "<html>вход</html>", "привет", "proxies:\n- {name: a}", "abc"])
def test_what_is_not_a_subscription_has_no_links(body):
    assert tn.listed(body) == []


# ------------------------------------------------------------------ программа


class _Said:
    """Что говорит программа: читается, как труба."""

    def __init__(self) -> None:
        self._lines: queue.Queue = queue.Queue()
        self.put = self._lines.put

    def readline(self) -> bytes:
        return self._lines.get()

    def __iter__(self):
        return iter(self.readline, b"")

    def __enter__(self):
        return self

    def __exit__(self, *_about) -> None:
        pass


class _Program:
    """Программа ``tunnel`` на столе. ``given`` — списки ссылок, которые ей дали, ``passed`` — сколько раз просили
    другой сервер."""

    ports = itertools.count(41001)

    def __init__(self, command: list, **_pipes) -> None:
        self.command, self.given, self.over, self.port, self.passed = command, [], None, next(self.ports), 0
        self.stdin = types.SimpleNamespace(write=self._take, flush=lambda: None, close=self.die)
        self.stdout = _Said()
        self.say(door=self.port)

    def _take(self, raw: bytes) -> None:
        if raw == b"-\n":
            self.passed += 1
            return
        *links, last = raw.decode().removesuffix("\n").split("\n")
        assert last == ""  # список кончается пустой строкой
        self.given.append(links)
        self.say(ways=len(links), of=len(links))

    def say(self, **what) -> None:
        self.stdout.put(json.dumps(what).encode() + b"\n")

    def die(self) -> None:
        self.over = 0
        self.stdout.put(b"")

    def poll(self):
        return self.over

    def wait(self, _seconds: float):
        return self.over


class _Box:
    """Колонка: ``shelf`` — что лежит в интернете и открывается прямо, ``behind`` — что только через дверь,
    ``programs`` — что она запускала."""

    def __init__(self, base: Path) -> None:
        self.base, self.lines, self.now, self.programs = base, [], 0.0, []
        self.shelf, self.behind, self.asked = {LIST: f"{VLESS}\n{HYSTERIA}"}, {}, []
        (base / "assets/tunnel").mkdir(parents=True)
        (base / tn.PROGRAM).write_bytes(b"")

    def start(self, command: list, **pipes) -> _Program:
        self.programs.append(_Program(command, **pipes))
        return self.programs[-1]

    def fetch(self, url: str, door: str = "") -> str:
        self.asked.append((url, door))
        body = (self.behind if door else self.shelf).get(url)
        if body is None:
            raise OSError("ConnectTimeout")
        return body

    def tunnel(self, *links: str, lists: tuple = (), known=None) -> Tunnel:
        made = Tunnel(self.base, self.lines.append, Ways(links=links, lists=lists), known, start=self.start,
                      fetch=self.fetch, clock=lambda: self.now)
        made.saved = []
        made.learned = lambda: made.saved.append(made.lists)
        return made


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=lambda: "cacert.pem"))
    monkeypatch.setattr(tn.shutil, "which", lambda name: f"/bin/{name}")
    made = _Box(tmp_path)
    yield made
    for program in made.programs:
        program.die()


def _till(done) -> None:
    until = time.monotonic() + 10
    while not done():
        assert time.monotonic() < until
        time.sleep(0.005)


def test_a_door_is_opened_once_and_links_are_not_seen_by_others(box):
    tunnel = box.tunnel(VLESS, NAIVE)
    assert str(tunnel) == "туннель" and box.programs == []  # откроется, когда спросят
    door = tunnel.door()
    (program,) = box.programs
    assert door == tunnel.door() == f"127.0.0.1:{program.port}" and len(box.programs) == 1
    assert program.command == ["nice", "-n", "10", str(box.base / tn.PROGRAM), "api.telegram.org:443", "cacert.pem"]
    assert program.given == [[VLESS, NAIVE]]
    tunnel.close()
    assert program.over == 0


def test_it_says_which_server_leads_and_why_none(box):
    """Имя сервера — на страницу, а в журнал — только номер: журнал уходит с жалобой в открытый GitHub."""
    tunnel = box.tunnel(NAIVE, HYSTERIA)
    tunnel.door()
    (program,) = box.programs
    program.say(open=340, way=1)
    _till(lambda: tunnel.server)
    assert str(tunnel) == "сервер «Третий»" and box.lines == ["✈ туннель: сервер 2 из 2, за 0.3 с"]
    program.say(trouble="nowhere", detail="HTTP 503")
    program.say(trouble="nowhere", detail="HTTP 502")
    _till(lambda: tunnel.trouble)
    program.say(open=90, way=0)
    _till(lambda: tunnel.server)
    assert str(tunnel) == "сервер «two.example»" and tunnel.trouble == ""
    assert box.lines[1:] == ["✈ туннель: сервер впускает, но до Telegram не доводит «HTTP 503»",
                             "✈ туннель: сервер 1 из 2, за 0.1 с"]


def test_what_the_program_says_is_heard_to_the_end(box):
    """Непонятная строка — не повод оглохнуть: программу, которую никто не слушает, рано или поздно заклинит."""
    tunnel = box.tunnel(NAIVE)
    tunnel.door()
    (program,) = box.programs
    program.stdout.put(b'{"trouble": "web", "detail": "\x01"}\n')
    program.say(open=90, way=7)
    program.say(trouble="web")
    program.say(open=90, way=0)
    _till(lambda: tunnel.server == "two.example")
    assert [line for line in box.lines if "не понял" in line] == [
        f"✈ туннель: не понял программу: {kind}" for kind in ("JSONDecodeError", "IndexError", "KeyError")]


def test_another_server_is_asked_for(box):
    tunnel = box.tunnel(VLESS, NAIVE)
    tunnel.pass_by()  # ещё не открывался — и просить некого
    tunnel.door()
    tunnel.pass_by()
    assert box.programs[0].passed == 1


def test_a_program_that_opens_no_door_is_not_waited_for(box, monkeypatch):
    monkeypatch.setattr(tn, "OPEN_S", 0.05)
    monkeypatch.setattr(_Program, "say", lambda self, **_what: None)  # запустилась и молчит
    tunnel = box.tunnel(VLESS)
    assert tunnel.door() == "" and tunnel.trouble == "программа туннеля не запускается"
    assert box.programs[0].over == 0  # и не осталась висеть


def test_a_program_that_died_is_started_again(box):
    tunnel = box.tunnel(VLESS)
    door = tunnel.door()
    box.programs[0].die()
    assert tunnel.door() != door and [program.given for program in box.programs] == [[[VLESS]]] * 2
    box.programs[1].say(open=90, way=0)
    _till(lambda: tunnel.server == "Первый, быстрый")


def test_no_program_no_door(box):
    (box.base / tn.PROGRAM).unlink()
    tunnel = box.tunnel(VLESS)
    assert tunnel.door() == tunnel.door() == "" and tunnel.trouble == "программа туннеля не запускается"
    assert len(box.lines) == 1  # раз на беду


def test_without_the_internet_nobody_knocks(box, monkeypatch):
    monkeypatch.setattr(station_net.PACE, "lost", True)
    assert box.tunnel(VLESS, lists=(LIST,)).door() == "" and box.programs == box.asked == []


# ------------------------------------------------------------------ подписка


def test_a_subscription_is_read_once_a_day(box):
    tunnel = box.tunnel(NAIVE, lists=(LIST,))
    assert tunnel.links == [NAIVE]
    tunnel.door()
    _till(lambda: tunnel.saved)
    (program,) = box.programs
    _till(lambda: program.given[-1] == [NAIVE, VLESS, HYSTERIA])
    box.shelf[LIST] = f"{VLESS}\nhy2://AAkey@new.example"
    box.now = tn.FRESH_S - 1
    tunnel.door()
    assert box.asked == [(LIST, "")]
    box.now = tn.FRESH_S + 1
    tunnel.door()
    _till(lambda: program.given[-1] == [NAIVE, VLESS, "hy2://AAkey@new.example"])
    assert tunnel.door() == f"127.0.0.1:{program.port}" and len(box.programs) == 1  # дверь та же
    _till(lambda: len(tunnel.saved) == 2)
    box.now *= 2
    tunnel.door()
    _till(lambda: len(box.asked) == 3)
    assert len(tunnel.saved) == 2 and not any("AA" in line or "example" in line for line in box.lines)


def test_a_list_known_before_is_enough_to_go(box):
    box.shelf.clear()
    tunnel = box.tunnel(lists=(LIST,), known={LIST: [HYSTERIA], "https://old.example/sub/AAkey": [VLESS]})
    assert tunnel.door() and box.programs[0].given == [[HYSTERIA]] and tunnel.lists == {LIST: [HYSTERIA]}
    _till(lambda: box.lines)
    assert box.lines == ["✈ подписка не открылась: ConnectTimeout"] and tunnel.links == [HYSTERIA]


def test_when_all_servers_are_dead_a_new_list_is_asked_for(box):
    tunnel = box.tunnel(lists=(LIST,), known={LIST: [HYSTERIA]})
    tunnel.door()
    _till(lambda: tunnel.saved)
    box.programs[0].say(trouble="silent", detail="no answer to connect")
    _till(lambda: tunnel.trouble)
    box.now = tn.AGAIN_S - 1
    tunnel.door()
    assert len(box.asked) == 1
    box.now = tn.AGAIN_S + 1
    tunnel.door()
    _till(lambda: len(box.asked) == 2)


def test_a_subscription_closed_from_here_is_read_through_the_tunnel(box):
    """Адреса подписок закрывают раньше, чем серверы."""
    box.shelf, box.behind = {}, {LIST: f"{HYSTERIA}\n{NAIVE}"}
    tunnel = box.tunnel(lists=(LIST,), known={LIST: [VLESS]})
    tunnel.door()
    _till(lambda: box.lines)
    box.programs[0].say(open=90, way=0)
    _till(lambda: tunnel.server)
    box.now = tn.FRESH_S + 1
    tunnel.door()
    _till(lambda: tunnel.saved)
    first, second = box.programs
    assert second.command[-2:] == ["host.example:443", "cacert.pem"] and second.given == [[VLESS]] and second.over == 0
    assert box.asked[-1] == (LIST, f"127.0.0.1:{second.port}") and first.given[-1] == [HYSTERIA, NAIVE]


@pytest.mark.parametrize("body, trouble", [
    ("ss://AAkey@four.example\ntrojan://AAkey@five.example", "таких серверов, как в подписке, я не умею: ss, trojan"),
    ("<html>вход</html>", "по адресу подписки лежит что-то другое"), (None, "подписка не открылась")])
def test_a_subscription_without_servers_we_know(box, body, trouble):
    box.shelf[LIST] = body
    tunnel = box.tunnel(lists=(LIST,))
    assert tunnel.door() == "" and tunnel.trouble == trouble and box.programs == []


# ------------------------------------------------------------------ скачать


@pytest.fixture
def web(monkeypatch):
    """``httpx`` на столе: ``asked`` — что у него спросили, ``answer`` — код и страница по частям; или он падает."""
    made = types.SimpleNamespace(asked=[], answer=(200, b"vless://", b"AAid@one.example"))

    @contextlib.contextmanager
    def stream(method: str, url: str, **how):
        made.asked.append((method, url, how))
        if isinstance(made.answer, Exception):
            raise made.answer
        status, *parts = made.answer
        yield types.SimpleNamespace(status_code=status, iter_bytes=lambda: iter(parts))

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(HTTPError=KeyError, InvalidURL=IndexError,
                                                                    Timeout=float))
    monkeypatch.setattr(tn.station_net, "steady", lambda kind, timeout: contextlib.nullcontext(
        types.SimpleNamespace(stream=stream)))
    return made


def test_a_page_is_fetched_straight_or_through_a_door(web):
    assert tn.fetched(LIST) == "vless://AAid@one.example" == tn.fetched(LIST, "127.0.0.1:41233")
    (_, straight, plain), (_, url, how) = web.asked
    assert straight == LIST and plain == {"follow_redirects": True}
    assert url == "https://127.0.0.1:41233/sub/AAkey" and how["headers"] == {"Host": "host.example"}
    assert how["extensions"] == {"sni_hostname": "host.example"}


@pytest.mark.parametrize("answer, said", [
    (KeyError(LIST), "KeyError"), ((404, b""), "HTTP 404"), ((200, bytes(tn.BODY_MOST), b"1"), "что-то большое")])
def test_what_did_not_open_is_told_without_the_address(web, answer, said):
    web.answer = answer
    with pytest.raises(OSError) as lost:
        tn.fetched(LIST)
    assert said in str(lost.value) and "AAkey" not in str(lost.value)
