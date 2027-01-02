"""Распознавание речи колонки: цепочка провайдеров с запасным и хеджем (#4550 в rob_box_project).

08.11: две колонки на одном ключе MiniMax ловили ``HTTP 429``, хост молчал 20 с; 08.11 же MiniMax отвечал 10–19 с и
падал по таймауту рукопожатия TLS — а Яндекс SpeechKit REST v1 с ключом колонки отвечает за 0,56 с (замер 09.11 с
колонки, тишина 1 с → ``{"result":""}``). gRPC на колонке нет, поэтому REST v1 (лимит 1 МБ: фраза 12 с — 384 КБ PCM).

Порядок — ``RBX_STT_ORDER`` (по умолчанию ``minimax,yandex``; провайдер без ключа пропускается):

* первый провайдер отказал (429, сеть, ошибка) — сразу следующий, без паузы;
* первый молчит дольше ``RBX_STT_HEDGE_S`` (2 с) — следующий запускается параллельно, берётся первый ответ со словами;
* фраза короче ``RBX_STT_SHORT_S`` (3 с, секунда из них — запас до неё) — следующий сразу, но не чаще
  ``RBX_STT_SHORT_PER_HOUR`` (30) раз в час: на коротких первый почти всегда отвечает пусто (см. :class:`SttChain`);
* колонку звали (``rush``) — сразу Яндекс: он отвечает за 0,5–0,9 с, MiniMax — за 1,3–2,9. И он один: MiniMax успел первым
  в четырёх обращениях из 180 (30.12–2.01) — в трёх из них несжатая фраза до Яндекса так и не дошла. MiniMax — если
  Яндекс отказал или молчит дольше хеджа;
* пустой ответ, пока спрошен кто-то ещё, — не тишина: ждём второго до ``RBX_STT_EMPTY_WAIT_S`` (1,5 с);
* перед отправкой фраза усиливается до полной шкалы (:func:`loud`, не больше чем в ``RBX_STT_GAIN_MAX`` раз, 60):
  на тихий звук MiniMax отвечает пусто;
* фраза всегда уходит сжатой, ввосьмеро короче: в тишине и в гуле машины облака понимают её так же, как несжатую, а
  отвечают быстрее (2.01: Яндекс — восемьдесят фраз, MiniMax — сорок). 30.12 в машине две несжатые копии закупоривали
  дорогу, и пропадали обе, а 2.01, когда связь казалась быстрой, одна просьба шла шестнадцать секунд;
* связь медленная (``station_net.PACE``) — Яндексу одному и без зова, а остальным — если он молчит втрое дольше хеджа;
* отказали все — :class:`Heard` с ``error`` (``limited`` — все упёрлись в лимит, ``offline`` — сеть, ``error``).

Решает код (ADR-0148): что считать отказом и кого звать — здесь, а не в модели.
"""
from __future__ import annotations

import collections
import concurrent.futures as cf
import json
import os
import re
import time
import urllib.parse
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

import station_net
from station_clock import steady

RATE = 16000
YANDEX_URL = "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize"
#: REST v1: не больше 1 МБ и 30 с звука за запрос.
YANDEX_MAX_BYTES = 1024 * 1024
#: Пустой ответ одного провайдера, пока спрошен другой: столько секунд ждём слов от второго, потом — тишина.
EMPTY_WAIT_S = 1.5


#: До какого пика (из 32767) усиливать фразу перед облаком и во сколько раз самое большее.
GAIN_PEAK = 29000
GAIN_MAX = 60.0


def seconds_of(pcm: bytes) -> float:
    """Длительность фразы: PCM s16le 16 кГц моно, с заголовком WAV или без."""
    return max(0, len(pcm) - (44 if pcm[:4] == b"RIFF" else 0)) / 2 / RATE


