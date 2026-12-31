"""Адаптер лампы mylamp (Lux) для колонки: что слать и что считать успехом решает код, не модель (ADR-0148).

Знание об HTTP-API и о поиске лампы в сети живёт только здесь. Снято с исходников
https://github.com/GOODWORKRINKZ/mylamp (клон 22.11.2026, ``src/web/LampWebServer.cpp``,
``src/live/LiveRequestJson.cpp``, ``include/AppConfig.h``, ``frontend/src/main.ts``) и проверено на той же прошивке,
собранной на компьютере (25.12.2026). Выключатель и таймер сна (``/api/power``) есть в прошивках с 26.12.2026. У той,
что постарше, яркость 1..96, а ниже единицы она поднимает до 1: погасить её — запустить эффект, в котором ничего не
нарисовано (:data:`DARK`).

Транспорт инжектируется: ``(method, url, body, headers, timeout) -> (status, body)``. По умолчанию у колонки —
:func:`lan_transport`.
"""

from __future__ import annotations

import contextlib
import errno
import http.client
import ipaddress
import json
import selectors
import socket
import struct
import time
import urllib.parse
from typing import Callable, Iterable, Optional, Tuple

# include/AppConfig.h: kMaxBrightness = 96, kDefaultBrightness = 32.
# include/settings/AppSettings.h: normalizeBrightness поднимает всё < 1 до 1.
BRIGHTNESS_MIN = 1
BRIGHTNESS_MAX = 96
BRIGHTNESS_DEFAULT = 32

FORM = "application/x-www-form-urlencoded; charset=UTF-8"
JSON = "application/json"

#: include/web/PowerApi.h, kMaxOffInMinutes: дольше таймер сна не заводится.
SLEEP_MAX_MIN = 720

#: Ни одного слоя, и часы спрятаны — все диоды погашены.
DARK = 'effect "off"\n\nclock {\n  enabled = 0\n}'
#: include/AppConfig.h, kTimeZone: пояс, пока его не выбрали.
ZONE_DEFAULT = "UTC0"
#: include/AppConfig.h, kHostName: имя лампы в домашней сети. Прошивки до 25.12.2026 его не знают.
NAME = "mylamp.local"
#: include/boards/CylinderC3.h, kProductName: чем лампа себя называет.
PRODUCT = "mylamp"
#: Куда задают вопросы по имени (mDNS), сколько раз и сколько секунд ждут ответа каждый раз.
MDNS = ("224.0.0.251", 5353)
NAME_TRIES, NAME_WAIT_S = 3, 0.5

# Транспорт: метод, полный URL, тело (bytes или None), заголовки, таймаут → (статус, тело).
Transport = Callable[[str, str, Optional[bytes], dict, float], Tuple[int, bytes]]


class LampError(Exception):
    """Лампа не сделала то, что просили. ``kind``: ``offline`` (сеть), ``rejected`` (лампа отказала),
    ``error`` (ответ не разобрать). Фразу «сделано» из этого класса строить нельзя.

    ``faults`` — на что лампа пожаловалась в эффекте: ``{"line": …, "column": …, "message": …}``."""

    def __init__(self, kind: str, detail: str = "", faults: tuple = ()) -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind, self.detail, self.faults = kind, detail, faults


def _join(base: str, path: str) -> str:
    return base.rstrip("/") + path


def _form(fields: dict) -> bytes:
    return urllib.parse.urlencode(fields).encode("ascii")


def _loads(body: bytes) -> dict:
    try:
        data = json.loads(body.decode("utf-8") if body else b"{}")
    except (UnicodeDecodeError, ValueError) as exc:
        raise LampError("error", "ответ лампы не JSON") from exc
    if not isinstance(data, dict):
        raise LampError("error", "ответ лампы не объект")
    return data


# ------------------------------------------------------------------ домашняя сеть


