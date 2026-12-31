"""Живые картинки лампы: странные аттракторы, фракталы, жидкость, «Жизнь» — всё, что вырастает из прошлого кадра и
на Lux не записывается, — светомузыка, песочные часы для таймера и новогодний отсчёт. И ещё танец: картинка на Lux,
которую лампа показывает сама, пляшет, пока играет музыка.

Считает их программа ``assets/fields/fields`` (исходник — ``tools/fields``): колонке это стоит нескольких процентов
одного ядра. Кадры она шлёт лампе сама, по домашней сети, а лампа — с прошивки v0.4.0 — показывает. Что играет динамик,
программа слышит от тех, через кого идёт микрофон (``tools/hearing``, ``tools/echo``): радио, песня и музыка с телефона
для неё одно и то же. А молчит колонка — танцует под то, что играет рядом (:meth:`Fields.overhear`). Здесь — как
картинки зовут и кто рисует сейчас.
"""
from __future__ import annotations

import contextlib
import itertools
import os
import random
import re
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional
from urllib.parse import urlsplit

from station_when import DAY, HOUR, MINUTE, span_words
from station_words import plural

PROGRAM = "assets/fields/fields"
#: Сюда программе — то, что слышно в комнате.
ROOM = ("127.0.0.1", 4050)
#: С какой прошивки лампа берёт кадры из сети.
_SINCE = (0, 4)
#: Столько секунд в подборке горит каждая.
TURN_S = 60.0
#: Лампа, на которой выбрали другую картинку, не слушает того, кто рисует, пока он не помолчит столько секунд.
HUSH_S = 3.0


class Field(NamedTuple):
    """Живая картинка: что рисовать программе (несколько имён — по очереди), как её зовут и как ещё. ``loose`` — слова
    не только о ней: понимаем их, когда назвали лампу, а «включи медитацию» — просьба к проигрывателю."""

    draws: str
    name: str
    also: tuple = ()
    loose: tuple = ()

    @property
    def line(self) -> str:
        """Что сказать, когда загорится."""
        if self.draws == COUNTDOWN:
            return _till_new_year(time.time())
        if self.draws == HOURGLASS:
            return "На лампе песочные часы. Поставь таймер — покажут, сколько ему осталось."
        if self.draws == MUSIC:
            return "На лампе светомузыка: танцует под всё, что играет, — у меня или рядом."
        if " " in self.draws:
            return f"На лампе {self.name.lower()}: сменяются раз в минуту."
        return f"На лампе — {self.name}."


_ATTRACTORS = "lorenz thomas aizawa rossler halvorsen dadras"
_ALL = ("mandelbrot coral lorenz spirals smoke julia nebula aizawa flock sand thomas pond life halvorsen fireflies "
        "rossler dadras")
