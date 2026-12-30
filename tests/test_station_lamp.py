"""Адаптер лампы mylamp: что ушло на лампу и что колонка имеет право сказать. Транспорт фейковый, а поиск в сети
ищет среди адресов этой же машины.

Эндпоинты сняты с исходников GOODWORKRINKZ/mylamp (22.11.2026):
``src/web/LampWebServer.cpp:178,185-186,193``, ``src/live/LiveRequestJson.cpp:36-61``,
``include/AppConfig.h:34-35``, ``frontend/src/main.ts:570-584,2472-2475``.
"""

import contextlib
import http.server
import json
import socket
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_lamp as lamp  # noqa: E402

BASE = "http://10.1.1.50"


class _Net:
    """Запоминает запрос и отвечает тем, что задали. ``boom`` — обрыв сети."""

    def __init__(self, status: int = 200, body: bytes = b"{}", boom: Exception = None) -> None:
        self.status, self.body, self.boom = status, body, boom
        self.calls = []

    def __call__(self, method, url, body, headers, timeout):
        self.calls.append((method, url, body, dict(headers), timeout))
        if self.boom is not None:
            raise self.boom
        return self.status, self.body


def _lamp(net: _Net) -> lamp.Lamp:
    return lamp.Lamp(BASE, net, timeout=2.5)


def test_set_brightness_posts_form_and_returns_confirmed_value():
    net = _Net(body=b'{"brightness":40,"maxBrightness":96}')
    assert _lamp(net).set_brightness(40) == 40

    method, url, body, headers, timeout = net.calls[0]
    assert (method, url, timeout) == ("POST", f"{BASE}/api/settings/display", 2.5)
    assert body == b"brightness=40"
    assert headers["Content-Type"] == lamp.FORM


def test_brightness_outside_firmware_range_is_not_sent():
    """Прошивка зажимает <1 в 1 и >96 в 96. Слать такое — соврать, что лампа стала темнее или ярче."""
    net = _Net()
    with pytest.raises(lamp.LampError) as low:
        _lamp(net).set_brightness(0)
    with pytest.raises(lamp.LampError) as high:
        _lamp(net).set_brightness(97)
    assert low.value.kind == high.value.kind == "rejected"
    assert net.calls == []


def test_the_switch_puts_the_lamp_out_and_keeps_the_picture():
    net = _Net(body=b'{"on":false,"offInSeconds":0}')
    _lamp(net).turn_off()
    ((method, url, body, headers, _timeout),) = net.calls
    assert (method, url, body) == ("POST", f"{BASE}/api/power", b"on=0") and headers["Content-Type"] == lamp.FORM
    with pytest.raises(lamp.LampError):  # просили зажечь, а она отвечает, что погашена
        _lamp(net).switch(True)


def test_sleep_timer_is_said_only_when_the_lamp_confirms_it():
    net = _Net(body=b'{"on":true,"offInSeconds":1800}')
    assert _lamp(net).sleep_in(30) is True and net.calls[0][2] == b"offInMinutes=30"
    with pytest.raises(lamp.LampError):  # отбой, а таймер идёт
        _lamp(net).sleep_in(0)
    assert _lamp(_Net(status=404, body=b"Not found")).sleep_in(30) is False


def test_older_firmware_is_put_out_by_an_effect_with_nothing_in_it():
    """Выключателя у неё нет, а яркость ниже единицы она не опускает."""
    net = _Net(body=b'{"ok":true,"errors":[]}')
    older = _lamp(net)
    older.transport = lambda method, url, *rest: (404, b"Not found") if "/power" in url else net(method, url, *rest)
    older.turn_off()
    method, url, body, _headers, _timeout = net.calls[0]
    source = json.loads(body)["source"]
    assert (method, url) == ("POST", f"{BASE}/api/live/run")
    assert source.startswith("effect ") and "layer" not in source and "enabled = 0" in source


def test_brightness_read_from_display_settings():
    net = _Net(body=b'{"brightness":32,"maxBrightness":96}')
    assert _lamp(net).brightness() == 32
    assert net.calls[0][:2] == ("GET", f"{BASE}/api/settings/display")


