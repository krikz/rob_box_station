"""DuckSidian: сводка о тратах, оценках или мастерской — голосом дома или карточкой в личный чат тому, кто её попросил.

Колонка сама ходит к DuckSidian (https://github.com/GOODWORKRINKZ/DuckSidian, docs/igorek.md, контракт v1): меняет
одноразовый код из его лички на ключ пары, держит длинный опрос и забирает то, что человек разрешил там нажатием.
Человек спрашивает и здесь («сколько мы потратили в прошлом месяце?»), но ответ придёт только после его подтверждения.

Одна пара — один человек и его личный чат с колонкой. Голосов колонка не различает, поэтому при нескольких парах вопрос
вслух она не примет: спросят из своего чата. Код, ключ и содержимое не попадают ни в журнал, ни к модели; ключ лежит
только в ``duck.json`` (0600). Что не вывелось сразу, второй раз не появится: DuckSidian отдаёт каждую вещь один раз."""

from __future__ import annotations

import contextlib
import json
import os
import random
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional
from urllib.parse import urlsplit

#: Длинный опрос DuckSidian держит до 50 с, клиент ждёт дольше; остальные запросы — ответ сразу.
WAIT_S, POLL_S, CALL_S = 50, 60.0, 10.0
#: После сбоя спрашиваем всё реже, до минуты; отключили выходы — раз в пять минут.
AGAIN_S, BACKOFF_MOST, SHUT_S = 1.0, 60.0, 300.0
SPEECH_MOST, QUESTION_MOST, CARD_MOST, TTL_MOST = 600, 240, 3500, 60.0
#: Что колонка умеет сейчас. Рамка — когда она в домашней сети и подтверждает показ, телевизор — никогда сам.
TARGETS = ("voice", "chat")
#: Адрес DuckSidian этого дома: сам он выдаёт команду без адреса — «свяжи с DuckSidian код».
SETTING = "RBX_DUCK_URL"
PAIRS_MOST = 4
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CODE = re.compile(r"[A-Za-z0-9_-]{24}")

#: «Свяжи с DuckSidian https://адрес код»: адрес нужен один раз, дальше колонка помнит его. Код — с учётом регистра.
_PAIR = re.compile(r"\W*(?:свяжи|свяжись|привяжи|привяжись)\s+(?:с|к)\s+(?:duck\s?sidian|дак\s?сид\w*)\b"
                   r"(?P<rest>.*)", re.I | re.S)
_UNPAIR = re.compile(r"\W*(?:отвяжи|отвяжись|забудь)\s+(?:от\s+)?(?:duck\s?sidian|дак\s?сид\w*)\W*", re.I)
#: Вопросы, которые DuckSidian умеет разобрать: оценки, траты, где лежит. «Спроси у DuckSidian …» — любой.
_NAMED = re.compile(r"\W*(?:спроси|узнай|уточни)\s+(?:у\s+)?(?:duck\s?sidian|дак\s?сид\w*)\W+(?P<what>.+)", re.I | re.S)
_ASKS = re.compile(
    r"\bкак(?:ие|ая|ой|ово|ая у\w*)?\b.*\b(?:оценк|успеваемост|пятёрк|пятерк|четвёрк|четверк|двойк)\w*"
    r"|\bсколько\b.*\b(?:оцен|пятёр|пятер|четвёр|четвер|двоек)\w*|\bуспеваемост\w*\b"
    r"|\b(?:сколько|на что)\b.*\b(?:потрат|трат|расход|израсход)\w*|\b(?:наши|мои) (?:траты|расходы)\b"
    r"|\bгде (?:лежит|лежат|у нас)\b", re.I | re.S)