#: Танцуют под то, что играет колонка.
MUSIC = "spectrum liquid bursts waterfall scope"
#: Сколько осталось до Нового года; последние десять секунд — во весь рост, в полночь — салют, год и поздравление.
COUNTDOWN = "newyear"
#: Песочные часы. Идёт таймер — песка ровно на столько, сколько ему осталось, а кончился — на лампе колокольчик.
HOURGLASS = "hourglass"
#: Картинка на Lux под музыку. Не слышно ритма — программа молчит, и лампа показывает картинку сама.
DANCE = "dance"
FIELDS = (
    Field(_ALL, "Живые картинки", ("живая картинка", "математические картинки"), (
        "математика", "что-нибудь живое", "что-нибудь математическое", "что-нибудь завораживающее",
        "что-нибудь необычное", "медитация", "гипноз")),
    Field(_ATTRACTORS, "Странные аттракторы", ("странный аттрактор", "аттрактор"), ("хаос", "теория хаоса")),
    Field("mandelbrot julia", "Фракталы", ("фрактал", "бесконечный фрактал")),
    Field("lorenz", "Аттрактор Лоренца", ("Лоренц", "бабочка Лоренца", "эффект бабочки")),
    Field("rossler", "Аттрактор Рёсслера", ("Рёсслер", "аттрактор Рослера")),
    Field("thomas", "Аттрактор Томаса"),
    Field("aizawa", "Аттрактор Айзавы", ("Айзава", "аттрактор Айзава")),
    Field("halvorsen", "Аттрактор Халворсена", ("Халворсен",)),
    Field("dadras", "Аттрактор Дадраса", ("Дадрас",)),
    Field("mandelbrot", "Множество Мандельброта", ("Мандельброт", "фрактал Мандельброта")),
    Field("julia", "Множество Жюлиа", ("Жюлиа", "фрактал Жюлиа", "множество Джулиа", "множество Жулиа")),
    Field("coral", "Живые кораллы", ("узоры Тьюринга", "реакция с диффузией"), ("кораллы", "лабиринт")),
    Field("spirals", "Спиральные волны", ("реакция Белоусова Жаботинского",), ("спирали",)),
    Field("pond", "Круги на воде", ("капли на воде", "дождь на воде"), ("пруд", "лужа")),
    Field("smoke", "Цветной дым", ("краски в воде", "чернила в воде"), ("дым", "жидкость", "вихри")),
    Field("life", "Игра Жизнь", ("игра в жизнь",), ("жизнь", "клеточный автомат")),
    Field("fireflies", "Светлячки", ("рой светлячков",)),
    Field("flock", "Стая птиц", (), ("стая", "птицы")),
    Field("sand", "Фигуры Хладни", ("Хладни", "поющий песок"), ("песок",)),
    Field("nebula", "Туманность", ("космическая туманность",)),
    Field(MUSIC, "Светомузыка", ("цветомузыка",), ("музыка", "под музыку", "танец", "танцы", "дискотека")),
    Field("spectrum", "Эквалайзер", ("столбики под музыку",), ("спектр",)),
    Field("liquid", "Краски под музыку"),
    Field("bursts", "Салют под музыку", ("брызги под музыку",)),
    Field("waterfall", "Музыкальный водопад"),
    Field("scope", "Осциллограф", ("звуковая волна",)),
    Field(COUNTDOWN, "Новогодний отсчёт", (
        "отсчёт до Нового года", "обратный отсчёт до Нового года", "сколько осталось до Нового года",
        "сколько до Нового года", "новогодний обратный отсчёт", "новогодний таймер", "таймер до Нового года",
        "новогодние часы"), ("обратный отсчёт", "Новый год")),
    Field(HOURGLASS, "Песочные часы", (), ("таймер", "сколько осталось", "часы с песком")),
)


def seasonal(now: float) -> tuple:
    """Картинки ко времени года — первыми на кнопках: отсчёт — в декабре и первого января."""
    today = time.localtime(now)
    return ("Новогодний отсчёт",) if today.tm_mon == 12 or today.tm_yday == 1 else ()


def new_year(now: float) -> tuple:
    """Когда полночь — секундами от 1970 года — и какой год наступит. Первого января он уже наступил: праздник — весь
    день."""
    today = time.localtime(now)
    year = today.tm_year + (today.tm_yday > 1)
    return time.mktime((year, 1, 1, 0, 0, 0, 0, 1, -1)), year


