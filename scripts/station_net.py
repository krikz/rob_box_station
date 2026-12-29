"""Облака готовы к вопросу: соединения открываются, пока человек договаривает, и не рвутся между репликами.

Вопрос колонке — три облака подряд: распознавание, модель, голос. Новое соединение с каждым — имя, TCP, TLS — стоит
0,13–0,18 с (замер 26.12 на колонке), а библиотеки рвут его через пять секунд тишины: платил каждый вопрос.
Адрес облака помнится (:class:`Names`): перестал роутер отвечать на имена — разговор не кончается. А умерло соединение
посреди вопроса — это видно через две секунды (:func:`mind_dead_lines`), а чаще оно умирает ещё до вопроса, под
грузом (:class:`Ready`).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import os
import secrets
import socket
import struct
import sys
import threading
import time
from typing import Callable, Iterable

#: Столько соединение живёт без дела, с. Сами облака не рвут его и дольше: Яндекс — где-то между 100 и 150 с,
#: DeepSeek и MiniMax держали все 150 (замер 26.12).
KEEP_S = 100.0
#: Столько ждём, по какому адресу облако сейчас, если прежний адрес известен, с. Обычно ответ — за 0,02 с.
ASK_S = 1.5
#: Столько отправленному можно оставаться без подтверждения, мс: обычно оно приходит за 50. Дольше — там уже никого.
DEAD_MS = 1500
#: Груз, который новое соединение проносит, пока человек договаривает. Замирает оно на четырнадцатом килобайте или
#: никогда: 29.12 из 210 проверенных умерло 21 — все под грузом, а из 189 выживших потом, на вопросе в 85 КБ, — ни одно.
#: Столько лишнего в заголовках HEAD берут все облака колонки и соединения не закрывают.
_LOAD = {f"X-Load-{part}": "0" * 7000 for part in range(3)}
#: Имена ``*.ts.net`` знает сам Tailscale (MagicDNS), а роутер и резолвер колонки — нет: 28.12 адрес DuckSidian был ей
#: неизвестен, хотя туннель работал.
TAILNET_DNS, TAILNET = ("100.100.100.100", 53), ".ts.net"


def tailnet_address(name: str, within: float = 1.0) -> str:
    """Адрес имени ``*.ts.net`` у Tailscale — вопрос A по UDP — или пусто."""
    ask = struct.pack("!6H", number := secrets.randbelow(65536), 0x0100, 1, 0, 0, 0) + b"".join(
        bytes([len(part)]) + part for part in name.encode("idna").rstrip(b".").split(b".")) + b"\0\0\1\0\1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
            link.settimeout(within)
            link.sendto(ask, TAILNET_DNS)
            told = link.recv(1500)
        if struct.unpack("!H", told[:2])[0] != number or told[3] & 0x0F:
            return ""
        at = len(ask)  # вопрос в ответе повторён слово в слово
        for _ in range(struct.unpack("!H", told[6:8])[0]):
            while told[at] and told[at] < 0xC0:  # имя записи: метками или ссылкой назад
                at += told[at] + 1
            at += 2 if told[at] >= 0xC0 else 1
            kind, _, _, size = struct.unpack("!2HIH", told[at:at + 10])
            if kind == 1 and size == 4:
                return ".".join(map(str, told[at + 10:at + 14]))
            at += 10 + size
    except (OSError, IndexError, struct.error, UnicodeError):  # Tailscale не ответил — имени нет, как и было
        pass
    return ""


def with_tailnet(ask: Callable) -> Callable:
    """``socket.getaddrinfo``, которому неизвестное имя ``*.ts.net`` скажет Tailscale."""
    def asked(host, port, family=0, type=0, proto=0, flags=0) -> list:  # noqa: A002  (имена — как у socket)
        try:
            return ask(host, port, family, type, proto, flags)
        except socket.gaierror:
            name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")
            address = tailnet_address(name) if name.endswith(TAILNET) and family in (0, socket.AF_INET) else ""
            if not address:
                raise
            where = int(port) if str(port or 0).isdigit() else socket.getservbyname(str(port))
            return [(socket.AF_INET, type or socket.SOCK_STREAM, proto, "", (address, where))]

    return asked


class Names:
    """Адреса по именам: молчат или отвечают отказом — годится прежний адрес.

    26.12 в 19:17–19:22 роутер то и дело не отвечал, где ``api.minimax.io``: каждый такой вопрос ждал десять секунд,
    колонка сдалась на 45-й и сказала «нет интернета». Сами облака всё это время работали."""

    def __init__(self, ask: Callable, log: Callable[[str], None]) -> None:
        """``ask`` — настоящий ``socket.getaddrinfo``."""
        self._ask, self._log = ask, log
        self._known: dict = {}
        self._asking: dict = {}  # о ком спросили и ещё ждём: второй раз о том же не спрашиваем
        self._silent: set = set()  # о ком не отвечают

    def __call__(self, host, port, family=0, type=0, proto=0, flags=0) -> list:  # noqa: A002  (имена — как у socket)
        what = (host, port, family, type, proto, flags)
        if what not in self._known:
            self._known[what] = self._ask(*what)
        elif what not in self._asking:
            asked = self._asking[what] = threading.Event()
            threading.Thread(target=self._refresh, args=(what, asked), daemon=True).start()
            if not asked.wait(ASK_S):
                self._note(host, silent=True)
        return self._known[what]

    def _refresh(self, what: tuple, asked: threading.Event) -> None:
        try:
            self._known[what] = self._ask(*what)
            self._note(what[0], silent=False)
        except OSError:
            self._note(what[0], silent=True)
        finally:
            self._asking.pop(what, None)
            asked.set()

    def _note(self, host, silent: bool) -> None:
        """В журнал — когда об имени перестали отвечать и когда ответили снова, а не о каждом вопросе."""
        if silent != (host in self._silent):
            (self._silent.add if silent else self._silent.discard)(host)
            name = host.decode() if isinstance(host, bytes) else host  # httpx спрашивает байтами
            self._log(f"🌐 {name}: " + ("адрес не говорят — беру прежний" if silent else "адрес снова говорят"))


def remember_names(log: Callable[[str], None]) -> None:
    """Всё, что открывает соединения в этом процессе, узнаёт адреса через :class:`Names`. Звать до первого из них.

    Вопрос об имени в домашней сети теряется, а glibc повторяет его через пять секунд: первый запрос к каталогу радио
    ждал 10,6 с (27.12). Повторять каждую секунду — из 56 новых имён ни одно не заняло больше секунды."""
    os.environ.setdefault("RES_OPTIONS", "timeout:1 attempts:6")
    if not isinstance(socket.getaddrinfo, Names):
        socket.getaddrinfo = Names(with_tailnet(socket.getaddrinfo), log)


def mind_dead_lines() -> None:
    """Соединение умерло посреди вопроса — ошибка через две секунды, а не через минуту. Звать до первого из них.

    29.12 из дома каждое пятое новое соединение с ``api.minimax.io``, а в другой час — ни одно, замирало, приняв ровно
    13 950 байт: дальше ни подтверждений, ни ответа. Вопрос модели и звук фразы длиннее. Linux сдался бы минут через
    пятнадцать, библиотеки ждали от 15 с до минуты, и столько же молчала колонка. Новое соединение тут же работает, и
    библиотеки открывают его сами — нужно только сказать им об ошибке."""
    plain = socket.socket.connect

    def connect(line: socket.socket, address) -> None:
        if line.type == socket.SOCK_STREAM and line.family in (socket.AF_INET, socket.AF_INET6):
            line.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, DEAD_MS)
        plain(line, address)

    if sys.platform == "linux" and "connect" not in vars(socket.socket):
        socket.socket.connect = connect


def online(clouds: Iterable[tuple] = (("stt.api.cloud.yandex.net", 443), ("api.deepseek.com", 443)),
           within: float = 2.0) -> bool:
    """Есть ли интернет: хоть одно облако берёт трубку. Об именах роутер отвечает и без интернета — из памяти."""
    def reached(cloud: tuple) -> bool:
        try:
            socket.create_connection(cloud, within).close()
            return True
        except OSError:
            return False

    pool = concurrent.futures.ThreadPoolExecutor(thread_name_prefix="online")
    try:
        calls = [pool.submit(reached, cloud) for cloud in clouds]
        return any(call.result() for call in concurrent.futures.as_completed(calls, within))
    except concurrent.futures.TimeoutError:
        return False
    finally:
        pool.shutdown(wait=False)


def steady(kind: str, timeout):
    """``httpx.Client`` или ``httpx.AsyncClient``, который не рвёт соединение между репликами."""
    import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

    return getattr(httpx, kind)(timeout=timeout, limits=httpx.Limits(keepalive_expiry=KEEP_S))


def steady_brains() -> list:
    """Модель ядра: соединение не рвётся, и перед вопросом никто не спрашивает у DeepSeek остаток на счёте.

    Спрашивало ядро (``HealthAwareFallbackLLM``): раз в пять минут, до самого запроса и по новому соединению —
    0,55–1,66 с. Колонку спрашивают реже, так что ждал почти каждый вопрос. Кончатся деньги — DeepSeek ответит 402, и
    ядро само уйдёт к запасному; проверка заранее экономила ему один отказ.

    Звать до сборки стенда. Ответ — список: при сборке в него ляжет соединение основной модели, для :class:`Ready`."""
    import openai.resources.chat.completions  # noqa: PLC0415, F401  (иначе эти 0,4 с импорта — в первом вопросе)
    import station_deepseek  # noqa: PLC0415
    from openai import _constants  # noqa: PLC0415
    from rob_box_harness.core import assembly  # noqa: PLC0415

    _constants.DEFAULT_CONNECTION_LIMITS.keepalive_expiry = KEEP_S
    assembly._default_balance_checkers = lambda spec: {}  # noqa: SLF001
    lines, build = [], assembly.build_provider

    def noticed(name):
        provider = station_deepseek.brain(name) or build(name)
        client = getattr(getattr(provider, "_inner", provider), "_client", None)
        if client is not None and not lines:
            lines.append((client._client, str(client.base_url)))  # noqa: SLF001
        return provider

    assembly.build_provider = noticed
    return lines


class Ready:
    """Прозвучало имя — открыть соединения и проверить их грузом: к концу фразы они уже есть, и те, что не замрут."""

    def __init__(self, lines: Iterable[tuple]) -> None:
        """``lines`` — (клиент ``httpx``, адрес): куда сейчас пойдёт вопрос."""
        self.lines, self.at, self.tasks = list(lines), -KEEP_S, ()

    def open(self) -> None:
        """По лёгкому запросу в каждое облако. Открывали недавно — соединения ещё живы."""
        now = time.monotonic()
        if now - self.at >= KEEP_S / 2:
            self.at = now
            self.tasks = [asyncio.ensure_future(self._greet(client, url)) for client, url in self.lines]

    @staticmethod
    async def _greet(client, url: str) -> None:
        for _ in range(2):  # умерло под грузом — на вопрос хватит и второго
            with contextlib.suppress(Exception):  # сети нет: об этом скажет сам вопрос
                if asyncio.iscoroutinefunction(client.head):
                    await client.head(url, headers=_LOAD)
                else:
                    await asyncio.to_thread(client.head, url, headers=_LOAD)
                return
