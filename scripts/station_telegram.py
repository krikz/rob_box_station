"""Чат с колонкой в Telegram: «Игорёк, передай маме, что я поел» приходит ей туда, а её ответ колонка скажет дома.

Бота заводит хозяин: @BotFather даёт ему токен, токен вписывают на странице «Телеграм». Там же — кто живёт дома: у
каждого своя ссылка на чат, и пока её не открыли, бот с человеком не говорит. Чужим он отвечает отказом.

Пишут ему, как сказали бы вслух: «что играет?», «погаси лампу», — ответ придёт текстом, а о лампе — и снимком с неё.
Чтобы прозвучало дома: «передай маме, что буду в семь», «скажи всем: еду домой» — или ответить на то, что пришло из
дома; «произнеси по-китайски „как дела“» колонка скажет сама. А голосовое прозвучит само — тем голосом, каким записано;
письма из дома тоже приходят с записью. По картинке колонка нарисует на лампе, а спросят о ней — ответит
(:mod:`station_sight`).

Telegram бывает не виден — из дома, а с телефона и подавно. Тогда нужна другая дорога: сервер по ссылке, подписка с
целым их списком (:mod:`station_tunnel`) или проход — своя машина, с которой он виден. Впишут их на странице или бросят
боту в чат, а живую колонка находит сама (:func:`line`). Шифрует и проверяет собеседника всё равно она: кто бы ни стоял
посередине, видит он только шифр. Токен, имена, чаты и дороги лежат в ``telegram.json`` (0600)."""

from __future__ import annotations

import collections
import contextlib
import json
import logging
import re
import secrets
import struct
import threading
import time
import traceback
import zlib
from pathlib import Path
from typing import Callable, Iterable, NamedTuple, Optional

import station_nap
import station_net
import station_smiles
import station_tunnel
from station_keep import keep_json
from station_lamp_ask import after_picture
from station_mail import CREW_TO, DAY, LETTERS_MOST, Mail, asked, whom_of
from station_sight import Seen
from station_tunnel import Tunnel, Ways
from station_words import quoted

HOST = "api.telegram.org"
#: Столько Telegram держит вопрос «что нового», пока ответить нечего; после сбоя спрашиваем снова через столько.
HOLD_S, AGAIN_S = 50, 15.0
#: Столько ждём соединения. Закрытый Telegram молчит, а человек на странице ждёт: без срока — больше двух минут. А
#: туннель за это время перебирает серверы: ему — дольше.
CONNECT_S, SEARCH_S = 8.0, 20.0
#: Сколько раз стучимся с ответом. Только пока соединения не было: оборвалось позже — ответ мог и уйти, а два одинаковых
#: хуже, чем ни одного.
KNOCKS, SHUT = 3, ("ConnectTimeout", "ConnectError")
#: Как часто смотреть, нет ли писем из дома и не прозвучало ли письмо домой.
CARRY_S = 3.0
#: Письмо старше — с часом, в который его сказали.
LATE_S = 600.0
#: Столько загорается на лампе новая картинка: раньше снимать её рано.
LIT_S = 1.0
#: Голосовое длиннее дома не дослушают.
VOICE_MOST_S = 60
#: Картинку берём такой ширины, не больше: связь бывает плохой. А на трёхстах точках из пятерых, прижавшихся щеками,
#: зрячая модель насчитала шестерых (замер 01.01).
PICTURE_MOST = 800
PEOPLE_MOST, NAME_MOST = 12, 24
#: Так начинается письмо из дома: ответили на него — значит, вслух. А так — от бригады, и ответ ей.
HOME, CREW = "🏠 ", "✉ "
HELLO = ("Я {name}, домашняя колонка. Пиши мне, как сказал бы вслух: «что играет?», «погаси лампу», «поставь таймер "
         "на десять минут».\n\nЧтобы я сказал это дома голосом: «передай маме, что буду в семь», «скажи всем: еду "
         "домой». Прозвучит — отмечу 👌. А когда дома скажут «{name}, передай {whom}…», я напишу сюда, и ответ на "
         "такое письмо тоже прочту вслух, даже если это смайлик.\n\nЗапишешь голосовое — дома прозвучит твой голос. "
         "А начнёшь его с имени, «{name}, погаси лампу», — сделаю сам.\n\nМоим голосом: «произнеси по-китайски „как "
         "дела“», «расскажи вслух сказку». Напишешь следом «на колонке» — дома прозвучит то, что я ответил сюда. Про "
         "лампу — ещё и снимок: «что горит на лампе?». Пришлёшь картинку или "
         "стикер — нарисую по ним на лампе: подпиши, если надо иначе, «пусть танцует». А спросишь, что на картинке, — отвечу. "
         "Смотрит на неё облако MiniMax.")
