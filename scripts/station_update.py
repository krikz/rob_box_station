"""Обновление колонки с GitHub по тегу (Шифу 07.11: «обновление колонки с гита», голосом «проверь обновление»).

Тянется код колонки — релиз (тег) ``krikz/rob_box_station``: ``scripts/*.py``, ``assets/``. Промпт и настройки
пользователя (``prompts/``, ``settings.json``, ``.env``) не трогаются. Токен не нужен: репозиторий публичный, а
негодный токен не мешает — чтение повторяется анонимно (``_get``). Токен на чтение (``GITHUB_TOKEN`` в ``.env``)
нужен, только если репозиторий закроют.

Что нового и что скачать, сказано в одном файле — списке выпуска ``release.json`` (:meth:`Updater.about`): его собирает
CI (``tools/build_release.py``), а отдаёт GitHub без счёта запросов. У API их шестьдесят в час на адрес, а адрес у
мобильной связи один на многих. Нет списка — выпуск старше v0.27.0 или репозиторий закрыт — спрашиваем API, как раньше.
Перед установкой — проверка места: новые файлы, прежние в ``prev/`` и запас. Мало — уходит прошлая версия и прежнее
ядро (с нынешними колонка уже прожила), а ради нового ядра — и кеши Питона, и только потом отказ словами. Прежнее ядро
уходит и само, когда новая версия прожила десять минут.
Качаются только изменившиеся файлы (:meth:`Updater._new_only`): в дороге связь рвётся раз в минуту, а выпуск одним
куском — пять мегабайт сначала. Не вышло — архив целиком, как раньше. Оборвавшийся файл продолжается с того же места
(``_HALF``), а оборвалось всё — колонка докачает сама, когда связь вернётся (:meth:`Updater.owe`): 1.01 в машине она
дважды попросила повторить просьбу, а ядро, полтора мегабайта одним куском, каждый раз начинала сначала.
Порядок: старые файлы → ``prev/``, новые — на место, ``VERSION`` = тег, перезапуск хоста. Сторож (отдельный процесс,
``setsid``) взводится хостом **в момент перезапуска** (``arm_watchdog``) и через ``WATCH_S`` проверяет метку
``/tmp/rbx_update_ok`` (хост ставит её, когда слушает и прожил 30 с); нет метки — возвращает ``prev/`` и
перезапускает хост. Ядро по пину тега скачивается вместе с выпуском, до того как тронут хоть один файл, и ждёт
перезапуска в ``core.next``; колонку обновили не так — ядро скачает сам старт.
"""
import gzip
import hashlib
import http.client
import io
import json
import math
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from time import monotonic, sleep
from typing import Callable, Iterator, Optional, Tuple

from station_keep import settle
from station_words import words_of

REPO = os.environ.get("RBX_UPDATE_REPO", "krikz/rob_box_station")
OK_MARK = Path("/tmp/rbx_update_ok")
WATCH_S = 90
CORE_ASSET, LIST = "station-core.tar.gz", "release.json"
#: Просили обновиться, а до какой версии, узнать не дала связь (:meth:`Updater.owe`).
NEWEST = "последняя"
CORE_ENV = Path("scripts/dialogue/.env")
#: Файл, без которого ядро — не ядро: по нему видно, что архив распаковался целиком и тот.
CORE_HEART = Path("src/rob_box_dialog/rob_box_dialog/turn.py")
CORE_STAGE_S = 30  # оставляем время на старт и 30 с проверки старому сторожу
#: Сеть у колонки домашняя: 27.12 имя гитхаба нашлось с третьего раза, а установка сдавалась на первом. Столько раз
#: пробуем, столько секунд между попытками, и дольше стольких секунд не начинаем новую.
TRIES, AGAIN_S, PATIENCE_S = 5, 3.0, 45.0
UPDATED = ("scripts/", "assets/")  # что берётся из релиза (scripts/*.py кладутся в корень установки)
#: Файлы выпуска по одному — мимо API: у того шестьдесят запросов в час на адрес, а адрес у мобильной связи один на
#: многих. Столько качаем разом.
RAW, AT_ONCE = "https://raw.githubusercontent.com", 4
#: Что пришло до обрыва: адрес → (метка файла у сервера, начало файла). Читаем по стольку байт.
_HALF: dict = {}
CHUNK = 32 * 2**10
#: Просили обновиться, а связь оборвалась: столько секунд это за колонкой. Пробует она раз в ``SOON_S``, а не приходит
#: ни байта — всё реже, до ``RARELY_S``.
OWED_S, SOON_S, RARELY_S = 3 * 3600.0, 15.0, 240.0
#: Сколько оставить свободным после установки: колонке ещё писать журнал, память и фразы. Сколько нужно ядру с этим
#: запасом и какая доля от его файлов ложится на диск: он сжимает сам, 8,1 МБ занимают 5,0 (замер 28.12).
SPARE, CORE_ROOM, PACKED = 1 * 2**20, 7 * 2**20, 0.65
#: Столько секунд новая версия живёт рядом с прежним ядром.
SETTLED_S = 600.0
#: Библиотеки, без которых ядро обходится с 0.7.386 — со своим клиентом модели. Рунтайм ставят один раз, и на прежних
#: колонках они лежат до сих пор.
CORE_CHAT = Path("src/rob_box_llm/rob_box_llm/chat_api.py")
SPENT = ("annotated_types", "httpcore2", "httpx2", "jiter", "openai", "pydantic", "pydantic_core", "truststore",
         "typing_inspection")


