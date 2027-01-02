"""Соединения с облаками: открываются, когда прозвучало имя, и живут дольше пяти секунд; адрес облака помнится."""
import asyncio
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_net as net  # noqa: E402
import station_stt as st  # noqa: E402


#: Одна проверка интернета в машине 30.12: столько брали трубку два облака.
ROAD = (0.47, 1.46)


def _on_the_road(pace: "net.Pace") -> None:
    for took in ROAD:
        pace.note(took)


def test_pace_of_home_and_of_the_road(pace):
    told: list = []
    pace.tell = told.append
    for took in (0.03, 0.05, 0.02, 0.06):
        pace.note(took)
    assert not pace.slow and pace.patience_ms() == net.DEAD_MS and pace.wait(2.0) == 2.0 and not told
    _on_the_road(pace)
    assert pace.slow and pace.patience_ms() == 9400 and pace.wait(2.0) == 6.0
    pace.note(1.5)
    assert pace.patience_ms() == net.PATIENT_MS
    for _ in range(4):
        pace.note(0.03)
    assert pace.slow and pace.usual < net.SLOW_S and pace.patience_ms() == net.PROVEN_MS  # хороша, но давно ли
    for _ in range(9):  # две минуты без заминок
        pace.note(0.03)
    assert not pace.slow and len(told) == 2 and "за 0.5 с" in told[0] and "снова быстрая" in told[1]


def test_jerky_net_is_told_as_it_is(pace):
    """2.01 в журнале стояло «медленная: облако берёт трубку за 0.1 с», а дело было в двух заминках."""
    told: list = []
    pace.tell = told.append
    for took in (0.05, 0.05, 0.05, 0.05, 0.9, 0.05, 0.05, 0.05, 1.24):
        pace.note(took)
    assert told == ["🌐 связь рывками: обычно облако берёт трубку за 0.05 с, а за две минуты 2 раза — до 1.2 с"
                    " — жду дольше, шлю меньше"]


def test_a_line_remembers_its_speed(tmp_path):
    switch = tmp_path / "tcp_slow_start_after_idle"
    switch.write_text("1\n")
    net.remember_speed(switch)
    assert switch.read_text() == "0\n"
    net.remember_speed(tmp_path / "нет" / "такого")  # не колонка: настроек ядра нет


def test_net_where_a_phrase_did_not_get_through_is_narrow(monkeypatch):
    """30.12, 16:34: трубку облака брали быстро, а три просьбы подряд до них не дошли."""
    now, told = [100.0], []
    pace = net.Pace(lambda: now[0])
    pace.tell = told.append
    pace.note(0.03)
    pace.strained()
    pace.strained()
    assert pace.slow and pace.wait(2.0) == 6.0 and len(told) == 1 and "узкая" in told[0]
    now[0] += net.NARROW_S
    assert not pace.slow


def test_one_lost_packet_is_not_a_slow_net(pace):
    """Дома пакет теряется, и облако берёт трубку через секунду: это не дорога."""
    for took in (0.03, 0.04, 0.03, 1.05):
        pace.note(took)
    assert not pace.slow


@pytest.mark.parametrize("road, waited, looks", [(False, 0.1, 0), (True, 0.3, 1)], ids=["дома", "в машине"])
def test_silent_model_is_asked_again_later_on_the_road(monkeypatch, pace, road, waited, looks):
    """В машине второй такой же вопрос, 85 КБ, задержит первый: ждём втрое дольше, а пока смотрим, на месте ли сеть."""
    looked: list = []
    pace.hurry = lambda: looked.append(1)
    monkeypatch.setattr(net, "AGAIN_S", 0.1)
    if road:
        _on_the_road(pace)
    began = time.monotonic()
    asyncio.run(net.till_again())
    assert waited <= time.monotonic() - began < waited + 0.15 and len(looked) == looks
    assert net.silent_s() == net.SILENT_S * (3 if road else 1)


def test_check_of_the_internet_is_the_pulse(monkeypatch, pace):
    """Отказ приходит сразу и о скорости не говорит, а не ответили вовсе — медленнее некуда."""
    plain = socket.socket.connect
    with socket.create_server(("127.0.0.1", 0)) as cloud:
        there, gone = ("127.0.0.1", cloud.getsockname()[1]), ("127.0.0.1", 9)

        def connect(line, address) -> None:
            if address[1] == 9:
                raise ConnectionRefusedError
            plain(line, address)

        monkeypatch.setattr(socket.socket, "connect", connect, raising=False)
        assert net.online([gone, there])
        assert len(pace._took) == 1 and not pace.slow

        def silence(line, address) -> None:
            time.sleep(0.2)
            raise TimeoutError

        monkeypatch.setattr(socket.socket, "connect", silence, raising=False)
        assert not net.online([there, there])
        assert pace.slow