def test_run_posts_lux_source_and_accepts_only_ok_true():
    source = 'effect "night"\nlayer fill {\n  color rgb(0, 0, 40)\n}'
    net = _Net(body=b'{"ok":true,"errors":[]}')
    _lamp(net).run(source)

    method, url, body, headers, _timeout = net.calls[0]
    assert (method, url) == ("POST", f"{BASE}/api/live/run")
    assert json.loads(body.decode("utf-8")) == {"source": source}
    assert headers["Content-Type"] == lamp.JSON


def test_empty_effect_is_not_sent():
    net = _Net()
    with pytest.raises(lamp.LampError):
        _lamp(net).run("   ")
    assert net.calls == []


def test_lamp_rejection_is_not_success():
    """Lux не скомпилировался — прошивка отвечает 400 и ``ok:false``. Это отказ, не «включено»."""
    raw = '{"ok":false,"errors":[{"line":1,"column":1,"message":"ожидался effect"}]}'.encode("utf-8")
    net = _Net(status=400, body=raw)
    with pytest.raises(lamp.LampError) as caught:
        _lamp(net).run('effect "x"')
    assert caught.value.kind == "rejected"
    assert "ожидался effect" in caught.value.detail
    assert caught.value.faults == ({"line": 1, "column": 1, "message": "ожидался effect"},)


def test_display_error_body_is_a_rejection():
    net = _Net(status=400, body=b'{"error":"brightness is required"}')
    with pytest.raises(lamp.LampError) as caught:
        _lamp(net).set_brightness(10)
    assert caught.value.kind == "rejected" and "brightness is required" in caught.value.detail


def test_confirmed_brightness_must_match_what_was_asked():
    net = _Net(body=b'{"brightness":1,"maxBrightness":96}')
    with pytest.raises(lamp.LampError) as caught:
        _lamp(net).set_brightness(40)
    assert caught.value.kind == "rejected" and "40" in caught.value.detail and "1" in caught.value.detail


def test_network_failure_is_offline_not_done():
    net = _Net(boom=TimeoutError("timed out"))
    with pytest.raises(lamp.LampError) as caught:
        _lamp(net).status()
    assert caught.value.kind == "offline"
    assert net.calls and net.calls[0][1] == f"{BASE}/api/status"


def test_garbage_body_is_an_error_not_success():
    net = _Net(body=b"<html>captive</html>")
    with pytest.raises(lamp.LampError) as caught:
        _lamp(net).brightness()
    assert caught.value.kind == "error"


def test_base_url_trailing_slash_is_folded():
    net = _Net(body=b'{"version":"1.0","activeEffect":"pulse"}')
    got = lamp.Lamp(BASE + "/", net).status()
    assert got["activeEffect"] == "pulse"
    assert net.calls[0][1] == f"{BASE}/api/status"


def test_empty_base_url_is_refused():
    with pytest.raises(ValueError):
        lamp.Lamp("  ", _Net())


# ---------------------------------------------------------------- сохранённые эффекты


class _Book:
    """Отвечает по адресам: ``{"GET /api/presets": {...}}``; остальное — ``{"ok": true}``."""

    def __init__(self) -> None:
        self.answers, self.calls = {}, []

    def __call__(self, method, url, body, headers, timeout):
        call = f"{method} {url[len(BASE):]}"
        self.calls.append((call, json.loads(body) if body else None))
        return 200, json.dumps(self.answers.get(call, {"ok": True})).encode("utf-8")


def test_presets_and_playlists_are_pairs_of_id_and_name():
    book = _Book()
    book.answers = {"GET /api/presets": {"items": [{"id": "aurora", "name": "Северное сияние"}, {"id": "rain"}, {}]},
                    "GET /api/playlists": {"items": None}}
    got = lamp.Lamp(BASE, book)
    assert got.presets() == [["aurora", "Северное сияние"], ["rain", "rain"]]
    assert got.playlists() == []