def lan_transport(method: str, url: str, body: Optional[bytes], headers: dict, timeout: float) -> Tuple[int, bytes]:
    """Один запрос — одно соединение: сервер лампы обслуживает их по очереди, и открытое держало бы остальных."""
    address = urllib.parse.urlsplit(url)
    link = http.client.HTTPConnection(address.hostname, address.port, timeout=timeout)
    try:
        asked = f"{address.path}?{address.query}" if address.query else address.path
        link.request(method, asked, body, {**headers, "Connection": "close"})
        answer = link.getresponse()
        return answer.status, answer.read()
    except http.client.HTTPException as exc:
        raise OSError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        link.close()


def is_lamp(status: dict) -> bool:
    """Так о себе отвечает только mylamp. На её движке работают и другие (настенная рамка): те называют свой
    ``product``, а лампа с прошивкой постарше — никакого."""
    return "hardwareType" in status and "activeEffect" in status and (status.get("product") or PRODUCT) == PRODUCT


def _introduced(heard: bytes) -> bool:
    """Ответ пришёл целиком, и это лампа."""
    head, _, body = heard.partition(b"\r\n\r\n")
    try:
        return b" 200 " in head[:13] and is_lamp(json.loads(body))
    except (TypeError, ValueError):
        return False


def find_lamp(own_ip: str, port: int = 80, wait: float = 2.5) -> str:
    """Адрес лампы в сети колонки (``http://10.1.1.50``) или пусто.

    Сначала зовём по имени. Прошивка старая и имени не знает — «кто ты» спрашиваем у всех соседей разом, но так
    находится не всегда: из длинного залпа вопросов до дремлющей лампы доходит меньше половины."""
    try:
        neighbours = ipaddress.ip_network(f"{own_ip}/24", strict=False).hosts()
    except ValueError:
        return ""
    named = address_by_name(own_ip, NAME)
    return (named and _lamp_among([named], port, wait)) or _lamp_among(map(str, neighbours), port, wait)


def address_by_name(own_ip: str, hostname: str) -> str:
    """Адрес того, кто откликнулся на ``hostname``, или пусто. Вопрос задан не с порта 5353, поэтому отвечают прямо
    нам (RFC 6762, 5.1) и адрес виден по самому ответу."""
    name = b"".join(bytes([len(part)]) + part for part in hostname.encode("ascii").split(b"."))
    ask = struct.pack("!6H", 0, 0, 1, 0, 0, 0) + name + struct.pack("!B2H", 0, 1, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
            link.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(own_ip))
            link.settimeout(NAME_WAIT_S)
            for _ in range(NAME_TRIES):
                link.sendto(ask, MDNS)
                with contextlib.suppress(TimeoutError):
                    answer, (host, _port) = link.recvfrom(1500)
                    if any(answer[6:8]):  # ответов в пакете больше нуля
                        return host
    except OSError:  # вопрос не ушёл — остаются соседи
        pass
    return ""


def _lamp_among(hosts: Iterable[str], port: int, wait: float) -> str:
    """Кто из ``hosts`` — лампа. Запрос уходит вместе с соединением: молчаливое лампа держала бы пять секунд, никому
    больше не отвечая."""
    ask = b"GET /api/status HTTP/1.1\r\nHost: lamp\r\nConnection: close\r\n\r\n"
    heard: dict = {}
    until = time.monotonic() + wait
    with selectors.DefaultSelector() as ready:
        try:
            for host in hosts:
                link = socket.socket()
                heard[link] = b""
                link.setblocking(False)
                if link.connect_ex((host, port)) in (0, errno.EINPROGRESS, errno.EWOULDBLOCK):
                    ready.register(link, selectors.EVENT_WRITE, host)
            while ready.get_map() and time.monotonic() < until:
                for key, _ in ready.select(until - time.monotonic()):
                    link = key.fileobj
                    try:
                        if key.events == selectors.EVENT_WRITE:
                            link.sendall(ask)
                            ready.modify(link, selectors.EVENT_READ, key.data)
                            continue
                        piece = link.recv(4096)
                    except OSError:  # соседа нет или порт закрыт
                        piece = b""
                    heard[link] += piece
                    if _introduced(heard[link]):
                        return f"http://{key.data}" + f":{port}" * (port != 80)
                    if not piece or len(heard[link]) > 16384:
                        ready.unregister(link)
        finally:
            for link in heard:
                link.close()
    return ""