def test_slow_cloud_is_waited_for_longer(monkeypatch, pace):
    waited: list = []
    monkeypatch.setattr(net, "_pick_up", lambda cloud, within: waited.append(within))
    assert net.online([("cloud", 443)])
    _on_the_road(pace)
    assert net.online([("cloud", 443)]) and net.online([("cloud", 443)], within=1.0)
    assert waited == [net.ONLINE_S, net.ONLINE_S * 3, 1.0]


class _Cloud:
    """Клиент ``httpx``: помнит, сколько раз его спросили. ``dies`` — сколько первых соединений умрёт под грузом."""

    def __init__(self, dies: int = 0) -> None:
        self.asked, self.dies = 0, dies

    async def head(self, url: str, headers: dict) -> None:
        self._opened(headers)

    def _opened(self, headers: dict) -> None:
        self.asked += 1
        assert sum(map(len, headers.values())) > 20000, "четырнадцать килобайт проходит и то, что замрёт"
        if self.asked <= self.dies:
            raise OSError("сети нет")


class _ThreadCloud(_Cloud):
    def head(self, url: str, headers: dict) -> None:  # распознавание ходит в сеть из потока
        assert threading.current_thread() is not threading.main_thread()
        self._opened(headers)


def test_connections_are_opened_once_for_a_run_of_questions(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(net.time, "monotonic", lambda: clock[0])
    clouds = [_Cloud(), _ThreadCloud(), _Cloud()]

    async def names(*pauses) -> None:
        ready = net.Ready((cloud, "https://cloud") for cloud in clouds)
        for pause in pauses:
            clock[0] += pause
            ready.open()
            await asyncio.gather(*ready.tasks)

    asyncio.run(names(0, 10, 10))
    assert [cloud.asked for cloud in clouds] == [1, 1, 1]
    asyncio.run(names(0, net.KEEP_S))  # молчали дольше, чем живёт соединение
    assert [cloud.asked for cloud in clouds] == [3, 3, 3]


def test_line_that_died_under_load_is_opened_again():
    """29.12 каждое десятое соединение с облаком замирало на четырнадцатом килобайте — пусть сейчас, а не на вопросе."""
    clouds = [_Cloud(dies=1), _ThreadCloud(dies=1), _Cloud(dies=9)]

    async def name() -> None:
        ready = net.Ready((cloud, "https://cloud") for cloud in clouds)
        ready.open()
        await asyncio.gather(*ready.tasks)

    asyncio.run(name())
    assert [cloud.asked for cloud in clouds] == [2, 2, 2], "а сети нет совсем — не долбимся"


def test_on_the_road_lines_are_opened_without_the_load(pace):
    """84 КБ проверки ушли бы по той же узкой дороге, что и вопрос, и прямо перед ним."""
    _on_the_road(pace)
    loads: list = []

    class _Any:
        async def head(self, url: str, headers: dict) -> None:
            loads.append(headers)

    async def name() -> None:
        ready = net.Ready([(_Any(), "https://cloud")])
        ready.open()
        await asyncio.gather(*ready.tasks)

    asyncio.run(name())
    assert loads == [{}]


@pytest.mark.skipif(sys.platform != "linux", reason="ждать подтверждения не дольше умеет Linux, как на колонке")
@pytest.mark.parametrize("kind", ["AsyncClient", "Client"])
def test_proven_line_is_not_torn_by_a_hiccup(server, minded, kind):
    """В машине связь замирает на секунду-другую: соединение, прошедшее под грузом, это переживёт."""
    pytest.importorskip("httpx")
    answers: list = []

    async def name() -> None:
        client = net.steady(kind, 5)
        plain = client.head
        if kind == "AsyncClient":
            async def head(url, headers):
                answers.append(await plain(url, headers=headers))
                return answers[-1]
        else:
            def head(url, headers):
                answers.append(plain(url, headers=headers))
                return answers[-1]
        client.head = head
        ready = net.Ready([(client, f"http://127.0.0.1:{server[0].server_port}/v1")])
        ready.open()
        await asyncio.gather(*ready.tasks)
        line = answers[0].extensions["network_stream"].get_extra_info("socket")
        assert line.getsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT) == net.PROVEN_MS

    asyncio.run(name())