STRANGER = "Я домашняя колонка и говорю только со своими. Ссылка на чат — на моей странице, «Телеграм»."
#: «Передай Маше, что ужин в духовке», «передай сообщение для Кирилла: …», «скажи всем: еду домой», «передай на колонку:
#: …». «Скажи громче» и «скажи мне, что…» — самой колонке.
_ALOUD = re.compile(
    r"(?:(?:а|и|ну|пожалуйста),? )*(?:"
    r"(?:(?:передай|сообщи)(?:те)?(?:,? пожалуйста)?,?(?: (?:сообщение|письмо|записку|весточку))?"
    r"|отправь(?:те)? (?:сообщение|письмо|записку|весточку))"
    r" (?:(?P<home>(?:на|в|через) (?:колонку|станцию|дом)|колонк[еу]|домой|дома|[🏠🏡]|всем|домашним|вслух)"
    r"|(?P<whom>(?:для )?(?!(?:на|в|к|с|из|от|по|о|об|для|через|что|чтобы|пожалуйста)\b)\w+))"
    r"|скажи(?:те)?(?:,? пожалуйста)?,? "
    r"(?:(?P<too>всем|домашним|дома|вслух|(?:в|на|через) (?:колонку|станцию))|(?P<him>детям|маме|папе|жене|мужу|бабушке|дедушке|ребятам"
    r"|(?!(?:мне|нам|ещ[её]|честно|точно|пожалуйста)\b)\w+(?=,? (?:что|чтобы) ))))"
    r"[,:]? (?:(?:то,? )?что )?(?P<text>.*\w.*)", re.IGNORECASE | re.DOTALL)
#: «Гром, обновим вечером?» — это бригаде: её зовут так же, как в письмах, а «клод» и «вектор» — вся она. Чужая
#: колонка этих имён не знает.
_CREW_CALL = re.compile(r"\W*(?P<name>\w+)(?=\W)\W*(?P<text>.*\w.*)", re.DOTALL)
_CREW_NAMES = {name.lower(): name for name in CREW_TO} | {"клод": "Бригада", "вектор": "Бригада"}
#: «Скажи в колонку: мурка, кыс-кыс» голосом — это просьба сказать самой, а не проиграть запись с этими словами.
_ITSELF = re.compile(r"(?:скажи|передай)(?:те)?(?:,? пожалуйста)?,? (?:в|на|через) (?:колонку|станцию)\b",
                     re.IGNORECASE)
#: Дома вслух — не эти слова, а ответ на них: «произнеси по-китайски „как дела“», «расскажи вслух сказку».
_LOUD = re.compile(r"\b(?:вслух|произнес\w*|озвуч\w*|колонкой|через колонку|(?:скажи|расскажи|прочитай|прочти)(?:те)?\b.*"
                   r"\b(?:на|в) колонк[еу])\b", re.IGNORECASE)
#: «На колонке», «да, отправь на колонку», «а теперь вслух»: ответ уже пришёл буквами, и просят его же — голосом. 01.01
#: сказка осталась в чате, а модель на «на колонке» ответила «сказка прозвучала». Кроме места, здесь только такие слова,
#: «сказку» — если просили её, и жалоба: «…а на колонку не отправил». Столько секунд ответ ещё можно озвучить.
_PLACE = re.compile(r"\b(?:вслух|голосом|озвуч\w*|(?:на|в|через|из) (?:колонк[еуи]|станци[июя]))\b", re.IGNORECASE)
_MISSED = re.compile(r"\bне (?:отправ|расска|сказа|озвуч|прозвуч|звуч|слы|произн|прочита|говор)\w*", re.IGNORECASE)
_SAME = re.compile(
    r"да|нет|ну|а|и|но|так|теперь|тогда|давай|хорошо|ок|окей|пожалуйста|можешь|можно|хочу|надо|нужно|лучше|ещ[её]|тоже|сейчас"
    r"|уже|только|же|ты|мне|нам|детям|дома|чтобы?|это|е[её]|его|вс[её]|то|самое|последнее|эту?|этот|свою|свой|сюда|в|на|через"
    r"|из|чате?|вслух|голосом|ответ|текст|колонк\w+|станци\w+|(?:отправ|переда|скаж|сказа|расска|прочита|прочт|произн|повтор"
    r"|включ|вывед|озвуч|напис|присла|воспроизвед|проигра)\w*", re.IGNORECASE)
AGAIN_S = 900.0
#: О лампе лучше один раз показать.
_LAMP = re.compile(r"\bламп\w*", re.IGNORECASE)
#: «Передай привет маме»: первым названо не кому, а что.
_GIFTS = ("привет", "приветы", "спасибо", "поздравления", "поцелуй")


