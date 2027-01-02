"""Лампа дома: просьба словами или от модели → что сделать с лампой → что ответить человеку (ADR-0148).

Слова разбирает :mod:`station_lamp_ask`, картинками ведает :mod:`station_lux`, сетью — :mod:`station_lamp`."""

from __future__ import annotations

import collections
import contextlib
import json
import math
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterator, NamedTuple, Optional

import station_company as company
import station_deepseek
import station_dice
import station_fields
import station_flags as flags
import station_lux as lux
import station_scene as scene
from station_artist import Artist
from station_keep import keep_json
from station_lamp import BRIGHTNESS_MAX, DARK, SLEEP_MAX_MIN, Lamp, LampError, find_lamp, is_lamp, lan_transport
from station_lamp_ask import (Order, amends, as_it_is, asked, complains, drawn_here, pictured, redraws,
                              under_picture, warmth_said)
from station_moves import Choreographer, Staged
from station_offline import PHRASES
from station_sight import Seen, Sitter
from station_when import MINUTE, span_words
from station_words import alike, plural, quoted, words_of

#: Ступени «ярче» и «темнее»: на глаз соседние отличаются одинаково.
STEPS = (1, 2, 4, 8, 16, 32, 48, 64, BRIGHTNESS_MAX)
#: Столько секунд после разговора о лампе «выключи» и «другой» — о ней.
NEAR_S = 120.0
#: Лампа в той же комнате отвечает за десятые доли секунды. Дольше — она выключена или сменила адрес.
KNOWN_S = 1.5
#: Столько ждёт тул модели: он держит всю колонку, а искать лампу по сети — секунды.
PATIENCE_S = 1.2
#: Через столько после запуска картинки смотрим, что получилось на диодах.
LOOK_S = 0.4
#: О новой картинке ответ лампы о себе узнаёт за секунду. Столько верим книге, а не ему.
SETTLE_S = 2.0
#: Сколько раз модель берётся за один рисунок и сколько ждать листа, с: приходит он за две, а замолчит — спросим снова.
TRIES, _SHEET_S = 3, 20
#: Лампа не ответила, когда рисунок уже готов: показать его ещё раз через столько секунд.
SHOW_AGAIN_S = (2.0, 5.0)
#: Сколько неудачных листов и поправок помнить о картинке и скольких нарисованных дома героев назвать режиссёру.
_TRIED_MOST, _OWN_MOST = 4, 40
#: Сколько новых героев в сутки колонка заказывает по своей воле, под музыку: каждый — десятая доля процента недельного
#: запаса подписки.
_BY_ITSELF, _DAY_S = 20, 24 * 60 * MINUTE
#: Столько секунд картинку ещё можно поправить: «добавь луну», «пусть прыгает выше».
FRESH_S = 600.0
#: Столько секунд гостит картинка к случаю (:meth:`Light.moment`).
MOMENT_S = 240.0
#: И столько — к броску кубика или к победе.
GLIMPSE_S = 12.0
#: А гость по телефону — пока не положит трубку, но не дольше.
GUEST_S = 900.0
#: «Сделай её красной» — о картинке, если последним делом показали её, и о самой лампе, если её включили.
_PICTURES, _ITSELF = ("draw", "effect", "next"), ("on", "off")
#: Человек выбрал, что гореть: оно и горит, пока он не выберет другое, а сама колонка картинок больше не меняет.
_CHOSEN = (*_PICTURES, "color", "text", "put", "exhibit", "cycle", "photo")
_STAYS = "Сам картинки больше не меняю."
#: На это лампа отвечает словами, а таймер сна у неё свой: в назначенный час исполнять тут нечего.
_TOLD = ("now", "list", "climate", "thermometer", "studio", "address", "look", "sleep")
#: Сколько градусов бывает в комнате: другое — оговорка.
_ROOM_C = (5, 40)
#: Почему лампа не поправила градусы: её слово → что сказать человеку.
_UNMENDED = {
    "not-warm-yet": "Лампа ещё не прогрелась: её включили недавно. Скажи то же самое минут через двадцать.",
    "no-sensor": "Датчик в лампе молчит, поправлять нечего.",
    "too-far": "Так сильно лампа сама себя не греет. Проверь: нужны градусы в комнате, рядом с лампой.",
}

#: Как ещё называют эффекты, которые лежат в самой лампе.
_ALSO = {"noise-fire": ("камин", "костёр", "пламя"), "fire-particles": ("искры", "светлячки"), "rain": ("ливень",),
         "starfield": ("звёзды", "космос", "звёздное небо"), "aurora": ("сияние",), "snake": ("змея",),
         "nyan-cat": ("нянкэт", "нян кэт"), "dna": ("спираль", "днк")}
#: Рисунок готов: что на нём. «Смотри» и «вот» здесь нельзя: в них своё ухо слышит «стоп», и колонка замолкает на
#: полуслове (замер 26.12: 0,31–0,55, у этих — не больше 0,17).
_DONE = "Готово: {}.", "Нарисовано: {}.", "Получилось: {}."
#: Перерисовать узор или прибор художник берётся подумав. И подсказка тому, кто просит перерисовать уже не в первый раз.
_LONG = "Подумаю подольше, с полминуты.", "Дай с полминуты, подумаю."
#: Героя нет в наборе — его рисует художник. Пока рисует, на лампе карандаш.
_NEW = "Такого я ещё не рисовал. Дай полминуты.", "Это новый герой, рисую с нуля. С полминуты."
_ANEW = "Рисую его заново, с полминуты.", "Дай с полминуты, перерисую его."
#: Движения нет в наборе — его ставит хореограф: образец, позы, взгляд со стороны, поправка.
_MOVES = "Такого я ещё не ставил. Дай полминуты, разучу.", "Разучиваю движения, это с полминуты."
_MOVES_ANEW = "Переставлю движения, с полминуты.", "Дай с полминуты, разучу по-другому."
_PENCIL = {"who": "карандаш", "does": "shake", "gives": "sparks"}
_HINT = " Если опять не то, скажи, что поправить."
#: На снимке их несколько, посмотрел ещё раз — и увидел то же самое.
_SAME = "Посмотрел ещё раз — вижу их так же. Скажи, что поправить: у кого какая шапка, волосы или куртка."
#: Рассвет к будильнику: картинка из комплекта и её ход — сама по себе она светает и темнеет по кругу.
_SUNRISE, _PACE = "Рассвет", "(0.5 - 0.5 * cos(t * 2 * pi / 120))"
#: Картинка из комплекта: тёмная ёлка, по которой снизу вверх бегут огни. О ней — своими словами.
_TREE = "Огни на ёлке"
#: Прежняя картинка гаснет плавно, и рано прибавить свет — вспыхнет она. После будильника лампа горит ещё час.
_FADE_S, _MORNING_MIN = 2.0, 60
#: «Выведи на лампу иероглифы» — просят показать их, а не написать это слово.
_NOT_WORDS = re.compile(r"иероглиф|узор|картин|рисун|орнамент", re.I)
#: Как часто спрашивать лампу о ней самой, пока открыта страница колонки, и какие готовые картинки — на её кнопках.
GLANCE_S = 3.0
_BUTTONS = ("Живые картинки", "Светомузыка", "Ёлочка", "Огонь", "Снегопад", "Северное сияние", "Море", "Ночник",
            "Салют", "Радуга", "Гирлянда", "Аттрактор Лоренца", "Множество Мандельброта", "Живые кораллы", "Эквалайзер",
            "Лава-лампа", "Сердечко", "Часы")
#: Список, который колонка заводит в лампе, если своего у неё нет, и сколько секунд горит каждый эффект.
_CYCLE, _CYCLE_MOST, _CYCLE_S = "igor-cycle", 15, 60
#: Нарисованное руками на странице самой лампы: так начинается id рисунка, так зовётся список из них, столько секунд
#: горит каждый. Страница для рисования есть у прошивки не старше этой.
_BY_HAND, _SHOW, _SHOW_S, _STUDIO_SINCE = "drawing-", "drawings", 20, (0, 3)
_STUDIO = ("Рисуй на телефоне или планшете: открой мою страницу и нажми под лампой «Рисовать самим».",
           "Давай! Открой мою страницу на телефоне или планшете, под лампой там кнопка «Рисовать самим».")
#: Картинку с телефона присылают со страницы колонки: как — тому, кто спросил вслух, и как она зовётся без имени.
_SEND = ("Открой на телефоне мою страницу: под лампой там кнопка «Картинка с телефона».",
         "Можно! На моей странице под лампой есть кнопка «Картинка с телефона»: выбери снимок, и он загорится.")
#: У кого из домашних есть чат с колонкой, тому проще прислать её туда (:meth:`Light.see`).
_SEND_THERE = " А пришлёшь в чат, в Телеграм, — нарисую по ней сам."
_PHOTO = "Картинка с телефона"
#: Столько секунд подряд таймера нет — значит, он отзвонил или его сняли: пора вернуть лампе её картинку.
_RUNG = 3
#: Столько помним, какие картинки в лампе: рисунок мог появиться минуту назад, мимо колонки.
_LEARNT_S, _WATCH_S = 30.0, 90.0


def _named(name: str, **how: str) -> dict:
    """Картинка с именем. ``how`` — чем её зажечь: ``preset`` или ``playlist`` из лампы либо ``source``."""
    return {"name": name, "line": f"На лампе — {name}.", **how}


def _drawn(picture: lux.Picture) -> tuple:
    """Имена и картинка, которая лежит у колонки."""
    return (picture.name, *picture.names), _named(picture.name, source=picture.source)


def _dancer(picture: lux.Picture) -> tuple:
    """Она же, но из тех, что пляшут под музыку (:meth:`Light._with_music`)."""
    names, known = _drawn(picture)
    return names, {**known, "dances": True}


_WARM = {"line": "Лампа горит тёплым белым.", "source": lux.fill((255, 150, 60))}


