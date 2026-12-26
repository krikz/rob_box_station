"""Соединения с облаками: открываются, когда прозвучало имя, и живут дольше пяти секунд."""
import asyncio
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_net as net  # noqa: E402
import station_stt as st  # noqa: E402


class _Cloud:
    """Клиент ``httpx``: помнит, сколько раз его спросили."""

    def __init__(self, broken: bool = False) -> None:
        self.asked, self.broken = 0, broken

    async def head(self, url: str) -> None:
        self.asked += 1
        if self.broken:
            raise OSError("сети нет")


class _ThreadCloud(_Cloud):
    def head(self, url: str) -> None:  # распознавание ходит в сеть из потока
        assert threading.current_thread() is not threading.main_thread()
        self.asked += 1


def test_connections_are_opened_once_for_a_run_of_questions(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(net.time, "monotonic", lambda: clock[0])
    clouds = [_Cloud(), _ThreadCloud(), _Cloud(broken=True)]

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


@pytest.fixture
def server():
    """Облако распознавания: считает соединения."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        connections: set = set()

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
