"""Дорога до Telegram через сервер в интернете: ссылка на него — ``vless://``, ``naive+https://`` или ``hysteria2://`` —
или подписка, адрес, по которому лежит целый список таких ссылок.

Проход на своей машине живёт, пока у неё есть интернет: 31.12 он пропал, и бот замолчал. А в подписке серверов много: не
ответил один — идём следующим.

Ходит программа ``assets/tunnel/tunnel`` (исходник — ``tools/tunnel``). Она открывает на самой колонке дверь — порт на
``127.0.0.1``, за которым Telegram, — и сама выбирает сервер. Шифрует и проверяет собеседника по-прежнему колонка
(:mod:`station_telegram`): серверы видят только шифр. Ссылка — это пароль: в журнал и на страницу она не попадает."""

from __future__ import annotations

import base64
import collections
import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional
from urllib.parse import unquote, urlsplit

import station_net
from station_words import plural, quoted

PROGRAM = "assets/tunnel/tunnel"
#: Подписку перечитываем раз в сутки: серверы в ней меняются. Не отвечает ни один — раз в десять минут.
FRESH_S, AGAIN_S = 86400.0, 600.0
#: Столько ждём подписку и столько байт в ней бывает; столько — пока программа откроет дверь.
READ_S, BODY_MOST, OPEN_S = 20.0, 1 << 20, 5.0
#: Больше проходов и подписок не нужно, а больше серверов — тесно в памяти колонки.
DOORS_MOST, LISTS_MOST, LINKS_MOST = 4, 4, 100
#: Чем кончилась дорога, по-человечески. Слова — программы.
TROUBLES = {
    "link": "в ссылке чего-то не хватает", "kind": "такого сервера я не умею", "silent": "сервер не отвечает",
    "tls": "сертификат сервера не подходит", "password": "пароль не подошёл", "reality": "ключ сервера не подошёл",
    "web": "вместо туннеля отвечает сайт", "nowhere": "сервер впускает, но до Telegram не доводит",
    "authorities": "у колонки нет списка сертификатов"}
NOT_A_WAY = ("Не понял. Сюда — ссылка на сервер (vless://, naive+https:// или hysteria2://), подписка (https://…) или "
             "адрес и порт своей машины: 10.1.1.9:8443.")

_SCHEME = r"(?:vless|naive\+https|hysteria2|hy2)://"
#: Одно от другого отделяет строка или начало следующего: в имени сервера, после «#», бывают и пробелы, и запятые.
_PIECES = re.compile(rf"[\r\n]+|(?<![\w+])(?={_SCHEME}|https?://)", re.IGNORECASE)
_LINK = re.compile(rf"{_SCHEME}[^\s#]+(?:#.*)?", re.IGNORECASE)
#: Адрес страницы — с путём, а «https://10.1.1.9:8443/» — просто проход.
_LIST = re.compile(r"https?://[^\s/?#]+(?:/[^\s?#]+|/?\?)[^\s#]*", re.IGNORECASE)
_DOOR = re.compile(r"[\w-]+(?:\.[\w-]+)*(?::\d{1,5})?", re.ASCII)
#: В чат шлют и обычные страницы, а подписку бот стирает: это пароль. Она видна по адресу, «…/sub/…», или так и названа.
_SUBSCRIPTION = re.compile(r"https?://\S*\bsub(?:scri\w+)?\b|^\W*(?:(?:вот|это|моя|наша|новая) )*подписка\W+http",
                           re.IGNORECASE)


class Ways(NamedTuple):
    """Дороги, которые вписал человек."""

    doors: tuple = ()  # проходы — адрес и порт своей машины, с которой Telegram виден
    links: tuple = ()  # ссылки на серверы
    lists: tuple = ()  # подписки

    def __str__(self) -> str:
        """Так они лежат на диске: по одной на строке."""
        return "\n".join((*self.links, *self.lists, *self.doors))

    def shown(self) -> str:
        """Так — на странице: без паролей."""
        return "\n".join((*map(masked, self.links + self.lists), *self.doors))


def masked(address: str) -> str:
    """Адрес без пароля: ``vless://…@host:443#Имя``, ``https://host/…``."""
    scheme, host, name = re.match(r"([\w+]+://)(?:[^/?#]*@)?([^/?#]*)[^#]*(#.*)?", address).groups("")
    return f"{scheme}{host}/…" if scheme.lower().startswith("http") else f"{scheme}…@{host}{name}"


def _found(written: str) -> tuple:
    """Ссылки, подписки и всё остальное, что было вокруг них."""
    links, lists, rest = [], [], []
    for piece in _PIECES.split(written):
        piece = piece.strip(" ,;\t")
        for kind, found in ((_LINK, links), (_LIST, lists)):
            if whole := kind.match(piece):
                found.append(whole[0].rstrip(" ,;"))
                piece = piece[whole.end():]
                break
        rest += filter(None, re.split(r"[,;\s]+", piece))
    return links, lists, rest