def _get(url: str, token: str, accept: str = "application/vnd.github+json") -> bytes:
    """Прочитать URL с GitHub. Негодный токен не валит чтение: публичный репозиторий отдаётся и без него."""
    headers = {"Accept": accept, "User-Agent": "rbx-station", "Accept-Encoding": "gzip"}
    if token:  # закрытый репо — токен на чтение; открытый — без токена (лимит GitHub 60 запросов в час)
        headers["Authorization"] = f"Bearer {token}"
    try:
        return _read(url, headers)
    except urllib.error.HTTPError as exc:
        # 08.11: в поле токена оказался отозванный токен — GitHub отвечал 401, и обновление «не проверялось».
        # Публичный репозиторий читается анонимно, поэтому повторяем без заголовка; закрытый отдаст 404.
        if not token or exc.code not in (401, 403):
            raise
        return _read(url, {name: value for name, value in headers.items() if name != "Authorization"})


def _read(url: str, headers: dict) -> bytes:
    """Ответ сервера. Имя не нашлось или соединение повисло — ещё раз; отказ сервера — сразу наружу."""
    began = monotonic()
    for left in reversed(range(TRIES)):
        try:
            return _fetch(url, headers)
        except urllib.error.HTTPError:
            raise
        except (OSError, http.client.HTTPException):  # и ответ, оборванный на середине
            if not left or monotonic() - began > PATIENCE_S:
                raise
            sleep(AGAIN_S)
    raise AssertionError  # сюда не доходит: последняя попытка отвечает или падает


def _fetch(url: str, headers: dict) -> bytes:
    """Один запрос. Файл, который в прошлый раз оборвался, — с того же места, если он у сервера всё тот же. Сверяем метку
    сами: на ``If-Range`` со слабой меткой, а сжатому GitHub даёт такую, он отвечает файлом с начала."""
    import ssl  # noqa: PLC0415

    import certifi  # noqa: PLC0415

    mark, begun = _HALF.pop(url, ("", b""))
    rest = {"Range": f"bytes={len(begun)}-"} if begun else {}
    req = urllib.request.Request(url, headers={**{k: v for k, v in headers.items() if k != "Authorization"}, **rest})
    if "Authorization" in headers:
        req.add_unredirected_header("Authorization", headers["Authorization"])
    try:
        answer = urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context(cafile=certifi.where()))
    except urllib.error.HTTPError as exc:
        if begun and exc.code == 416:  # такого места в файле уже нет
            raise ConnectionError("остатка нет, файл сменился") from exc
        raise
    except (OSError, http.client.HTTPException):
        if begun:
            _HALF[url] = (mark, begun)
        raise
    with answer as r:
        if r.status == 206 and r.headers.get("ETag") != mark:
            raise ConnectionError("файл на сервере сменился")
        data, left = bytearray(begun if r.status == 206 else b""), r.length  # длины сервер мог и не назвать — None
        try:
            while left != 0 and (piece := r.read1(CHUNK if left is None else min(CHUNK, left))):
                data += piece
                left = None if left is None else left - len(piece)
            if left:
                raise http.client.IncompleteRead(b"", left)
        except (OSError, http.client.HTTPException):
            if r.headers.get("ETag") and data:
                _HALF[url] = (r.headers["ETag"], bytes(data))
            raise
        return gzip.decompress(data) if r.headers.get("Content-Encoding") == "gzip" else bytes(data)