_PENDING = ("Подтверди в DuckSidian, и я отвечу.", "Жду твоего подтверждения в DuckSidian.")
_IN_CHAT = ("Подтверди в DuckSidian — отправлю в твой чат.", "Как подтвердишь в DuckSidian, пришлю в твой чат.")
_OFFLINE = ("DuckSidian не отвечает. Спроси чуть позже.", "Не могу дозвониться до DuckSidian. Попробуй позже.")
_SHUT = ("DuckSidian пока не разрешает мне такие вопросы: включи их там в /igorek.",)
_SOON = ("Слишком часто: спроси ещё раз через четверть минуты.",)
_GONE = ("Связь с DuckSidian отозвана. Чтобы связать снова, возьми там новый код.",)
_WHOSE = ("У меня несколько связей с DuckSidian. Спроси из своего чата со мной, чтобы я знал, чья.",)
_HOW = ("Возьми команду в DuckSidian: /igorek → Связать колонку. Она вида «свяжи с DuckSidian https://адрес код», "
        "код живёт три минуты.")
_WHERE = ("Код вижу, а адреса DuckSidian ещё не знаю. Возьми новый код и пришли их вместе: «свяжи с DuckSidian "
          "https://адрес код». Адрес нужен один раз.")


class DuckError(Exception):
    """DuckSidian не ответил."""


class Pair(NamedTuple):
    """Связь одного человека: его имя и чат с колонкой, адрес DuckSidian, ключ, номер связи и что ему разрешено."""

    who: str
    chat: int
    url: str
    token: str
    pair_id: str
    targets: tuple