def loud(pcm: bytes, top: float = GAIN_MAX) -> bytes:
    """Та же фраза, усиленная до полной шкалы: пик — ``GAIN_PEAK``, но не больше чем в ``top`` раз.

    Микрофон колонки пишет тихо: у настоящих обращений пик 850–1550 из 32767. Замер 07.12 на ``10.1.1.13``, девять
    записей голого «Игорёк», которые оба облака распознают: речь вдвое тише при том же шуме микрофона — MiniMax
    отвечает пусто на 5 из 9, вчетверо тише — на 8 из 9; те же записи после усиления — имя в 9 и в 8 из 9. Яндекс
    слышит имя во всех вариантах. Отсюда «вейк с четвёртой попытки»: человек зовёт чуть дальше или тише, MiniMax
    молчит, а пустой текст цепочка считала тишиной. Двадцать записей, где имя и так слышно, усиление не испортило
    (MiniMax 19 из 20, Яндекс 20 из 20).

    Усиливается только копия для облака: своя модель вейка и сбор примеров получают звук как есть.
    ``top`` ≤ 1 — выключено. Звук уже громкий (хватает усиления меньше чем в 1,25 раза) или тишина — как есть.
    """
    if top <= 1:
        return pcm
    try:
        import audioop  # noqa: PLC0415  (в Питоне колонки 3.12 есть; с 3.13 убран — тогда без усиления)
    except ImportError:
        return pcm
    head = pcm[:44] if pcm[:4] == b"RIFF" else b""
    body = pcm[len(head):]
    body = body[:len(body) - len(body) % 2]
    peak = audioop.max(body, 2) if body else 0
    gain = min(top, GAIN_PEAK / peak) if peak else 0.0
    return head + audioop.mul(body, 2, gain) if gain >= 1.25 else pcm