def ways(written: str, known: Ways = Ways()) -> Optional[Ways]:
    """Дороги, которые вписали, хоть вперемешку. ``known`` — прежние: со страницы они возвращаются без паролей. Не
    понять — ``None``."""
    links, lists, doors = _found(written)
    before = {masked(one): one for one in known.links + known.lists}
    links, lists = ([before.get(one, one) for one in some] for some in (links, lists))
    doors = [re.sub(r"^https?://|/$", "", one) for one in doors]
    if not all(map(_DOOR.fullmatch, doors)) or any("…" in one.partition("#")[0] for one in links + lists):
        return None
    found = Ways(*(tuple(dict.fromkeys(some)) for some in (doors, links, lists)))
    return found if len(found.doors) <= DOORS_MOST and len(found.lists) <= LISTS_MOST else None


def thrown(words: str) -> Optional[Ways]:
    """Боту бросили ссылку на сервер или подписку: дороги из неё. Обычная страница или просто слова — ``None``."""
    links, lists, _ = _found(words)
    lists = lists if _SUBSCRIPTION.search(words) else []
    return Ways(links=tuple(links), lists=tuple(lists[:LISTS_MOST])) if links or lists else None


def listed(body: str) -> list:
    """Ссылки из подписки: по одной на строке, а всё вместе — обычно в base64."""
    if "://" not in body:
        packed = re.sub(r"[\s=]", "", body).replace("-", "+").replace("_", "/")
        with contextlib.suppress(ValueError):
            body = base64.b64decode(packed + "=" * (-len(packed) % 4), validate=True).decode("utf-8", "replace")
    return [line for line in map(str.strip, body.splitlines()) if re.match(r"[\w+]+://", line)]


def fetched(url: str, door: str = "") -> str:
    """Что лежит по адресу. ``door`` — дверь, за которой он виден, если сам не открывается. Не вышло — ``OSError``."""
    import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

    logging.getLogger("httpx").setLevel(logging.WARNING)  # сама она пишет адреса целиком, а этот — пароль
    host, where, body = urlsplit(url).netloc.rpartition("@")[2], {}, b""
    if door:
        url = url.replace(host, door, 1)
        where = {"headers": {"Host": host}, "extensions": {"sni_hostname": host.partition(":")[0]}}
    try:
        with station_net.steady("Client", httpx.Timeout(READ_S)) as client, client.stream(
                "GET", url, follow_redirects=True, **where) as got:
            if got.status_code != 200:
                raise OSError(f"HTTP {got.status_code}")
            for part in got.iter_bytes():
                body += part
                if len(body) > BODY_MOST:
                    raise OSError("там что-то большое, не подписка")
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise OSError(type(exc).__name__) from None
    return body.decode("utf-8", "replace")