def test_proven_connection_is_the_one_the_question_goes_by(server):
    pytest.importorskip("httpx")
    cloud, connections = server
    url = f"http://127.0.0.1:{cloud.server_port}/v1"

    async def talk() -> None:
        async with net.steady("AsyncClient", 5) as client:
            ready = net.Ready([(client, url)])
            ready.open()
            await asyncio.gather(*ready.tasks)
            await client.post(url, content=b"x" * 85000)

    asyncio.run(talk())
    assert len(connections) == 1


@pytest.fixture
def server():
    """Облако распознавания: считает соединения."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        connections: set = set()

        def do_HEAD(self) -> None:
            self.connections.add(self.client_address)
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            self.connections.add(self.client_address)
            self.rfile.read(int(self.headers["Content-Length"]))
            body = b'{"result": "\xd0\xb4\xd0\xb0"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, Handler.connections
    server.shutdown()
    server.server_close()


def test_recognition_keeps_one_connection(server, monkeypatch):
    pytest.importorskip("httpx")
    cloud, connections = server
    monkeypatch.setattr(st, "YANDEX_URL", f"http://127.0.0.1:{cloud.server_port}/stt")
    yandex = st.YandexSTT("KEY")

    assert [yandex.recognize(b"\x00\x00" * 160) for _ in range(3)] == ["да"] * 3
    assert len(connections) == 1
    client, url = yandex.line()
    assert client._transport._pool._keepalive_expiry == net.KEEP_S and url == st.YANDEX_URL


def test_no_network_is_offline_and_not_a_crash(monkeypatch):
    pytest.importorskip("httpx")
    monkeypatch.setattr(st, "YANDEX_URL", "http://127.0.0.1:9/stt")
    with pytest.raises(st.SttError) as failed:
        st.YandexSTT("KEY").recognize(b"\x00\x00")
    assert failed.value.kind == "offline"


@pytest.fixture
def minded():
    """Соединения этого процесса — под присмотром."""
    net.mind_dead_lines()
    net.mind_dead_lines()  # второй раз ничего не меняет
    yield
    if "connect" in vars(socket.socket):
        del socket.socket.connect


@pytest.mark.skipif(sys.platform != "linux", reason="ждать подтверждения не дольше умеет Linux, как на колонке")
def test_dead_line_is_noticed_in_seconds(server, minded, pace):
    """Одно место на всех: и библиотеки, которые ждут, и те, что на asyncio, открывают соединения одинаково."""
    port = server[0].server_port

    def patience(line) -> int:
        return line.getsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT)

    async def opened() -> int:
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            return patience(writer.get_extra_info("socket"))
        finally:
            writer.close()

    with socket.create_connection(("127.0.0.1", port), 5) as line:
        assert patience(line) == net.DEAD_MS
    assert asyncio.run(opened()) == net.DEAD_MS
    _on_the_road(pace)  # а в машине живое соединение молчит и дольше
    assert asyncio.run(opened()) == pace.patience_ms() > 9000


@pytest.mark.skipif(sys.platform != "linux", reason="соединения помнятся там, где за ними присматривают")
def test_when_the_net_is_gone_nobody_waits(server, minded, pace, monkeypatch):
    """Сервер молчит, а сторож сказал: интернета нет. Ждавший узнаёт об этом сейчас, новых соединений не начинаем."""
    monkeypatch.setattr(net, "_cloud", lambda address: True)
    with socket.create_server(("127.0.0.1", 0)) as cloud:
        place, came = cloud.getsockname(), []

        def wait() -> None:
            with socket.create_connection(place, 30) as line:
                try:
                    came.append(line.recv(10))
                except OSError as exc:
                    came.append(exc)

        async def also() -> None:
            reader, writer = await asyncio.open_connection(*place)
            came.append(await reader.read(10))
            writer.close()

        waiters = [threading.Thread(target=wait), threading.Thread(target=lambda: asyncio.run(also()))]
        for waiter in waiters:
            waiter.start()
        assert _until(lambda: len(net._LINES) >= 2)
        time.sleep(0.05)
        began = time.monotonic()
        pace.lost = True
        assert net.hang_up() == 2
        for waiter in waiters:
            waiter.join(5)
        assert time.monotonic() - began < 2 and came == [b"", b""] and not net._LINES
        with pytest.raises(OSError) as refused:
            socket.create_connection(place, 30)
        assert refused.value.errno == net.errno.ENETUNREACH
        assert net.online([place])  # а сторож проверяет и дальше
        pace.lost = False
        socket.create_connection(place, 5).close()


@pytest.mark.skipif(sys.platform != "linux", reason="соединения помнятся там, где за ними присматривают")
def test_a_pipe_that_took_the_number_is_not_kept_open(monkeypatch):
    """Соединение закрылось, а его номер достался трубе к динамику. 30.12 обрыв сети оставил её копию открытой: динамик
    не узнал, что звук кончился, и радио больше не заиграло."""
    heard, told = net.os.pipe()
    monkeypatch.setattr(net, "_LINES", {told: ("142.250.74.78", 443)})
    assert net.hang_up() == 0 and not net._LINES
    net.os.close(told)
    net.os.set_blocking(heard, False)
    assert net.os.read(heard, 1) == b""  # осталась бы копия — «ещё не готово»
    net.os.close(heard)


@pytest.mark.parametrize("address, cloud", [
    ("142.250.74.78", True), ("192.168.1.54", False), ("100.99.1.2", False), ("127.0.0.1", False), ("2a02:6b8::1", True),
    ("дом", False)])
def test_what_is_a_cloud(address, cloud):
    """Лампа, телевизор и свои по Tailscale от интернета не зависят."""
    assert net._cloud((address, 443)) is cloud


def test_name_is_not_asked_for_when_there_is_nobody_to_ask(names, pace):
    ask, router, _ = names
    _address(ask)
    pace.lost = True
    assert _address(ask) == "1.1.1.1" and router.asked == 1
    with pytest.raises(socket.gaierror):
        ask("api.example.com", 443)
    assert ask("192.168.1.54", 80) and ask("lamp.local", 80) and router.asked == 3


def test_other_lines_work_as_before(server, minded):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as line:
        line.connect(("127.0.0.1", 9))  # UDP подтверждений не ждёт
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as line, pytest.raises(OSError):
        line.connect(("127.0.0.1", 9))
    pytest.importorskip("httpx")
    assert net.steady("Client", 5).post(f"http://127.0.0.1:{server[0].server_port}/", content=b"x" * 85000).is_success


class _Router:
    """Кто отвечает на имена: сразу, отказом или молчит, пока его не отпустят."""

    def __init__(self) -> None:
        self.asked, self.address, self.fails, self.talks = 0, "1.1.1.1", False, threading.Event()
        self.talks.set()

    def __call__(self, host, port, *how) -> list:
        self.asked += 1
        address, fails = self.address, self.fails
        self.talks.wait(5)
        if fails:
            raise socket.gaierror(-3, "Temporary failure in name resolution")
        return [(2, 1, 6, "", (address, port))]


@pytest.fixture
def names(monkeypatch):
    """Имена через роутер теста и журнал."""
    router, told = _Router(), []
    monkeypatch.setattr(net, "ASK_S", 0.1)
    return net.Names(router, told.append), router, told


def _address(names) -> str:
    return names(b"cloud", 443, type=1)[0][4][0]  # httpx спрашивает байтами


def _until(happened) -> bool:
    ends = time.monotonic() + 3
    while not happened() and time.monotonic() < ends:
        time.sleep(0.01)
    return happened()


def test_router_forgot_the_name_but_the_station_did_not(names):
    """26.12 роутер пять минут то и дело не отвечал, где распознавание: облака работали, а колонка — нет."""
    ask, router, told = names
    assert _address(ask) == "1.1.1.1"
    router.fails = True
    assert [_address(ask) for _ in range(3)] == ["1.1.1.1"] * 3
    router.fails, router.address = False, "2.2.2.2"
    assert _address(ask) == "2.2.2.2"  # облако переехало — сразу по новому адресу
    assert told == ["🌐 cloud: адрес не говорят — беру прежний", "🌐 cloud: адрес снова говорят"]


def test_silent_router_is_waited_for_once(names):
    ask, router, told = names
    _address(ask)
    router.talks.clear()
    began = time.monotonic()
    assert [_address(ask) for _ in range(5)] == ["1.1.1.1"] * 5
    assert time.monotonic() - began < 1 and router.asked == 2 and len(told) == 1  # спросили раз, ответа ещё ждём
    router.address = "2.2.2.2"
    router.talks.set()
    assert _until(lambda: len(told) == 2)
    assert _address(ask) == "2.2.2.2"


def test_on_the_road_the_known_address_is_taken_at_once(names, pace, monkeypatch):
    monkeypatch.setattr(net, "ASK_S", 30)
    ask, router, told = names
    _address(ask)
    _on_the_road(pace)
    router.address = "2.2.2.2"
    router.talks.clear()
    assert _address(ask) == "1.1.1.1" and not told
    router.talks.set()
    assert _until(lambda: _address(ask) == "2.2.2.2")  # спросили всё равно, ответ — следующему


def test_unknown_name_is_an_error_as_before(names):
    ask, router, _ = names
    router.fails = True
    with pytest.raises(socket.gaierror):
        _address(ask)


def test_every_connection_asks_through_it(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)  # после теста — как было
    monkeypatch.setattr(net.os, "environ", {})
    told: list = []
    net.remember_names(told.append)
    net.remember_names(told.append)  # второй раз — тот же
    assert isinstance(socket.getaddrinfo, net.Names) and not isinstance(socket.getaddrinfo._ask, net.Names)
    assert "timeout:1" in net.os.environ["RES_OPTIONS"]  # потерянный вопрос об имени — через секунду, а не через пять

    async def asyncio_asks() -> list:
        return await asyncio.get_running_loop().getaddrinfo("127.0.0.1", 80, type=socket.SOCK_STREAM)

    assert asyncio.run(asyncio_asks())[0][4] == ("127.0.0.1", 80)
    assert [what[0] for what in socket.getaddrinfo._known] == ["127.0.0.1"]


def _tailscale(monkeypatch, answers: dict):
    """MagicDNS на этой машине: имя → адрес, нет имени — NXDOMAIN. Отдаёт, о чём его спросили."""
    door = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    door.bind(("127.0.0.1", 0))
    monkeypatch.setattr(net, "TAILNET_DNS", door.getsockname())
    asked: list = []

    def serve() -> None:
        while True:
            try:
                ask, whom = door.recvfrom(512)
            except OSError:  # закрыли
                return
            labels, at = [], 12
            while ask[at]:
                labels.append(ask[at + 1:at + 1 + ask[at]].decode())
                at += ask[at] + 1
            asked.append(".".join(labels))
            address = answers.get(asked[-1])
            head = ask[:2] + (b"\x81\x80" if address else b"\x81\x83") + b"\0\1" + bytes([0, bool(address)]) + b"\0" * 4
            record = b"\xc0\x0c\0\1\0\1\0\0\1\x2c\0\4" + bytes(map(int, address.split("."))) if address else b""
            door.sendto(head + ask[12:at + 5] + record, whom)

    threading.Thread(target=serve, daemon=True).start()
    return door, asked


def test_a_tailnet_name_is_asked_of_tailscale(monkeypatch):
    """28.12: туннель на колонке есть, а имени DuckSidian её резолвер не знал — и связи не было."""
    door, asked = _tailscale(monkeypatch, {"duck.tail1.ts.net": "100.99.1.2"})

    def unknown(host, *_what):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    ask = net.with_tailnet(unknown)
    try:
        assert ask("duck.tail1.ts.net", 443, 0, socket.SOCK_STREAM)[0][4] == ("100.99.1.2", 443)
        assert ask(b"duck.tail1.ts.net", "https", 0, socket.SOCK_STREAM)[0][4] == ("100.99.1.2", 443)
        for name in ("nobody.tail1.ts.net", "api.example.com"):
            with pytest.raises(socket.gaierror):
                ask(name, 443)
        assert asked == ["duck.tail1.ts.net"] * 2 + ["nobody.tail1.ts.net"]
    finally:
        door.close()


def test_without_tailscale_the_name_is_unknown_as_before(monkeypatch):
    door, _ = _tailscale(monkeypatch, {})
    door.close()  # никто не отвечает
    assert net.tailnet_address("duck.tail1.ts.net", 0.05) == ""


def test_internet_is_there_when_any_cloud_picks_up():
    """Роутер отвечает на имена и без интернета, из памяти: верим только соединению."""
    with socket.create_server(("127.0.0.1", 0)) as cloud:
        there, gone = ("127.0.0.1", cloud.getsockname()[1]), ("127.0.0.1", 9)
        assert net.online([gone, there]) and not net.online([gone])
    assert not net.online([("cloud.invalid", 443)], within=1.0)
