"""Ключ пылесоса из аккаунта Xiaomi: войти по ссылке один раз — дальше облако не нужно.

С устройством говорят по домашней сети (:mod:`station_miio`), но с его ключом, а ключ знает только аккаунт, к которому
оно подключено в Mi Home. Хозяин входит на странице самой Xiaomi: ни логина, ни пароля колонка не видит. Она ждёт, пока
вход подтвердят, забирает список устройств и забывает всё, кроме ключа пылесоса.

Порядок запросов и подпись — как в https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor (MIT); первый шаг
проверен на живом облаке 27.12.2026.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import http.cookiejar
import itertools
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable, Iterator, NamedTuple

LOGIN = "https://account.xiaomi.com/longPolling/loginUrl"
#: Серверы Mi Home: устройство живёт на том, чей регион выбран в приложении.
SERVERS = ("ru", "de", "cn", "sg", "us", "i2", "tw", "in")
AGENT = "Mozilla/5.0 (Linux; Android 14) APP/com.xiaomi.mihome APPV/10.5.201"
#: Ответ на вход Xiaomi держит открытым, пока его не подтвердят; спрашиваем кусками по столько секунд.
POLL_S = 10.0


class XiaomiError(Exception):
    """Вход не удался или облако ответило не то."""


class Ticket(NamedTuple):
    """Приглашение войти: где, та же ссылка QR-кодом, где ждать итога и сколько секунд оно живёт."""

    url: str
    picture: str
    wait: str
    seconds: float


class Found(NamedTuple):
    """Устройство из аккаунта."""

    name: str
    model: str
    token: str
    device: int
    host: str


def _said(answer: str) -> dict:
    """Ответы страниц входа начинаются с метки, которой нет в JSON."""
    try:
        said = json.loads(answer.replace("&&&START&&&", "", 1))
    except ValueError as exc:
        raise XiaomiError("ответ не разобрать") from exc
    if not isinstance(said, dict):
        raise XiaomiError("ответ не разобрать")
    return said


def rc4(key: bytes, text: bytes) -> bytes:
    """RC4 без первых 1024 байт: так облако Xiaomi прячет просьбы и ответы под своим же TLS."""
    box, at = list(range(256)), 0
    for place in range(256):
        at = (at + box[place] + key[place % len(key)]) % 256
        box[place], box[at] = box[at], box[place]
    out, one, two = bytearray(), 0, 0
    for byte in itertools.chain(bytes(1024), text):
        one = (one + 1) % 256
        two = (two + box[one]) % 256
        box[one], box[two] = box[two], box[one]
        out.append(byte ^ box[(box[one] + box[two]) % 256])
    return bytes(out[1024:])


def signed_key(secret: str, nonce: str) -> str:
    """Ключ одного запроса: секрет входа и случайное число."""
    return base64.b64encode(hashlib.sha256(base64.b64decode(secret) + base64.b64decode(nonce)).digest()).decode()


def signature(path: str, fields: dict, key: str) -> str:
    line = "&".join(["POST", path, *(f"{name}={value}" for name, value in fields.items()), key])
    return base64.b64encode(hashlib.sha1(line.encode("utf-8")).digest()).decode()


def sealed(path: str, question: str, secret: str, nonce: str) -> dict:
    """Поля запроса: сам вопрос и его подпись, спрятанные ключом этого запроса."""
    key = signed_key(secret, nonce)
    fields = {"data": question}
    fields["rc4_hash__"] = signature(path, fields, key)
    fields = {name: base64.b64encode(rc4(base64.b64decode(key), value.encode("utf-8"))).decode()
              for name, value in fields.items()}
    return {**fields, "signature": signature(path, fields, key), "ssecurity": secret, "_nonce": nonce}


class Web:
    """Запросы с общими печеньками: вход раздаёт их в несколько приёмов."""

    def __init__(self) -> None:
        import certifi  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._jar),
            urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where())))

    def __call__(self, url: str, body: "bytes | None" = None, headers: "dict | None" = None, wait: float = 20) -> str:
        request = urllib.request.Request(url, body, {"User-Agent": AGENT, **(headers or {})})
        with self._opener.open(request, timeout=wait) as answer:
            return answer.read().decode("utf-8", "replace")

    def cookie(self, name: str) -> str:
        return next((cookie.value or "" for cookie in self._jar if cookie.name == name), "")


class Account:
    """Один вход в аккаунт: приглашение → ожидание → устройства."""

    def __init__(self, web=None, clock=time.monotonic, pause=time.sleep) -> None:
        self._web, self._clock, self._pause = web or Web(), clock, pause
        self._user, self._secret, self._pass = "", "", ""
        self._whose: dict = {}  # устройство → (сервер, чей аккаунт): по ним лежит его карта
        #: Что ещё нашлось в аккаунте — для журнала: чему учить колонку дальше.
        self.models: list = []

    def invite(self) -> Ticket:
        """Ссылка, по которой хозяин войдёт: с телефона или с компьютера."""
        question = {"_qrsize": "300", "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue", "_hasLogo": "false",
                    "callback": "https://sts.api.io.mi.com/sts", "sid": "xiaomiio", "serviceParam": "",
                    "_locale": "ru_RU", "_dc": str(int(time.time() * 1000))}
        said = _said(self._web(f"{LOGIN}?{urllib.parse.urlencode(question)}"))
        try:
            return Ticket(said["loginUrl"], said["qr"], said["lp"], float(said.get("timeout") or 300))
        except KeyError as exc:
            raise XiaomiError("ссылку на вход не дали") from exc

    def wait(self, ticket: Ticket, wanted=lambda: True) -> None:
        """Дождаться, пока вход подтвердят. ``wanted`` — ещё ли это нужно: хозяин мог начать заново."""
        until, said = self._clock() + ticket.seconds, None
        while said is None:
            if not wanted() or self._clock() > until:
                raise XiaomiError("вход не подтвердили")
            try:
                said = _said(self._web(ticket.wait, wait=POLL_S))
            except (OSError, http.client.HTTPException) as exc:  # ещё не вошли — или моргнула сеть
                if isinstance(exc, urllib.error.HTTPError):
                    raise XiaomiError(f"ожидание входа: HTTP {exc.code}") from exc
                self._pause(1.0)
        if not said.get("ssecurity") or not said.get("location"):
            raise XiaomiError("вход не подтвердили")
        self._user, self._secret = str(said["userId"]), str(said["ssecurity"])
        self._web(said["location"])
        self._pass = self._web.cookie("serviceToken")
        if not self._pass:
            raise XiaomiError("пропуск в облако не дали")

    # ---------------------------------------------------------------- устройства

    def _ask(self, server: str, path: str, **question) -> dict:
        nonce = base64.b64encode(os.urandom(8) + int(time.time() // 60).to_bytes(4, "big")).decode()
        fields = sealed(path, json.dumps(question), self._secret, nonce)
        host = ("" if server == "cn" else server + ".") + "api.io.mi.com"
        cookies = {"userId": self._user, "yetAnotherServiceToken": self._pass, "serviceToken": self._pass,
                   "locale": "ru_RU", "timezone": "GMT+03:00", "is_daylight": "0", "dst_offset": "0",
                   "channel": "MI_APP_STORE"}
        answer = self._web(f"https://{host}/app{path}?{urllib.parse.urlencode(fields)}", b"", {
            "Accept-Encoding": "identity", "Content-Type": "application/x-www-form-urlencoded",
            "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2", "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
            "Cookie": "; ".join(f"{name}={value}" for name, value in cookies.items())})
        key = base64.b64decode(signed_key(self._secret, nonce))
        try:
            said = json.loads(rc4(key, base64.b64decode(answer)))
        except ValueError as exc:
            raise XiaomiError(f"сервер {server} ответил не то") from exc
        result = said.get("result") if isinstance(said, dict) else None
        return result if isinstance(result, dict) else {}

    def _homes(self, server: str) -> Iterator[tuple]:
        """Дома хозяина и те, что с ним делят: (номер, чей)."""
        own = self._ask(server, "/v2/homeroom/gethome", fg=True, fetch_share=True, fetch_share_dev=True, limit=300,
                        app_ver=7)
        yield from ((home["id"], self._user) for home in own.get("homelist") or ())
        shared = self._ask(server, "/v2/user/get_device_cnt", fetch_own=True, fetch_share=True).get("share") or {}
        yield from ((home["home_id"], home["home_owner"]) for home in shared.get("share_family") or ())

    def devices(self, server: str) -> Iterator[Found]:
        for home, owner in self._homes(server):
            rows = self._ask(server, "/v2/home/home_device_list", home_owner=int(owner), home_id=int(home), limit=200,
                             get_split_device=True, support_smart_home=True).get("device_info") or ()
            for row in rows:
                if row.get("token") and str(row.get("did", "")).isdigit():
                    self._whose[int(row["did"])] = server, owner
                    yield Found(str(row.get("name") or row.get("model")), str(row.get("model") or ""), row["token"],
                                int(row["did"]), str(row.get("localip") or ""))

    def vacuums(self, servers: Iterable[str] = SERVERS) -> tuple:
        """Пылесосы и сколько всего устройств видно. На каком сервере они нашлись, дальше не ищем."""
        seen, trouble = [], None
        for server in servers:
            try:
                here = list(self.devices(server))
            except (OSError, http.client.HTTPException, XiaomiError, KeyError, ValueError) as exc:
                trouble = exc  # этот сервер молчит — устройство может быть на другом
                continue
            seen.append(len(here))
            self.models += sorted(device.model for device in here)
            found = [device for device in here if ".vacuum." in device.model]
            if found:
                return found, sum(seen)
        if not seen:
            raise XiaomiError(f"облако не отвечает: {type(trouble).__name__}")
        return [], sum(seen)

    def plan(self, device: int) -> bytes:
        """Файл карты пылесоса (:func:`station_floor.read`). Он там, только если пылесос его выложил: попросить об этом
        нужно по домашней сети. Устройства — из :meth:`vacuums` этого же входа."""
        number = next((number for number in self._whose if number & 0xFFFFFFFF == device), None)
        if number is None:
            raise XiaomiError("этого пылесоса в аккаунте нет")
        server, owner = self._whose[number]
        place = self._ask(server, "/v2/home/get_interim_file_url", obj_name=f"{owner}/{number}/0").get("url")
        if not place:
            raise XiaomiError("карты в облаке нет")
        return self._web(str(place)).strip().encode("ascii", "replace")
