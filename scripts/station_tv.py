"""Телевизор с приставкой на Android: просьба словами или от модели → что нажать → что ответить (ADR-0148).

Слова разбирает :mod:`station_tv_ask`, с приставкой говорит :mod:`station_adb`, подключают её на странице «Телевизор»
(:mod:`station_tv_page`). Ставить на приставку ничего не нужно: всё это умеет сам Android, если в нём включена отладка.

Видео колонка ищет на YouTube сама (:mod:`station_youtube`) и даёт приставке ссылку. Не вышло или просили «в ВК» — ищет
в приложении «VK Видео» и включает первое найденное: искать в нём тоже можно ссылкой, а что нашлось, видно из разметки
экрана. Просили «на ютубе» — в «VK Видео» не уходит, а говорит, что не нашлось; ушла сама — говорит и об этом."""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import re
import secrets
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_youtube
from station_adb import PORT, Adb, AdbError, Key
from station_keep import keep_json
from station_media import Offline
from station_tv_ask import CHANNEL, Order, asked, names_tv, place
from station_tv_channels import APPS, CHANNELS, beside, named, shelf
from station_when import span_words
from station_words import quoted, words_of
from station_youtube import Video

#: Столько секунд после разговора о телевизоре «пауза» и «громче» — о нём.
NEAR_S = 120.0
#: Столько после фразы «на ютубе» — и о поиске, который по ней попросила модель: место она теряет.
PLACE_S = 30.0
_PLACES = {"youtube": "на ютубе", "vk": "в ВК видео"}
#: Сколько ждать ответа с каждой попытки: задремавшая приставка первые пакеты пропускает.
WAITS = (3.0, 5.0, 8.0)
#: Раз во столько секунд искать пропавшую приставку по всей сети.
SEEK_AGAIN_S = 600.0
#: Столько ждёт тул модели: он держит всю колонку.
PATIENCE_S = 1.5
#: На столько шагов из пятнадцати — «громче» и «тише».
STEP = 2
#: Сколько ждать, пока поиск покажет найденное, и пока видео начнётся: перед ним бывает реклама. По ссылке — быстрее:
#: 5 с, а если приложение не открыто — 13.
FOUND_S, STARTS_S, LOOK_S, LINK_S = 30.0, 90.0, 1.5, 30.0
#: На сколько секунд мотает одно нажатие и сколько их самое большее.
KEY_S, KEYS = 10, 120
#: Страница открыта: раз во столько секунд смотреть, что на телевизоре; закрыли — перестать через столько; не ответил —
#: столько не беспокоить.
GLANCE_S, GLANCED_S, SILENT_S = 5.0, 15.0, 30.0
#: Кто открывает ссылки YouTube, от лучшего: у SmartTube нет рекламы, и сделан он для телевизора.
TUBES = ("org.smarttube.stable", "org.smarttube.beta", "com.liskovsoft.smarttubetv.beta",
         "com.teamsmart.videomanager.tv", "com.google.android.youtube.tv", "com.google.android.youtube")
_VIDEO = "com.vk.vkvideo"
#: Раз во сколько секунд смотреть, не включили ли приставку, и сколько ждать, пока её adbd перезапустится.
WATCH_S, REST_S = 30.0, 3.0
#: Она не ответила — столько помним, что просили показать, и раз во столько смотрим, не вернулась ли.
WISH_S, WISH_LOOK_S = 600.0, 5.0
#: Помним это: «потише» и «пауза» к тому времени уже не нужны.
_LASTING = ("show", "channel", "open")
#: Загрузилась ли, отладочный ли у неё Android — только такой даёт adbd право на то, что ниже, — и какое это включение.
_BOOT = "getprop sys.boot_completed; getprop ro.debuggable; cat /proc/sys/kernel/random/boot_id"
#: Wi-Fi пусть не экономит и сам не ищет точку получше (так умеет чип Broadcom, остальные промолчат), а процессор не
#: спит и с погашенным экраном. Держится до выключения из розетки.
_AWAKE = ("cmd wifi force-hi-perf-mode enabled; echo igorek > /sys/power/wake_lock; "
          "wpa_cli -i wlan0 -p /data/vendor/wifi/wpa/sockets driver 'wl roam_off 1' >/dev/null 2>&1")
_SEARCH = "https://vk.com/video?q="
#: Где на экране середина плеера и кнопка «на весь экран» — долями ширины и высоты: она видна секунды, а разметку экран
#: отдаёт дольше.
_PLAYER, _FULL = (0.375, 0.375), (0.7313, 0.6778)
#: Состояния и возможности плеера: https://developer.android.com/reference/android/media/session/PlaybackState. У
#: рекламы перемотки нет.
PLAYS, PAUSED, _SEEKS = 3, 2, 1 << 8
#: Приложения, чьё имя в названии пакета не узнать, и какой из пакетов лучше: для телевизора — первый.
_APPS = (
    (r"вк видео|вк|вконтакте|vk video|vk", ("com.vk.vkvideo", "com.vkontakte.android")),
    (r"ют\w{1,3}б\w*|youtube", TUBES),
    (r"нетфликс\w*|netflix", ("com.netflix.ninja", "com.netflix.mediaclient")),
    (r"тик ?ток\w*|tiktok", ("com.tiktok.tv", "com.zhiliaoapp.musically")),
    (r"телеканалы|каналы|эфир|тв каналы|цтв", ("limehd.ru.ctv", "limehd.ru.lite", "com.andevapps.ontv")),
    (r"винк\w*|wink", ("ru.rt.video.app.tv",)),
    (r"премьер\w*|premier", ("gpm.tnt_premier",)),
    (r"браузер\w*|интернет", ("org.mozilla.tv.firefox", "com.android.chrome")),
)
_LETTERS = str.maketrans({one: other for one, other in zip("абвгдезийклмнопрстуфхыэ", "abvgdeziiklmnoprstufhye")} | {
    "ж": "zh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ю": "yu", "я": "ya", "ъ": "", "ь": "", "ё": "e", " ": ""})