class Tunnel:
    """Дверь на самой колонке, а за ней — место ``to``. Открывается, когда спросят её адрес (:meth:`door`)."""

    def __init__(self, base: Path, log: Callable[[str], None], given: Ways, lists: Optional[dict] = None, *,
                 to: str = "api.telegram.org:443", start=subprocess.Popen, fetch=fetched, clock=time.monotonic) -> None:
        """``lists`` — что лежало в подписках в прошлый раз: адрес → ссылки."""
        self._base, self._log, self._given, self._to = base, log, given, to
        self._start, self._fetch, self._clock = start, fetch, clock
        self.lists = {url: links for url, links in (lists or {}).items() if url in given.lists}
        self.learned: Callable[[], None] = lambda: None  # в подписках — новое
        self._lock, self._read_at = threading.RLock(), float("-inf")
        self._work: Optional[subprocess.Popen] = None
        self._door = ""
        self._sent: collections.deque = collections.deque()  # списки, о которых программа ещё не отозвалась
        self.server = ""  # каким сервером идём; пусто — пока никаким
        self.trouble = ""  # почему никаким, словами

    def __str__(self) -> str:
        return f"сервер «{self.server}»" if self.server else "туннель"

    @property
    def links(self) -> list:
        """Все серверы, до которых мы умеем дойти."""
        every = [*self._given.links, *(link for url in self._given.lists for link in self.lists.get(url, ()))]
        return [link for link in dict.fromkeys(every) if _LINK.match(link)][:LINKS_MOST]

    def door(self) -> str:
        """Адрес двери; пусто — идти нечем. Упала программа — поднимется снова."""
        if station_net.PACE.gone:
            return ""
        with self._lock:
            patience = FRESH_S if self.links and not self.trouble else AGAIN_S
            if self._given.lists and self._clock() - self._read_at > patience:
                self._read_at = self._clock()
                if self.links:  # пока читаем новый список, ходим по прежнему
                    threading.Thread(target=self.read, daemon=True).start()
                else:
                    self.read()
            if self.links and (self._work is None or self._work.poll() is not None):
                self._open()
            return self._door

    def read(self) -> None:
        """Перечитать подписки. Не открылась — остаётся прежний список."""
        came = False
        for url in self._given.lists:
            body = self._body(url)
            came, links = came or bool(body), listed(body)
            with self._lock:
                if not links or links == self.lists.get(url):
                    continue
                self.lists = {**self.lists, url: links}
                self._give()
            self._log(f"✈ подписка: {len(links)} {plural(len(links), 'сервер', 'сервера', 'серверов')}")
            self.learned()
        if not self.links:
            kinds = sorted({link.partition(":")[0] for links in self.lists.values() for link in links})
            self.trouble = (f"таких серверов, как в подписке, я не умею: {', '.join(kinds)}" if kinds
                            else "по адресу подписки лежит что-то другое" if came else "подписка не открылась")

    def _body(self, url: str) -> str:
        try:
            return self._fetch(url)
        except OSError as exc:
            self._log(f"✈ подписка не открылась: {exc}")
        if not self.server:
            return ""
        # Адреса подписок закрывают раньше, чем серверы: тогда за новым списком — через прежний.
        place = urlsplit(url)
        port = place.port or (443 if place.scheme.lower() == "https" else 80)
        through = Tunnel(self._base, lambda _line: None, Ways(links=tuple(self.links)),
                         to=f"{place.hostname}:{port}", start=self._start)
        try:
            return self._fetch(url, through.door())
        except OSError:
            return ""
        finally:
            through.close()

    def _open(self) -> None:
        import certifi  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

        program, self._door, self._sent = self._base / PROGRAM, "", collections.deque()
        nice, opened = ["nice", "-n", "10"] if shutil.which("nice") else [], threading.Event()
        try:
            if not os.access(program, os.X_OK):
                program.chmod(0o755)  # обновление кладёт файлы без права запуска
            self._work = self._start([*nice, str(program), self._to, certifi.where()], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as exc:
            return self._failed("программа туннеля не запускается", f"{type(exc).__name__}: {exc}")
        threading.Thread(target=self._listen, args=(self._work, self._sent, opened), daemon=True).start()
        self._give()
        if not opened.wait(OPEN_S) or not self._door:
            self.close()
            self._failed("программа туннеля не запускается", "двери нет")

    def _give(self) -> None:
        """Сказать программе, какими серверами ходить: ссылки по строке, пустая — конец. Не в доводах: их видит всякий,
        кто смотрит список программ."""
        links = self.links
        self._sent.append(links)
        self._tell(*links, "")

    def pass_by(self) -> None:
        """Сервер впустил, а разговор замер. Он выиграл бы и снова: пусть программа ставит его последним."""
        self._log("✈ туннель: разговор замер — беру другой сервер")
        with self._lock:
            self._tell("-")

    def _tell(self, *lines: str) -> None:
        work = self._work
        if work:
            with contextlib.suppress(OSError, ValueError):  # упала — новой дадим всё сразу
                work.stdin.write("".join(f"{line}\n" for line in lines).encode())
                work.stdin.flush()

    def _listen(self, work: subprocess.Popen, sent: collections.deque, opened: threading.Event) -> None:
        """Что говорит программа: где дверь, каким сервером пошла и почему не вышло. Слушать надо, пока она жива: не
        станет слушателя — и она рано или поздно встанет."""
        links: list = []
        with work.stdout:
            for line in work.stdout:
                try:
                    said = json.loads(line)
                    if "door" in said:
                        self._door = f"127.0.0.1:{said['door']}"
                        opened.set()
                    elif "ways" in said:
                        links = sent.popleft()
                    elif "open" in said:
                        way, took = said["way"], said["open"] / 1000
                        self.server, self.trouble = _name(links[way]), ""
                        self._log(f"✈ туннель: сервер {way + 1} из {len(links)}, за {took:.1f} с")
                    elif "trouble" in said:
                        self._failed(TROUBLES.get(said["trouble"], said["trouble"]), said["detail"])
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    self._log(f"✈ туннель: не понял программу: {type(exc).__name__}")
        opened.set()  # не открыла и ушла

    def _failed(self, trouble: str, detail: str) -> None:
        """Дороги нет. В журнал — раз на беду, а не раз в четверть минуты; имена серверов — в кавычках."""
        if trouble != self.trouble:
            self._log(f"✈ туннель: {trouble} {quoted(detail)}")
        self.server, self.trouble = "", trouble

    def close(self) -> None:
        """Закончился её ввод — программа уходит сама."""
        with self._lock:
            work, self._work, self._door = self._work, None, ""
        if work is None:
            return
        with contextlib.suppress(OSError):
            work.stdin.close()
        try:
            work.wait(2)
        except subprocess.TimeoutExpired:
            work.kill()
            work.wait(2)


def _name(link: str) -> str:
    """Имя сервера: оно после «#», а не написали — адрес."""
    address, _, name = link.partition("#")
    return unquote(name).strip() or re.sub(r"^.*@|[/?].*$", "", address)