def line() -> Callable[..., tuple]:
    """Запрос к DuckSidian: адрес, метод, тело, ключ, срок → (код, ответ или ``None``). Ни тело, ни ключ, ни адрес с
    параметрами никуда не пишутся: параметров у адреса нет вовсе."""
    import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

    client = httpx.Client(limits=httpx.Limits(max_keepalive_connections=PAIRS_MOST + 1))

    def post(url: str, method: str, body: dict, token: str = "", seconds: float = CALL_S) -> tuple:
        try:
            answer = client.post(f"{url}/v1/igorek/{method}", json=body, timeout=seconds,
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
        except httpx.HTTPError as exc:
            raise DuckError(type(exc).__name__) from None
        try:
            told = answer.json() if answer.content else None
        except ValueError:
            told = None
        return answer.status_code, told if isinstance(told, dict) else None

    return post


def address(words: str) -> str:
    """Адрес из команды: только ``https`` и без пути. Не адрес — пусто."""
    parts = urlsplit(words.strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.fragment:
        return ""
    return f"https://{parts.netloc}" if parts.path in ("", "/") else ""


class Duck:
    """Связи с DuckSidian. ``say`` — сказать дома и дождаться конца: ``spoken``, ``busy`` или ``failed``; ``card`` —
    отдать карточку в личный чат: приняли ли."""

    def __init__(self, base: Path, log: Callable[[str], None], *, dial=line, clock=time.monotonic,
                 pause=time.sleep) -> None:
        self._path, self._log, self._dial = base / "duck.json", log, dial
        self._clock, self._pause = clock, pause
        self._lock, self._post = threading.RLock(), None
        self._say: Callable[[str, float, bool], str] = lambda _line, _until, _asked: "failed"
        self._card: Callable[[int, str], bool] = lambda _chat, _text: False
        self._started = False
        self._pairs = self._read()

    @property
    def pairs(self) -> tuple:
        return tuple(self._pairs)

    def _read(self) -> list:
        try:
            rows = json.loads(self._path.read_text(encoding="utf-8")).get("pairs", [])
            return [Pair(str(one["who"]), int(one["chat"]), str(one["url"]), str(one["token"]), str(one["pair_id"]),
                         tuple(one["targets"])) for one in rows if address(str(one.get("url") or ""))]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return []

    def _keep(self, pairs: list) -> None:
        """Ключи — личное: файл только хозяину колонки."""
        with self._lock:
            self._pairs = pairs
            fresh = self._path.with_suffix(".new")
            fresh.unlink(missing_ok=True)
            with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as book:
                json.dump({"pairs": [pair._asdict() for pair in pairs]}, book, ensure_ascii=False)
            os.replace(fresh, self._path)

    def _call(self, url: str, method: str, body: dict, token: str = "", seconds: float = CALL_S) -> tuple:
        self._post = self._post or self._dial()
        return self._post(url, method, body, token, seconds)

    # ---------------------------------------------------------------- связать и отвязать: личный чат

    def private(self, who: str, chat: int, words: str) -> Optional[str]:
        """Команда из личного чата, которую не должны видеть ни журнал, ни модель. Не она — ``None``."""
        if _UNPAIR.fullmatch(words):
            return self._unpair(who)
        found = _PAIR.fullmatch(words)
        if not found:
            return None
        rest = found["rest"].split()
        url = next((site for word in rest if (site := address(word))), "") or next(
            (pair.url for pair in self._pairs if pair.who == who), "") or next(
            (pair.url for pair in self._pairs), "") or address(os.environ.get(SETTING, ""))
        code = next((word for word in rest if _CODE.fullmatch(word)), "")
        if not url or not code:
            return _WHERE if code else _HOW if not url else f"Код не подошёл. {_HOW}"
        return self._pair(who, chat, url, code)

    def _pair(self, who: str, chat: int, url: str, code: str) -> str:
        others = [pair for pair in self._pairs if pair.who != who]
        if len(others) >= PAIRS_MOST:
            return f"Больше {PAIRS_MOST} связей не поместится."
        try:
            status, told = self._call(url, "pair", {"code": code, "targets": list(TARGETS)})
        except DuckError as exc:
            self._log(f"🦆 связать не вышло: {exc}")
            return random.choice(_OFFLINE)
        token, number = str((told or {}).get("token") or ""), str((told or {}).get("pair_id") or "")
        if status != 201 or not _ID.fullmatch(number) or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", token):
            self._log(f"🦆 связать не вышло: ответ {status}")
            return ("Код не подошёл: он истёк, уже использован или эта колонка занята. Возьми новый в DuckSidian, "
                    "/igorek → Связать колонку." if status == 403 else random.choice(_OFFLINE))
        targets = tuple(one for one in TARGETS if one in (told.get("targets") or ()))
        pair = Pair(who, chat, url, token, number, targets)
        self._keep([*(one for one in self._pairs if one.who != who), pair])
        self._log(f"🦆 связь {number}: есть")
        if self._started:
            self._poll_in_background(pair)
        return (f"Связал. Номер связи — {number}: сверь его в DuckSidian и включи там, что мне можно: "
                f"голос, карточки в этот чат, вопросы. Отвязать — «отвяжи DuckSidian».")

    def _unpair(self, who: str) -> str:
        if not any(pair.who == who for pair in self._pairs):
            return "Ты с DuckSidian не связан."
        self._keep([pair for pair in self._pairs if pair.who != who])
        self._log("🦆 связь забыта по просьбе")
        return "Забыл ключ. Отозвать его и у DuckSidian: /igorek → Отвязать."

    # ---------------------------------------------------------------- вопрос

    def asks(self, words: str) -> bool:
        """Вопрос, который понимает DuckSidian. Связи нет — это не к нему."""
        return bool(self._pairs) and bool(_NAMED.fullmatch(words) or _ASKS.search(words))

    def question(self, words: str, who: str = "") -> Optional[str]:
        """Передать вопрос; ответ придёт позже, после подтверждения. ``None`` — DuckSidian его не понял: пусть модель.
        ``who`` — кто пишет в чат; пусто — спросили вслух."""
        named = _NAMED.fullmatch(words)
        what = " ".join((named["what"] if named else words).split())[:QUESTION_MOST]
        mine = [pair for pair in self._pairs if pair.who == who] if who else list(self._pairs)
        if not mine:
            return f"Ты с DuckSidian ещё не связан. {_HOW}" if named else None
        if len(mine) > 1:
            return random.choice(_WHOSE)
        pair = mine[0]
        wanted = "chat" if who else "voice"
        target = wanted if wanted in pair.targets else next(iter(pair.targets), "")
        if not target:
            return random.choice(_SHUT)
        body = {"request_id": secrets.token_urlsafe(9), "question": what, "targets": [target]}
        try:
            status, told = self._call(pair.url, "query", body, pair.token)
        except DuckError as exc:
            self._log(f"🦆 вопрос не дошёл: {exc}")
            return random.choice(_OFFLINE)
        self._log(f"🦆 вопрос: {status} {str((told or {}).get('status') or '')}".rstrip())
        if status == 202:
            return random.choice(_PENDING if target == "voice" else _IN_CHAT)
        if status == 200:
            clarify = told and told.get("status") == "clarify" and str(told.get("speech") or "").strip()
            return clarify[:SPEECH_MOST] if clarify else None
        if status == 401:
            self._forget(pair)
            return random.choice(_GONE)
        return random.choice(_SHUT if status == 403 else _SOON if status == 429 else _OFFLINE)

    # ---------------------------------------------------------------- опрос и доставка

    def start(self, say: Callable[[str, float, bool], str], card: Callable[[int, str], bool]) -> None:
        self._say, self._card, self._started = say, card, True
        for pair in self._pairs:
            self._poll_in_background(pair)

    def _poll_in_background(self, pair: Pair) -> None:
        threading.Thread(target=self._poll, args=(pair,), daemon=True, name=f"duck-{pair.pair_id}").start()

    def _alive(self, pair: Pair) -> bool:
        return pair in self._pairs

    def _poll(self, pair: Pair) -> None:
        delay = AGAIN_S
        while self._alive(pair):
            try:
                status, told = self._call(pair.url, "next", {"wait": WAIT_S}, pair.token, POLL_S)
            except DuckError:
                status, told = 0, None
            received = self._clock()
            if not self._alive(pair):
                return  # отвязали, пока ждали: пришедшее уже не наше
            if status == 200 and told:
                delay = AGAIN_S
                self._deliver(pair, told, received)
            elif status == 204:
                delay = AGAIN_S
            elif status == 401:
                self._forget(pair)
                self._card(pair.chat, random.choice(_GONE))
                return
            else:
                if status:
                    self._log(f"🦆 опрос: {status}")
                self._pause(SHUT_S if status == 403 else delay)
                delay = AGAIN_S if status == 403 else min(BACKOFF_MOST, 2 * delay)

    def _deliver(self, pair: Pair, packet: dict, received: float) -> None:
        """Вывести одну вещь туда, куда её разрешили, — или честно сказать, что не вышло. Второй попытки нет."""
        number, target = str(packet.get("request_id") or ""), str(packet.get("target") or "")
        if not _ID.fullmatch(number):
            return
        try:
            ttl = min(TTL_MOST, max(0.0, float(packet.get("ttl_s") or 0)))
        except (TypeError, ValueError):
            ttl = 0.0
        until, asked = received + ttl, bool(packet.get("in_reply_to"))
        done = "failed"
        try:
            if packet.get("status") != "ok" or target not in pair.targets or self._clock() > until:
                done = "failed"
            elif target == "voice":
                speech = " ".join(str(packet.get("speech") or "").split())
                done = self._say(speech, until, asked) if 0 < len(speech) <= SPEECH_MOST else "failed"
            elif target == "chat":
                card = packet.get("card") if isinstance(packet.get("card"), dict) else {}
                lines = [str(one) for one in card.get("lines") or () if str(one).strip()]
                words = "\n".join(filter(None, [str(card.get("title") or "").strip(), *lines]))
                done = "sent" if 0 < len(words) <= CARD_MOST and self._card(pair.chat, words) else "failed"
        except Exception as exc:  # noqa: BLE001 — что бы ни случилось с выводом, квитанция нужна
            self._log(f"🦆 вывести не вышло: {type(exc).__name__}")
        self._log(f"🦆 {target or 'неизвестно куда'}: {done}")
        self._ack(pair, number, done)

    def _ack(self, pair: Pair, number: str, done: str) -> None:
        for delay in (0, 2.0):
            if delay:
                self._pause(delay)
            with contextlib.suppress(DuckError):
                status, _ = self._call(pair.url, "ack", {"request_id": number, "status": done}, pair.token)
                if status == 401:
                    self._forget(pair)
                return  # 409 — первую квитанцию уже приняли, а ответ потерялся

    def _forget(self, pair: Pair) -> None:
        self._log(f"🦆 связь {pair.pair_id} отозвана")
        self._keep([one for one in self._pairs if one != pair])