def test_activate_stops_the_playlist_first_and_checks_what_lit_up():
    book = _Book()
    book.answers = {"POST /api/presets/rain/activate": {"activePresetId": "rain"},
                    "POST /api/presets/snow/activate": {"activePresetId": "rain"}}
    lamp.Lamp(BASE, book).activate("rain")
    assert [call for call, _ in book.calls] == ["POST /api/playlists/stop", "POST /api/presets/rain/activate"]
    with pytest.raises(lamp.LampError) as caught:
        lamp.Lamp(BASE, book).activate("snow")
    assert caught.value.kind == "rejected" and "snow" in caught.value.detail


def test_playlist_is_saved_and_started():
    book = _Book()
    book.answers = {"POST /api/playlists/igor-cycle/start": {"activePlaylistId": "igor-cycle"}}
    got = lamp.Lamp(BASE, book)
    got.save_playlist("igor-cycle", "По очереди", ["rain", "aurora"], 60)
    got.start_playlist("igor-cycle")
    assert book.calls == [
        ("PUT /api/playlists/igor-cycle", {"name": "По очереди", "repeat": True, "entries": [
            {"presetId": "rain", "durationSec": 60, "enabled": True},
            {"presetId": "aurora", "durationSec": 60, "enabled": True}]}),
        ("POST /api/playlists/igor-cycle/start", None)]
    with pytest.raises(lamp.LampError):
        got.start_playlist("igor-other")


@pytest.mark.parametrize("actual, sent", [(22.0, b"actualC=22"), (21.5, b"actualC=21.5"), (0.0, b"reset=1")])
def test_lamp_is_told_how_warm_it_is(actual, sent):
    net = _Net(200, b'{"temperatureC": 22.0, "rawC": 36.4, "offsetC": -14.4}')
    assert _lamp(net).correct(actual)["temperatureC"] == 22.0
    method, url, body = net.calls[0][:3]
    assert (method, url, body) == ("POST", f"{BASE}/api/settings/sensor", sent)


def test_older_lamp_cannot_be_told_how_warm_it_is():
    assert _lamp(_Net(404, b'{"error": "not found"}')).correct(22.0) is None


def test_lamp_whose_timezone_nobody_chose_takes_the_speakers():
    """С завода часы лампы идут по Гринвичу: в Москве она показывала бы на три часа меньше."""
    net = _Net(body=b'{"timezone":"UTC0"}')
    _lamp(net).adopt_timezone("MSK-3")
    assert [call[:3] for call in net.calls] == [("GET", f"{BASE}/api/settings/time", None),
                                                ("POST", f"{BASE}/api/settings/time", b"timezone=MSK-3")]
    assert net.calls[1][3]["Content-Type"] == lamp.FORM


@pytest.mark.parametrize("own, zone, asked", [("CET-1CEST,M3.5.0,M10.5.0/3", "MSK-3", ["GET"]), ("UTC0", "", []),
                                              ("UTC0", "UTC0", [])])
def test_timezone_is_left_alone(own, zone, asked):
    """Хозяин выбрал пояс сам — не спорим. Колонке предложить нечего — не о чем и спрашивать."""
    net = _Net(body=json.dumps({"timezone": own}).encode("utf-8"))
    _lamp(net).adopt_timezone(zone)
    assert [call[0] for call in net.calls] == asked


def test_frame_is_what_the_diodes_show_and_older_firmware_has_none():
    assert _lamp(_Net(body=bytes(1536))).frame() == bytes(1536)
    assert _lamp(_Net(status=404, body=b"Not found")).frame() == b""


# ---------------------------------------------------------------- поиск в сети


@contextlib.contextmanager
def _neighbour(answer: str, code: int = 200):
    """Устройство на этой же машине: на любой вопрос отвечает одним и тем же. Отдаёт порт и список вопросов."""
    asked = []

    class Device(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            asked.append(self.path)
            self.send_response(code)
            self.end_headers()
            self.wfile.write(answer.encode("utf-8"))

        def log_message(self, *_args) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Device)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_port, asked
    finally:
        server.shutdown()
        server.server_close()


#: Колонка — тоже эта машина, только под другим адресом: вся сеть 127.0.0.0/24 — она сама.
OWN = "127.0.0.77"
LAMP = '{"hardwareType": "esp32-c3", "activeEffect": "boot-solid", "activePresetName": "Огонь"}'