def _blob_sha(data: bytes) -> str:
    """Имя содержимого у гита: тот ли это файл, видно, и не скачивая его."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 — так его считает гит


def _release_file(tag: str, name: str) -> str:
    """Файл, приложенный к релизу, по прямой ссылке — мимо API. Без тега — к последнему."""
    return f"https://github.com/{REPO}/releases/{f'download/{tag}' if tag else 'latest/download'}/{name}"


class Spoiled(OSError):
    """Скачалось не то, что обещал список выпуска."""


class NoRoom(OSError):
    """На диске не хватает места."""


def _core_ref(core: Path) -> str:
    try:
        lines = (core / "SOURCE").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return ""
    return next((line.removeprefix("ref ") for line in lines if line.startswith("ref ")), "")


def _extract_core(raw: bytes, target: Path, ref: str) -> None:
    """Распаковать только обычные файлы бандла в отдельный каталог."""
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        members = tar.getmembers()
        if shutil.disk_usage(target.parent).free < PACKED * sum(m.size for m in members) + SPARE:
            raise NoRoom("не хватает места для ядра")
        for member in members:
            rel = PurePosixPath(member.name)
            if (not member.isfile() or rel.parts[:2] != ("rbx", "core") or len(rel.parts) < 3
                    or ".." in rel.parts or "\\" in member.name or ":" in member.name or rel.name == ".env"):
                raise ValueError(f"недопустимый файл ядра: {member.name}")
            dest = target.joinpath(*rel.parts[2:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as incoming, dest.open("xb") as out:
                shutil.copyfileobj(incoming, out)
    if _core_ref(target) != ref or not (target / CORE_HEART).is_file():
        raise ValueError(f"архив ядра не соответствует пину {ref}")


def _put(dest: Path, data: bytes) -> None:
    """Файл — на место целиком: записан рядом и переименован, права прежние. Поверх писать нельзя: своё ухо и ``echo``
    работают всё время, а работающую программу Linux перезаписать не даёт («Text file busy») — v0.3.2 из-за этого сама
    не обновлялась. Переименование её не трогает: она доработает со своим файлом."""
    fresh = dest.with_name(f"{dest.name}.new")
    try:
        fresh.write_bytes(data)
        with open(fresh, "rb+") as file:
            os.fsync(file.fileno())  # иначе после обрыва питания вместо кода — пустой файл: station_keep
        if dest.exists():
            shutil.copymode(dest, fresh)
        fresh.replace(dest)
    finally:
        fresh.unlink(missing_ok=True)


class Updater:
    def __init__(self, base: Path, token: Callable[[], str], log: Callable[[str], None]) -> None:
        self.base, self.token, self.log = base, token, log
        self._pieces: dict = {}  # отпечаток → файл выпуска, который уже скачался
        self._raw: Tuple[str, bytes] = ("", b"")  # выпуск, который скачался целиком
        self._list: dict = {}  # список выпуска, о котором спрашивали последним
        self._about: Tuple[str, dict] = ("", {})  # а без списка — что о релизе рассказал API
        #: Дозвалась ли до GitHub в прошлый раз: «обновлений нет» — ответ, а «не ответил» — ещё нет.
        self.reached = True
        self._staged = ""  # его ядро: лежит в ``core.next``
        self._owed: Tuple[str, float] = ("", 0.0)  # что просили поставить — и до какого часа это за колонкой
        self._one = threading.Lock()  # качает кто-то один: по просьбе или сама

    def current(self) -> str:
        try:
            return (self.base / "VERSION").read_text(encoding="utf-8").strip() or "без версии"
        except OSError:
            return "без версии"

    def sync_core(self) -> bool:
        """На первом старте после OTA поставить ядро именно из релиза запущенного хоста."""
        pin = self.base / "core_ref.txt"
        if not pin.is_file():  # установленный вручную стенд без пина
            return False
        ref = pin.read_text(encoding="utf-8").strip()
        if not ref:
            raise ValueError("пустой пин ядра")
        core, previous = self.base / "core", self.base / "core.prev"
        if not core.exists() and _core_ref(previous):
            previous.rename(core)  # прерывание между двумя rename
        if _core_ref(core) == ref:
            return False
        if _core_ref(previous) == ref:
            return self.restore_core()
        version, ready = self.current(), self.base / "core.next"
        if _core_ref(ready) == ref:  # скачано вместе с выпуском
            self._switch_core(ready)
        else:
            began = monotonic()
            with tempfile.TemporaryDirectory(prefix=".core-stage-", dir=self.base) as stage:
                candidate = Path(stage) / "core"
                self._download_core(version, ref, candidate)
                if monotonic() - began > CORE_STAGE_S or self.current() != version:
                    raise TimeoutError("окно обновления ядра истекло")
                self._switch_core(candidate)
        self.log(f"⬆ ядро диалога: {ref} из {version}")
        return True

    def _download_core(self, version: str, ref: str, target: Path) -> None:
        """Ядро ``ref`` из релиза ``version`` — в каталог ``target``."""
        tag = urllib.parse.quote(version, safe="")
        root = f"https://api.github.com/repos/{REPO}/releases"
        token = self.token()
        listed = self.about(version).get("core") or {}
        if listed.get("ref") == ref:
            url, digest = _release_file(tag, CORE_ASSET), f"sha256:{listed['sha256']}"
        else:
            if self._about[0] != tag:
                self._about = (tag, json.loads(_get(f"{root}/tags/{tag}", token)))
            asset = next((asset for asset in self._about[1]["assets"] if asset["name"] == CORE_ASSET), None)
            if asset is None:
                raise ValueError(f"в релизе {tag} нет {CORE_ASSET}")
            url, digest = f"{root}/assets/{int(asset['id'])}", asset.get("digest")
        self._room(CORE_ROOM, "core.prev")  # не prev/: на первом старте им откатывает сторож
        self._forget_compiled(CORE_ROOM)
        raw = _get(url, token, "application/octet-stream")
        if digest != "sha256:" + hashlib.sha256(raw).hexdigest():
            raise ValueError("SHA-256 архива ядра не совпадает с релизом")
        _extract_core(raw, target, ref)

    def _stage_core(self, tag: str, raw: bytes) -> None:
        """Ядро нового выпуска — рядом, в ``core.next``: на перезапуск сеть уже не нужна. То же ядро, что стоит или
        стояло до него, скачивать незачем."""
        ready = self.base / "core.next"
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tar:
            pins = [tar.extractfile(m).read() for m in tar.getmembers() if m.name.endswith("/scripts/core_ref.txt")]
        ref = pins[0].decode("utf-8").strip() if pins else ""
        if ref and ref == self._staged == _core_ref(ready):  # скачано заранее (:meth:`bring`)
            return
        shutil.rmtree(ready, ignore_errors=True)
        if ref and ref not in (_core_ref(self.base / "core"), _core_ref(self.base / "core.prev")):
            try:
                self._download_core(tag, ref, ready)
            except BaseException:
                shutil.rmtree(ready, ignore_errors=True)
                raise
            self._staged = ref

    def restore_core(self) -> bool:
        previous = self.base / "core.prev"
        if not _core_ref(previous):
            return False
        self._switch_core(previous)
        self.log(f"⬆ ядро диалога: возвращено {_core_ref(self.base / 'core')}")
        return True

    def settle(self) -> None:
        """Новая версия прижилась: прежнее ядро больше не понадобится, а места на диске мало."""
        if (self.base / "core.prev").exists():
            shutil.rmtree(self.base / "core.prev", ignore_errors=True)
            self.log("⬆ версия прижилась — прежнее ядро убрано")
        site = self.base / "site"
        spent = [path for name in SPENT for path in (site / name, *site.glob(f"{name}-*.dist-info")) if path.exists()]
        if spent and (self.base / "core" / CORE_CHAT).is_file():
            for path in spent:
                shutil.rmtree(path, ignore_errors=True)
            self.log(f"⬆ библиотеки, которые ядру больше не нужны, убраны: {len(spent)} каталогов")

    def cramped(self) -> bool:
        """Прежнее ядро ещё рядом, а места в обрез: кеши Питона для нового, три с половиной мегабайта, подождут, пока прежнее
        уйдёт (:meth:`settle`). 2.01 в репетиции обновления с новым ядром на первом старте осталось 116 КБ."""
        return (self.base / "core.prev").exists() and shutil.disk_usage(self.base).free < CORE_ROOM

    def _switch_core(self, candidate: Path) -> None:
        core, previous = self.base / "core", self.base / "core.prev"
        env = (core if core.exists() else previous) / CORE_ENV
        if env.is_file() and env != candidate / CORE_ENV:
            (candidate / CORE_ENV).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(env, candidate / CORE_ENV)
        settle()  # ядро и ключи — на флешку раньше, чем их имена поменяются местами
        with tempfile.TemporaryDirectory(prefix=".core-swap-", dir=self.base) as scratch:
            saved = Path(scratch) / "previous"
            if previous.exists():
                previous.rename(saved)
            try:
                if core.exists():
                    core.rename(previous)
                (saved if candidate == previous else candidate).rename(core)
            except OSError:
                if not core.exists() and previous.exists():
                    previous.rename(core)
                if saved.exists():
                    saved.rename(previous)
                raise

    def about(self, tag: str = "") -> dict:
        """Список выпуска ``tag``, а без тега — последнего: версия, «что нового», отпечатки файлов и ядра. Списка у выпуска
        нет — пусто. Связи нет — ``OSError``."""
        if tag and self._list.get("tag") == tag:
            return self._list
        try:
            told = json.loads(_get(_release_file(tag, LIST), "", "*/*"))
        except urllib.error.HTTPError as exc:
            self.log(f"⬆ списка выпуска {tag or 'последнего'} нет: {exc.code}")
            return {}
        except ValueError:  # страница провайдера вместо файла
            return {}
        if not (isinstance(told, dict) and str(told.get("tag", "")).startswith("v") and told.get("files")):
            return {}
        self._list = told
        return told

    def latest(self) -> Tuple[Optional[str], str]:
        """(новый тег или None, фраза) для опубликованного релиза с загруженным ядром."""
        try:
            newest = self.about().get("tag") or self._newest_by_api()
            self.reached = True
        except Exception as exc:  # noqa: BLE001
            self.log(f"⬆ проверка обновления: {type(exc).__name__}: {exc}")
            code, token = getattr(exc, "code", None), self.token()
            self.reached = code in (401, 404) or code == 403 and bool(token)
            if not token and code == 404:  # закрытый репо без токена GitHub отвечает 404
                return None, "Репозиторий закрытый: для обновлений впиши токен гитхаба на странице настроек."
            if token and code in (401, 403):
                return None, "Гитхаб не принял токен: очисти поле с токеном или впиши рабочий."
            return None, "Не смог проверить обновление: гитхаб не ответил."
        if not newest:
            return None, "Опубликованных обновлений с ядром пока нет."
        current = self.current()
        if not newer_than(newest, current):
            return None, f"Обновлений нет, у меня версия {current}."
        notes = self.notes(newest)
        return newest, (f"Есть новая версия {newest}, у меня {self.current()}."
                        + (f" Что нового: {notes}" if notes else ""))

    def _newest_by_api(self) -> str:
        releases = json.loads(_get(f"https://api.github.com/repos/{REPO}/releases?per_page=20", self.token()))
        names = [r["tag_name"] for r in releases
                 if not (r.get("draft") or r.get("prerelease")) and r.get("tag_name", "").startswith("v")
                 and any(a.get("name") == CORE_ASSET and a.get("state") == "uploaded" and a.get("digest")
                         for a in r.get("assets", ()))]
        return max(names, key=version_key, default="")

    def news(self) -> str:
        """«Какая у тебя версия?», «чему ты научился?»: что стоит сейчас и что в ней нового."""
        current = self.current()
        if not current.startswith("v"):
            return "Номера версии у меня нет: ставили вручную."
        if self.owed:
            return f"У меня версия {current}, докачиваю {self.owed}."
        notes = self.notes(current)
        return f"У меня версия {current}." + (f" Что нового: {notes}" if notes else "")

    def notes(self, tag: str) -> str:
        """«Что нового» — описание аннотированного тега (пишется для людей, Шифу 07.11); нет — пусто."""
        try:
            listed = self.about(tag)
            if listed:
                return str(listed.get("notes", ""))[:400]
            ref = json.loads(_get(f"https://api.github.com/repos/{REPO}/git/ref/tags/{tag}", self.token()))
            if ref.get("object", {}).get("type") != "tag":
                return ""
            obj = json.loads(_get(ref["object"]["url"], self.token()))
            return " ".join(str(obj.get("message", "")).split())[:400]
        except Exception as exc:  # noqa: BLE001
            self.log(f"⬆ описание {tag} не прочитано: {type(exc).__name__}")
            return ""

    def owe(self, tag: str) -> None:
        """Просили поставить, а связь оборвалась: докачать, когда она вернётся. Пусто — ничего не должна."""
        self._owed = (tag, monotonic() + OWED_S)

    @property
    def owed(self) -> str:
        """Какой выпуск за колонкой; просили давно — уже никакой."""
        tag, until = self._owed
        return tag if monotonic() < until else ""

    def bring(self) -> bool:
        """Скачать выпуск, который за колонкой, и его ядро, не тронув ни одного файла: поставить его потом — дело секунд, и
        сеть не нужна. По одному файлу за раз: по узкой связи тем временем и разговаривают. Виновата не связь — качать
        больше нечего, а почему не ставится, скажет :meth:`install`. Нового, оказалось, и нет — ничего и не должна."""
        with self._one:
            if self.owed == NEWEST:
                found, _phrase = self.latest()
                if not self.reached:
                    return False
                self._owed = (found or "", self._owed[1])
            tag = self.owed
            if not tag:
                return False
            try:
                self._stage_core(tag, self._release(tag, at_once=1))
            except (NoRoom, tarfile.TarError):
                pass
            except Exception as exc:  # noqa: BLE001 — сеть: не вышло сейчас — позже
                self.log(f"⬆ {tag} ещё не здесь, пришло {self.come // 1024} КБ: {type(exc).__name__}: {exc}")
                return False
            return True

    @property
    def come(self) -> int:
        """Сколько байт уже пришло: прибавилось — связь живая, и ждать дольше незачем."""
        return (sum(map(len, self._pieces.values())) + sum(len(begun) for _mark, begun in _HALF.values())
                + len(self._raw[1]))

    def _release(self, tag: str, at_once: int = 0) -> bytes:
        """Архив выпуска — один раз: между «скачано» и «поставлено» пройдёт и час."""
        if self._raw[0] != tag:
            whole = (f"https://api.github.com/repos/{REPO}/tarball/{tag}" if self.token() else
                     f"https://codeload.github.com/{REPO}/tar.gz/refs/tags/{urllib.parse.quote(tag)}")
            self._raw = (tag, self._new_only(tag, at_once or AT_ONCE) or _get(whole, self.token(), "*/*"))
        return self._raw[1]

    def install(self, tag: str) -> str:
        """:meth:`_install`, а поставила или отказала совсем — больше ничего не должна, и скачанное не нужно."""
        with self._one:
            said = self._install(tag)
            if said:  # пусто — виновата связь
                self._pieces.clear()
                self._raw, self._staged, self._owed = ("", b""), "", ("", 0.0)
            return said

    def _install(self, tag: str) -> str:
        """Скачать тег, отложить старое в ``prev/``, поставить новое. Сторожа отката взводит хост при перезапуске.

        Файлы пишутся по одному поверх старых. Сбой посреди (битый архив, запись не прошла) — всё, что успели
        тронуть, возвращается (:meth:`_undo`), ``VERSION`` прежняя, фраза — отказ: до 07.12 исключение уходило
        наружу, хост падал со смесью версий на диске, а сторож отката не взводился вовсе."""
        try:
            raw = self._release(tag)
        except Exception as exc:  # noqa: BLE001 — сеть не роняет хост (07.11: тайм-аут codeload уронил хост)
            self.log(f"⬆ {tag} не скачана: {type(exc).__name__}: {exc}")
            return ""
        try:
            need = self._changes(raw) + SPARE
            free = self._room(need, "prev", "core.prev")
            if free < need:
                free = self._forget_compiled(need)
            if free < need:  # Шифу 07.11: «надо проверять, что места хватает»
                self.log(f"⬆ {tag} не поставлена: свободно {free / 2**20:.1f} МБ, нужно {need / 2**20:.1f} МБ")
                return (f"Не хватает места для обновления: нужно {math.ceil(need / 2**20)} мегабайт, "
                        f"свободно {free // 2**20}.")
            self._stage_core(tag, raw)
        except tarfile.TarError as exc:
            self.log(f"⬆ {tag} не поставлена: {type(exc).__name__}: {exc}")
            return "Не смог поставить обновление: архив не распаковался. Осталась прежняя версия."
        except NoRoom as exc:
            self.log(f"⬆ {tag} не поставлена: {exc}")
            return f"Не хватает места для обновления: ядру нужно {CORE_ROOM // 2**20} мегабайт."
        except Exception as exc:  # noqa: BLE001 — ни один файл ещё не тронут
            self.log(f"⬆ ядро для {tag} не скачано: {type(exc).__name__}: {exc}")
            return ""
        prev = self.base / "prev"
        shutil.rmtree(prev, ignore_errors=True)
        prev.mkdir()
        touched: list = []  # (файл, был ли он до установки) — в порядке записи, для отката
        try:
            for dest, data in self._files(raw):
                self._replace(prev, dest, data, touched)
            count = len(touched)
            self._replace(prev, self.base / "VERSION", (tag + "\n").encode("utf-8"), touched)
        except Exception as exc:  # noqa: BLE001 — колонка должна остаться на прежней версии, а не на смеси двух
            self._undo(prev, touched)
            self.log(f"⬆ {tag} не поставлена: {type(exc).__name__}: {exc} — прежние файлы возвращены")
            return "Не смог поставить обновление: архив не распаковался. Осталась прежняя версия."
        settle()  # и ``prev/``: из него колонка вернётся, если новая версия не поднимется
        OK_MARK.unlink(missing_ok=True)
        self.log(f"⬆ поставлена {tag}: {count} файлов, старое — в prev/")
        return f"Обновляюсь до {tag}, через минуту вернусь."

    def _new_only(self, tag: str, at_once: int) -> Optional[bytes]:
        """Архив из одних изменившихся файлов выпуска: какие они, видно по списку с отпечатками. Скачанное до обрыва не
        пропадает — следующая попытка продолжит. Не дали списка или самих файлов — ``None``: возьмём архив целиком."""
        try:
            listed = self.about(tag).get("files") or {}
            rows = [{"path": path, "sha": sha} for path, sha in listed.items() if path.startswith(UPDATED)]
            if not rows:
                listing = json.loads(_get(
                    f"https://api.github.com/repos/{REPO}/git/trees/{urllib.parse.quote(tag)}?recursive=1", self.token()))
                rows = [row for row in listing["tree"] if row["type"] == "blob" and row["path"].startswith(UPDATED)]
                if listing.get("truncated") or not rows:
                    return None
            new = [row for row in rows if self._own_sha(row["path"]) != row["sha"]]
            with ThreadPoolExecutor(at_once) as crowd:
                try:
                    pieces = list(crowd.map(lambda row: self._piece(tag, row["path"], row["sha"]), new))
                except BaseException:
                    crowd.shutdown(wait=False, cancel_futures=True)  # остальных не ждать: связи нет и для них
                    raise
        except (urllib.error.HTTPError, ValueError, KeyError, TypeError) as exc:  # лимит, чужой тег, не список — не связь
            self.log(f"⬆ по одному файлу не вышло: {type(exc).__name__} — беру архив целиком")
            return None
        except Spoiled as exc:  # продолжать незачем: в следующий раз будет то же
            self._list = {}
            self.log(f"⬆ по одному файлу не вышло: {exc} — беру архив целиком")
            return None
        except (OSError, http.client.HTTPException) as exc:
            if self._pieces:  # связь оборвалась, а часть уже здесь: пять мегабайт сначала не помогут
                self.log(f"⬆ {tag}: связь оборвалась, скачано файлов {len(self._pieces)} — продолжу с них")
                raise
            self.log(f"⬆ по одному файлу не вышло: {type(exc).__name__} — беру архив целиком")
            return None
        self.log(f"⬆ {tag}: новых файлов {len(new)} из {len(rows)}, {sum(map(len, pieces)) / 1024:.0f} КБ")
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as tar:
            for row, data in zip(new, pieces):
                info = tarfile.TarInfo(f"{tag}/{row['path']}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return out.getvalue()

    def _own_sha(self, path: str) -> str:
        """Отпечаток того файла, что стоит; нет его — пусто."""
        try:
            return _blob_sha((self.base / path.removeprefix("scripts/")).read_bytes())
        except OSError:
            return ""

    def _piece(self, tag: str, path: str, sha: str) -> bytes:
        """Один файл выпуска — с проверкой, что он тот самый."""
        if sha not in self._pieces:
            data = _get(f"{RAW}/{REPO}/{urllib.parse.quote(tag)}/{urllib.parse.quote(path)}", self.token(), "*/*")
            if _blob_sha(data) != sha:
                raise Spoiled(f"{path} скачался не тем")
            self._pieces[sha] = data
        return self._pieces[sha]

    def _files(self, raw: bytes) -> Iterator[tuple]:
        """Что ставится из архива: куда и что."""
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tar:
            for m in tar.getmembers():
                rel = m.name.split("/", 1)[1] if "/" in m.name else ""
                if m.isfile() and rel.startswith(UPDATED) and ".." not in rel:
                    yield self.base / rel.removeprefix("scripts/"), tar.extractfile(m).read()

    def _changes(self, raw: bytes) -> int:
        """Сколько байт займёт установка: новые файлы и прежние в ``prev/``. Те, что не изменились, не в счёт. До
        v0.6.2 требовалось 3× архива + 2 МБ, и 27.12 колонка с 7,6 МБ свободных не поставила бы и правку в строку."""
        return sum(len(data) + (dest.stat().st_size if dest.exists() else 0) for dest, data in self._files(raw)
                   if not (dest.exists() and dest.read_bytes() == data))

    def _room(self, need: int, *spare: str) -> int:
        """Сколько свободно. Мало — убрать ``spare``: прошлую версию, прежнее ядро — откат к ним уже не нужен."""
        for past in spare:
            if shutil.disk_usage(self.base).free < need and (self.base / past).exists():
                self.log(f"⬆ места мало — убираю {past}")
                shutil.rmtree(self.base / past, ignore_errors=True)
        return shutil.disk_usage(self.base).free

    def _forget_compiled(self, need: int) -> int:
        """Тесно — убрать кеши Питона у нынешнего ядра и библиотек: новому ядру прежние не подойдут, а что ещё
        пригодится, Питон соберёт на старте сам. Отдаёт, сколько стало свободно. 31.12 на колонке было свободно 3,4 МБ,
        ядро просило 4,1, а кешей на ней лежало двенадцать — на флешке это семь."""
        if (free := shutil.disk_usage(self.base).free) >= need:
            return free
        caches = [cache for part in ("core", "site") for cache in (self.base / part).rglob("__pycache__")]
        for cache in caches:
            shutil.rmtree(cache, ignore_errors=True)
        if caches:
            self.log(f"⬆ места мало — убраны кеши Питона, каталогов: {len(caches)}")
        return shutil.disk_usage(self.base).free

    def _replace(self, prev: Path, dest: Path, data: bytes, touched: list) -> None:
        """Записать файл установки: прежний — в ``prev/`` (его же берёт сторож отката), запись — в ``touched``
        ДО записи на диск: оборванная запись тоже должна откатиться. Тот же самый файл не трогаем."""
        existed = dest.exists()
        if existed and dest.read_bytes() == data:
            return
        if existed:
            backup = prev / dest.relative_to(self.base)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, backup)
        touched.append((dest, existed))
        dest.parent.mkdir(parents=True, exist_ok=True)
        _put(dest, data)

    def _undo(self, prev: Path, touched: list) -> None:
        """Вернуть всё, что установка успела тронуть: прежние файлы — из ``prev/``, новые — убрать."""
        for dest, existed in reversed(touched):
            try:
                if existed:
                    _put(dest, (prev / dest.relative_to(self.base)).read_bytes())
                else:
                    dest.unlink(missing_ok=True)
            except OSError as exc:
                self.log(f"⬆ откат: {dest.name} не вернулся: {exc}")

    def arm_watchdog(self) -> None:
        """Взвести сторожа отката. Зовёт хост в момент перезапуска, а не распаковка.

        08.11 на 10.1.1.141: сторож спал с момента распаковки и за 90 с не дождался метки — потому что в это же
        окно попала озвучка «Обновляюсь до …» (56 с на тормозящем MiniMax), перезапуск и 30 с до метки. Откат
        съел удачную установку. Теперь окно начинается там, где колонка уже всё сказала.
        """
        self._watchdog()

    def _watchdog(self) -> None:
        """Отдельный процесс: нет метки здоровья за ``WATCH_S`` от перезапуска — вернуть ``prev/`` и перезапустить."""
        # сначала остановить: программы, которые хост держит запущенными, поверх не перезаписать
        script = (f"sleep {WATCH_S}; [ -f {OK_MARK} ] && exit 0; /etc/init.d/S99zzzrbxhost stop; sleep 2; "
                  f"cp -a {self.base}/prev/. {self.base}/ && echo \"$(date) откат обновления\" >> /tmp/station.log; "
                  "/etc/init.d/S99zzzrbxhost restart")
        subprocess.Popen(["setsid", "sh", "-c", script], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def version_key(tag: str) -> list[int]:
    """Числа тега ``vX.Y.Z`` для сравнения. Нечисловая часть — ноль, не догадка о порядке."""
    return [int(part) if part.isdigit() else 0 for part in tag[1:].split(".")]


def newer_than(candidate: str, current: str) -> bool:
    """``True``, только если опубликованный тег новее установленного. Совпал или старше — не катим."""
    if not candidate.startswith("v") or not current.startswith("v"):
        return False
    return version_key(candidate) > version_key(current)


def offer_suffix(tag: "Optional[str]", command: str) -> str:
    """Хвост фразы «проверь»: код предлагает поставить, только если тег новее. Иначе пусто."""
    return " Скажи «Игорёк, обновись», чтобы поставить." if tag and command == "check" else ""


def install_phrase(installed: str) -> str:
    """Фраза после попытки поставить. Пустой результат установки — отказ, не «обновился»."""
    return installed or "Не смог скачать обновление, попробуй позже."


def should_restart(installed: str) -> bool:
    """Перезапуск только если установка сама сказала, что поставила. Отказ и пусто — хост живёт дальше."""
    return installed.startswith("Обновляюсь")


#: О ней самой, а не о новостях: «что нового?» без «ты» — вопрос к модели.
_NEWS = re.compile(
    r"(?:(?:а|и|ну|скажи|расскажи|слушай) )*(?:"
    r"какая (?:у тебя |сейчас |стоит |твоя )*верси\w+(?: у тебя| стоит| сейчас| прошивки)*"
    r"|(?:что|чему)(?: ты| тебя| у тебя| в тебе| теперь| нового| новому| новенького| еще| уже| сегодня| за ночь"
    r"| ночью)*"
    r" (?:научил(?:ся|ась|и)|умеешь нового|умеешь новенького|появилось|изменилось|поменялось|улучшили)"
    r"(?: ты| тебя| у тебя| в тебе| нового| новому| новенького| сегодня| за ночь| после обновления)*"
    r"|(?:что|чего) (?:ты )?нового (?:ты )?(?:теперь )?(?:умеешь|можешь|знаешь)"
    r"|что нового (?:у тебя|в тебе|в (?:этой |новой |последней )?(?:версии|прошивке)))")


def asks_news(text: str) -> bool:
    """Спросили, какая она теперь: на это модель отвечала «всё по-старому» и «номер версии я не знаю» (29.12)."""
    return bool(_NEWS.fullmatch(" ".join(words_of(text))))


#: Что стоит рядом с «обновись» и ничего к нему не прибавляет.
_NEAR = frozenset("а ну и да же уже теперь сейчас давай давайте пожалуйста быстро быстренько ты тебе нам пора надо нужно "
                  "можешь можно будем срочно сам еще раз снова".split())


#: Передумали: «не обновляйся», «отмени обновление».
_NOT_NOW = re.compile(r"(?:(?:а|и|ну|нет|всё|все|лучше|пока|давай|пожалуйста|уже|сейчас|потом) )*"
                      r"(?:не (?:надо |нужно |стоит )?обновля(?:йся|ться|й|ть)(?: обновление)?"
                      r"|(?:отмени|останови|отложи|прекрати|брось) обновлени\w+"
                      r"|обновлени\w+ (?:не (?:надо|нужно)|отмени|отложи))"
                      r"(?: (?:пока|сейчас|пожалуйста|лучше|потом|уже|сегодня))*")


def told_not_to(text: str) -> bool:
    """Просят не обновляться: та, что должна докачать выпуск сама (:meth:`Updater.owe`), бросает."""
    return bool(_NOT_NOW.fullmatch(" ".join(words_of(text))))


def update_command(text: str) -> str:
    """«проверь обновление» → ``check`` (сказать, что нового, не ставить); «обновись» → ``install``; иначе ``""``.
    Шифу 07.11: сначала Игорёк проверяет и рассказывает, что нового, ставит — по отдельной просьбе.

    Облако пишет «обновись» и как «обновить»: 1.01 модель в ответ попросила повторить «точно». Больше ничего не сказано —
    значит, о ней самой: «обнови прогноз погоды» — нет."""
    low, words = text.lower().replace("ё", "е"), words_of(text)
    if "обнов" not in low or "не" in words:
        return ""
    rest = [word for word in words if word not in _NEAR]
    if len(rest) == 1:
        return "check" if rest[0].startswith("обновлен") else "install"
    if any(w in low for w in ("обновись", "обновляйся", "поставь обновлен", "установи обновлен", "обнови себя")):
        return "install"
    return "check" if any(w in low for w in ("провер", "есть ли", "какие", "что нового")) else ""