class Station(NamedTuple):
    """Что чату нужно от самой колонки."""

    ask: Callable[[str, bool, str], str]  # фразу — разговору, как написанную на странице: слова, вслух ли, кто → ответ
    bare: Callable[[str], Optional[str]] = lambda words: None  # позвали колонку по имени — остальные слова, нет — None
    frame: Callable[[], bytes] = lambda: b""  # кадр с лампы
    sound: Callable[[bytes], bytes] = lambda message: b""  # голосовое → звук
    message: Callable[[bytes], bytes] = lambda sound: b""  # звук → голосовое
    words: Callable[[bytes], str] = lambda sound: ""  # что в звуке сказано
    see: Callable[[bytes, str], Seen] = lambda picture, words: Seen("")  # картинка и подпись к ней → что на ней
    #: Кому ответили буквами — сказать то же вслух; пусто — последнее, иначе — вот это сообщение бота. Нечего — ``False``.
    again: Callable[[str, str], bool] = lambda who, text: False
    #: Кто, его чат и слова → ответ на то, чего не должны видеть ни журнал, ни модель (код DuckSidian); не то — None.
    secret: Callable[[str, int, str], Optional[str]] = lambda who, chat, words: None


class TelegramError(Exception):
    """Telegram отказал (``code`` — его ответ: 401 — токен не тот) или не ответил (0)."""

    def __init__(self, code: int, what: str) -> None:
        super().__init__(what)
        self.code = code


#: Как назвать файл: по имени Telegram узнаёт, что в нём.
_FILES = {"photo": "photo.png", "voice": "voice.ogg"}


def line(token: str, ways: Iterable = (HOST,)) -> Callable[..., object]:
    """Разговор с Telegram по одному соединению: метод и его поля → ответ. Адрес запроса — с токеном, поэтому в журнал
    не попадает ни он, ни текст сбоя.

    ``ways`` — дороги по порядку: туннель (:class:`station_tunnel.Tunnel`), адреса проходов, а напрямую — сам
    :data:`HOST`. Закрыта одна — идём следующей и дальше держимся той, что открылась. Просьбу повторяем, только пока
    соединения не было: оборвалось позже — письмо могло и уйти. Но и тогда следующий разговор пойдёт другой дорогой: так
    и бывает, когда проход умер. В туннеле дорог много: сначала — другим сервером, а оборвалось и там — мимо него."""
    import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

    logging.getLogger("httpx").setLevel(logging.WARNING)  # сама она пишет адреса целиком
    client = station_net.steady("Client", httpx.Timeout(HOLD_S + 15.0, connect=CONNECT_S))
    ways, lock, torn = list(ways), threading.Lock(), False

    def call(method: str, **fields) -> object:
        """Метод Telegram; ``file`` — забрать файл по пути ``path``."""
        nonlocal torn
        for left in reversed(range(len(ways))):
            way = ways[0]
            try:
                said = ask(way, method, fields)
                torn = False
                return said
            except TelegramError as exc:
                if exc.code:  # дошло, а Telegram отказал
                    torn = False
                    raise
                shut = str(exc) in SHUT
                torn = not (shut or torn or isinstance(way, str))
                if torn:  # в туннеле, и в первый раз
                    way.pass_by()
                    raise
                with lock:
                    if ways[0] == way:  # слушают и пишут два потока: дорогу меняет первый, кто споткнулся
                        ways.append(ways.pop(0))
                if not left or not shut:
                    raise

    def ask(way, method: str, fields: dict) -> object:
        files = {name: value if isinstance(value, tuple) else (_FILES[name], value)
                 for name, value in fields.items() if isinstance(value, (bytes, tuple))}
        body = {"files": files, "data": {name: value for name, value in fields.items() if name not in files}}
        where = {"headers": {"Host": HOST}, "extensions": {"sni_hostname": HOST}}
        door = way
        if not isinstance(way, str):
            door, where["timeout"] = way.door(), httpx.Timeout(HOLD_S + 15.0, connect=SEARCH_S)
            if not door:
                raise TelegramError(0, SHUT[-1])
        try:
            if method == "file":
                got = client.get(f"https://{door}/file/bot{token}/{fields['path']}", **where)
                return got.content if got.status_code == 200 else b""
            told = client.post(f"https://{door}/bot{token}/{method}", **where,
                               **(body if files else {"json": fields})).json()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            raise TelegramError(0, type(exc).__name__) from None
        if not told.get("ok"):
            raise TelegramError(int(told.get("error_code", 0)), str(told.get("description", ""))[:120])
        return told["result"]

    call.way = lambda: "" if ways[0] == HOST else str(ways[0])
    return call


def _roads(given: Ways, tunnel: Optional[Tunnel]) -> list:
    """Туннель, за ним проходы, а напоследок — напрямую."""
    return [*([tunnel] if tunnel else ()), *given.doors, HOST]


def _shut(tunnel: Optional[Tunnel]) -> None:
    if tunnel:
        tunnel.close()