def _painted(wish: dict, source: str, sheet: dict) -> dict:
    """Рисунок модели под именем, которое она ему дала; ``wish`` — чем просили, ``sheet`` — её лист: по нему рисунок
    потом поправят."""
    title, what = lux.title_in(source), pictured(wish["asked"]) or wish["asked"]
    return {**_named(title or lux.titled(what), source=source), **wish, "sheet": sheet, "dances": True,
            **({} if title else {"line": f"На лампе то, что попросили нарисовать: {what}."})}


def _wished(what: str, before: Optional[dict]) -> dict:
    """Чем просили картинку: ``asked`` — сама просьба, ``added`` — поправки к ней, ``tried`` — листы, которые не
    понравились. Поправка просьбу не меняет: запомненный жираф найдётся по «жирафа», а не по «добавь луну»."""
    if not before or not (amends(what) or complains(what)):
        return {"asked": what}
    wish = {"asked": before.get("asked", before["name"]), "added": before.get("added", []),
            "tried": before.get("tried", [])}
    if complains(what):
        return {**wish, "tried": scene.tried(before)[-_TRIED_MOST:]}
    return {**wish, "added": [*wish["added"], what][-_TRIED_MOST:]}


class _Job(NamedTuple):
    """Один рисунок: лампа, номер просьбы, её слова, чем просили картинку, та, что на лампе, и перерисовать ли её."""

    lamp: Lamp
    ticket: int
    what: str
    wish: dict
    before: Optional[dict]
    again: bool
    quiet: bool = False  # рисует колонка по своей воле: говорить об этом незачем
    new: bool = True  # можно ли заказать художнику нового героя
    sitter: Optional[Sitter] = None  # картинка, по которой рисуют главного из них
    drawn: Optional[dict] = None  # кого по этой просьбе уже нарисовали и по какому описанию: лист исправят, а герой останется


def _for_painter(job: _Job) -> str:
    """Просьба художнику: что нарисовать, что потом уточняли и что из его программ сейчас на лампе."""
    order = lux.order_for(job.wish["asked"], job.wish.get("added", ()))
    if not job.before or not job.before.get("sheet", {}).get("lux"):
        return order
    fix = ("Человеку она не понравилась. Нарисуй заново: понятнее и заметно иначе." if job.again
           else "Если просят её поправить — поправь её.")
    return f"{order}\n\nСейчас на лампе твоя программа:\n{job.before['source']}\n{fix}"


def _has_studio(seen: dict) -> bool:
    """Умеет ли прошивка лампы рисовать на своей странице. Пробная сборка без номера — свежая."""
    version = re.match(r"v?(\d+)\.(\d+)", str(seen.get("version", "")))
    return bool(seen) and (version is None or (int(version[1]), int(version[2])) >= _STUDIO_SINCE)


def _on_air(seen: dict) -> Optional[dict]:
    """Что горит, по словам самой лампы. О картинке, которую ей прислали, она не помнит — ``None``. Как и о той, что
    рисуют для неё сейчас: называет она свою, которая под ней."""
    if seen.get("streaming"):
        return None
    preset = seen.get("activePresetId")
    name = seen.get("activePresetName") or preset
    if seen.get("activePlaylistId"):
        return {"playlist": seen["activePlaylistId"], "name": name,
                "line": "Картинки на лампе сменяют друг друга" + (f", сейчас — {name}." if name else ".")}
    return _named(name, preset=preset) if preset else None


def _degrees(seen: dict) -> str:
    warmth = round(seen["temperatureC"])
    return f"{warmth} {plural(warmth, 'градус', 'градуса', 'градусов')}"


def _room(seen: dict) -> str:
    damp = round(seen.get("humidityPercent") or 0)
    return f"В комнате {_degrees(seen)}" + (
        f", влажность {damp} {plural(damp, 'процент', 'процента', 'процентов')}." if damp else ".")