class SttError(Exception):
    """Провайдер не дал текста. ``kind``: ``limited`` (429/квота), ``offline`` (сеть), ``auth``, ``error``."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind, self.detail = kind, detail


@dataclass
class Heard:
    """Итог распознавания: текст (может быть пустым — тишина/шум), кто ответил, что отказало по дороге."""

    text: str = ""
    provider: str = ""
    error: str = ""  # пусто — распознано; иначе вид отказа последнего провайдера
    seconds: float = 0.0
    notes: tuple = ()  # «minimax: limited», «хедж: yandex» — для лога

    @property
    def ok(self) -> bool:
        return not self.error


class Line:
    """POST по одному соединению на все запросы. Прежде их было по новому на каждый: ответ Яндекса — 0,44 с, а по
    открытому — 0,26 (замер 26.12 на колонке)."""

    def __init__(self, timeout: float) -> None:
        self.client = station_net.steady("Client", timeout)

    def __call__(self, url: str, body: bytes, headers: dict) -> tuple:
        """(статус, тело); сеть — :class:`SttError` ``offline``."""
        import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

        try:
            answer = self.client.post(url, content=body, headers=headers)
        except httpx.HTTPError as exc:  # DNS, отказ соединения, таймаут
            raise SttError("offline", f"{type(exc).__name__}: {exc}") from exc
        return answer.status_code, answer.content


class YandexSTT:
    """Yandex SpeechKit REST v1 (синхронное распознавание короткого аудио), ключ ``Api-Key``. ``swift`` — отвечает быстрее
    других: позвали колонку — спрашивают его."""

    name, swift = "yandex", True

    def __init__(self, api_key: str, folder_id: str = "", transport: Optional[Callable] = None,
                 timeout: float = 8.0, lang: str = "ru-RU", spent: Optional[Callable] = None,
                 pack: Optional[Callable[[bytes], bytes]] = None) -> None:
        """``spent(секунд)`` — записать распознанное в счёт (``station_spent``); ``pack`` — сжать звук в Ogg Opus
        (``station_opus``), пусто — не вышло: уйдёт как есть."""
        self.api_key, self.folder_id, self.lang = api_key.strip(), folder_id.strip(), lang
        self.spent, self.pack = spent or (lambda seconds: None), pack
        self.transport = transport or Line(timeout)

    @classmethod
    def maybe_from_env(cls, env=os.environ, **kw) -> Optional["YandexSTT"]:
        key = env.get("YANDEX_API_KEY", "").strip()
        return cls(key, env.get("YANDEX_FOLDER_ID", ""), **kw) if key else None

    def line(self) -> tuple:
        """Клиент и адрес — открыть соединение заранее (``station_net.Ready``)."""
        return self.transport.client, YANDEX_URL

    def recognize(self, pcm: bytes) -> str:
        """PCM s16le 16 кГц моно → текст. Отказ — :class:`SttError`."""
        if pcm[:4] == b"RIFF":  # пришёл WAV — заголовок Яндексу не нужен (format=lpcm)
            pcm = pcm[44:]
        pcm = pcm[:YANDEX_MAX_BYTES - (YANDEX_MAX_BYTES % 2)]
        packed = self.pack(pcm) if self.pack else b""
        sound = {"format": "oggopus"} if packed else {"format": "lpcm", "sampleRateHertz": str(RATE)}
        query = {"lang": self.lang, **sound, "topic": "general"}
        if self.folder_id:
            query["folderId"] = self.folder_id
        status, body = self.transport(f"{YANDEX_URL}?{urllib.parse.urlencode(query)}", packed or pcm,
                                      {"Authorization": f"Api-Key {self.api_key}"})
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            data = {}
        if status == 200 and "result" in data:
            self.spent(seconds_of(pcm))  # платим и за пустой ответ
            return str(data.get("result") or "").strip()
        detail = f"HTTP {status} {str(data.get('error_code') or '')} {str(data.get('error_message') or '')[:120]}"
        if status == 429:
            raise SttError("limited", detail.strip())
        if status in (401, 403):
            raise SttError("auth", detail.strip())
        raise SttError("error", detail.strip())


#: На шум MiniMax отвечает по-китайски: 28.12 на смех из телевизора — «（笑声）», «смех». Два раза из семидесяти пяти.
_FOREIGN = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uac00-\ud7af\uff00-\uffef]+")


def ours(text: str) -> str:
    """Распознанное без иероглифов; кроме них ничего — пусто: слов не было."""
    left = " ".join(_FOREIGN.sub(" ", text).split())
    return left if left == text or re.search(r"\w", left) else ""


class MiniMaxSTT:
    """Обёртка провайдера ядра (``rob_box_llm.stt_providers.minimax_provider``) под общий интерфейс цепочки."""

    name = "minimax"

    def __init__(self, provider, pack: Optional[Callable[[bytes], bytes]] = None) -> None:
        """``pack`` — как у Яндекса."""
        self.provider, self.pack = provider, pack

    @classmethod
    def maybe_from_env(cls, pack: Optional[Callable[[bytes], bytes]] = None) -> Optional["MiniMaxSTT"]:
        try:
            from rob_box_llm.stt_providers import minimax_provider as mm  # noqa: PLC0415
        except ImportError:
            return None
        provider = mm.MiniMaxSTTProvider.maybe_from_env(client=station_net.steady("Client", mm.DEFAULT_TIMEOUT))
        return cls(provider, pack) if provider is not None else None

    def line(self) -> tuple:
        return self.provider._client, self.provider._base_url  # noqa: SLF001

    def recognize(self, pcm: bytes) -> str:
        from rob_box_llm.stt_providers import minimax_provider as mm  # noqa: PLC0415

        bare = pcm[44:] if pcm[:4] == b"RIFF" else pcm
        try:
            return ours((self.provider.transcribe(self.pack and self.pack(bare) or pcm).text or "").strip())
        except mm.MiniMaxSTTRateLimitError as exc:
            raise SttError("limited", "HTTP 429") from exc
        except getattr(mm, "MiniMaxSTTQuotaError", mm.MiniMaxSTTRateLimitError) as exc:
            raise SttError("limited", f"квота: {exc}") from exc
        except mm.MiniMaxSTTAuthError as exc:
            raise SttError("auth", str(exc)[:120]) from exc
        except mm.MiniMaxSTTUnavailableError as exc:  # таймаут, сеть
            raise SttError("offline", str(exc)[:160]) from exc
        except mm.MiniMaxSTTError as exc:
            raise SttError("error", f"{type(exc).__name__}: {str(exc)[:120]}") from exc


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


class SttChain:
    """Провайдеры по порядку: отказ — следующий сразу, молчание дольше ``hedge_s`` — следующий параллельно.

    Пустой текст — тишина или шум, и запасного ради него не зовём: он платный, а фон мастерской — семь фраз в минуту.
    Два исключения (07.12, живой лог ``10.1.1.13`` за 76 минут: MiniMax ответил пусто на 12 из 13 фраз короче 1,5 с —
    голое «Игорёк» доходило с четвёртой попытки):

    * **запрос второму уже ушёл** (хедж, короткая фраза) — пустой ответ первого ещё не тишина: ждём слов от второго
      не дольше ``empty_wait_s``. В том логе четыре раза Яндекс был спрошен хеджем, а его ответ выброшен — пустой
      MiniMax успел раньше;
    * **фраза не длиннее** ``short_s`` — следующий провайдер запускается сразу, а не через ``hedge_s`` молчания
      первого. Это платный запрос сверх обычного, поэтому не чаще ``short_per_hour`` раз в час; исчерпано — фраза
      идёт как раньше. ``short_s=0`` — выключено (так цепочка и создаётся без :meth:`from_env`).

    Что Яндекс слышит голое имя лучше MiniMax, записями не проверено: в том же логе он сам ответил пусто на две
    короткие фразы из трёх.
    """

    def __init__(self, providers: Sequence, hedge_s: Optional[float] = None, limited_retry_s: float = 0.6,
                 short_s: float = 0.0, short_per_hour: int = 30, empty_wait_s: float = EMPTY_WAIT_S,
                 gain_max: float = GAIN_MAX) -> None:
        self.providers: List = [p for p in providers if p is not None]
        self.hedge_s = _env_float("RBX_STT_HEDGE_S", 2.0) if hedge_s is None else hedge_s
        self.limited_retry_s = limited_retry_s
        self.short_s, self.short_per_hour, self.empty_wait_s = short_s, int(short_per_hour), empty_wait_s
        self.gain_max = gain_max  # во сколько раз самое большее усиливать фразу перед облаком (:func:`loud`)
        self.clock: Callable[[], float] = time.monotonic  # часы запаса на час (в тестах — свои)
        self._early: "collections.deque" = collections.deque()  # когда запасной запускался сразу, за последний час
        self._early_out = False  # про исчерпанный запас в лог — один раз, пока он снова не появится
        #: Проигравшего не прервать: он досчитывает сам, и 08.11 это занимало 10–19 с. Следующим фразам — свои потоки.
        self._pool = cf.ThreadPoolExecutor(max_workers=8, thread_name_prefix="stt")

    @classmethod
    def from_env(cls, available: Optional[dict] = None, **given) -> "SttChain":
        """Цепочка по ``RBX_STT_ORDER``; ``available`` — имя → провайдер (тесты), иначе ключи из окружения. ``given`` —
        им: ``pack`` обоим, остальное Яндексу — он считает, во что встал."""
        if available is None:
            available = {"minimax": MiniMaxSTT.maybe_from_env(given.get("pack")), "yandex": YandexSTT.maybe_from_env(**given)}
        order = [n.strip().lower() for n in os.environ.get("RBX_STT_ORDER", "minimax,yandex").split(",") if n.strip()]
        chosen = [available.get(name) for name in order]
        return cls(chosen, short_s=_env_float("RBX_STT_SHORT_S", 3.0),
                   short_per_hour=int(_env_float("RBX_STT_SHORT_PER_HOUR", 30)),
                   empty_wait_s=_env_float("RBX_STT_EMPTY_WAIT_S", EMPTY_WAIT_S),
                   gain_max=_env_float("RBX_STT_GAIN_MAX", GAIN_MAX))

    def names(self) -> List[str]:
        return [p.name for p in self.providers]

    def lines(self) -> List[tuple]:
        return [p.line() for p in self.providers]

    def _call(self, provider, pcm: bytes) -> str:
        """Один провайдер; 429 — ещё одна попытка через ``limited_retry_s`` (лимит MiniMax транзиентный)."""
        try:
            return provider.recognize(pcm)
        except SttError as exc:
            if exc.kind != "limited" or len(self.providers) > 1:
                raise  # есть запасной — не ждём, сразу к нему
            time.sleep(self.limited_retry_s)
            return provider.recognize(pcm)

    def _early_allowed(self, notes: list) -> bool:
        """Можно ли запустить запасного сразу: таких запусков не больше ``short_per_hour`` за последний час."""
        now = self.clock()
        while self._early and now - self._early[0] >= 3600:
            self._early.popleft()
        if len(self._early) >= self.short_per_hour:
            if not self._early_out:
                notes.append(f"короткие фразы: запас {self.short_per_hour} в час вышел — запасной по молчанию первого")
            self._early_out = True
            return False
        self._early.append(now)
        self._early_out = False
        return True

    def _answered(self, futures, wait: Optional[float]) -> set:
        """Кто ответил; ждать не дольше ``wait``. Молчат подозрительно долго — сторож проверит сеть: нет её — всё, что
        ждёт облако, оборвут, и ответ придёт сразу, хоть и отказом."""
        soon = min(self.hedge_s or 2.0, 60.0 if wait is None else wait)
        done, _ = cf.wait(list(futures), timeout=soon, return_when=cf.FIRST_COMPLETED)
        if not done and wait != soon:
            station_net.PACE.hurry()
            done, _ = cf.wait(list(futures), timeout=None if wait is None else wait - soon,
                              return_when=cf.FIRST_COMPLETED)
        return done

    def hear(self, pcm: bytes, rush: bool = False) -> Heard:
        """Распознать фразу. ``rush`` — колонку звали, человек ждёт ответа: сразу к быстрому (``swift``), а нет такого — к
        двоим. Фраза не прошла ни к кому, хотя связь казалась быстрой, — значит, узкая."""
        heard = self._heard(pcm, rush)
        if heard.error == "offline" and not station_net.PACE.lost:
            station_net.PACE.strained()
        return heard

    def _heard(self, pcm: bytes, rush: bool) -> Heard:
        t0 = steady()
        if not self.providers:
            return Heard(error="error", notes=("нет ни одного провайдера STT",))
        notes: list = []
        errors: list = []
        futures: dict = {}
        queue = list(self.providers)
        empty = ""  # кто первым ответил пусто, пока спрошен кто-то ещё
        empty_until = 0.0

        audio = loud(pcm, self.gain_max)  # облаку — погромче: на тихий звук MiniMax отвечает пусто
        hedge_s = station_net.PACE.wait(self.hedge_s)
        slow = station_net.PACE.slow
        alone = (rush or slow) and any(getattr(provider, "swift", False) for provider in queue)
        if alone:
            queue.sort(key=lambda provider: not getattr(provider, "swift", False))

        def launch() -> None:
            provider = queue.pop(0)
            futures[self._pool.submit(self._call, provider, audio)] = provider

        def heard(text: str, provider: str) -> Heard:
            for other in futures:  # проигравший: результат не нужен (поток досчитает сам)
                other.cancel()
            return Heard(text=text, provider=provider, seconds=steady() - t0, notes=tuple(notes))

        launch()
        length = seconds_of(pcm)
        if alone:
            notes += ["связь медленная: спрошен один"] * slow
        elif queue and rush:
            launch()
        elif queue and 0 < length <= self.short_s and self._early_allowed(notes):
            notes.append(f"короткая фраза {length:.1f} с: {queue[0].name} сразу")
            launch()
        while futures:
            if empty:
                wait = max(0.0, empty_until - steady())
            else:
                wait = hedge_s if queue and hedge_s > 0 else None
            done = self._answered(futures, wait)
            if not done and empty:  # второй слов не дал за отведённое — тишина
                late = ", ".join(provider.name for provider in futures.values())
                notes.append(f"пусто у {empty}, {late} молчит {self.empty_wait_s:.1f} с — тишина")
                return heard("", empty)
            if not done:  # первый молчит — зовём следующего параллельно, ждём того, кто ответит раньше
                notes.append(f"хедж: {futures[next(iter(futures))].name} молчит {hedge_s:.1f} с → "
                             f"{queue[0].name}")
                launch()
                continue
            for future in done:
                provider = futures.pop(future)
                try:
                    text = future.result()
                except SttError as exc:
                    errors.append(exc.kind)
                    notes.append(f"{provider.name}: {exc.kind} {exc.detail}".strip())
                    if queue and not futures and not empty:
                        launch()
                    continue
                except Exception as exc:  # noqa: BLE001 — сбой провайдера не роняет хост
                    errors.append("error")
                    notes.append(f"{provider.name}: {type(exc).__name__}")
                    if queue and not futures and not empty:
                        launch()
                    continue
                if text:
                    if empty:
                        notes.append(f"пусто у {empty}, слова у {provider.name}")
                    return heard(text, provider.name)
                if not futures:  # пусто, и больше никто не спрошен — тишина (запасного ради неё не зовём)
                    return heard("", empty or provider.name)
                if not empty:  # пусто, но запрос второму уже ушёл — дождаться его слов
                    empty, empty_until = provider.name, steady() + self.empty_wait_s
        if empty:  # первый ответил пусто, остальные отказали — всё равно тишина, а не сбой
            return heard("", empty)
        if errors and all(e == "limited" for e in errors):
            kind = "limited"
        elif errors and all(e == "offline" for e in errors):
            kind = "offline"
        else:
            kind = "error"
        return Heard(error=kind, seconds=steady() - t0, notes=tuple(notes))
