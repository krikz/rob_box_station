"""Облака готовы к вопросу: соединения открываются, пока человек договаривает, и не рвутся между репликами.

Вопрос колонке — три облака подряд: распознавание, модель, голос. Новое соединение с каждым — имя, TCP, TLS — стоит
0,13–0,18 с (замер 26.12 на колонке), а библиотеки рвут его через пять секунд тишины: платил каждый вопрос.
Адрес облака помнится (:class:`Names`): перестал роутер отвечать на имена — разговор не кончается.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import os
import socket
import threading
import time
from typing import Callable, Iterable

#: Столько соединение живёт без дела, с. Сами облака не рвут его и дольше: Яндекс — где-то между 100 и 150 с,
#: DeepSeek и MiniMax держали все 150 (замер 26.12).
KEEP_S = 100.0
#: Столько ждём, по какому адресу облако сейчас, если прежний адрес известен, с. Обычно ответ — за 0,02 с.
ASK_S = 1.5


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
        socket.getaddrinfo = Names(socket.getaddrinfo, log)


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
    """Прозвучало имя — открыть соединения: к концу фразы они уже есть."""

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
        try:
            if asyncio.iscoroutinefunction(client.head):
                await client.head(url)
            else:
                await asyncio.to_thread(client.head, url)
        except Exception:  # noqa: BLE001 — сети нет: об этом скажет сам вопрос
            pass