class Light:
    """Одна лампа. Её адрес и последняя картинка — в ``lamp.json``, картинки, которые человек попросил запомнить, —
    в ``lamp_pictures``: ни перезапуск колонки, ни её обновление их не теряют.

    С лампой говорит один поток за раз (``_lock``); картинку модель рисует без него, а показывает, только если за это
    время не попросили другую (``_ticket``)."""

    def __init__(self, base: Path, log: Callable[[str], None], own_ip: Callable[[], str],
                 model: Optional[Callable[[str], str]] = None, painter: Optional[Callable[[str], str]] = None,
                 thinker: Optional[Callable[[str], str]] = None, artist: Optional[Artist] = None,
                 choreographer: Optional[Choreographer] = None, *, transport=lan_transport, find=find_lamp,
                 clock=time.monotonic, pause=time.sleep) -> None:
        self.log = log
        #: Сказать человеку то, что выяснилось уже после ответа. Динамик подставляет свою очередь.
        self.tell: Callable[[str], object] = log
        #: Показана картинка, о которой просили: её имя — в дневник (:mod:`station_diary`).
        self.shown: Callable[[str], object] = lambda name: None
        #: Режиссёр придумывает сценку, художник пишет программу для того, чего в сценках нет, а думающий художник
        #: берётся за неё, когда первая не понравилась. Героев, которых нет в наборе, рисует :mod:`station_artist`.
        #: Режиссёра зовёт и рамка: он понимает, что просят движение (:mod:`station_frame`).
        self.director, self._painter, self._thinker, self._artist = model, painter, thinker, artist
        #: Движения, которых нет в наборе, ставит :mod:`station_moves`.
        self._choreographer = choreographer
        #: Есть ли у кого-нибудь чат с колонкой: туда присылают картинки.
        self.chatty: Callable[[], bool] = lambda: False
        self._sitter: Optional[Sitter] = None  # последняя картинка, которую прислали, чтобы нарисовать по ней
        self._own_ip, self._transport, self._find = own_ip, transport, find
        self._clock, self._pause = clock, pause
        self._path, self._shelf, folder = base / "lamp.json", base / "lamp_pictures", base / "assets" / "lamp"
        self._figures, self._letters, self._flags = folder / "figures.txt", folder / "art.txt", folder / "flags.txt"
        self._pictures = lux.load_pictures(folder)
        #: Номера, нарисованные от руки по кадрам: художнику таких не нарисовать, поэтому и «нарисуй» — о них.
        self._numbers = lux.load_pictures(folder / "numbers")
        self._shows = [lux.Picture(names[0], names[1:], source) for names, source in scene.shows(self._figures)]
        self._kept = lux.load_pictures(self._shelf)
        self._book = self._read()
        self._lock, self._ticket, self._until, self._settled = threading.RLock(), 0, 0.0, 0.0
        self._since, self._pictured, self._heard = -FRESH_S, False, ""
        self._how_warm = False  # спросили, сколько на градуснике, и ждём числа
        self._painting, self._drawing = 0, ""  # номер просьбы, по которой сейчас рисуют, и что
        self._pencil = 0  # и та, по которой на лампе карандаш
        self._staging = 0  # и та, для которой хореографа уже звали
        self._ordered: collections.deque = collections.deque()  # когда заказывали новых героев по своей воле
        #: Что лампа и её яркость ответили странице, когда, и спрашиваем ли сейчас.
        self._seen, self._bright, self._glanced, self._glancing = {}, 0, -GLANCE_S, False
        self._learnt = -_LEARNT_S
        #: Просьба, по которой лампа отдана таймеру (:meth:`_lend`).
        self._lent = -1
        #: Куда вернуться из цепочки временных картинок (номер последней, была ли погашена, что горело).
        self._visit = (-1, False, None)
        #: Кто меняет картинки под то, что вокруг (``station_follow``). Даёт хост, когда начал слушать.
        self.follower = None
        self.fields = station_fields.Fields(base, log, clock=clock, pause=pause)
        self._hand = ThreadPoolExecutor(1)

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str) -> Optional[Order]:
        """Фраза человека → просьба к лампе или ``None``: решит модель. Лампу не назвали («включи огонь») — слушаемся,
        только когда она в доме есть и такая картинка готова."""
        self._heard, near = text, self._clock() < self._until
        order, waited, self._how_warm = asked(text, near), near and self._how_warm, False
        if waited and warmth_said(text):  # «сколько на градуснике?» — «двадцать два»: это не яркость
            order = Order("thermometer", warmth_said(text))
        if self._before() and (redraws(text) or near and (complains(text) or self._amended(order, text))):
            order = Order("draw", text)
        if order and not self._ours(order):
            order = None
        if order == Order("follow", "0", True) and not (self.follower and self.follower.on):
            order = None  # «хватит рисовать» — не лампе: сама она и не рисует
        if order == Order("dance", "0", True) and not (self._book.get("shown") or {}).get("dances"):
            order = None  # «не танцуй» — тоже не ей
        self._talked(order)
        return order

    def _ours(self, order: Order) -> bool:
        """Лампу назвали — или она в доме есть и такая картинка готова."""
        return not order.guess or bool(self._book.get("url")) and (
            order.do != "effect" or bool(self._ready(order.what)))

    def can(self, deed: str, whole: str) -> bool:
        """Исполнит ли лампа такую просьбу, когда придёт её час. «Погаси свет через полчаса» — это её таймер сна."""
        order = asked(deed) if self.known() else None
        return bool(order) and order.do not in _TOLD and self._ours(order) and not asked(whole)

    def _amended(self, order: Optional[Order], text: str) -> bool:
        """Поправка к картинке. Просто «синий» — тоже: одним цветом лампа горит, если назвали или включили её саму."""
        if order is None:
            return amends(text)
        named = asked(text)  # «сделай лампу зелёной» понятно и без разговора — это не о картинке
        return order.do == "color" and self._pictured and not (named and named.do == "color")

    def _talked(self, order: Optional[Order]) -> None:
        self._until = self._clock() + NEAR_S if order else 0.0
        if order and order.do in _PICTURES + _ITSELF:
            self._pictured = order.do in _PICTURES

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло. Ждёт лампу — звать не из цикла событий."""
        try:
            with self._lock:
                lamp, seen = self._reach()
                self._after_dawn(lamp, order.do)
                before = self._ticket
                said = getattr(self, f"_{order.do}")(lamp, seen, order.what.strip())
                if order.do in _CHOSEN and self._ticket != before:
                    said = self._stays(said)
        except Exception as exc:  # noqa: BLE001 — человек ждёт ответа, чем бы лампа ни удивила
            self.log(f"💡 {order.do}: {type(exc).__name__}: {exc}")
            lost = isinstance(exc, LampError) and exc.kind == "offline"
            return self._phrase("lamp_lost") if lost else "Лампа не послушалась. Попробуй ещё раз."
        self.log(f"💡 {order.do}: {quoted(said)}")
        return said

    def _stays(self, said: str) -> str:
        """Выбранное человеком — насовсем: 28.12 светомузыку через пять минут сменила картинка под то, что играет, а он
        «думал, что она будет всегда». Песочные часы — на время таймера, ему и мешать незачем."""
        if not (self.follower and self.follower.on) or self._on_loan():
            return said
        self.follower.every(0)
        return f"{said} {_STAYS}"

    def hang(self, name: str, source: str) -> str:
        """Картинка с телефона: показать, а с именем — и запомнить."""
        return self.do(Order("photo", json.dumps([name, source])))

    def see(self, picture: bytes, words: str) -> Seen:
        """Картинка из чата и подпись к ней → что на ней. Просить «как на картинке» — о последней, на которую посмотрели."""
        seen = self._artist.see(picture, words) if self._artist else Seen(
            "Чтобы разглядывать картинки, мне нужен ключ MiniMax.")
        self._sitter = seen.sitter or self._sitter
        return seen

    def answer(self, order: Order) -> str:
        """То же для тула модели: лампа задумалась — итог колонка скажет, когда он будет."""
        if order.do in ("draw", "effect") and self._before() and (complains(self._heard) or amends(self._heard)):
            # Поправку модель пересказывает, и смысл теряется: 27.12 «перерисуй, не то» стало «танк едет по полю»
            order = Order("draw", self._heard)
        self._talked(order)
        job = self._hand.submit(self.do, order)
        try:
            return job.result(PATIENCE_S)
        except TimeoutError:
            job.add_done_callback(lambda done: self.tell(done.result()))
            return "Ищу лампу, сейчас скажу."

    def paint(self, what: str, wake: bool) -> str:
        """Нарисовать молча: просит не человек, а :mod:`station_follow`. ``wake`` — можно и погашенную. Ждёт, пока
        дорисует. Пусто — готово или уже попросили другое; ``off`` — лампа погашена или в ней рассвет, ``busy`` —
        рисуют то, что попросил человек, ``failed`` — не вышло."""
        with self._lock:
            if self._painting or self._on_loan():
                return "busy"
            lamp, seen = self._reach()
            if self._book.get("dawned") or not wake and self._dark(lamp, seen):
                return "off"
            self._ticket += 1
            while self._ordered and self._clock() - self._ordered[0] > _DAY_S:
                self._ordered.popleft()
            job = _Job(lamp, self._ticket, what, {"asked": what}, None, again=False, quiet=True,
                       new=len(self._ordered) < _BY_ITSELF)
        return "" if self._stage(job) else "failed"

    def moment(self, what: str, wake: bool) -> None:
        """Временный рисунок к случаю (:mod:`station_mood`)."""
        self._visitor(what, wake, self._stage, MOMENT_S)

    def glimpse(self, show: str, wake: bool) -> None:
        """К игре (:mod:`station_games`): кубик, монетка, отгадка, о ком речь или салют победителю — на несколько секунд;
        флаг, буква и картинка за занавесом ждут, пока думает человек."""
        kind, _, what = show.partition(" ")
        hidden = lux.figures_called(self._figures, [words_of(one) for one in what.split("|")]) if kind == "picture" else {}
        answer = lux.figure_called(self._figures, what) if kind == "figure" else None
        if kind == "about":  # «у осьминога три сердца» — осьминог; никого из набора не назвали — лампа горит как горела
            answer = next(iter(lux.figures_in(self._figures, what)), None)
            if not answer:
                return
        flag = [flag for flag in flags.flags(self._flags) if f"flag {flag.code}" == show] if (
            show.startswith("flag ")) else []
        sheet = {"name": lux.titled(answer.names[0]), "who": answer.names[0], "does": "jump"} if answer else {
            "name": "Победа", "show": "fireworks"}
        picture = {"name": "Игра", "line": "На лампе — игра.",
                   "source": lux.veiled(hidden[0], hidden.get(1)) if hidden else flags.show(flag) if flag else
                   station_dice.picture(show) or scene.compose(sheet, self._figures)}
        stays = GLIMPSE_S * {"letter": 4, "flag": 4, "picture": 6}.get(kind, 1)
        self._visitor(show, wake, lambda job: not self._put_up(job, picture), stays)

    def near(self) -> bool:
        """Можно ли показать что-нибудь прямо сейчас: лампа отвечает и не занята. Искать её по сети некогда."""
        if not self.known() or self._painting or self._on_loan() or self._book.get("dawned"):
            return False
        try:
            return is_lamp(Lamp(self._book["url"], self._transport, KNOWN_S).status())
        except LampError:
            return False

    def guest(self, sheet: dict, wake: bool, stays: Callable[[], bool]) -> None:
        """Тот, кому позвонили (:mod:`station_guest`): стоит на лампе, пока у трубки, — ``stays``."""
        picture = {"name": sheet["name"], "line": f"На лампе — {sheet['name']}.",
                   "source": scene.compose(sheet, self._figures)}
        self._visitor(sheet["name"], wake, lambda job: not self._put_up(job, picture), GUEST_S, stays)

    def _visitor(self, what: str, wake: bool, stage: Callable[[_Job], bool], seconds: float,
                 stays: Optional[Callable[[], bool]] = None) -> None:
        """Показать и вернуть то, что было. Снимок и номер берём вместе: за время рисования могут попросить другое. Две
        радости подряд — вернуться к тому, что было до обеих. Ждёт — звать из своего потока."""
        try:
            with self._lock:
                if self._painting or self._on_loan() or self._book.get("dawned"):
                    return
                lamp, seen = self._reach()
                dark = self._dark(lamp, seen)
                if dark and not wake:
                    self.log("💡 к случаю не нарисовал: ночь")
                    return
                was = self._burning(seen) or self._book.get("shown")
                visiting = self._visit[0] == self._ticket and not dark and not _on_air(seen)
                if visiting:
                    _, dark, was = self._visit
                self._ticket += 1
                # к радости и к беде картинка нужна сразу, а не через полминуты: новых героев не ждём
                job = _Job(lamp, self._ticket, what, {"asked": what}, None, again=False, quiet=True, new=False)
                self._visit = (job.ticket, dark, was)
            shown = False
            try:
                shown = stage(job)
                if shown and not self._stale(job):
                    self.log(f"💡 к случаю: {quoted(what)}")
                    while seconds > 0 and (not stays or stays()):
                        step = 1.0 if stays else seconds
                        self._pause(step)
                        seconds -= step
            finally:
                if shown or visiting:
                    self._end_visit(job, dark, was)
                with self._lock:
                    if self._visit[0] == job.ticket:
                        self._visit = (-1, False, None)
        except Exception as exc:  # noqa: BLE001 — лампа, сеть, модель: слова уже прозвучали и без картинки
            self.log(f"💡 к случаю не вышло: {type(exc).__name__}: {exc}")

    def _end_visit(self, job: _Job, dark: bool, was: Optional[dict]) -> None:
        """За четыре минуты меняется и адрес. Связь пропала — дать ей вернуться, а человеку — передумать."""
        for delay in (0, *SHOW_AGAIN_S):
            if delay:
                self._pause(delay)
            try:
                with self._lock:
                    if self._stale(job) or self._book.get("dawned") or self._on_loan():
                        return
                    lamp, seen = self._reach()
                    if self._dark(lamp, seen) or _on_air({**seen, "streaming": False}):
                        return  # на самой лампе погасили или выбрали другое
                    if seen.get("streaming") and not self.fields.on:
                        return  # рисует кто-то другой
                    if dark:
                        lamp.turn_off()
                        self.fields.stop()
                        self._remember(was, dark=True, recall=True)
                    elif was:
                        # _show выдал бы новый номер ещё до ответа лампы, лишив нас повтора при таймауте.
                        restored, _ = self._light(lamp, was, looks=0)
                        self._remember(restored, dark=False)
                        self._since = self._clock()
                    self._ticket += 1
                    return
            except LampError as exc:
                if exc.kind != "offline":
                    raise
                self.log(f"💡 не вернул картинку: {exc}")

    def about(self) -> Optional[dict]:
        """Что с лампой — странице колонки: по последнему ответу, а новый спрашиваем в своём потоке, чтобы не ждать
        погашенную. Лампы в доме нет — ``None``."""
        if not self.known():
            return None
        if not self._glancing and self._clock() - self._glanced > GLANCE_S:
            self._glancing = True
            threading.Thread(target=self._glance, daemon=True).start()
        seen, shown = self._corrected(self._seen), self._book.get("shown") or {}
        power = seen.get("power") or {}
        lit = power["on"] if "on" in power and self._glanced > self._settled else not self._book.get("dark")
        return {"there": bool(self._seen), "on": bool(self._seen) and lit, "brightness": self._bright,
                "name": "Песочные часы" if self._on_loan() else (
                    (_on_air(seen) or shown).get("name") or shown.get("line", "").strip(".")),
                "off_in": power.get("offInSeconds", 0), "painting": self._drawing if self._painting else "",
                "studio": f"{self._book['url']}/draw" if _has_studio(self._seen) else "",
                "follow": bool(self.follower and self.follower.on), "pictures": self._offered(),
                "dance": not self._book.get("still") if self._alive() else None}

    def doing(self) -> str:
        """Что колонка делает с лампой сама, без просьбы; ничего — пусто."""
        return self.follower.told if self.follower else ""

    def _glance(self) -> None:
        """Спросить лампу, как она. Адрес сменился — найдёт её первая же просьба, а не страница."""
        try:
            lamp = Lamp(self._book["url"], self._transport, KNOWN_S)
            self._seen, self._bright = lamp.status(), round(100 * lamp.brightness() / BRIGHTNESS_MAX)
            self._meet(self._seen)
            self._refresh(lamp)
        except LampError:
            self._seen = {}
        self._glanced, self._glancing = self._clock(), False

    def _offered(self) -> list:
        """Имена на кнопках: что нарисовали руками, что просили запомнить и готовые, что к месту и ко времени."""
        drawn = [name for _, name in self._by_hand()][-6:]
        kept = [picture.name for picture in self._kept if picture.name not in drawn][-6:]
        ready = set(self.names()) - {*drawn, *kept}
        every = ["Наши рисунки"] if len(drawn) > 1 else []
        buttons = station_fields.seasonal(time.time()) + _BUTTONS
        return [*every, *reversed(drawn), *reversed(kept), *(name for name in buttons if name in ready)]

    def _by_hand(self) -> list:
        """Рисунки со страницы лампы: ``[id, имя]``, новые — в конце."""
        return [effect for effect in self._book.get("effects") or () if effect[0].startswith(_BY_HAND)]

    def frame(self) -> bytes:
        """Кадр с диодов — странице; лампа погашена или не отвечает — пусто."""
        if not self._seen:
            return b""
        try:
            return Lamp(self._book["url"], self._transport, KNOWN_S).frame() or b""
        except LampError:
            return b""

    def known(self) -> bool:
        """Лампа в этом доме уже отзывалась."""
        return bool(self._book.get("url"))

    def names(self) -> list:
        """Имена всех готовых картинок: тех, что просили запомнить, из лампы и из комплекта колонки."""
        return [names[0] for names, _ in self._all()]

    # ---------------------------------------------------------------- книга и связь

    def _read(self) -> dict:
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return book if isinstance(book, dict) else {}

    def _keep(self, **news) -> None:
        self._book.update(news)
        try:
            keep_json(self._path, self._book)
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self.log(f"💡 lamp.json не записан: {exc}")

    def _reach(self) -> tuple:
        """Лампа и её состояние. Адрес ей раздаёт роутер: по прежнему не ответила — ищем заново."""
        known = self._book.get("url")
        if known:
            try:
                seen = Lamp(known, self._transport, KNOWN_S).status()
                if is_lamp(seen):
                    self._meet(seen)
                    if self._book.get("moved"):
                        self._same_time(Lamp(known, self._transport))
                    return Lamp(known, self._transport), self._corrected(seen)
            except LampError as exc:
                self.log(f"💡 по прежнему адресу лампы нет: {exc}")
        found = self._find(self._own_ip())
        if not found:
            raise LampError("offline", "в домашней сети её нет")
        lamp = Lamp(found, self._transport)
        seen = lamp.status()
        self.log(f"💡 лампа нашлась: {found}, прошивка {seen.get('version')}")
        self._keep(url=found)
        self._meet(seen)
        self._learn(lamp)
        self._same_time(lamp)
        return lamp, seen

    def _meet(self, seen: dict) -> None:
        """Прошивка лампы сменилась — запомнить: от неё зависит, какие картинки можно обещать."""
        if seen.get("version") != self._book.get("version"):
            self._keep(version=seen.get("version"))

    def _alive(self) -> bool:
        """Можно ли показать картинку, которую рисует колонка: есть чем, и лампа чужие кадры берёт."""
        return self.fields.ready() and station_fields.takes_frames(self._book.get("version"))

    def new_timezone(self) -> None:
        """Колонка переехала: часам на лампе — туда же. Не отвечает — когда отзовётся."""
        if self.known():
            self._keep(moved=True)
            threading.Thread(target=self._move_clock, daemon=True).start()

    def _move_clock(self) -> None:
        try:
            with self._lock:
                self._reach()
        except LampError as exc:
            self.log(f"💡 часы на лампе переведу потом: {exc}")

    def _same_time(self, lamp: Lamp) -> None:
        """Часы на лампе идут по её поясу. Хозяин его не выбрал или все переехали — пусть будет как у колонки."""
        moved = bool(self._book.get("moved"))
        try:
            lamp.adopt_timezone(os.environ.get("TZ", ""), moved)
        except LampError as exc:
            self.log(f"💡 пояс колонки лампа не взяла: {exc}")
            if exc.kind == "offline":
                return
        if moved:
            self._keep(moved=False)

    def _corrected(self, seen: dict) -> dict:
        """Состояние лампы, в котором уже есть то, что колонка зажгла только что."""
        if self._clock() >= self._settled:
            return seen
        shown = {} if self._book["dark"] else self._book["shown"]
        return {**seen, "activePresetId": shown.get("preset"), "activePresetName": shown.get("name"),
                "activePlaylistId": shown.get("playlist"), "streaming": "field" in shown}

    def _learn(self, lamp: Lamp) -> bool:
        """Перечитать, какие эффекты лежат в лампе. ``True`` — есть новое."""
        effects, self._learnt = lamp.presets(), self._clock()
        if effects == self._book.get("effects"):
            return False
        self._keep(effects=effects)
        return True

    def watch(self, going: Callable[[], bool] = lambda: True) -> None:
        """Время от времени узнавать, что нового в лампе: рисунок, который ребёнок только что назвал, код должен узнать
        по имени сразу, а не спрашивать модель. Свой поток, на всё время работы."""
        while going():
            with contextlib.suppress(LampError):  # погашена или унесли — не новость
                self._tend()
            self._pause(_WATCH_S)
            if self.known() and self._clock() - self._learnt >= _WATCH_S:
                with contextlib.suppress(LampError):
                    lamp = Lamp(self._book["url"], self._transport, KNOWN_S)
                    self._meet(lamp.status())
                    self._learn(lamp)

    def _tend(self) -> None:
        """Присмотреть за живой картинкой и за той, что пляшет. Лампу погасили или выбрали на ней другую — рисовать
        больше незачем. Колонку перезапустили — рисовать дальше."""
        with self._lock:
            shown = self._book.get("shown") or {}
            dances = bool(shown.get("dances")) and not self._book.get("still")
            wanted = (dances or "field" in shown) and not self._book.get("dark") and not self._book.get("dawned")
            if not self.known() or not (wanted or self.fields.on):
                return
            lamp = Lamp(self._book["url"], self._transport, KNOWN_S)
            seen = lamp.status()
            self._meet(seen)
            other = _on_air({**seen, "streaming": False})  # свою под чужими кадрами лампа называет, присланную — нет
            if not (seen.get("power") or {}).get("on", True):
                self.fields.stop()
                self._keep(dark=True)
            elif other if dances else self.fields.on and not seen.get("streaming"):
                self.fields.stop()
                self._keep(shown=other)
            elif wanted and not self.fields.on and self._alive():
                self._with_music(lamp, shown) if dances else self._animate(lamp, shown["field"])

    def _refresh(self, lamp: Lamp) -> None:
        """Вспомнить, что в лампе, если смотрели давно. Не вышло — хватит и того, что помним."""
        if self._clock() - self._learnt >= _LEARNT_S:
            try:
                self._learn(lamp)
            except LampError as exc:
                self.log(f"💡 список картинок лампа не отдала: {exc}")

    def _phrase(self, key: str) -> str:
        return random.choice(PHRASES[key])

    # ---------------------------------------------------------------- картинки

    def _all(self, loose: bool = False) -> Iterator[tuple]:
        """Все готовые: имена и сама картинка. Та, что просили запомнить, — раньше заводской с тем же именем.
        ``loose`` — речь точно о лампе, и «дым» — это картинка."""
        yield from map(_dancer, self._kept)
        yield from self._living(loose)
        for preset, name in self._book.get("effects") or ():
            yield (name, *_ALSO.get(preset, ())), _named(name, preset=preset)
        yield from map(_drawn, self._pictures)
        yield from map(_dancer, [*self._shows, *self._numbers])

    def _ready(self, what: str, lamp: Optional[Lamp] = None, kept: bool = False) -> Optional[dict]:
        """Готовая картинка по имени в любой форме. С ``lamp`` речь точно о лампе: ищем и среди того, что в ней
        появилось, и по началу имён, которые просили запомнить: «жирафа» — это «Жираф ест листья». ``kept`` — только
        среди них."""
        def found(pictures: list, whole: bool) -> Optional[dict]:
            return next((picture for words in lux.called(what) for names, picture in pictures
                         if any(alike(name if whole else name[:len(words)], words) for name in map(words_of, names))),
                        None)

        if kept:  # живую картинку модель не нарисует: «нарисуй фрактал» — это она
            ready = found([*map(_dancer, self._kept), *self._living(), *map(_dancer, self._numbers)], whole=True)
        else:
            ready = found(list(self._all(loose=lamp is not None)), whole=True)
        if not ready and (known := flags.find(self._flags, what)):
            ready = _named(flags.titled(known), source=flags.show(known))
        if ready or not lamp:
            return ready
        if kept:
            return found(list(map(_dancer, self._kept)), whole=False)
        return self._learn(lamp) and self._ready(what) or found(list(map(_dancer, self._kept)), whole=False)

    def _living(self, loose: bool = False) -> Iterator[tuple]:
        """Картинки, которые рисует сама колонка (:mod:`station_fields`)."""
        if self._alive():
            for field in station_fields.FIELDS:
                names = (field.name, *field.also, *(field.loose if loose else ()))
                yield names, {"name": field.name, "line": field.line, "field": field.draws}

    def _light(self, lamp: Lamp, picture: dict, looks: int = 1) -> tuple:
        """Зажечь. Отдаёт картинку, какой она осталась гореть, и её нагрузку (``None`` — прошивка не показывает)."""
        if "field" in picture:
            self._animate(lamp, picture["field"])
            return picture, None
        lit = self._lit(lamp, picture, looks)
        self._with_music(lamp, lit[0])  # не раньше: между двумя картинками мелькнула бы та, что под ними
        return lit

    def _with_music(self, lamp: Lamp, picture: dict) -> None:
        """Нарисованное пляшет под то, что играет колонка. Готовым узорам, часам и надписям это ни к чему."""
        if picture.get("dances") and not self._book.get("still") and self._alive():
            self.fields.dance(lamp.base_url, picture["source"])
        else:
            self.fields.stop()

    def _animate(self, lamp: Lamp, draws: str) -> None:
        """Живая картинка: рисует её колонка, лампа только показывает."""
        self.fields.show(lamp.base_url, draws)
        lamp.switch(True)  # чужие кадры погашенную лампу не зажигают
        self._pause(LOOK_S)
        if not lamp.status().get("streaming"):
            self.fields.stop()
            raise LampError("rejected", "лампа не берёт кадры из сети")

    def _lit(self, lamp: Lamp, picture: dict, looks: int) -> tuple:
        if "preset" in picture:
            lamp.activate(picture["preset"])
            return picture, None
        if "playlist" in picture:
            lamp.start_playlist(picture["playlist"])
            return picture, None
        source = lux.equipped(picture["source"], self._figures)
        lamp.run(source)
        frames = self._looked(lamp, looks)
        if looks > 1 and lux.one_sided(frames) and (both := lux.on_both_sides(source)):
            try:
                lamp.run(both)
                source, frames = both, self._looked(lamp, looks)
            except LampError as exc:
                self.log(f"💡 с обеих сторон не вышло: {exc}")
                lamp.run(source)
        load = max((lux.load(frame) for frame in frames if frame), default=None)
        if load and load > lux.LOAD_MAX:
            source = lux.limited(source, lux.LOAD_MAX / load)
            lamp.run(source)
        return {**picture, "source": source}, load

    def _looked(self, lamp: Lamp, looks: int) -> list:
        """Что на диодах: столько кадров, через ``LOOK_S`` каждый."""
        frames = []
        for _ in range(looks):
            self._pause(LOOK_S)
            frames.append(lamp.frame())
        return frames

    def _show(self, lamp: Lamp, picture: dict, looks: int = 1) -> str:
        """Зажечь и запомнить: после «выключи» «включи» вернёт то же."""
        self._ticket += 1
        if picture.get("field") == station_fields.HOURGLASS and self.fields.timer():
            return self._lend(lamp)
        shown, _ = self._light(lamp, picture, looks)
        self._remember(shown, dark=False)
        self._since = self._clock()
        self._keep(dawned=False)
        self.shown(picture.get("name", ""))
        return picture["line"]

    # ---------------------------------------------------------------- лампа — таймеру

    def show_timer(self) -> None:
        """«Песочные часы на пять минут»: таймер поставлен — показать его. Лампу ждать незачем, колонка уже ответила."""
        threading.Thread(target=self.do, args=(Order("effect", "песочные часы"),), daemon=True).start()

    def _lend(self, lamp: Lamp) -> str:
        """Песочные часы на лампе, пока таймер идёт и звонит. Книга помнит прежнюю картинку: она потом и вернётся."""
        dark = self._dark(lamp, lamp.status())
        self._animate(lamp, station_fields.HOURGLASS)
        self._lent = self._ticket
        threading.Thread(target=self._give_back, args=(lamp, self._ticket, dark), daemon=True).start()
        return self._on_loan()

    def _on_loan(self) -> str:
        """Что сказать о таймере, если лампа сейчас его; нет — пусто."""
        timer = self.fields.timer() if self._lent == self._ticket and self.fields.on else None
        if not timer:
            return ""
        left = round(timer[0] - time.time())
        if left <= 0:
            return "На лампе колокольчик: таймер звонит."
        step = 5 if left < 2 * MINUTE else MINUTE
        return f"На лампе песочные часы: {span_words(math.ceil(left / step) * step, left=True)}."

    def _give_back(self, lamp: Lamp, ticket: int, dark: bool) -> None:
        """Дождаться, пока таймер отзвонит или его снимут, и вернуть лампе то, что было. Отложили — песок заново. Свой
        поток; попросили лампу о другом — она уже не наша."""
        told, silent = self.fields.timer(), 0
        while silent < _RUNG:  # таймер кончился — звонок начнётся не в тот же миг
            self._pause(1.0)
            timer = self.fields.timer()
            silent = 0 if timer else silent + 1
            with self._lock:
                if self._ticket != ticket or not self.fields.on:
                    return
                if timer and timer != told:
                    told = timer
                    self.fields.show(lamp.base_url, station_fields.HOURGLASS)
        with self._lock, contextlib.suppress(LampError):
            if self._ticket != ticket:
                return
            shown = self._book.get("shown") or {}
            if not dark and "field" in shown:
                self._animate(lamp, shown["field"])
                return
            if dark:
                self.fields.stop()  # к своей картинке лампа вернётся сама
                lamp.turn_off()
            else:
                self._with_music(lamp, shown)

    def _remember(self, shown: Optional[dict], dark: bool, recall: bool = False) -> None:
        self._settled = self._clock() + SETTLE_S
        self._keep(shown=shown, dark=dark, recall=recall)

    def _burning(self, seen: dict) -> Optional[dict]:
        """Что горит. Присланной картинки лампа не назовёт, но её помнит колонка; ``None`` — не узнать."""
        shown = self._book.get("shown") or {}
        sent = "source" in shown or "field" in shown
        return _on_air(seen) or (shown if sent and not self._book.get("dark") else None)

    def _dark(self, lamp: Lamp, seen: dict) -> bool:
        """Погашена ли. Прошивка без выключателя об этом не скажет: погашенная она горит картинкой, в которой пусто."""
        if "power" in seen:
            return not seen["power"]["on"]
        return not _on_air(seen) and self._book.get("dark", True) and not any(lamp.frame())

    # ---------------------------------------------------------------- что умеет: лампа, её состояние, слова → ответ

    def _on(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if not self._dark(lamp, seen):
            return "Лампа уже горит."
        shown = self._book.get("shown") or {}
        # Живое лампа не помнит, а после временной картинки помнит как раз её, не прежнюю.
        ours = "field" in shown or self._book.get("recall")
        if "power" in seen and not ours and not self._book.get("dawned") and lamp.switch(True):
            self._keep(dark=False)
            self._with_music(lamp, shown)
            return self._phrase("lamp_on")
        try:
            self._show(lamp, self._book.get("shown") or _WARM)
        except LampError as exc:
            if exc.kind == "offline":
                raise
            self._show(lamp, _WARM)  # прежний эффект из лампы удалили
        return self._phrase("lamp_on")

    def _off(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return "Лампа и так не горит."
        self._ticket += 1
        lamp.turn_off()
        self.fields.stop()
        self._remember(self._burning(seen) or self._book.get("shown"), dark=True)
        return self._phrase("lamp_off")

    def _sleep(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """Погаснуть через ``what`` минут; «0» — передумали."""
        minutes = int(what) if what.isdigit() else -1
        if not 0 <= minutes <= SLEEP_MAX_MIN:
            return "Могу погасить лампу через сколько-то минут, но не позже чем через двенадцать часов."
        if not lamp.sleep_in(minutes):
            return "Таймера у лампы пока нет, ей нужна новая прошивка."
        if not minutes:
            return "Хорошо, сама лампа не погаснет."
        self._keep(dark=False)
        return f"Лампа погаснет через {span_words(MINUTE * minutes)}."

    def _brighter(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return self._on(lamp, seen, "")
        level = next((step for step in STEPS if step > lamp.brightness()), None)
        if level is None:
            return "Ярче некуда."
        self._shine(lamp, level)
        return self._phrase("lamp_brighter")

    def _dimmer(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return "Лампа и так не горит."
        level = next((step for step in reversed(STEPS) if step < lamp.brightness()), None)
        if level is None:
            return "Темнее некуда, могу только выключить."
        self._shine(lamp, level)
        return self._phrase("lamp_dimmer")

    def _brightness(self, lamp: Lamp, seen: dict, what: str) -> str:
        """«50», «+20», «-20»; пусто — сколько сейчас. Проценты — от самого яркого, что лампа умеет."""
        percent = round(100 * lamp.brightness() / BRIGHTNESS_MAX)
        value = re.search(r"([+-]?)\s*(\d+)", what)
        if not value:
            return f"Яркость лампы {percent} из ста."
        change = {"+": percent, "-": percent}.get(value[1], 0)
        percent = min(100, max(0, change + int(f"{value[1]}{value[2]}")))
        if not percent:
            return self._off(lamp, seen, "")
        self._shine(lamp, max(1, round(BRIGHTNESS_MAX * percent / 100)))
        if self._dark(lamp, seen):
            self._on(lamp, seen, "")
        return f"Яркость лампы {percent} из ста."

    def _shine(self, lamp: Lamp, level: int) -> None:
        lamp.set_brightness(level)
        self._bright = round(100 * level / BRIGHTNESS_MAX)

    def _color(self, lamp: Lamp, seen: dict, what: str) -> str:
        """Один цвет во всю лампу. «Красный с синим» — уже рисунок."""
        found = lux.colour(what)
        if not found:
            return self._draw(lamp, seen, what)
        rgb, how = found
        return self._show(lamp, {"line": f"Лампа горит {how}.", "source": lux.fill(rgb)}, looks=0)

    def _text(self, lamp: Lamp, _seen: dict, what: str) -> str:
        source = lux.ticker(what)
        if not source:
            return "Такими буквами лампа писать не умеет."
        end = "" if what[-1] in ".!?" else "."
        return self._show(lamp, {"line": f"На лампе надпись: {what}{end}", "source": source}, looks=0)

    def _put(self, lamp: Lamp, seen: dict, what: str) -> str:
        """«Выведи на лампу эквалайзер» — картинка, «выведи на лампу привет» — надпись: есть картинка с таким именем
        или нет."""
        if _NOT_WORDS.search(what):
            return self._draw(lamp, seen, what)
        self._refresh(lamp)
        picture = self._ready(what, lamp) or self._spare(what)
        return self._show(lamp, picture) if picture else self._text(lamp, seen, what)

    def _next(self, lamp: Lamp, seen: dict, _what: str) -> str:
        """Следующая из готовых, по кругу."""
        self._learn(lamp)
        now, names = (self._burning(seen) or {}).get("name"), self.names()
        place = names.index(now) + 1 if now in names else 0
        return self._show(lamp, [picture for _, picture in self._all()][place % len(names)])

    def _effect(self, lamp: Lamp, seen: dict, what: str) -> str:
        """«Включи огонь»: готовая картинка, а нет такой — нарисовать."""
        if drawn_here(what):
            return self._exhibit(lamp, seen, "")
        self._refresh(lamp)  # «рыбка», которую ребёнок только что нарисовал, — раньше нашей
        ready = what and self._ready(what, lamp)
        said = self._show(lamp, ready) if ready else self._draw(lamp, seen, what)
        return self._phrase("lamp_tree") if ready and ready["name"] == _TREE else said

    def _draw(self, lamp: Lamp, seen: dict, what: str) -> str:
        """Нарисовать новое — или показать рисунок, который просили запомнить. Пусто — что-нибудь другое."""
        if not what:
            now = (self._burning(seen) or {}).get("name")
            return self._show(lamp, random.choice([picture for names, picture in self._all() if names[0] != now]))
        ready = self._ready(what, lamp, kept=True) if self.director else self._spare(what)
        if ready:
            return self._show(lamp, ready)
        if self.director is None:
            return "Такой картинки у меня нет, а чтобы рисовать новые, нужен ключ MiniMax или DeepSeek."
        self._ticket += 1
        self._painting, self._drawing = self._ticket, pictured(what) or what
        threading.Thread(target=self._paint, args=(lamp, what, self._ticket), daemon=True).start()
        return self._phrase("lamp_again" if self._before() and complains(what) else "lamp_draw")

    def _studio(self, _lamp: Lamp, seen: dict, _what: str) -> str:
        """«Хочу порисовать на лампе»: где это делают."""
        return random.choice(_STUDIO) if _has_studio(seen) else "Чтобы рисовать руками, лампе нужна новая прошивка."

    def _photo(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """Присланная картинка, а без неё — как её прислать."""
        if not what:
            return random.choice(_SEND) + _SEND_THERE * self.chatty()
        name, source = json.loads(what)
        said = self._show(lamp, {**_named(name or _PHOTO, source=source), "dances": True})
        if not name:
            return said
        lux.keep_picture(self._shelf, name, "", source)
        self._kept = lux.load_pictures(self._shelf)
        return f"На лампе — {name}. Запомнил: попросишь вслух — покажу."

    def _look(self, lamp: Lamp, seen: dict, _what: str) -> str:
        """«Найди лампу»: раз дошло до ответа — нашлась. Нет её — скажет :meth:`do`."""
        return "Лампа на связи, но не горит." if self._dark(lamp, seen) else f"Лампа на связи. {self._now(lamp, seen, '')}"

    def _address(self, lamp: Lamp, seen: dict, _what: str) -> str:
        """«Какой адрес у лампы?» — его набирают на телефоне, поэтому числами: имя ``mylamp.local`` знает не каждый."""
        numbers = ", ".join(lamp.base_url.rpartition("/")[2].partition(":")[0].split("."))
        page = " А проще — с моей страницы: под лампой там кнопка «Рисовать самим»." if _has_studio(seen) else ""
        # «Адрес лампы — четыре числа…»: в паузе после «лампы» своё ухо слышало «стоп», и колонка обрывала себя (28.12)
        return f"Адрес лампы: {numbers} — четыре числа через точку.{page}"

    def _exhibit(self, lamp: Lamp, seen: dict, _what: str) -> str:
        """«Покажи наши рисунки»: всё, что нарисовали руками, по очереди."""
        self._learn(lamp)
        drawings = self._by_hand()
        if not drawings:
            return f"На лампе ещё никто ничего не нарисовал. {self._studio(lamp, seen, '')}"
        if len(drawings) == 1:
            preset, name = drawings[0]
            return self._show(lamp, _named(name, preset=preset))
        lamp.save_playlist(_SHOW, "Наши рисунки", [preset for preset, _ in reversed(drawings)], _SHOW_S)
        return self._show(lamp, {"name": "Наши рисунки", "playlist": _SHOW,
                                 "line": f"Показываю ваши рисунки по очереди. Всего их {len(drawings)}."})

    def _follow(self, _lamp: Lamp, _seen: dict, what: str) -> str:
        """Раз в столько минут — новая картинка под то, что играет и о чём говорят, или только о том, о чём просили:
        «5 новогодние картинки». «0» — больше не менять."""
        if self.follower is None:
            return "Чтобы придумывать картинки, нужен ключ MiniMax или DeepSeek."
        self._ticket += not self._painting  # свою, недорисованную, уже не показывать
        every, theme = re.fullmatch(r"(\d*)[\s,]*(.*)", " ".join(what.split())).groups()
        return self.follower.every(int(every) if every else None, theme)

    def _dance(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """Плясать ли нарисованному под музыку; «0» — нет."""
        self._keep(still=what == "0")
        shown = self._book.get("shown") or {}
        if "field" not in shown and not self._on_loan():
            self._with_music(lamp, {} if self._book.get("dark") else shown)
        return "Хорошо, рисунки под музыку больше не пляшут." if what == "0" else (
            "Хорошо: заиграет музыка — рисунок на лампе запляшет.")

    def _list(self, lamp: Lamp, _seen: dict, _what: str) -> str:
        self._learn(lamp)
        names = self.names()
        some = ", ".join(random.sample(names, min(6, len(names))))
        return f"Есть {some} и другие, всего {len(names)}. А могу нарисовать, что попросишь."

    def _now(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return "Лампа не горит."
        shown = _named(_SUNRISE) if self._book.get("dawned") and not _on_air(seen) else self._burning(seen)
        line = self._on_loan() or (shown or {"line": "Лампа горит, а что на ней, я не знаю."})["line"]
        if not self._on_loan() and shown and "field" in shown:  # новогодний отсчёт со вчера ушёл вперёд
            line = next((field.line for field in station_fields.FIELDS if field.draws == shown["field"]), line)
        left = seen.get("power", {}).get("offInSeconds")
        return f"{line} Погаснет через {span_words(MINUTE * math.ceil(left / MINUTE))}." if left else line

    def _save(self, _lamp: Lamp, seen: dict, what: str) -> str:
        """Запомнить рисунок у себя. Лампе его не отдать: её список эффектов обрывается на третьем десятке."""
        shown = self._book.get("shown") or {}
        name = lux.titled(what or shown.get("name", ""))
        if _on_air(seen) or "source" not in shown or name == shown.get("name") and name in self.names():
            return "Такая картинка у меня уже есть."
        if not name:
            return "Скажи, как её назвать."
        lux.keep_picture(self._shelf, name, shown.get("asked", ""), shown["source"])
        self._kept = lux.load_pictures(self._shelf)
        self._keep(shown={**shown, **_named(name)})
        return f"Запомнил: {name}."

    def _cycle(self, lamp: Lamp, _seen: dict, _what: str) -> str:
        """Картинки по очереди: список, который завёл хозяин лампы, а нет его — из её эффектов."""
        lists = [playlist for playlist, _ in lamp.playlists() if playlist != _SHOW]
        if not lists:
            self._learn(lamp)
            effects = [preset for preset, _ in self._book["effects"][:_CYCLE_MOST]]
            lamp.save_playlist(_CYCLE, "По очереди", effects, _CYCLE_S)
        turn = {"line": "Картинки на лампе теперь сменяют друг друга.", "playlist": (lists or [_CYCLE])[0]}
        return self._show(lamp, turn)

    def _climate(self, _lamp: Lamp, seen: dict, _what: str) -> str:
        """Датчик стоит рядом с огоньками, и они его греют. С прошивки v0.5.1 лампа своё тепло вычитает сама, а прежняя
        показывает, сколько внутри неё."""
        if seen.get("temperatureC") is None:
            return "У лампы нет датчика температуры."
        if "temperatureOffsetC" in seen:
            return _room(seen)
        return f"Внутри лампы {_degrees(seen)}: её греют свои же огоньки, в комнате прохладнее."

    def _thermometer(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """«На градуснике 22, поправь лампу»: по этому числу она узнаёт, на сколько греет свой датчик."""
        if not what:
            self._how_warm = True
            return "Сколько на настоящем градуснике? Скажи — поправлю."
        actual = float(what)
        if actual and not _ROOM_C[0] <= actual <= _ROOM_C[1]:
            return f"В комнате столько не бывает: жду от {_ROOM_C[0]} до {_ROOM_C[1]} градусов."
        try:
            shows = lamp.correct(actual)
        except LampError as exc:
            refused = next((said for word, said in _UNMENDED.items() if word in exc.detail), "")
            if not refused:
                raise
            return refused
        if shows is None:
            return "Поправлять градусы лампа научится с новой прошивкой."
        if shows.get("temperatureC") is None:
            return _UNMENDED["no-sensor"]
        return f"{'Поправил' if actual else 'Поправку убрал'}. {_room(shows)}"

    def _dawn(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """Рассвет к будильнику: от темноты до утреннего света за ``what`` секунд. Прежняя картинка и яркость вернутся,
        когда лампу о чём-нибудь попросят, а сама она погаснет через час после будильника."""
        self._ticket += 1
        picture = next(picture for picture in self._pictures if picture.name == _SUNRISE)
        lamp.run(picture.source.replace(_PACE, f"clamp(t / {what}, 0, 1)"))
        self.fields.stop()
        self._keep(dawned=True, dark=False, before_dawn=self._book.get("before_dawn") or lamp.brightness())
        self._pause(_FADE_S)
        lamp.set_brightness(BRIGHTNESS_MAX)
        lamp.sleep_in(int(what) // 60 + _MORNING_MIN)
        return "Светает."

    def _after_dawn(self, lamp: Lamp, do: str) -> None:
        """Рассвет светит во всю силу и сам погаснет. Попросили лампу о другом — вернуть ей прежнюю яркость и не гасить:
        она нужна и дальше."""
        if self._book.get("before_dawn") and do not in ("dawn", "now", "list", "climate", "thermometer"):
            if do not in ("brighter", "dimmer", "brightness"):
                lamp.set_brightness(self._book["before_dawn"])
                lamp.sleep_in(0)
            self._keep(before_dawn=None)

    # ---------------------------------------------------------------- рисует модель

    def _before(self) -> Optional[dict]:
        """Картинка, которую ещё можно поправить: горит она, показали её недавно, и есть кому рисовать."""
        shown = self._book.get("shown") or {}
        fresh = self._clock() - self._since < FRESH_S and not self._book.get("dark")
        return shown if fresh and self.director and shown.get("name") else None

    def _paint(self, lamp: Lamp, what: str, ticket: int) -> None:
        """Нарисовать новое и рассказать, что вышло. Свой поток: модель думает секунды, а лампа тем временем нужна."""
        before = None if pictured(what) else self._before()
        wish = _wished(what, before)
        job = _Job(lamp, ticket, what, wish, before, bool(before) and complains(what),
                   sitter=self._sitter if pictured(wish["asked"]) else None, drawn={})
        try:
            try:
                done = self._stage(job)
            except LampError:
                raise
            except Exception as exc:  # noqa: BLE001 — у провайдера модели их десяток: сеть, ключ, лимит
                self.log(f"💡 рисовать не вышло: {type(exc).__name__}: {exc}")
                done = False
            line = "" if done else self._instead(job)
        except LampError as exc:
            self.log(f"💡 рисунок не показать: {exc}")
            line = self._phrase("lamp_lost")
        finally:
            if self._painting == ticket:
                self._painting = 0
        if line:
            self.tell(line)

    def _instead(self, job: _Job) -> str:
        """Рисунок не вышел: показать хотя бы похожее, если такое есть."""
        with self._lock:
            spare = self._spare(job.what)
            if self._stale(job):
                return ""
            if spare:
                return self._show(job.lamp, spare)
            if self._pencil == job.ticket:
                self._light(job.lamp, self._lit_before(), looks=0)
            return "Нарисовать это не получилось. Попроси другими словами."

    def _spare(self, what: str) -> Optional[dict]:
        """Что показать без модели: готовая картинка, фигурка с таким именем или герой, которого уже рисовали."""
        figure = None if (ready := self._ready(what)) else lux.figure_called(self._figures, what) or (
            self._artist and self._artist.known(what, flat=True))
        return _named(figure.names[0].capitalize(), source=lux.figure_show(figure)) if figure else ready

    def _stale(self, job: _Job) -> bool:
        """Попросили уже другое."""
        return job.ticket != self._ticket

    def _gathered(self, job: _Job) -> bool:
        """Присланный снимок, где их несколько: каждый — рядом, во всю лампу, по приметам, а с пиксельной картинки — точка в
        точку. Попросили о чём-то в подписи — режиссёр впишет это в готовый лист, а не сумел — покажем и так."""
        sheet, wish = company.sheet(pictured(job.what), list(job.sitter.people)), under_picture(job.what)
        if wish:
            ready = {"name": sheet["name"], "asked": pictured(job.what), "sheet": sheet, "posed": True}
            try:
                if self._stage(job._replace(what=wish, before=ready)):
                    return True
            except LampError:
                raise
            except Exception as exc:  # noqa: BLE001 — как и в _paint: у провайдера модели их десяток
                self.log(f"💡 о просьбе под снимком: {type(exc).__name__}: {exc}")
        return not self._try_on(job, _painted(job.wish, scene.compose(sheet, self._figures, self._cast(job, sheet, None)), sheet))

    def _looked_again(self, job: _Job) -> bool:
        """«Не похоже» — о тех, кто на снимке: посмотреть на него ещё раз. Увидел то же — пусть скажут, что поправить."""
        sheet = job.before["sheet"]
        people = self._artist.people(job.sitter)
        if not people or people == sheet["people"]:
            self.tell(_SAME)
            return True
        sheet = {**sheet, "people": people}
        return not self._try_on(job, _painted(job.wish, scene.compose(sheet, self._figures), sheet))

    def _stage(self, job: _Job) -> bool:
        """Сценка: модель придумывает лист, ставит её код."""
        if job.sitter and job.sitter.people:
            if pictured(job.what):
                return self._gathered(job)
            shown = (job.before or {}).get("sheet") or {}
            if job.again and shown.get("people") and not company.exact(shown):  # точки и так те же: пусть рисует художник
                return self._looked_again(job)
        if job.again and self._thinker and len(job.wish["tried"]) % 2 == 0 and not (
                self._artist and job.wish["tried"][-1].get("draw") or self._choreographer and scene.ordered(
                    job.wish["tried"][-1])):  # второй раз не то: пусть рисует другой
            return self._program(job, {"name": job.wish["asked"], "lux": True})
        own = self._artist.names()[-_OWN_MOST:] if self._artist and not pictured(job.what) else ()
        artist = self._artist if job.new else None
        order = question = scene.again_for(job.before) if job.again else scene.order_for(job.what, job.before, own)
        for _ in range(TRIES):
            answer = self.director(question)
            try:
                sheet = scene.closer((scene.fresh if job.again else scene.kept)(scene.read(answer), job.before))
                sheet = scene.alone(sheet) if as_it_is(job.what) else sheet
                if sheet.get("lux") and self._painter:
                    return self._program(job, sheet)
                sheet, film = self._staged(job, sheet)
                source = scene.compose(sheet, self._figures, {} if film else self._cast(job, sheet, artist), film)
                trouble = self._try_on(job, _painted(job.wish, source, sheet))
            except scene.Stranger as exc:  # художника нет, или он не смог: пусть модель рисует сама, буквами
                artist, trouble = None, f"{exc} {self._letters.read_text(encoding='utf-8')}\n"
            except scene.SheetError as exc:
                trouble = str(exc)
            if not trouble:
                return True
            self.log(f"💡 переделываю сценку: {trouble[:200]}")
            question = f"{order}\n\nТвой прошлый лист:\n{answer}\n\n{trouble} Исправь и верни лист целиком."
        return False

    def _staged(self, job: _Job, sheet: dict) -> tuple:
        """Лист с поставленным движением и сам мультик. Хореографа нет, не вышло или рисуем по своей воле, а такого ещё
        не ставили, — лист без ``act``: герой и ``does`` в нём запасные. На одну просьбу он ставит один раз: лист потом
        исправляют из-за другого, а ждать его снова — ещё четверть минуты."""
        order, plain = scene.ordered(sheet), {key: value for key, value in sheet.items() if key != "act"}
        if not order or not self._choreographer:
            return plain, None
        screen, called = scene.screen_of(sheet, self._figures), self._staging == job.ticket
        now = None if called else (job.before or {}).get("sheet", {}).get("act")
        now = now if isinstance(now, dict) and now.get("poses") else None
        anew = not called and (job.again or "fix" in order)
        if anew and job.again:
            self._choreographer.forget(order)
        staged = None if anew else self._choreographer.known(order, screen, now)
        if not (staged or called or job.quiet or self._stale(job)):
            self._staging = job.ticket
            self._sketch(job, random.choice(_MOVES_ANEW if anew else _MOVES))
            before = now if "fix" in order or now and now.get("does") == order.get("does") else None
            staged = self._choreographer.stage(order, job.wish["asked"], screen, before, job.what,
                                               lambda first: self._drafted(job, sheet, first))
        return ({**sheet, "act": staged.act}, staged.film) if staged else (plain, None)

    def _drafted(self, job: _Job, sheet: dict, first: Staged) -> None:
        """Первый вариант танца — на лампу вместо карандаша: пока его правят, человек уже видит, что выйдет."""
        with self._lock, contextlib.suppress(LampError, scene.SheetError):
            if not self._stale(job):
                self._light(job.lamp, {"source": scene.compose(sheet, self._figures, film=first.film)})

    def _cast(self, job: _Job, sheet: dict, artist: Optional[Artist]) -> dict:
        """Герои, которых нет в наборе: кого-то здесь уже рисовали, остальных нарисует ``artist``. Картинка не
        понравилась или просят поправить самого героя — и его рисуют заново. Прислали новую — тоже: рыжий кот на ней другой."""
        exact, fresh, shown = bool(pictured(job.wish["asked"])), bool(pictured(job.what)), (job.before or {}).get("sheet") or {}
        looks = scene.strangers(sheet, self._figures, exact) if self._artist else {}
        before = scene.strangers(shown, self._figures, exact) if looks else {}
        if job.again:  # «не похоже» — и о тех, кого взяли с картинки точка в точку
            before.update(dict.fromkeys(company.exact(shown), ""))
        anew = {name for name, look in looks.items() if (job.drawn or {}).get(name) != look and (
            fresh or name in before and (job.again or before[name] != look))}
        ready = {name: self._artist.known(name) for name in company.exact(sheet)} if self._artist else {}
        cast = {name: figure for name, figure in ready.items() if figure}
        cast.update({name: self._artist.known(name) for name in looks if name not in anew})
        wanted = {name: look for name, look in looks.items() if not cast.get(name)}
        flat = {name: self._artist.known(name, flat=True) for name in wanted}
        if not wanted or artist is None:
            return {**cast, **flat}
        if untold := [name for name, look in wanted.items() if not look]:
            raise scene.SheetError(f"Фигурки «{untold[0]}» нет. Опиши её в draw.")
        if job.quiet:
            self._ordered.extend([self._clock()] * len(wanted))
        else:
            self._sketch(job, random.choice(_ANEW if anew and not fresh else _NEW))
        articles, main = scene.articles(sheet), str(sheet.get("who") or "").strip()
        with ThreadPoolExecutor(len(wanted)) as hands:
            drawn = dict(zip(wanted, hands.map(
                lambda name: artist.draw(name, wanted[name], articles.get(name, ""), job.sitter if name == main else None,
                                         close=bool(sheet.get("close"))) or flat[name], wanted)))
        if job.drawn is not None:
            job.drawn.update(wanted)
        return {**cast, **drawn}

    def _sketch(self, job: _Job, line: str) -> None:
        """Пока художник рисует: сказать, сколько ждать, и зажечь карандаш."""
        self.tell(line)
        with self._lock, contextlib.suppress(LampError):
            if not self._stale(job):
                self._light(job.lamp, {"source": scene.compose(_PENCIL, self._figures)}, looks=0)
                self._pencil = job.ticket

    def _program(self, job: _Job, sheet: dict) -> bool:
        """Узор, прибор, игра: программу на языке лампы модель пишет сама, за пару секунд. Просят перерисовать — сначала
        подумает, от десяти секунд до минуты; исправлять жалобы лампы — снова быстро: думать там не над чем."""
        order = question = _for_painter(job)
        thinks = job.again and self._thinker is not None
        if thinks:
            self.tell(random.choice(_LONG))
        for _ in range(TRIES):
            source, thinks = lux.code_of(self._written(question, thinks)), False
            trouble = self._try_on(job, _painted(job.wish, source, sheet)) if source else "В ответе нет программы."
            if not trouble:
                return True
            self.log(f"💡 переделываю рисунок: {trouble}")
            question = f"{order}\n\nТвоя прошлая программа:\n{source}\n\n{trouble} Исправь и верни программу целиком."
        return False

    def _written(self, question: str, thinks: bool) -> str:
        """Ответ художника. Не додумал — пусто: нарисует быстрый."""
        if not thinks:
            return self._painter(question)
        try:
            return self._thinker(question)
        except Exception as exc:  # noqa: BLE001 — думать она может и минуту, а соединение столько не живёт
            self.log(f"💡 не додумал: {type(exc).__name__}: {exc}")
            return ""

    def _try_on(self, job: _Job, picture: dict) -> str:
        """Показать рисунок. Пусто — готово или попросили уже другое, иначе — что модели исправить. Связь с лампой
        пропала — ещё раз: 27.12 она моргнула на секунду, и готовое дерево никто не увидел."""
        for wait in SHOW_AGAIN_S:
            try:
                return self._put_up(job, picture)
            except LampError as exc:
                if exc.kind != "offline":
                    raise
                self.log(f"💡 покажу ещё раз: {exc}")
                self._pause(wait)
        return self._put_up(job, picture)

    def _put_up(self, job: _Job, picture: dict) -> str:
        with self._lock:
            if self._stale(job):
                return ""
            try:
                shown, load = self._light(job.lamp, picture, looks=3)
            except LampError as exc:
                if exc.kind != "rejected":
                    raise
                return lux.complaint(exc.faults)
            if load == 0:
                self._light(job.lamp, self._lit_before(), looks=0)
                return "Лампа это приняла, но на экране ничего не видно."
            self._remember(shown, dark=False)
            self._keep(dawned=False)
            self._since = self._clock()
            if job.quiet:
                return ""
            self._until = self._since + NEAR_S  # картинку только увидели: сейчас о ней и скажут
            self.shown(shown.get("name", ""))
        # Имя скажет, что модель поняла: просьбу могли расслышать не так
        named = lux.title_in(shown["source"])
        said = random.choice(_DONE).format(named.rstrip(".! ")) if named else self._phrase("lamp_drawn")
        self.tell(said + _HINT * (len(job.wish.get("tried", ())) > 1))
        return ""

    def _lit_before(self) -> dict:
        """Чем лампа горела до неудачного рисунка."""
        return {"source": DARK} if self._book.get("dark") else self._book.get("shown") or _WARM


# ------------------------------------------------------------------ тул модели

LAMP_TOOL = "lamp"
#: Что тул умеет и что ему для этого передать в ``what``.
_DEEDS = {
    "on": "", "off": "", "brighter": "", "dimmer": "",
    "sleep": f"in how many minutes the lamp goes out by itself, 1 to {SLEEP_MAX_MIN}; 0 — call that off",
    "brightness": "percent, 1 to 100, or a change, +20 or -20; empty — tell how bright it is",
    "color": "one colour in Russian («тёплый белый», «тёмно-синий») or RRGGBB",
    "draw": "what to show, in Russian and in the person's own words («дракон над замком ночью»): the artist thinks up "
            "the rest, so add nothing of yours; empty — anything. A correction of the picture on the lamp goes here "
            "too, as it was said («пусть прыгает выше», «не похоже, перерисуй»)",
    "text": f"the words to write, {lux.TEXT_MAX} characters at most",
    "follow": "in how many minutes to think up and draw a new picture by itself, again and again, after what is "
              "playing or talked about right now («обновляй лампу раз в десять минут», «рисуй под радио»); a subject "
              "they name goes after the number («меняй новогодние картинки» — «5 новогодние картинки»); 0 — stop "
              "that; empty — every 5",
    "dance": "1 — a drawn picture dances while music plays, as it does unless told otherwise; 0 — it does not",
    "next": "", "cycle": "", "exhibit": "", "studio": "", "photo": "", "address": "", "look": "", "list": "",
    "now": "", "climate": "",
    "thermometer": "what a real thermometer in the room shows, in degrees, when the person says the lamp is wrong "
                   "about it («на градуснике 22, поправь лампу»): the lamp then takes its own heat away; 0 — stop "
                   "that; empty — ask how much it is",
    "save": "the name to remember the present picture by; empty — what it was asked for with",
}
#: Чего нет в описании тула: как лампе попасть в домашнюю сеть. Имя и пароль её собственной сети — из её README.
LAMP_FACTS = (
    f"- A lamp at this home is yours to control: the `{LAMP_TOOL}` tool; never say you cannot. It has to be on the "
    "same Wi-Fi as you, then you find it yourself. Asked how to connect it, tell these steps briefly: plug the lamp "
    "in; join its own Wi-Fi «MYLAMP» from a phone, password 12345678; open http://192.168.4.1; press the Wi-Fi icon, "
    "choose «Клиент Wi-Fi», enter the home network and its password, press «Сохранить»; then say «Игорёк, включи "
    "лампу».\n")


def tool_row(light: Light) -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "The lamp at this home: a glowing cylinder of 32×16 coloured dots. Call it whenever the person wants something "
        "of the lamp or of the light in the room, however they put it («сделай уютно», «мне темно», «порадуй ребёнка "
        "лампой», «напиши на ней, как меня зовут»), and say nothing yourself: the speaker does it and answers. It acts "
        "at once; the only timer it has is `sleep`, to go out later. `draw` shows a ready picture by its name ("
        + ", ".join(light.names()) + ") and draws anything else anew: any creature, person, thing, scene or "
        "pattern; the real flag of any country is ready, too («флаг Японии», «флаги России и Китая» — one on each "
        "side); «Песочные часы» shows how much is left of the timer set with `alarm`; «Светомузыка» dances to what you "
        "play, and while you are silent — to the music in the room: a TV, another speaker, people singing. "
        "`next` — the next ready picture, `cycle` — all of them in turn, `exhibit` — in turn those that "
        "people of this home drew by hand on the lamp's own page («покажи, что дети нарисовали»), `studio` — tell how "
        "to draw by hand there («хочу порисовать»), `photo` — tell how to send it a picture from a phone («как тебе "
        "передать картинку?»), `address` — its address in the home network, to open its page from a phone: only when they "
        "ask for the address; `look` — find the lamp and tell whether it answers («найди лампу», «ты её видишь?»), "
        "`list` — which there are, `now` — what is on the lamp, `save` — remember the present picture, to show it by its name "
        "later, `climate` — temperature and humidity in the room by its sensor.")
    what = "; ".join(f"`{do}` — {meaning}" for do, meaning in _DEEDS.items() if meaning)
    return LAMP_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": list(_DEEDS)},
        "what": {"type": "string", "description": f"For {what}. Otherwise omit."}}}, "action.local", "say"


def install_tool(stand, light: Light) -> None:
    """Обработчик тула: отвечает человеку сама колонка (``say``), а не модель."""

    def lamp(args: dict) -> tuple:
        do = str(args.get("do") or "")
        if do not in _DEEDS:
            return False, {"status": "rejected", "detail": f"лампа не умеет «{do}»"}
        do = "effect" if do == "draw" else do  # имена готовых картинок модель видит в описании тула
        return True, {"status": "done", "say": light.answer(Order(do, str(args.get("what") or "")))}

    setattr(stand.tools, f"_t_{LAMP_TOOL}", lamp)


def open_light(base: Path, log: Callable[[str], None], own_ip: Callable[[], str], artist: Optional[Artist] = None,
               choreographer: Optional[Choreographer] = None) -> Optional[Light]:
    """Лампа колонки. ``None`` — в установке нет её картинок (выпуск постарше)."""
    folder = base / "assets" / "lamp"
    try:
        play, language = (folder / "director.txt").read_text(encoding="utf-8"), lux.painter(folder)
    except OSError as exc:
        log(f"💡 лампы нет: {exc}")
        return None
    director, painter = (station_deepseek.asker(rules, timeout=wait, temperature=0.7, max_tokens=limit)
                         for rules, wait, limit in ((play, _SHEET_S, 1500), (language, 60, 4000)))
    thinker = station_deepseek.asker(language, timeout=150, max_tokens=20000, thinking=True)
    return Light(base, log, own_ip, director, painter, thinker, artist, choreographer)