class Chat:
    """Бот колонки и чаты своих. ``station`` — сама колонка: её даёт :meth:`start`."""

    def __init__(self, base: Path, log: Callable[[str], None], mail: Mail, *, name: str = "Игорёк", dial=line,
                 dig=Tunnel, pause=time.sleep, clock=time.time) -> None:
        self._path, self._log, self._mail, self._name = base / "telegram.json", log, mail, name
        self._dial, self._dig, self._pause, self._clock = dial, dig, pause, clock
        self._lock, self._joined = threading.RLock(), threading.Event()
        self.station = Station(lambda words, aloud, who: "")
        self.trouble = ""  # чем кончился последний разговор с Telegram; пусто — всё хорошо
        self._spoken: dict = {}  # письмо домой → чат и сообщение, из которых оно вышло
        self._told: dict = {}  # кому ответили буквами → его слова и когда
        self._late: collections.deque = collections.deque()  # что выяснилось позже ответа: кому, что и о лампе ли
        self._parcels: collections.deque = collections.deque()  # кому, что сказать под первым файлом и сами файлы
        self._album = ""  # альбом приходит по картинке, а рисуем по первой: какой из них был последним
        #: ``people`` — {name, code, chat, sent}: код приглашения, чат (0 — ещё не открыт) и последнее письмо в нём.
        #: ``voices`` — отдавать ли с письмом из дома и запись голоса. ``via`` — дороги, которые вписали; ``lists`` —
        #: что лежало в подписках в прошлый раз.
        self._book = {"token": "", "via": "", "lists": {}, "bot": "", "offset": 0, "voices": True, "people": []}
        try:
            self._book.update(json.loads(self._path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            pass
        self._call, self._tunnel = None, None
        if self._book["token"]:
            tunnel = self._dug(self._given)
            self._go(dial(self._book["token"], _roads(self._given, tunnel)), tunnel)
            self._joined.set()
        self._share()

    # ---------------------------------------------------------------- страница

    @property
    def bot(self) -> str:
        """Имя бота, без «@»; не подключён — пусто."""
        return self._book["bot"]

    @property
    def via(self) -> str:
        """Дороги до Telegram, какими их показать: по одной на строке и без паролей; пусто — только напрямую."""
        return self._given.shown()

    @property
    def way(self) -> str:
        """Какой дорогой ходим сейчас, словами."""
        way, servers = getattr(self._call, "way", str)(), len(self._tunnel.links) if self._tunnel else 0
        if not way:
            return "напрямую"
        return f"через {way}" + (f", а всего их {servers}" if servers > 1 and way == str(self._tunnel) else "")

    @property
    def astray(self) -> str:
        """Почему не ведёт туннель; пусто — ведёт, или его нет."""
        return self._tunnel.trouble if self._tunnel else ""

    @property
    def voices(self) -> bool:
        """Уходит ли в чат и запись голоса."""
        return self._book["voices"]

    def with_voices(self) -> None:
        self._keep(voices=not self.voices)

    @property
    def people(self) -> list:
        """Кто живёт дома: имя, ссылка-приглашение и открыт ли у него чат."""
        return [{"name": one["name"], "open": bool(one["chat"]), "link": f"https://t.me/{self.bot}?start={one['code']}"}
                for one in self._book["people"]]

    def join(self, token: str, via: str = "") -> str:
        """Подключить бота по токену. Что не вышло — словами, вышло — пусто."""
        given = self.ways(via)
        if given is None:
            return station_tunnel.NOT_A_WAY
        self._keep(via=str(given))
        tunnel = self._dug(given)
        call = self._dial(token, _roads(given, tunnel))
        try:
            bot = call("getMe")["username"]
        except TelegramError as exc:
            self._log(f"✈ бот не подключился: {exc.code} {exc}")
            why = f" Туннель: {tunnel.trouble}." if tunnel and tunnel.trouble else ""
            _shut(tunnel)
            return "Такого бота нет: проверь токен." if exc.code in (401, 404) else (
                f"Telegram не отвечает.{why} Попробуй ещё раз, а если он закрыт отсюда — впиши другую дорогу.")
        self._keep(token=token, bot=bot, offset=0)
        self._go(call, tunnel)
        self._joined.set()
        self._log("✈ бот подключён")
        return ""

    def leave(self) -> None:
        """Забыть бота. Кто живёт дома — остаётся, а чаты с новым ботом заведут новые."""
        self._joined.clear()
        with self._lock:
            self._call = None
            self._keep(token="", bot="", people=[{**one, "chat": 0} for one in self._book["people"]])
        _shut(self._tunnel)

    # ---------------------------------------------------------------- дороги до Telegram

    @property
    def _given(self) -> Ways:
        """Дороги, которые вписали, как есть, с паролями."""
        return station_tunnel.ways(self._book["via"]) or Ways()

    def _dug(self, given: Ways) -> Optional[Tunnel]:
        """Туннель, если для этих дорог он нужен."""
        if not given.links and not given.lists:
            return None
        return self._dig(self._path.parent, self._log, given, self._book["lists"])

    def _go(self, call: Callable, tunnel: Optional[Tunnel]) -> None:
        """Дальше разговаривать так."""
        old, self._call, self._tunnel = self._tunnel, call, tunnel
        if tunnel:
            tunnel.learned = lambda: self._keep(lists=tunnel.lists)
        lists = tunnel.lists if tunnel else {}
        if lists != self._book["lists"]:
            self._keep(lists=lists)
        _shut(old)

    def ways(self, written: str) -> Optional[Ways]:
        """Дороги, которые вписали на странице. Прежние она показывает без паролей: их узнаём."""
        return station_tunnel.ways(written, self._given)

    def through(self, given: Optional[Ways]) -> str:
        """Ходить до Telegram другой дорогой. Сначала — проверить её: не ведёт — останемся на прежней. Что вышло —
        словами."""
        if given is None:
            return station_tunnel.NOT_A_WAY
        tunnel, token = self._dug(given), self._book["token"]
        try:
            self._dial(token, [tunnel] if tunnel else given.doors or (HOST,))("getMe")
        except TelegramError:
            why = f": {tunnel.trouble}" if tunnel and tunnel.trouble else ""
            _shut(tunnel)
            return f"Этой дорогой до Telegram не дойти{why}. Хожу прежней."
        self._keep(via=str(given))
        self._go(self._dial(token, _roads(given, tunnel)), tunnel)
        self._log("✈ дорога до Telegram новая")
        return f"Готово: хожу {self.way}."

    def _thrown(self, words: str) -> str:
        """Боту бросили ссылку на сервер или подписку — пойти через неё. Не бросили — пусто."""
        given = station_tunnel.thrown(words)
        return self.through(given._replace(doors=self._given.doors)) if given else ""

    def add(self, name: str) -> str:
        """Записать своего. Что не так — словами."""
        name = name.strip()[:NAME_MOST]
        name = name[:1].upper() + name[1:]
        if not re.fullmatch(r"[\w-]+", name) or name in CREW_TO:
            return "Впиши одно слово — как его зовут дома: «Папа», «Юля»."
        with self._lock:
            people = self._book["people"]
            if any(one["name"] == name for one in people):
                return f"{name} здесь уже есть."
            if len(people) >= PEOPLE_MOST:
                return "Больше не поместится."
            self._keep(people=[*people, {"name": name, "code": secrets.token_urlsafe(8), "chat": 0, "sent": 0}])
        return ""

    def drop(self, name: str) -> None:
        with self._lock:
            self._keep(people=[one for one in self._book["people"] if one["name"] != name])

    # ---------------------------------------------------------------- из Telegram

    def start(self, station: Station) -> None:
        self.station = station
        for work in (self._listen, self._carry):
            threading.Thread(target=work, daemon=True).start()

    def _listen(self) -> None:
        while self._joined.wait():
            if not self.hear():
                self._pause(AGAIN_S)

    def hear(self) -> bool:
        """Дождаться сообщений и ответить на них. ``False`` — Telegram не отвечает."""
        call = self._call
        if call is None:
            return True
        try:
            for update in call("getUpdates", offset=self._book["offset"], timeout=HOLD_S, allowed_updates=["message"]):
                self._keep(offset=update["update_id"] + 1)  # раньше ответа: сломает он нас — второй раз не придёт
                message = update.get("message") or {}
                if (message.get("chat") or {}).get("type") == "private":
                    self._read(message)
        except TelegramError as exc:
            if str(exc) != self.trouble:  # раз на беду, а не раз в четверть минуты
                self._log(f"✈ Telegram: {exc.code} {exc}")
            self.trouble = str(exc) or "ошибка"
            return False
        self.trouble = ""
        return True

    def _read(self, message: dict) -> None:
        """Одно письмо. Чем бы оно ни удивило, следующие бот прочтёт: поток у него один, а в облако из него ходят."""
        try:
            self._take(message)
        except TelegramError:
            raise
        except Exception as exc:  # noqa: BLE001 — оборвался ответ облака, пришло невиданное письмо
            place = traceback.extract_tb(exc.__traceback__)[-1]  # а не текст: в нём может оказаться и код из письма
            self._log(f"✈ письмо не разобрал: {type(exc).__name__}, {Path(place.filename).name}:{place.lineno}")
            self._say(message["chat"]["id"], "С этим письмом я не справился. Попробуй ещё раз.")

    def _take(self, message: dict) -> None:
        chat = message["chat"]["id"]
        words = " ".join(str(message.get("text") or message.get("caption") or "").split())
        who = next((one for one in self._book["people"] if one["chat"] == chat), None)
        if who is None:
            return self._meet(chat, words)
        sound, picture = b"", picture_in(message)
        if message.get("voice"):
            sound, words = self._listened(message["voice"])
            if not sound:
                return self._say(chat, words)
        elif words.startswith("/"):
            return self._say(chat, self._hello(who))
        elif not words and not picture:
            self._log(f"✈ {quoted(who['name'])}: ни слов, ни голоса, ни картинки")
            return self._say(chat, "Я понимаю слова, голосовые и картинки.")
        private = None if sound else self._thrown(words) or self.station.secret(who["name"], chat, words)
        if private is not None:
            with contextlib.suppress(TelegramError):
                self._talk("deleteMessage", chat_id=chat, message_id=message["message_id"])
            self._log(f"✈ {quoted(who['name'])}: личная команда")
            return self._say(chat, private)
        how = " голосом" * bool(sound) + " с картинкой" * bool(picture)
        self._log(f"✈ {quoted(who['name'])}{how}: {quoted(words)}")
        replied = message.get("reply_to_message") or {}
        replied = str(replied.get("text") or replied.get("caption") or "")
        author = replied.removeprefix(CREW).partition(":")[0] if replied.startswith(CREW) else ""
        if author in CREW_TO:
            self._mail.write(author, words or "голосовое без слов", who["name"])
            return self._nod(chat, message["message_id"])
        called = _CREW_CALL.fullmatch(words)
        mate = _CREW_NAMES.get(called["name"].lower()) if called and self._mail.tended else ""
        if mate:
            self._mail.write(mate, called["text"], who["name"])
            return self._say(chat, f"Передал {CREW_TO[mate]}.")
        mine = self.station.bare(words)
        if mine:  # «Игорёк, погаси лампу» — и голосом это просьба к нему, а не домашним
            words, sound = mine, b""
        if picture and not spoken(words):
            return self._draw(who["name"], message, picture, words)
        if _ITSELF.match(words):
            sound = b""
        before, when = self._told.get(who["name"], ("", float("-inf")))
        mark = replied if ((message.get("reply_to_message") or {}).get("from") or {}).get("is_bot") else ""
        again = not (sound or replied.startswith(HOME)) and (mark or self._clock() - when < AGAIN_S) and same_aloud(
            words, f"{before} {mark}")
        aloud = "" if again else words or "голосовое сообщение" if sound or replied.startswith(HOME) else spoken(words)
        resting = station_nap.clock()
        night = bool(resting) or not DAY[0] <= time.localtime(self._clock()).tm_hour < DAY[1]
        if not aloud:
            loud = again or bool(_LOUD.search(words))
            why = f"Мне велели спать до {resting}, вслух не говорю. " if resting else (
                "Ночью вслух не говорю: дома, может быть, спят. ")
            if again and night:
                return self._say(chat, why.strip())
            self._told[who["name"]] = (words, self._clock()) if not loud or night else ("", float("-inf"))
            if again and self.station.again(who["name"], mark):
                return self._say(chat, "Говорю на колонке.")
            said = self._asked(words, loud and not night, who["name"])
            return self._say(chat, why * (loud and night) + said, lamp=bool(_LAMP.search(words)))
        if len(aloud) > LETTERS_MOST and not sound:
            return self._say(chat, f"Вслух длинное не слушают: уложись в {LETTERS_MOST} букв.")
        letter = self._mail.arrive(who["name"], station_smiles.aloud(aloud)[:LETTERS_MOST], urgent=True, sound=sound)
        self._spoken[letter["id"]] = (chat, message["message_id"])
        if resting:
            self._say(chat, f"Скажу, когда проснусь: мне велели спать до {resting}.")
        elif night:
            self._say(chat, f"Скажу в {DAY[0]} утра: сейчас дома, может быть, спят.")

    def _listened(self, voice: dict) -> tuple:
        """Голосовое → звук и слова в нём. Нет звука — вместо слов, что ответить."""
        if voice.get("duration", 0) > VOICE_MOST_S:
            return b"", "Длиннее минуты дома не дослушают. Скажи короче."
        try:
            path = self._call("getFile", file_id=voice["file_id"])["file_path"]
            sound = self.station.sound(self._call("file", path=path))
        except TelegramError as exc:
            self._log(f"✈ голосовое не скачать: {exc.code} {exc}")
            sound = b""
        return sound, " ".join(self.station.words(sound).split()) if sound else "Запись не открылась. Пришли ещё раз."

    def _draw(self, who: str, message: dict, picture: dict, words: str) -> None:
        """Прислали картинку: нарисовать по ней на лампе, а спросили о ней — ответить."""
        chat, album = message["chat"]["id"], message.get("media_group_id", "")
        if album and album == self._album:
            return
        self._album = album
        self._nod(chat, message["message_id"], "👀")  # разглядывать её до четверти минуты
        try:
            path = self._call("getFile", file_id=picture["file_id"])["file_path"]
            seen = self.station.see(self._call("file", path=path), words)
        except TelegramError as exc:
            self._log(f"✈ картинку не скачать: {exc.code} {exc}")
            return self._say(chat, "Картинка не открылась. Пришли ещё раз.")
        if not seen.line:
            return self._say(chat, "Не разглядел. Пришли ещё раз или напиши словами, что нарисовать.")
        if not seen.look:  # о ней спросили — это ответ
            return self._say(chat, seen.line)
        said = self._asked(after_picture(seen.line, seen.look, words), False, who)
        self._say(chat, f"На картинке {seen.line}. {said}", lamp=True)

    def _asked(self, words: str, aloud: bool, who: str) -> str:
        try:
            return self.station.ask(words, aloud, who) or "Готово."
        except Exception as exc:  # noqa: BLE001 — разговор мог и повиснуть, а чат жить должен
            self._log(f"✈ не ответила: {type(exc).__name__}: {exc}")
            return "Думаю слишком долго. Спроси ещё раз."

    def card(self, chat: int, words: str) -> bool:
        """Личная карточка: взял ли её Telegram. Переслать и сохранить её нельзя."""
        if self._call is None:
            return False
        try:
            self._talk("sendMessage", chat_id=chat, text=words[:4000], protect_content=True,
                       disable_web_page_preview=True)
        except TelegramError as exc:
            self._log(f"✈ карточка не дошла: {exc.code}")
            return False
        return True

    def parcel(self, words: str, files: list, to: str = "") -> str:
        """Отнести файлы — ``(имя, байты)``: картинки снимками, ``.ogg`` голосовым, остальное документами, ``words`` — под
        первым. Кому — ``to``, а не сказано — первому, кто открыл чат: это хозяин. Ответ — его имя, пусто — нести некому.
        Без файлов — только узнать. Нет связи — :meth:`carry` отнесёт, когда появится."""
        who = next((one["name"] for one in self._book["people"] if one["chat"] and to in ("", one["name"])), "")
        if who and files:
            self._parcels.append((who, words, collections.deque(files)))
        return who

    def _give(self) -> None:
        """Отдать посылки: по файлу, и что дошло, второй раз не посылать."""
        while self._parcels:
            who, words, files = self._parcels[0]
            chat = next((one["chat"] for one in self._book["people"] if one["name"] == who), 0)
            while files and chat:
                name, body = files[0]
                kind = {"png": "photo", "ogg": "voice"}.get(name.rpartition(".")[2], "document")
                try:
                    self._talk(f"send{kind.capitalize()}", chat_id=chat, **{kind: (name, body)},
                               **({"caption": words[:1000]} if words else {}))
                except TelegramError as exc:
                    if not exc.code or exc.code == 429 or exc.code >= 500:
                        raise  # не дошло по дороге — в другой раз
                    self._log(f"✈ файл не взяли: {exc}")
                    if kind == "voice":  # голосовых человек не принимает — тогда файлом
                        files[0] = name.replace(".ogg", ".opus"), body
                        continue
                files.popleft()
                words = ""
                self._parcels[0] = who, words, files
            self._parcels.popleft()

    def later(self, who: str, line: str, lamp: bool) -> None:
        """Выяснилось позже ответа: «Получилось: кот на крыше». Отнесёт :meth:`carry`: здесь ждать сети нельзя."""
        self._late.append((who, line, lamp))

    def _meet(self, chat: int, words: str) -> None:
        """Пришёл кто-то новый: по ссылке со страницы — свой, иначе — чужой. Второй раз ссылка не сработает."""
        code = words.partition(" ")[2] if words.startswith("/start") else ""
        who = next((one for one in self._book["people"] if code and secrets.compare_digest(
            one["code"].encode(), code.encode())), None)
        if not who:
            return self._say(chat, STRANGER)
        self._note(who, chat=chat, code=secrets.token_urlsafe(8))
        self._log(f"✈ чат открыт: {quoted(who['name'])}")
        self._say(chat, self._hello(who))

    def _hello(self, who: dict) -> str:
        return HELLO.format(name=self._name, whom=whom_of(who["name"]))

    # ---------------------------------------------------------------- из дома

    def _carry(self) -> None:
        while self._joined.wait():
            try:
                self.carry()
            except TelegramError:
                self._pause(AGAIN_S)
            self._pause(CARRY_S)

    def carry(self) -> None:
        """Отнести письма из дома и отметить те, что дома прозвучали. Чат закрыт — письма ждут, пока его откроют."""
        while self._late:
            name, line, lamp = self._late.popleft()
            for chat in [one["chat"] for one in self._book["people"] if one["name"] == name and one["chat"]]:
                self._say(chat, line, lamp)
        for who in self._book["people"]:
            for letter in self._mail.letters_to(who["name"], who["sent"]) if who["chat"] else ():
                late = self._clock() - letter["at"] > LATE_S
                when = time.strftime("%d.%m %H:%M", time.localtime(letter["at"])) + " — " if late else ""
                sign = f"{CREW}{letter['from']}: " if "told" in letter else HOME
                try:
                    self._hand(who["chat"], sign + when + letter["text"], letter["id"])
                except TelegramError as exc:
                    if exc.code not in (400, 403):
                        raise
                    self._log(f"✈ чат закрыт: {quoted(who['name'])}")
                    self._note(who, chat=0)
                    break
                self._note(who, sent=letter["id"])
                self._mail.delivered(letter["id"])
        self._give()
        for number, (chat, message) in list(self._spoken.items()):
            if self._mail.told(number):
                del self._spoken[number]
                self._nod(chat, message)

    # ---------------------------------------------------------------- мелочи

    def _talk(self, method: str, **fields) -> None:
        call = self._call
        if call:
            call(method, **fields)

    def _hand(self, chat: int, words: str, number: int) -> None:
        """Отдать письмо; прозвучало оно дома голосом — вместе с записью. Голосовых человек не принимает — словами."""
        voice = self.station.message(self._mail.sound(number)) if self._book["voices"] else b""
        try:
            if voice:
                return self._talk("sendVoice", chat_id=chat, voice=voice, caption=words[:1000])
        except TelegramError as exc:
            if exc.code != 400:
                raise
            self._log(f"✈ голос не взяли: {exc}")
        self._send(chat, words)

    def _nod(self, chat: int, message: int, sign: str = "👌") -> None:
        """Отметить сообщение: дошло. Не отметилось — не беда."""
        with contextlib.suppress(TelegramError):
            self._talk("setMessageReaction", chat_id=chat, message_id=message, reaction=[{"type": "emoji", "emoji": sign}])

    def _send(self, chat: int, words: str) -> None:
        self._talk("sendMessage", chat_id=chat, text=words[:4000], disable_web_page_preview=True)

    def _say(self, chat: int, words: str, lamp: bool = False) -> None:
        """Ответить; ``lamp`` — вместе со снимком лампы, если есть что снять. Не достучались — ещё раз, а не дошло и
        так — человек спросит сам."""
        shot = self._shot() if lamp else b""
        for left in reversed(range(KNOCKS)):
            try:
                if shot:
                    self._talk("sendPhoto", chat_id=chat, photo=shot, caption=words[:1000])
                else:
                    self._send(chat, words)
                return
            except TelegramError as exc:
                if not left or str(exc) not in SHUT:
                    self._log(f"✈ ответ не дошёл: {exc.code} {exc}")
                    return

    def _shot(self) -> bytes:
        self._pause(LIT_S)
        try:
            frame = self.station.frame()
        except Exception as exc:  # noqa: BLE001 — без снимка можно, без ответа нельзя
            self._log(f"✈ лампу не снять: {type(exc).__name__}: {exc}")
            frame = b""
        return picture(frame) if any(frame) else b""

    def _note(self, who: dict, **news) -> None:
        with self._lock:
            self._keep(people=[{**one, **news} if one["name"] == who["name"] else one for one in self._book["people"]])

    def _share(self) -> None:
        """Почта узнаёт, кто у нас свои: «передай маме» — это им."""
        people = self._book["people"]
        self._mail.family = tuple(one["name"] for one in people)
        self._mail.reached = lambda name: name in CREW_TO or any(one["chat"] for one in people if one["name"] == name)

    def _keep(self, **news) -> None:
        """Токен и чаты — личное: файл только хозяину."""
        with self._lock:
            self._book.update(news)
            keep_json(self._path, self._book, 0o600)
            self._share()


def picture(frame: bytes, wide: int = 32, dot: int = 16, gap: int = 2) -> bytes:
    """Кадр лампы (по три байта на точку) → PNG: каждый диод — квадратик, между ними темно."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack("!I", len(body)) + kind + body + struct.pack("!I", zlib.crc32(kind + body))

    rows, dark = b"", (b"\0" + bytes(wide * dot * 3)) * gap
    for start in range(0, len(frame), wide * 3):
        lit = (frame[at:at + 3] * (dot - gap) + bytes(3 * gap) for at in range(start, start + wide * 3, 3))
        rows += (b"\0" + b"".join(lit)) * (dot - gap) + dark
    size = struct.pack("!2I5B", wide * dot, len(frame) // (wide * 3) * dot, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def picture_in(message: dict) -> dict:
    """Картинка в сообщении, поменьше (:data:`PICTURE_MOST`): снимок, стикер, а от гифки и ролика — их первый кадр. Нет её —
    та, на которую ответили; снимок лампы, который прислал сам бот, — не в счёт."""
    if sizes := message.get("photo"):
        return next((size for size in reversed(sizes) if size["width"] <= PICTURE_MOST), sizes[0])
    for kind in ("sticker", "animation", "video", "video_note", "document"):
        thing = message.get(kind) or {}
        if thing and (kind != "document" or str(thing.get("mime_type")).startswith("image/")):
            still = kind == "sticker" and not (thing.get("is_animated") or thing.get("is_video"))
            return thing if still else thing.get("thumbnail") or {}
    replied = message.get("reply_to_message") or {}
    return {} if (replied.get("from") or {}).get("is_bot") else picture_in(replied) if replied else {}


def same_aloud(words: str, before: str) -> bool:
    """Просят сказать дома то, на что только что ответили буквами; ``before`` — о чём тогда спросили."""
    said, known = re.findall(r"\w+", _MISSED.sub(" ", words).lower()), re.findall(r"\w+", before.lower())
    return bool(_PLACE.search(words)) and all(
        _SAME.fullmatch(word) or len(word) > 4 and any(word[:5] == other[:5] for other in known) for word in said)


def spoken(words: str) -> str:
    """Что из написанного сказать дома вслух; пусто — это к самой колонке: просьба или письмо бригаде."""
    said = _ALOUD.fullmatch(words)
    if not said or (letter := asked(words)) and letter.do != "absent":  # «передай маме» — а мама как раз дома
        return ""
    whom, what = said["whom"] or said["him"] or "", said["text"]
    return what if not whom else f"{whom} {what}" if whom.lower() in _GIFTS else f"{whom} — {what}"