#: После этого телевизор зазвучит.
LOUD = ("show", "channel", "open", "play", "next", "previous", "on", "loud")
#: Поиску видео это не мешает: просят громче, пока он идёт, — а не другого. Остальное его отменяет.
_BESIDE = ("on", "louder", "quieter", "volume", "mute", "loud", "status", "note")
#: А после этого «другое» — уже не о найденном.
_ANEW = ("show", "open", "home", "close", "off")
_FRONT = "dumpsys window | grep mCurrentFocus"
#: Кто сейчас маленьким окном поверх остального: «картинка в картинке».
_PINNED = "dumpsys activity activities | grep mode=pinned"
#: Погашен ли сам телевизор. У приставок на Rockchip экран, который выключили его кнопкой или пультом, пропадает с
#: кабеля: ``HDMI-A-1:85:disconnected``. Приставка тогда не засыпает: 28.12 ночью она стояла с фильмом на паузе перед
#: тёмным экраном, а колонка на «включи телевизор» ответила бы «уже включён». Не Rockchip — не знаем.
_CABLE = "getprop vendor.hwc.device.display-0"
#: Сколько ждать экрана после пробуждения приставки: кабель оживает не сразу.
LIGHTS_S = 4.0
#: Как включить погашенный экран. Дома это монитор BenQ GL2450H (имя из EDID, 29.12): у него кнопка, а пульта и CEC нет
#: — включить его колонка не может, только приставку; без сигнала монитор засыпает сам и просыпается с ним.
_BY_HAND = "включи его кнопкой или пультом"
DARK = f"Только экран погашен — {_BY_HAND}."
_DARK_ON = f"Приставка работает, а экран погашен — {_BY_HAND}."
#: После этих просьб смотрят на экран — погашен он, сказать, а не отвечать в тёмную комнату. Поиск говорит сам.
_SHOWN = ("channel", "open", "play", "on")
#: Надписи поверх экрана — приложение TvOverlay на приставке (поставлено 29.12 с «ок» Шифу): карточка в углу ложится
#: поверх того, что идёт, — без паузы и без смены приложения. Слушает HTTP в домашней сети. Его служба после перезапуска
#: приставки может не встать — поднимаем её сами и сразу гасим её часы и затемнение, иначе они висели бы на экране.
#: Проверено на живой приставке 29.12: надпись и картинка поверх SmartTube на паузе, плеер не тронут, карточка ушла
#: сама. Заголовок жирный, в две строки, длиннее — с многоточием; текст под ним переносится.
OVERLAY_APP = "com.tabdeveloper.tvoverlay"
OVERLAY_PORT = 5001
_OVERLAY_START = f"am start-foreground-service -n {OVERLAY_APP}/.OverlayService"
#: Рисовать поверх других приложений ему разрешают отдельно (``appops set … allow``): без этого надписи не видно.
_OVERLAY_ALLOWED = f"appops get {OVERLAY_APP} SYSTEM_ALERT_WINDOW"
_OVERLAY_QUIET = {"clockOverlayVisibility": 0, "overlayVisibility": 0}
OVERLAY_SOURCE = "Игорёк"
#: Сколько ждать, пока поднятая служба начнёт слушать (на приставке — секунда), и ответа на запрос; сколько карточка
#: висит обычно и самое большее.
OVERLAY_UP_S, OVERLAY_CALL_S, OVERLAY_S, OVERLAY_MOST_S = 5.0, 5.0, 15, 60
#: Карточка — в пятую часть ширины экрана: в заголовок входит около 60 букв, текст длиннее 500 режем. Картинку
#: приложение берёт в теле запроса, base64.
OVERLAY_TITLE_CHARS, OVERLAY_CHARS, OVERLAY_PICTURE_MOST = 60, 500, 256 * 1024
#: Кто отвечает: модель, серийный номер, версия Android.
_WHO = "getprop ro.product.model; getprop ro.serialno; getprop ro.build.version.sdk"
_TITLES = ", ".join(channel.title for channel in CHANNELS)
_NO_VIDEO = "Видео я ищу в приложении «ВК Видео», а на приставке его нет. Поставь его из магазина."
_SILENT_TUBE = "YouTube сейчас не отвечает. Попробуй чуть позже."
_NOTHING = "На YouTube по запросу «{what}» ничего не нашлось. Попробуй сказать иначе."
_JOIN = "Телевизор я ещё не знаю. Открой мою страницу, раздел «Телевизор»: там нужно один раз подключить приставку."


class Playing(NamedTuple):
    """Что делает плеер приставки. ``title`` пусто — приложение названия не говорит. ``at`` — на какой секунде видео,
    ``since`` — когда по её часам это было. ``app`` из :data:`APPS` — это телеканал: :meth:`Tv._now`."""

    state: int = 0
    actions: int = 0
    title: str = ""
    app: str = ""
    since: float = 0.0
    at: float = 0.0


class Tubed(NamedTuple):
    """Чем кончился поиск на YouTube: заиграло ли, что приставке отдали, а оно не заиграло, и молчит ли сам YouTube."""

    played: bool = False
    stuck: Optional[Video] = None
    silent: bool = False


class Wish(NamedTuple):
    """Просьба, которая ждёт приставку, и до какой поры."""

    order: Order
    till: float