@pytest.fixture(autouse=True)
def answer_to_the_name(monkeypatch):
    """Имя лампы в сети этой машины никому не известно. Вызов заводит того, кто на него откликается с 127.0.0.1:
    ``answers`` — сколько ответов в пакете. Отдаёт список вопросов."""
    monkeypatch.setattr(lamp, "NAME_WAIT_S", 0.05)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as door:
        door.bind(("127.0.0.1", 0))
        monkeypatch.setattr(lamp, "MDNS", door.getsockname())

        def begin(answers: int = 1) -> list:
            asked = []

            def listen() -> None:
                with contextlib.suppress(OSError):  # тест кончился, сокет закрыт
                    while True:
                        question, who = door.recvfrom(1500)
                        asked.append(question)
                        door.sendto(b"\0\0\x84\0\0\1\0" + bytes([answers]) + bytes(4) + question[12:], who)

            threading.Thread(target=listen, daemon=True).start()
            return asked

        yield begin


#: Отсюда лампу по соседям не найти: она отвечает только на 127.0.0.1, а это другая сеть.
FAR = "127.0.5.77"


def test_lamp_is_called_by_name_first(answer_to_the_name):
    questions = answer_to_the_name()
    with _neighbour(LAMP) as (port, asked):
        assert lamp.find_lamp(FAR, port) == f"http://127.0.0.1:{port}"
        assert asked == ["/api/status"]
    # Один вопрос, записанный по правилам DNS: «mylamp», «local», адрес IPv4.
    assert questions == [b"\0\0\0\0\0\1\0\0\0\0\0\0" b"\6mylamp\5local\0" b"\0\1\0\1"]


def test_another_device_under_that_name_is_not_a_lamp(answer_to_the_name):
    answer_to_the_name()
    with _neighbour('{"status": "ok"}') as (port, asked):
        assert lamp.find_lamp(FAR, port, wait=0.5) == ""
        assert asked == ["/api/status"]


def test_empty_answer_to_the_name_is_no_address(answer_to_the_name):
    questions = answer_to_the_name(answers=0)
    with _neighbour(LAMP) as (port, asked):
        assert lamp.find_lamp(FAR, port, wait=0.5) == ""
        assert asked == [] and len(questions) == lamp.NAME_TRIES


def test_lamp_is_found_among_the_neighbours():
    """Прошивка старая и имени не знает."""
    with _neighbour(LAMP) as (port, asked):
        url = lamp.find_lamp(OWN, port)
        assert url == f"http://127.0.0.1:{port}" and asked == ["/api/status"]
        assert lamp.is_lamp(lamp.Lamp(url, lamp.lan_transport).status())


@pytest.mark.parametrize("product, ours", [(None, True), ("", True), ("mylamp", True), ("igortret", False)])
def test_a_wall_frame_with_the_same_engine_is_not_a_lamp(product, ours):
    """Рамка отвечает теми же полями, что и лампа, — без ``product`` колонка приняла бы её за вторую."""
    status = {**json.loads(LAMP), **({} if product is None else {"product": product})}
    assert lamp.is_lamp(status) is ours


@pytest.mark.parametrize("answer, code", [("<html>router</html>", 200), ('{"status": "ok"}', 200), ("[1]", 200),
                                          (LAMP, 404)])
def test_another_device_is_not_taken_for_a_lamp(answer, code):
    with _neighbour(answer, code) as (port, asked):
        assert lamp.find_lamp(OWN, port) == ""
        assert asked


def test_nobody_answers_and_no_network():
    with _neighbour(LAMP) as (port, _asked):
        pass  # устройство выключили
    assert lamp.find_lamp(OWN, port, wait=0.3) == ""
    assert lamp.find_lamp("") == ""


def test_dead_lamp_is_offline():
    with _neighbour(LAMP) as (port, _asked):
        pass
    with pytest.raises(lamp.LampError) as caught:
        lamp.Lamp(f"http://127.0.0.1:{port}", lamp.lan_transport, timeout=0.5).status()
    assert caught.value.kind == "offline"