def _till_new_year(now: float) -> str:
    left = int(new_year(now)[0] - now)
    if left <= 0:
        return "С Новым годом! На лампе салют."
    days, step = left // DAY, HOUR if left >= DAY else MINUTE
    told = f"{days} {plural(days, 'день', 'дня', 'дней')}" if days > 6 else span_words(left // step * step, left=True)
    return f"До Нового года {told or 'меньше минуты'}. Отсчёт — на лампе."


def takes_frames(version: object) -> bool:
    """Покажет ли лампа с такой прошивкой чужие кадры. Пробная сборка без номера — свежая."""
    found = re.match(r"v?(\d+)\.(\d+)", str(version or ""))
    return bool(version) and (found is None or (int(found[1]), int(found[2])) >= _SINCE)


class Fields:
    """Кто рисует на лампе. Программа одна: новая картинка сменяет прежнюю плавно, а кончился её ввод — она прощается с
    лампой, и та возвращается к своей."""

    def __init__(self, base: Path, log: Callable[[str], None], *, start=subprocess.Popen, clock=time.monotonic,
                 pause=time.sleep) -> None:
        self._program, self._log, self._start = base / PROGRAM, log, start
        #: Ближайший таймер: когда кончится — секундами от 1970 года — и на сколько он. Даёт хост.
        self.timer: Callable[[], Optional[tuple]] = lambda: None
        self._clock, self._pause = clock, pause
        self._sheet = Path(tempfile.gettempdir()) / "rbx_dance.lux"  # картинка танцору
        self._work: Optional[subprocess.Popen] = None
        self._ear: Optional[socket.socket] = None  # есть, пока картинка танцует под звук
        self._host, self._quiet_at, self._over = "", -HUSH_S, threading.Event()

    def ready(self) -> bool:
        """Есть ли чем рисовать: выпуск постарше программы не привёз, а на Windows ей не запуститься."""
        return os.name != "nt" and self._program.exists()

    @property
    def on(self) -> bool:
        return self._work is not None and self._work.poll() is None

    def dance(self, url: str, source: str) -> None:
        """Заиграет музыка — картинка, которую лампа показывает сейчас, затанцует."""
        self._sheet.write_text(source, encoding="utf-8")
        self.show(url, DANCE)

    def show(self, url: str, draws: str) -> None:
        """Рисовать на лампе по этому адресу. Имён несколько — по очереди."""
        host = urlsplit(url).hostname or ""
        if not self.on or host != self._host:
            self.stop()
            if draws != DANCE:  # танцор и сам сначала молчит: слушает, играет ли музыка
                self._pause(max(0.0, HUSH_S - (self._clock() - self._quiet_at)))
            if not os.access(self._program, os.X_OK):
                self._program.chmod(0o755)  # обновление кладёт файлы без права запуска
            self._work = self._start([str(self._program), host], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            self._host = host
        self._over.set()
        self._over = over = threading.Event()
        names = draws.split()
        self._listen(names[0] in (DANCE, *MUSIC.split()))
        self._draw(names[0])
        if len(names) > 1:
            threading.Thread(target=self._take_turns, args=(names, over), daemon=True).start()

    def _listen(self, on: bool) -> None:
        ear, self._ear = self._ear, None
        if ear:
            ear.close()
        if on:
            ear = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            ear.setblocking(False)
            ear.connect(ROOM)
            self._ear = ear

    def overhear(self, sound: bytes) -> None:
        """Что слышно в комнате: сырой микрофон, 16 кГц моно. Играет ли колонка сама, программа разберёт. Дальше этой
        машины звук не идёт."""
        ear = self._ear
        if ear:
            with contextlib.suppress(OSError):  # программа упала или ещё не слушает: микрофон её не ждёт
                ear.send(sound)

    def _draw(self, name: str) -> bool:
        """Попросить программу. Зерно — случай: и цвета, и узор каждый раз другие. Отсчёту — ещё срок: полночь и какой
        год, конец таймера и на сколько он, а танцору — картинка."""
        work = self._work
        until = {COUNTDOWN: lambda: new_year(time.time()), HOURGLASS: self.timer}.get(name, lambda: None)()
        about = " {:.2f} {:d}".format(*until) if until else f" {self._sheet}" if name == DANCE else ""
        try:
            work.stdin.write(f"{name} {random.randrange(1, 10 ** 6)}{about}\n".encode())
            work.stdin.flush()
        except (AttributeError, OSError, ValueError) as exc:  # остановили или упала сама
            self._log(f"💡 живая картинка: {type(exc).__name__}: {exc}")
            return False
        return True

    def _take_turns(self, names: list, over: threading.Event) -> None:
        for name in itertools.islice(itertools.cycle(names), 1, None):
            if over.wait(TURN_S) or not self._draw(name):
                return

    def stop(self) -> None:
        """Больше не рисовать."""
        self._over.set()
        self._listen(False)
        work, self._work = self._work, None
        if work is None:
            return
        self._quiet_at = self._clock()
        try:
            work.stdin.close()  # прощается с лампой и уходит
            work.wait(2)
        except (OSError, subprocess.TimeoutExpired):
            work.kill()
            work.wait(2)