# ------------------------------------------------------------------ сама лампа


class Lamp:
    """Одна лампа mylamp по базовому URL (``http://10.1.1.50``). Без сети: ходит только через ``transport``."""

    def __init__(self, base_url: str, transport: Transport, timeout: float = 4.0) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("пустой адрес лампы")
        self.base_url = base_url.strip().rstrip("/")
        self.transport = transport
        self.timeout = timeout

    def _ask(self, method: str, path: str, body: Optional[bytes] = None, kind: str = "") -> Tuple[int, bytes]:
        try:
            return self.transport(method, _join(self.base_url, path), body, {"Content-Type": kind} if kind else {},
                                  self.timeout)
        except (OSError, TimeoutError) as exc:
            raise LampError("offline", f"{type(exc).__name__}: {exc}") from exc

    def _call(self, method: str, path: str, body: Optional[bytes] = None, kind: str = "") -> dict:
        return self._done(*self._ask(method, path, body, kind))

    @staticmethod
    def _done(status: int, raw: bytes) -> dict:
        """Ответ лампы, если она сделала, что просили."""
        data = _loads(raw)
        if status != 200 or data.get("ok") is False:
            detail = str(data.get("error") or "")
            errors = data.get("errors")
            errors = errors if isinstance(errors, list) else []
            if not detail and errors:
                first = errors[0]
                detail = str(first.get("message") if isinstance(first, dict) else first)
            raise LampError("rejected", f"HTTP {status} {detail}".strip(),
                            tuple(fault for fault in errors if isinstance(fault, dict)))
        return data

    def _send(self, method: str, path: str, data: dict) -> dict:
        return self._call(method, path, json.dumps(data).encode("utf-8"), JSON)

    def status(self) -> dict:
        """``GET /api/status``: словарь как прислала лампа (``activePresetName``, ``temperatureC``, …).

        ``activeEffect`` там всегда один и тот же: что горит на самом деле, он не говорит."""
        return self._call("GET", "/api/status")

    def frame(self) -> bytes:
        """``GET /api/frame``: что сейчас на диодах, три байта на каждый. Прошивка постарше не умеет — пусто."""
        status, raw = self._ask("GET", "/api/frame")
        return raw if status == 200 else b""

    # ---------------------------------------------------------------- выключатель

    def _power(self, **fields: int) -> Optional[dict]:
        """``POST /api/power``: ``{"on": …, "offInSeconds": …}`` из ответа. ``None`` — в прошивке этого ещё нет."""
        status, raw = self._ask("POST", "/api/power", _form(fields), FORM)
        return None if status == 404 else self._done(status, raw)

    def switch(self, on: bool) -> bool:
        """Погасить или зажечь плавно; картинка остаётся той же. ``False`` — выключателя у лампы нет."""
        power = self._power(on=int(on))
        if power is not None and power.get("on") is not on:
            raise LampError("rejected", "лампа не подтвердила, что переключилась")
        return power is not None

    def turn_off(self) -> None:
        """Погасить. Без выключателя — картинкой, в которой пусто: яркость 0 прошивка поднимет до 1."""
        if not self.switch(False):
            self.run(DARK)

    def sleep_in(self, minutes: int) -> bool:
        """Погаснуть самой через ``minutes``; погашенная от этого зажигается, 0 — отбой. ``False`` — таймера у лампы
        нет."""
        power = self._power(offInMinutes=minutes)
        if power is not None and bool(power.get("offInSeconds")) != bool(minutes):
            raise LampError("rejected", "лампа не подтвердила таймер")
        return power is not None

    # ---------------------------------------------------------------- яркость

    def brightness(self) -> int:
        """``GET /api/settings/display`` → яркость, которую лампа подтвердила."""
        data = self._call("GET", "/api/settings/display")
        try:
            return int(data["brightness"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LampError("error", "в ответе нет яркости") from exc

    def set_brightness(self, value: int) -> int:
        """``POST /api/settings/display`` формой ``brightness=N``. Возвращает яркость из ответа лампы.

        Вне 1..96 не шлём: прошивка молча зажмёт, и колонка соврала бы, что поставила запрошенное.
        """
        if isinstance(value, bool) or not isinstance(value, int) or not BRIGHTNESS_MIN <= value <= BRIGHTNESS_MAX:
            raise LampError("rejected", f"яркость {value}: у лампы только {BRIGHTNESS_MIN}..{BRIGHTNESS_MAX}")
        data = self._call("POST", "/api/settings/display", _form({"brightness": str(value)}), FORM)
        try:
            confirmed = int(data["brightness"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LampError("error", "лампа не подтвердила яркость") from exc
        if confirmed != value:
            raise LampError("rejected", f"просила {value}, лампа подтвердила {confirmed}")
        return confirmed

    # ---------------------------------------------------------------- градусник

    def correct(self, actual: float) -> Optional[dict]:
        """``POST /api/settings/sensor`` формой ``actualC=22``: сколько в комнате по настоящему градуснику — по нему
        лампа узнаёт, на сколько греет свой датчик; 0 — забыть, считать по-заводскому. Отдаёт, что она показывает
        теперь. ``None`` — в прошивке этого ещё нет."""
        fields = {"actualC": f"{actual:g}"} if actual else {"reset": "1"}
        status, raw = self._ask("POST", "/api/settings/sensor", _form(fields), FORM)
        return None if status == 404 else self._done(status, raw)

    # ---------------------------------------------------------------- часы

    def adopt_timezone(self, zone: str, moved: bool = False) -> None:
        """``/api/settings/time``: лампе, в которой пояс не выбрали, — ``zone``, строкой POSIX (``MSK-3``); ``moved`` —
        переехали: тогда какой бы ни стоял. Их у прошивки шестнадцать, другого она не примет."""
        if zone and (moved or zone != ZONE_DEFAULT == self._call("GET", "/api/settings/time").get("timezone")):
            self._call("POST", "/api/settings/time", _form({"timezone": zone}), FORM)

    # ---------------------------------------------------------------- что горит

    def run(self, source: str) -> None:
        """``POST /api/live/run`` телом ``{"source": "<Lux>"}``. Успех — только ``{"ok": true}``.

        Эффект временный: прошивка зовёт ``runTemporary`` и пресет не сохраняет. Не разобрала — горит прежний.
        """
        text = (source or "").strip()
        if not text:
            raise LampError("rejected", "пустой эффект")
        self._send("POST", "/api/live/run", {"source": text})

    def presets(self) -> list:
        """Сохранённые в лампе эффекты: ``[[id, имя], …]``."""
        return self._items("/api/presets")

    def playlists(self) -> list:
        return self._items("/api/playlists")

    def _items(self, path: str) -> list:
        items = self._call("GET", path).get("items")
        return [[str(item["id"]), str(item.get("name") or item["id"])] for item in items or () if item.get("id")]

    def activate(self, preset: str) -> None:
        """Зажечь сохранённый эффект. Список эффектов прежде остановить: сам он очередь не уступит."""
        self._call("POST", "/api/playlists/stop")
        lit = self._call("POST", f"/api/presets/{preset}/activate").get("activePresetId")
        if lit != preset:
            raise LampError("rejected", f"просила {preset}, лампа подтвердила {lit}")

    def start_playlist(self, playlist: str) -> None:
        lit = self._call("POST", f"/api/playlists/{playlist}/start").get("activePlaylistId")
        if lit != playlist:
            raise LampError("rejected", f"просила список {playlist}, лампа подтвердила {lit}")

    def save_playlist(self, playlist: str, name: str, presets: list, seconds: int) -> None:
        entries = [{"presetId": preset, "durationSec": seconds, "enabled": True} for preset in presets]
        self._send("PUT", f"/api/playlists/{playlist}", {"name": name, "repeat": True, "entries": entries})