class Tv:
    """Одна приставка. Адрес и ключ, по которому она впускает, — в ``tv.json``: ни перезапуск колонки, ни обновление их
    не теряют."""

    def __init__(self, base: Path, log: Callable[[str], None], own_ip: Callable[[], str] = lambda: "", *, adb=Adb,
                 port: int = PORT, waits=WAITS, clock=time.monotonic, pause=time.sleep,
                 tube=station_youtube.search, overlay_port: int = OVERLAY_PORT) -> None:
        self.log = log
        #: Сказать человеку то, что выяснилось уже после ответа. Динамик подставляет свою очередь.
        self.tell: Callable[[str], object] = log
        self._own_ip, self._adb, self._port, self._waits = own_ip, adb, port, waits
        self._overlay_port = overlay_port  # приложение надписей на приставке
        self._clock, self._rest, self._tube = clock, pause, tube
        #: Что ещё нашлось на YouTube — на «другое» сразу после поиска — и что включили по ссылке: сам плеер, как
        #: оно зовётся, не говорит.
        self._more, self._more_till, self._linked = [], 0.0, None
        self._picked = False  # что показать, выбрала модель — пусть выберет и «другое»
        self._place, self._place_till = "", 0.0  # где искать, назвали последней фразой, и до какой поры это помнить
        self._tuned = ""  # какой канал включали последним: сама приставка, какой на экране, не говорит
        self._path, self._book = base / "tv.json", {}
        self._others = shelf(base / "assets" / "tv" / "channels.txt")
        self._hand, self._until, self._turn = ThreadPoolExecutor(1), 0.0, 0
        #: Когда искали её по всей сети и пропала ли она: о пропавшей журналу хватит одной строки.
        self._sought, self._lost = -SEEK_AGAIN_S, False
        #: Была ли на связи полминуты назад, с какого включения она уже не засыпает (:meth:`rouse`), когда это сделали и
        #: какие поиски идут: посреди поиска не трогаем.
        self._there, self._roused, self._eased, self._busy = False, "", -SEEK_AGAIN_S, set()
        self._met = False  # видели ли приставку с тех пор, как колонку включили: в машине и в гостях её нет
        #: Чего ждут от приставки, пока её нет, что из этого исполняем сейчас и когда она не ответила на просьбу.
        self._wish: Optional[Wish] = None
        self._trying: Optional[Wish] = None
        self._missed, self._nudge = -WISH_S, threading.Event()
        #: Что на телевизоре, для страницы: последний взгляд, до какой поры смотреть и с какой — снова пробовать.
        #: Взгляды считаем: после нажатия нужен тот, что начат позже него.
        self._glimpse: dict = {}
        self._looking, self._look_till, self._look_from = False, 0.0, 0.0
        self._eye, self._poke, self._begun, self._ended = threading.Condition(), threading.Event(), 0, 0
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
            self._book = book if isinstance(book, dict) and len(book.get("key") or ()) == 2 else {}
            self._linked = Video(*self._book["video"]) if self._book.get("video") else None
        except (OSError, ValueError, TypeError):
            pass

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str, aside: bool = False) -> Optional[Order]:
        """Фраза человека → просьба или ``None``: решит модель. ``aside`` — играет сама колонка: «пауза» — ей."""
        self._place, self._place_till = place(text)[0], self._clock() + PLACE_S
        order = asked(text, not aside and self._clock() < self._until, self._others)
        if order and not self.known() and not names_tv(text):
            return None  # «включи НТВ», «включи песню с ютуба» в доме без приставки
        if order == Order("next") and self._picked and self._more and self._clock() < self._more_till:
            order = None
        self._until = self._clock() + NEAR_S if order and self.known() else 0.0
        return order

    def can(self, deed: str, _whole: str) -> bool:
        """Исполнит ли он такую просьбу, когда придёт её час: «через час выключи телевизор»."""
        order = asked(deed, others=self._others) if self.known() else None
        return bool(order) and order.do != "status"

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло. Ждёт приставку — звать не из цикла событий."""
        if order.do not in _BESIDE:
            self._wish = self._trying = None
        if order.do in _ANEW:
            self._picked = False
        return self._obey(order)

    def _obey(self, order: Order) -> str:
        self._turn += order.do not in _BESIDE
        if order.do in _ANEW:
            self._more = []
        try:
            said = getattr(self, f"_{order.do}")(order.what) if self.known() else _JOIN
        except Exception as exc:  # noqa: BLE001 — человек ждёт ответа, чем бы приставка ни удивила
            said = self._excuse(order, exc)
        else:
            if order.do in _SHOWN and self.known() and _BY_HAND not in said:
                said = self._lit(said)
        self.log(f"📺 {order.do}: {quoted(said)}")
        return said

    def _lit(self, said: str) -> str:
        """Сделано, а экран погашен — так и сказать. Только что проснувшейся приставке кабель оживает не сразу:
        ждём его до :data:`LIGHTS_S`. Не дождались ответа приставки — промолчим об экране."""
        try:
            with self._box() as box:
                lit = self._waited(LIGHTS_S, lambda: True, lambda: not _dark(box))
        except (AdbError, OSError):
            return said
        return said if lit else f"{said} {DARK}"

    def _excuse(self, order: Order, exc: Exception) -> str:
        """Почему не вышло — словами; в журнал — как есть."""
        self.log(f"📺 {order.do}: {type(exc).__name__}: {exc}")
        kind = getattr(exc, "kind", "")
        if kind == "offline":
            return self._gone(order)
        return ("Приставка меня больше не впускает. Подключи её заново на моей странице, раздел «Телевизор»."
                if kind == "stranger" else "Телевизор не послушался. Попробуй ещё раз.")

    def _gone(self, order: Order) -> str:
        """Приставки нет. Что показать — помним и включим, когда вернётся: 28.12 одно и то же просили четыре раза. Нет
        её и в другой раз — пульт не поможет."""
        now = self._clock()
        again, self._missed = now < self._missed + WISH_S, now
        if order.do in _LASTING:
            tried = self._trying if self._trying and self._trying.order == order else Wish(order, now + WISH_S)
            self._wish = tried if now < tried.till else None
            self._nudge.set()
        cure = "Выдерни её из розетки и включи снова" if again else "Разбуди её пультом"
        then = "" if not self._wish else ", а дальше я сам" if again else ", и я сразу включу"
        return f"Приставка {'всё ещё не отвечает' if again else 'не отвечает: спит или выключена'}. {cure}{then}."

    def answer(self, order: Order) -> str:
        """То же для тула модели: приставка задумалась — итог колонка скажет, когда он будет."""
        self._until = self._clock() + NEAR_S
        job = self._hand.submit(self._chosen, order)
        try:
            return job.result(PATIENCE_S)
        except TimeoutError:
            job.add_done_callback(lambda done: self.tell(done.result()))
            return "Сейчас, телевизор просыпается."

    def _chosen(self, order: Order) -> str:
        """Что показать, решила модель: тогда и «другое» — ей, другое название (:meth:`asked`)."""
        said = self.do(order)
        if order.do in _ANEW:
            self._picked = True
        return said

    # ---------------------------------------------------------------- кто она

    def known(self) -> bool:
        return bool(self._book.get("host"))

    def here(self) -> bool:
        """Стоит ли её предлагать: дома она хоть раз да отзовётся, а в машине 30.12 колонка звала к телевизору трижды."""
        return self.known() and self._met

    def about(self) -> dict:
        """Кто подключён, без ключа: ``name`` и ``host``."""
        return {"name": self._book.get("name") or "Приставка", "host": self._book["host"]} if self.known() else {}

    def join(self, host: str) -> dict:
        """Познакомиться. Ключ незнаком — приставка спросит на экране, впустить ли, и ждёт ответа с пульта."""
        key = Key(*(int(part, 16) for part in self._book["key"])) if self._book.get("key") else Key.make()
        self._keep({**self._book, "key": [f"{key.n:x}", f"{key.d:x}"]})  # не впустила сразу — спросит о том же ключе
        with self._adb(host, key, port=self._port, wait=max(self._waits), ask=True) as box:
            who = _who(box)
        self._keep({**self._book, "host": host, **who})
        self.log(f"📺 приставка подключена: {who['name'] or 'без имени'}")
        return self.about()

    def forget(self) -> None:
        """Забыть приставку. Ключ остаётся: подключат снова — спрашивать на экране ей не придётся."""
        self._turn += 1
        self._keep({field: value for field, value in self._book.items() if field == "key"})
        self.log("📺 приставка забыта")

    def _keep(self, book: dict) -> None:
        """В книге лежит ключ, поэтому файл — только хозяину."""
        keep_json(self._path, book, 0o600)
        self._book = book

    # ---------------------------------------------------------------- связь

    @contextlib.contextmanager
    def _box(self):
        """Разговор с приставкой. Молчит — стучимся ещё, потом ищем: роутер мог дать ей другой адрес. Но не каждый раз:
        чаще она просто выключена. А отладку слушает не она одна, поэтому найденную узнаём по серийному номеру."""
        key = Key(*(int(part, 16) for part in self._book["key"]))
        box = self._knock(self._book["host"], key, self._waits)
        if box is None:
            lately, self._sought = self._clock() < self._sought + SEEK_AGAIN_S, self._clock()
            for host in [] if lately or not self._book.get("serial") else self.near():
                box = host != self._book["host"] and self._knock(host, key, self._waits[:1])
                if box and self._mine(box):
                    self.log(f"📺 приставка нашлась: {host}")
                    self._keep({**self._book, "host": host})
                    break
                if box:
                    box.__exit__(None, None, None)
            else:
                self._lost = True
                raise AdbError("offline", f"{self._book['host']} молчит, и рядом её нет")
        if self._lost:
            self._lost = False
            self.log("📺 приставка снова отвечает")
        self._missed, self._met = -WISH_S, True
        try:
            yield box
        finally:
            box.__exit__(None, None, None)

    def watch(self) -> None:
        """Свой поток: приставку включили — чтобы больше не засыпала и чтобы исполнить, о чём просили без неё."""
        while True:
            self.tend()
            self._nudge.clear()
            if self._wish:
                self._rest(WISH_LOOK_S)
            else:
                self._nudge.wait(WATCH_S)

    def tend(self) -> None:
        """Включённая приставка пропадает из сети: Wi-Fi экономит, чип ищет точку получше, процессор спит. 28.12 она за
        три часа была видна две минуты. Появилась — настроить; на связи постоянно — не беспокоить."""
        before, self._there = self._there, self.known() and _answers(self._book["host"], self._port)
        self._met = self._met or self._there
        if self._there and not (before and self._roused) and not self._busy:
            try:
                self._there = self.rouse()
            except AdbError as exc:
                self._there = exc.kind != "offline"  # пропала посреди разговора — через полминуты ещё раз
                self._roused = exc.kind if self._there else ""  # не впускает — и не стучимся, пока не включат снова
                self.log(f"📺 Wi-Fi приставки: {exc.kind}: {exc}")
        self._fulfil()

    def _fulfil(self) -> None:
        """Приставка вернулась — включить то, о чём просили без неё. Опять пропала — ждём дальше, но не вечно."""
        wish = self._wish
        if wish and self._clock() >= wish.till:
            self._wish = None
        elif wish and self._there:
            self._wish, self._trying = None, wish
            said = self._obey(wish.order)
            if not self._wish:
                self._until = self._clock() + NEAR_S
                self.tell(f"Приставка вернулась. {said}")

    def rouse(self) -> bool:
        """Чтобы не засыпала и не пропадала: раз за включение — и когда вернулась, потому что Android мог перезапустить
        Wi-Fi, а с ним забыл и запрет искать точку. Ещё загружается — ``False``."""
        with self._box() as box:
            ready, free, boot = (line.strip() for line in (box.shell(_BOOT).split("\n") + [""] * 3)[:3])
            if ready != "1":
                return False
            known, self._roused = boot == self._roused, boot
            if free != "1":
                if not known:
                    self.log("📺 настроить Wi-Fi приставка не даёт: в простое может не отвечать")
                return True
            if known and self._clock() < self._eased + SEEK_AGAIN_S:
                return True
            self._roused = ""  # пока не сделали
            with contextlib.suppress(AdbError):  # adbd перезапускается, и разговор обрывается
                box.raw("root:")
        self._rest(REST_S)
        with self._box() as box:
            trouble = box.shell(_AWAKE).strip()
            with contextlib.suppress(AdbError):
                box.raw("unroot:")
        self._roused, self._eased = boot, self._clock()
        self.log(f"📺 Wi-Fi приставки: {trouble[-100:]}" if trouble else "📺 Wi-Fi приставки настроен: не заснёт")
        return True

    def _mine(self, box: Adb) -> bool:
        """Та ли это приставка. Чужая впустит тоже, если отладка у неё без спроса."""
        try:
            return _who(box)["serial"] == self._book["serial"]
        except AdbError:
            return False

    def _knock(self, host: str, key: Key, waits: tuple) -> Optional[Adb]:
        """Открытый разговор; не отвечает — ``None``."""
        trouble = None
        for wait in waits:
            try:
                return self._adb(host, key, port=self._port, wait=wait).__enter__()
            except AdbError as exc:
                if exc.kind != "offline" and host == self._book["host"]:
                    raise
                trouble = exc
        if trouble and not self._lost:
            self.log(f"📺 {host}: {trouble.kind}: {trouble}")
        return None

    def near(self) -> list:
        """Адреса в домашней сети, где слушают отладку Android. Кроме своего: она открыта и на самой колонке."""
        own = self._own_ip()
        if not own:
            return []

        def open_at(host: str) -> str:
            try:
                with socket.create_connection((host, self._port), 1.5):
                    return host
            except OSError:
                return ""

        home = own.rpartition(".")[0]
        with ThreadPoolExecutor(64) as crowd:
            return [host for host in crowd.map(open_at, (
                f"{home}.{number}" for number in range(1, 255) if f"{home}.{number}" != own)) if host]

    # ---------------------------------------------------------------- странице

    def glance(self) -> dict:
        """Что на телевизоре: ``on`` (``None`` — не отвечает, а с ``asking`` — ещё не ответил), ``title``, ``playing``,
        ``paused``, ``volume``, ``channels``. Страница спрашивает каждые несколько секунд, и ждать приставку ей незачем:
        отвечаем прошлым взглядом, а смотрим в своём потоке. Разговор на все взгляды один: вход стоит трети секунды
        работы процессора."""
        now = self._clock()
        with self._eye:  # страницу открыли двое — разговор всё равно один
            self._look_till = now + GLANCED_S
            if not self._looking and now >= self._look_from:
                self._looking = True
                threading.Thread(target=self._look, daemon=True).start()
        return {**self.about(), "on": None, "asking": self._looking, "title": "", "playing": False, "paused": False,
                "volume": 0, "channels": [channel.title for channel in CHANNELS], **self._glimpse}

    def settle(self, most: float = 1.5) -> None:
        """Нажали на странице: дождаться взгляда, на котором это уже видно."""
        with self._eye:
            pressed = self._begun
            self._poke.set()
            self._eye.wait_for(lambda: self._ended > pressed or not self._looking, most)

    def _look(self) -> None:
        lost = self._lost
        try:
            with self._box() as box:
                while self._clock() < self._look_till:
                    self._begun += 1
                    on = self._awake(box)
                    now, (level, most) = (self._now(box), self._level(box)) if on else (Playing(), (0, 1))
                    self._glimpse = {"on": on, "title": self._titled(now), "playing": now.state == PLAYS,
                                     "paused": now.state == PAUSED, "volume": round(100 * level / most)}
                    with self._eye:
                        self._ended = self._begun
                        self._eye.notify_all()
                    self._poke.wait(GLANCE_S)
                    self._poke.clear()
        except Exception as exc:  # noqa: BLE001 — страница и так покажет «не отвечает»
            if not lost:
                self.log(f"📺 взгляд: {type(exc).__name__}: {exc}")
            self._glimpse, self._look_from = {}, self._clock() + SILENT_S
        finally:
            with self._eye:
                self._looking = False
                self._eye.notify_all()

    # ---------------------------------------------------------------- надписи поверх экрана

    def overlay(self, title: str, message: str = "", seconds: int = OVERLAY_S, picture: bytes = b"") -> str:
        """Карточка в углу экрана на ``seconds`` секунд поверх того, что идёт: без паузы и без смены приложения;
        ``picture`` — PNG или JPEG под текстом. Итог — для квитанций DuckSidian (``target: tv``): ``shown`` — экран
        горит, приставка не спит, приложение надпись приняло; ``dark`` — показать некому: приставка спит или не
        отвечает, экран погашен (будить не будем: надпись — не повод включать телевизор); ``missing`` — нет
        приставки, приложения TvOverlay или его права рисовать поверх; ``failed`` — не вышло. Что написано, в журнал не
        попадает: это бывает личным. Ждёт приставку — звать не из цикла событий."""
        title, message = title.strip(), _cut(message.strip(), OVERLAY_CHARS)
        seconds = max(1, min(OVERLAY_MOST_S, int(seconds)))
        if not (title or message or picture) or len(picture) > OVERLAY_PICTURE_MOST:
            said = "failed"
        elif not self.known():
            said = "missing"
        else:
            try:
                said = self._overlaid(title, message, seconds, picture)
            except AdbError as exc:
                said = "dark" if exc.kind == "offline" else "failed"
            except OSError:
                said = "failed"
        self.log(f"📺 надпись на {seconds} с: {said}")
        return said

    def _overlaid(self, title: str, message: str, seconds: int, picture: bytes) -> str:
        with self._box() as box:
            if not self._awake(box) or _dark(box):
                return "dark"
            host = self._book["host"]
            lacking = "" if _answers(host, self._overlay_port) else self._raised(box, host)
        if lacking:
            return lacking
        card = {"id": f"igorek-{secrets.token_hex(4)}", "title": title, "message": message, "source": OVERLAY_SOURCE,
                "corner": "top_end", "duration": seconds}
        if picture:
            card["image"] = base64.b64encode(picture).decode("ascii")
        return "shown" if _overlay_call(host, self._overlay_port, "/notify", card).get("success") is True else "failed"

    def _raised(self, box: Adb, host: str) -> str:
        """Служба надписей не слушает — поднять её и погасить её часы. Пусто — слушает; ``missing`` — нечего поднимать
        или ей не дали рисовать поверх; ``failed`` — не поднялась."""
        if OVERLAY_APP not in _packages(box) or not re.search(r"(?:SYSTEM_ALERT_WINDOW|Default mode): allow",
                                                               box.shell(_OVERLAY_ALLOWED)):
            return "missing"
        if "Error" in box.shell(_OVERLAY_START) or not self._waited(
                OVERLAY_UP_S, lambda: True, lambda: _answers(host, self._overlay_port)):
            self.log("📺 надписи: служба не поднялась")
            return "failed"
        _overlay_call(host, self._overlay_port, "/set/overlay", _OVERLAY_QUIET)
        self.log("📺 надписи: служба поднята")
        return ""

    def _note(self, what: str) -> str:
        """«Напиши на телевизоре, что ужин готов». Короткое — жирным заголовком, длинное — текстом под ним."""
        what = what.strip()
        if not what:
            return "Что написать на телевизоре?"
        short = len(what) <= OVERLAY_TITLE_CHARS
        return {"shown": "Написал на телевизоре.",
                "dark": "Не написал: телевизор не горит. Включи его и попроси снова.",
                "missing": "Писать на телевизоре мне нечем: на приставке нет приложения TvOverlay.",
                }.get(self.overlay(what if short else "", "" if short else what), "Написать на телевизоре не вышло.")

    # ---------------------------------------------------------------- пульт: слова → ответ

    def _on(self, _what: str) -> str:
        with self._box() as box:
            if not self._awake(box):
                box.shell("input keyevent KEYCODE_WAKEUP")
                return "Включаю телевизор."
            if _dark(box):
                return _DARK_ON
        return "Телевизор уже включён."

    def _off(self, _what: str) -> str:
        with self._box() as box:
            if not self._awake(box):
                return "Приставка и так спит."
            box.shell("input keyevent KEYCODE_SLEEP")
        return "Выключаю."

    def _awake(self, box: Adb) -> bool:
        return "mWakefulness=Awake" in box.shell("dumpsys power | grep mWakefulness=")

    def _now(self, box: Adb) -> Playing:
        """Что на экране. Телеканал плеером не представляется, и приставка отвечает о видео, которое бросили в другом
        приложении: поэтому сперва — чьё окно на экране."""
        front = _front(box)
        return Playing(PLAYS, title=self._tuned, app=front) if front in APPS else _playing(box)

    def _press(self, do: str, said: str) -> str:
        """Кнопка плеера: она действует на то, что играет, в каком бы приложении это ни было. А каналы переключаем
        сами."""
        with self._box() as box:
            now = self._now(box)
            if not now.state:
                return "На телевизоре сейчас ничего не играет."
            if now.app not in APPS:
                box.shell(f"cmd media_session dispatch {do}")
                return said
        if do in ("next", "previous"):
            return self._flip(do)
        return "Телеканал и так идёт." if do == "play" else (
            "Это телеканал: эфир на паузу не поставить. Могу выключить звук.")

    def _flip(self, do: str) -> str:
        """Соседний канал."""
        return self._channel(beside(self._tuned, 1 if do == "next" else -1).title)

    def _pause(self, _what: str) -> str:
        return self._press("pause", "Поставил на паузу.")

    def _play(self, _what: str) -> str:
        """Видео, которое включала колонка, уже не на экране — открыть его снова: приложение помнит, где бросили."""
        with self._box() as box:
            self._wake(box)
            front, now = _front(box), _playing(box)
            left = not now.state or front in APPS or self._ours(now) and now.app != front
            if self._linked and left and self._link(box, _tube_of(_packages(box)), self._linked):
                return f"Продолжаю: {_spoken(self._linked.title)}."
        return self._press("play", "Продолжаю.")

    def _next(self, what: str) -> str:
        """«Другое» сразу после поиска — следующее из найденного, а позже — то, что следующим считает плеер. «Следующий
        канал» — всегда канал."""
        if what == CHANNEL:
            return self._flip("next")
        if not self._more or self._clock() >= self._more_till:
            return self._press("next", "Включаю следующее.")
        self._more_till = self._clock() + NEAR_S
        with self._box() as box:
            self._link(box, _tube_of(_packages(box)), self._more.pop(0))
        return "Включаю другое."

    def _wind(self, what: str) -> str:
        """Перемотать на столько секунд: «+300», «-30»; «0» — к началу. Видео, которое нашла колонка, открываем заново с
        нужной секунды, в остальных нажимаем кнопку."""
        step = int(what) if re.fullmatch(r"[+-]?\d+", what) else 0
        with self._box() as box:
            now = self._now(box)
            if not now.state:
                return "На телевизоре сейчас ничего не играет."
            if now.app in APPS:
                return "Это телеканал: эфир не перемотать."
            place = max(0.0, now.at + (_uptime(box) - now.since) * (now.state == PLAYS))
            goal = max(0, round(place + step)) if step else 0
            if self._ours(now):
                self._link(box, now.app, self._linked, max(1, goal))  # ноль — «с того места, где бросили»
            else:
                presses = min(KEYS, round(abs(goal - place) / KEY_S) or 1)
                key = "KEYCODE_MEDIA_FAST_FORWARD" if goal > place else "KEYCODE_MEDIA_REWIND"
                box.shell("input keyevent" + f" {key}" * presses)
        way = "вперёд" if step > 0 else "назад"
        return f"Перемотал {way} на {span_words(abs(step))}." if step else "Включаю с начала."

    def _previous(self, what: str) -> str:
        return self._flip("previous") if what == CHANNEL else self._press("previous", "Включаю предыдущее.")

    def _back(self, _what: str) -> str:
        with self._box() as box:
            box.shell("input keyevent KEYCODE_BACK")
        return "Вернулся."

    def _home(self, _what: str) -> str:
        with self._box() as box:
            box.shell("input keyevent KEYCODE_HOME")
            self._rest(1.0)
            self._unpin(box)
        return "Главный экран."

    def _close(self, what: str) -> str:
        """Закрыть приложение совсем: то, из которого просто ушли, продолжает играть."""
        with self._box() as box:
            package = app_of(what, _packages(box))
            if not package:
                return f"Приложения «{what}» на телевизоре нет."
            box.shell(f"am force-stop {package}")
        return "Закрыл."

    @staticmethod
    def _unpin(box: Adb) -> None:
        """Убрать «картинку в картинке»: видео, из которого ушли, остаётся окном поверх всего. 28.12 так поверх кино
        висело «ВК Видео», и закрыть его просили четыре раза."""
        for package in set(re.findall(r" A=\d+:(\S+)", box.shell(_PINNED))):
            box.shell(f"am force-stop {package}")

    def _leave(self, box: Adb, package: str) -> None:
        """Перед тем как открыть ``package``: закрыть «ВК Видео», если на экране оно. Само оно, когда из него уходят,
        сворачивается в окошко и играет дальше. 29.12 оно так висело поверх YouTube: два видео разом приставка не
        тянет, всё тормозило, а колонка слушала не тот плеер, решила, что YouTube не заиграл, и включила «ВК Видео»
        снова."""
        self._unpin(box)
        if package != _VIDEO and _front(box) == _VIDEO:
            box.shell(f"am force-stop {_VIDEO}")

    def _ours(self, now: Playing) -> bool:
        """Играет то, что включили по ссылке: названия такого видео плеер не говорит, а следующего за ним — говорит."""
        return bool(self._linked) and now.app in TUBES and not now.title

    def _titled(self, now: Playing) -> str:
        return self._linked.title if self._ours(now) else now.title

    def _status(self, _what: str) -> str:
        with self._box() as box:
            if not self._awake(box):
                return "Приставка спит."
            now = self._now(box)
        if now.app in APPS:  # с пульта могли переключить
            return "Идёт телеканал. " + (
                f"Последним я включал {now.title}." if now.title else "Какой, приставка не говорит.")
        if now.state in (PLAYS, PAUSED) and self._titled(now):
            title = _spoken(self._titled(now))
            return f"{'По телевизору идёт' if now.state == PLAYS else 'На телевизоре пауза'}: {title}."
        return {PLAYS: "По телевизору что-то идёт, а названия приставка не говорит.",
                PAUSED: "На телевизоре пауза."}.get(now.state, "Телевизор включён, но ничего не играет.")

    # ---------------------------------------------------------------- громкость

    def _level(self, box: Adb) -> tuple:
        """Громкость сейчас и самая большая. Без звука — ноль."""
        said = box.shell("cmd media_session volume --stream 3 --get")
        found = re.search(r"volume is (\d+) in range \[\d+\.\.(\d+)\]", said)
        if not found:
            raise AdbError("broken", "громкости не сказала")
        return int(found.group(1)), int(found.group(2))

    def _turned(self, to: Callable[[int, int], int]) -> str:
        """Новая громкость: ``to(сейчас, самая большая)``. Был без звука — сперва вернуть его."""
        with self._box() as box:
            now, most = self._level(box)
            if not now:
                box.shell("input keyevent KEYCODE_VOLUME_MUTE")
                now, most = self._level(box)
            level = max(0, min(most, to(now, most)))
            box.shell(f"cmd media_session volume --stream 3 --set {level}")
        return f"Громкость телевизора {round(100 * level / most)} из ста."

    def _louder(self, _what: str) -> str:
        return self._turned(lambda now, _most: now + STEP)

    def _quieter(self, _what: str) -> str:
        return self._turned(lambda now, _most: now - STEP)

    def _volume(self, what: str) -> str:
        percent = min(100, int(what)) if what.isdigit() else 50
        return self._turned(lambda _now, most: round(most * percent / 100))

    def _mute(self, _what: str) -> str:
        with self._box() as box:
            if self._level(box)[0]:
                box.shell("input keyevent KEYCODE_VOLUME_MUTE")
        return "Выключил звук у телевизора."

    def _loud(self, _what: str) -> str:
        return self._turned(lambda now, _most: now)

    # ---------------------------------------------------------------- что показать

    def _open(self, what: str) -> str:
        with self._box() as box:
            package = app_of(what, _packages(box))
            if not package:
                return f"Приложения «{what}» на телевизоре нет."
            self._wake(box)
            self._leave(box, package)
            for shelf in ("LEANBACK_LAUNCHER", "LAUNCHER"):  # для телевизора у приложения бывает свой вход
                door = box.shell("cmd package resolve-activity --brief -a android.intent.action.MAIN -c "
                                 f"android.intent.category.{shelf} {package}").split()
                if door and "/" in door[-1]:
                    box.shell(f"am start -n {door[-1]}")
                    return "Открываю."
        return "Приложение есть, а открываться не хочет."

    def _channel(self, what: str) -> str:
        """Канал — ссылкой в «Цифровом ТВ»: оно открывает его сразу, искать по экрану не нужно."""
        channel = named(what, self._others)
        if not channel:
            return "Такого канала я не знаю. Знаю первую двадцатку, а остальные — по полному имени."
        with self._box() as box:
            packages = _packages(box)
            app = next((package for package in APPS if package in packages), "")
            if not app:
                return "Каналы я включаю в приложении «Цифровое ТВ», а на приставке его нет. Поставь его из магазина."
            self._wake(box)
            self._leave(box, app)
            said = box.shell(f"am start -a android.intent.action.VIEW -d 'lhd://{app}.video/{channel.number}' -p {app}")
            if "Error" in said:
                self.log(f"📺 {app}: {said.strip()[-200:]}")
                return "Приложение с каналами есть, а открывать их по просьбе не умеет. Обнови его на приставке."
        self._tuned, self._more = channel.title, []
        return f"Включаю: {channel.title}."

    def _wake(self, box: Adb) -> None:
        if not self._awake(box):
            box.shell("input keyevent KEYCODE_WAKEUP")
            self._rest(2.0)

    def _show(self, what: str) -> str:
        """Найти видео и включить. Это от пяти секунд до минуты, поэтому — в своём потоке, а человеку отвечаем сразу.
        Назвали одно место, «включи ютуб», — открыть его."""
        whole, (where, what) = Order("show", what), place(what)
        if where and not what:
            return self._open(where)
        if not what:
            return "Что показать? Скажи, например: «включи на телевизоре мультик про кота»."
        if not where and self._place and self._clock() < self._place_till:
            where = self._place  # сказали «на youtube ищи», а модель это слово потеряла
            whole = Order("show", f"{what} {_PLACES[where]}")  # приставки нет — искать там же, когда вернётся
        threading.Thread(target=self._seek, args=(whole, what, where, self._turn), daemon=True).start()
        return f"Ищу на телевизоре: {what}."

    def _seek(self, whole: Order, what: str, where: str, turn: int) -> None:
        """Включилось — молчим: видно и так. Попросили другое — бросаем на полпути."""
        def wanted() -> bool:
            return turn == self._turn

        self._busy.add(turn)
        try:
            with self._box() as box:
                self._wake(box)
                tube = "" if where == "vk" else _tube_of(_packages(box))
                first = self._tubed(box, tube, what, wanted) if tube else Tubed()
                line = moved = ""
                if not first.played and wanted():
                    if where == "youtube":
                        line = self._tube_only(tube, first, what)
                    else:
                        line = self._played(box, what, wanted)
                        line, moved = self._no_tube(tube, first, what, line)
                if not line and wanted():  # «видно и так» — только если экран горит
                    line = f"Включил, только экран погашен — {_BY_HAND}." if _dark(box) else moved
        except Exception as exc:  # noqa: BLE001 — обещали поискать: молча пропасть нельзя
            line = self._excuse(whole, exc) if wanted() else str(exc)
        finally:
            self._busy.discard(turn)
        self.log(f"📺 поиск {quoted(what)}: {quoted(line) if line else 'играет'}")
        if line and turn == self._turn and not (self._trying and self._wish):  # ждём её дальше: об этом уже сказано
            self.tell(line)

    def _tube_only(self, tube: str, first: Tubed, what: str) -> str:
        """Просили «на ютубе» — сказать, почему не вышло, а не включить другое. 29.12 имя расслышали как «кирборкджи»,
        YouTube по нему ничего не нашёл, и трижды открылось чужое видео в «ВК Видео», хотя просили «на youtube, на
        youtube». Что искали, говорим вслух: ослышались — будет слышно."""
        if first.stuck:
            return self._stuck(first.stuck, _NO_VIDEO)
        if not tube:
            return "На приставке нет YouTube. Скажи «найди в ВК» и что искать — поищу там."
        return _SILENT_TUBE if first.silent else _NOTHING.format(what=what)

    def _no_tube(self, tube: str, first: Tubed, what: str, vk: str) -> tuple:
        """На YouTube не вышло, искали в «ВК Видео», и кончилось это словами ``vk`` (пусто — играет). Что сказать, если
        не вышло и там, и что — если включилось: почему на экране вдруг «ВК Видео»."""
        if vk:
            missed = _SILENT_TUBE if first.silent else _NOTHING.format(what=what)
            return (self._stuck(first.stuck, vk) if first.stuck else missed if vk == _NO_VIDEO and tube else vk), ""
        why = ("" if not tube else f"На YouTube нашлось «{_spoken(first.stuck.title)}», но не включилось"
               if first.stuck else "YouTube не отвечает" if first.silent else "На YouTube не нашлось")
        return "", why and f"{why}, включил в «ВК Видео»."

    def _tubed(self, box: Adb, tube: str, what: str, wanted: Callable[[], bool]) -> Tubed:
        """Найти на YouTube и включить."""
        try:
            found = self._tube(what)
        except Offline as exc:
            self.log(f"📺 {exc}")
            return Tubed(silent=True)
        if not found:
            self.log(f"📺 YouTube: ничего по запросу {quoted(what)}")
        if not found or not wanted():
            return Tubed()
        self._more, self._more_till, begun = found[1:], self._clock() + NEAR_S, _uptime(box)
        self.log(f"📺 {found[0].link} {quoted(found[0].title)}")
        if not self._link(box, tube, found[0]):
            return Tubed(stuck=found[0])
        try:
            played = bool(self._waited(LINK_S, wanted, lambda: (
                now := _playing(box, tube)).state == PLAYS and now.since > begun))  # а не прежнее
        except AdbError as exc:  # пропала из сети, а ссылка уже у неё: покажет и без нас
            self.log(f"📺 {exc.kind}: {exc}")
            return Tubed(played=exc.kind == "offline")
        return Tubed(played, None if played else found[0])

    def _stuck(self, video: Video, vk: str) -> str:
        """Ссылку приставке отдали, а видео не заиграло, и «ВК Видео» не помог. 28.12 так было с «Кофе Дэнс»: к нему
        YouTube пускает только после входа в аккаунт, а колонка сказала «ничего не нашлось». Сказать как есть и
        предложить следующее найденное."""
        said = f"На YouTube нашлось «{_spoken(video.title)}», но не включилось"
        said += "" if vk == _NO_VIDEO else ", в «ВК Видео» тоже не вышло"
        if not self._more:
            return f"{said}."
        self._more_till = self._clock() + NEAR_S  # «другое» — из найденного, даже если «ВК Видео» искал долго
        return f"{said}. Скажи «другое» — включу следующее."

    def _link(self, box: Adb, tube: str, video: Video, place: int = 0) -> bool:
        """Включить видео, с секунды ``place``."""
        self._leave(box, tube)
        if video != self._linked:
            self._linked = video
            self._keep({**self._book, "video": list(video)})
        link = video.link + (f"&t={place}" if place else "")
        return "Error" not in box.shell(f"am start -a android.intent.action.VIEW -d '{link}' -p {tube}")

    def _played(self, box: Adb, what: str, wanted: Callable[[], bool]) -> str:
        """Чем кончился поиск в «ВК Видео», если не видео на весь экран. ``-S`` — начать приложение заново: от прошлого
        поиска на экране остаётся прежнее."""
        link = f"{_SEARCH}{urllib.parse.quote(what, safe='')}"
        said = box.shell(f"am start -S -a android.intent.action.VIEW -d '{link}' -p {_VIDEO}")
        if "Error" in said:
            self.log(f"📺 {_VIDEO}: {said.strip()[-200:]}")
            return _NO_VIDEO
        spot = self._waited(FOUND_S, wanted, lambda: _first(box.shell(
            "uiautomator dump /sdcard/igorek.xml >/dev/null 2>&1; cat /sdcard/igorek.xml; rm -f /sdcard/igorek.xml")))
        if not spot:
            return f"По запросу «{what}» ничего не нашлось."
        box.shell("input tap {} {}".format(*spot))
        begun = self._waited(STARTS_S, wanted, lambda: (now := _playing(box)).state == PLAYS and now.actions & _SEEKS)
        if not begun:
            return "Видео я открыл, а оно не заиграло."
        width, height = (int(side) for side in re.findall(r"(\d+)x(\d+)", box.shell("wm size"))[-1])
        for across, down in (_PLAYER, _FULL):  # первое нажатие показывает кнопки, второе — на весь экран
            box.shell(f"input tap {round(across * width)} {round(down * height)}")
            self._rest(0.5)
        return ""

    def _waited(self, most: float, wanted: Callable[[], bool], look: Callable[[], object]):
        """Смотреть, пока не увидим. Не увидели или уже не нужно — ``None``."""
        until = self._clock() + most
        while wanted() and self._clock() < until:
            seen = look()
            if seen:
                return seen
            self._rest(LOOK_S)
        return None


def _overlay_call(host: str, port: int, path: str, body: dict) -> dict:
    """Запрос приложению надписей: одно соединение в домашней сети, мимо прокси. Не ответило или ответило не объектом
    JSON — пусто."""
    link = http.client.HTTPConnection(host, port, timeout=OVERLAY_CALL_S)
    try:
        link.request("POST", path, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                     {"Content-Type": "application/json", "Connection": "close"})
        told = json.loads(link.getresponse().read(65536) or b"{}")
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        link.close()
    return told if isinstance(told, dict) else {}


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else f"{text[:most - 1].rstrip()}…"


def _answers(host: str, port: int) -> bool:
    """Слушает ли там кто-нибудь: вход по ключу стоит трети секунды работы процессора, а это — ничего."""
    try:
        with socket.create_connection((host, port), 2.0):
            return True
    except OSError:
        return False


def _who(box: Adb) -> dict:
    """Имя и серийный номер. Не Android — ``broken``."""
    model, serial, sdk = (line.strip() for line in (box.shell(_WHO).split("\n") + [""] * 3)[:3])
    if not sdk.isdigit():
        raise AdbError("broken", "отвечает не Android")
    return {"name": model, "serial": serial or model}


def _packages(box: Adb) -> set:
    return set(re.findall(r"package:(\S+)", box.shell("pm list packages")))


def _front(box: Adb) -> str:
    """Чьё окно на экране."""
    found = re.search(r" (\S+)/", box.shell(_FRONT))
    return found.group(1) if found else ""


def _dark(box: Adb) -> bool:
    """Погашен ли телевизор: экран пропал с кабеля. Приставка этого не знает или уже не отвечает — считаем, что горит:
    ссылка на видео у неё, и оправдываться не в чем."""
    try:
        return ":disconnected" in box.shell(_CABLE)
    except (AdbError, OSError):
        return False


def _tube_of(packages: set) -> str:
    """Чем на приставке смотреть YouTube; нечем — пусто."""
    return next((package for package in TUBES if package in packages), "")


def _uptime(box: Adb) -> float:
    """Сколько секунд она включена: по этим часам живёт и плеер."""
    return float(box.shell("cut -d' ' -f1 /proc/uptime"))


def _playing(box: Adb, app: str = "") -> Playing:
    """Что делает плеер. Их на приставке бывает несколько: главный — тот, что играет, за ним — тот, что на паузе.
    ``app`` — спросить только его: рядом может играть и чужой."""
    found = [Playing()]
    for block in box.shell("dumpsys media_session").split("package=")[1:]:
        state = re.search(r"state=(?:PlaybackState \{state=)?(?:\w+\()?(\d+)", block)
        about = re.search(r"metadata:.*?description=(.*)", block)
        title = about.group(1).rsplit(", ", 2)[0].strip() if about else ""
        found.append(Playing(int(state.group(1)) if state else 0, _number("actions", block),
                             "" if title == "null" else title, block.split()[0], _number("updated", block) / 1000,
                             _number("position", block) / 1000))
    return max((now for now in found if now.app in (app or now.app, "")),
               key=lambda now: {PLAYS: 2, PAUSED: 1}.get(now.state, 0))


def _number(field: str, block: str) -> int:
    found = re.search(rf"\b{field}=(\d+)", block)
    return int(found.group(1)) if found else 0


def _spoken(title: str) -> str:
    """Название для голоса: «Один дома 🎄 Фильм целиком | Чёткая картинка» → «Один дома»."""
    parts = re.split(r"[^\w\s.,!?:;()«»\"'’&+%№/—–-]+", title)
    return next((part.strip(" .,:—–-") for part in parts if re.search(r"\w", part)), title)


def _first(screen: str) -> Optional[tuple]:
    """Середина первого найденного видео в разметке экрана; его ещё нет — ``None``."""
    try:
        nodes = xml.etree.ElementTree.fromstring(screen[screen.index("<?xml"):]).iter("node")
    except (ValueError, xml.etree.ElementTree.ParseError):
        return None
    for node in nodes:
        if node.get("resource-id", "").endswith("/video_item_list_root"):
            left, top, right, bottom = map(int, re.findall(r"\d+", node.get("bounds", "")))
            return (left + right) // 2, (top + bottom) // 2
    return None


def app_of(name: str, packages: set) -> str:
    """Пакет приложения по его имени; такого нет — пусто."""
    said = " ".join(words_of(name))
    for pattern, wanted in _APPS:
        if re.fullmatch(pattern, said):
            return next((package for package in wanted if package in packages), "")
    latin = said.translate(_LETTERS)
    return next((package for package in sorted(packages) if len(latin) > 2 and any(
        part.startswith(latin) for part in package.split("."))), "")


# ------------------------------------------------------------------ тул модели

TV_TOOL = "tv"
_DEEDS = ("show", "channel", "open", "close", "pause", "play", "next", "previous", "wind", "louder", "quieter",
          "volume", "mute", "loud", "on", "off", "home", "back", "status", "note")
TV_FACTS = f"- The TV at this home is yours to control: the `{TV_TOOL}` tool; never say you cannot.\n"


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "The TV at this home, an Android box. Call it whenever the person wants something on the TV, however they put "
        "it («хочу мультики на большом экране», «на телеке что-то громко», «что там показывают»), and say nothing "
        "yourself: the speaker does it and answers. `show` finds a video on YouTube and plays it: put a short search "
        "query in `what`. Asked for a kind and not for a title («какую-нибудь киношку для десятилетнего», «фильм про "
        "любовь», «что-нибудь весёлое»), choose one well-known film or cartoon yourself, right for those who watch, "
        "and search for its title: «фильм Приключения Электроника», never «фильм для детей»; asked for another one "
        "then, `show` another title. `next` right after `show` plays another video found by the same words. `play` "
        "goes on with what was paused or left, the last film too. `channel` turns on a live TV channel "
        f"named in `what`: {_TITLES} or any other by its full name; `next` and `previous` with «{CHANNEL}» in `what` "
        "turn to the one beside it. `open` opens an app named in `what`, `close` closes it, with its small window too. "
        "`wind` takes seconds in `what`: «+300» — forward, «-60» — back, «0» — from the beginning. "
        "`volume` takes percent in `what`. `loud` brings the sound back after `mute`. `on` wakes the box, `off` puts "
        "it to sleep. `status` tells what is on this screen right now («что это за фильм?», «что там показывают?»). "
        "A question about the TV programme — «что сегодня по телевизору?», «что идёт по Первому каналу?», «во сколько "
        "«Ирония судьбы»?» — is not for this tool: answer it with `search_web`, and never switch the channel or wake "
        "the box for it. `note` writes the words in `what` in a corner of the screen for 15 seconds over whatever is "
        "on, without pausing it: when asked to write words, a message or a reminder on the TV («напиши на телевизоре, "
        "что ужин готов» → «Ужин готов!»), never to find a video. The speaker's own music, radio and stories are not "
        "the TV: use this only when the TV is meant.")
    return TV_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": list(_DEEDS)},
        "what": {"type": "string", "description": "For `show` — what to search for, for `channel` — the channel, for "
                 "`open` and `close` — the app, for `volume` — percent, for `wind` — seconds, for `next` and "
                 f"`previous` — «{CHANNEL}» if a TV channel is meant, for `note` — the words to write. Otherwise "
                 "omit."}},
    }, "action.local", "say"


def install_tool(stand, tv: Tv) -> None:
    """Обработчик тула: отвечает человеку сама колонка (``say``), а не модель."""

    def tool(args: dict) -> tuple:
        do = str(args.get("do") or "")
        if do not in _DEEDS:
            return False, {"status": "rejected", "detail": f"телевизор не умеет «{do}»"}
        return True, {"status": "done", "say": tv.answer(Order(do, str(args.get("what") or "")))}

    setattr(stand.tools, f"_t_{TV_TOOL}", tool)
