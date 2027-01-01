"""Подкасты, радио, книги, сказки, песни и шум дождя: играет поток из интернета, пока колонка молчит.

* Колонку назвали, она заговорила, звонит будильник — передача замолкает (:meth:`Player.hold`) и сама идёт дальше, когда
  снова тихо: с того же слова. «Пауза» и «хватит» — до «продолжи».
* Место в каждом выпуске — в ``player.json``: ни перезапуск колонки, ни её обновление его не теряют.

Что играть, ищет ``station_media``, звук даёт ``station_stream``, просьбы словами разбирает ``station_media_ask``.
"""
from __future__ import annotations

import collections
import itertools
import json
import os
import random
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Slow
from pathlib import Path
from typing import Callable, Optional

import station_ahead
import station_choice
import station_deepseek
import station_feeds
import station_media as media
import station_net
import station_noise
import station_promise
import station_radio
from station_keep import keep_json
from station_media import BOOK, NOISE, PODCAST, RADIO, SONG, TALE, Gone, Item, Offline, Show
from station_media_ask import Order, asked
from station_offline import PHRASES
from station_stream import HEAD, RATE, SOUND, Stream, pipe_size
from station_when import span_words
from station_words import quoted, words_of

__all__ = ["RATE", "Player", "open_player"]
PROGRAM = "assets/player/player"
#: Куски по 0,1 с. Столько копим, прежде чем зазвучать: сеть заминается; столько повторяем после паузы, чтобы не
#: потерять оборванное слово.
START, AGAIN = 10, 20
#: Радио смолкло, не проиграв и полминуты, — виновата станция: включить другую.
LASTED = 300
#: Столько колонка должна молчать, прежде чем передача пойдёт дальше.
SETTLE_S = 0.8
#: Столько секунд играть нечего — открыть микрофон и копить звук дальше: 30.12 в машине он по капле шёл две минуты, а
#: колонка всё это время не слышала имени — «завис».
HUNGRY_S = 2.0
#: И прежде чем зазвучать снова — столько секунд звука, а с каждым разом вдвое больше: лучше раз подождать, чем слушать по
#: секунде. Больше стольких байт не ждём: столько запас держит, даже когда памяти нет.
GATHER_S, GATHER_MOST = 10.0, 448 << 10
#: Дольше этого скачанное на паузе не держим: память колонке нужна и самой.
KEEP_S = 1800.0
#: Пропал интернет — ждём его: от посёлка до посёлка едут и полчаса. Ночью — недолго: сама она никого не разбудит.
#: Радио проверяет сеть раз в столько секунд, а запись сперва накопит столько байт — полминуты: связь бывает и на миг.
WAIT_S, WAIT_NIGHT_S, NIGHT, CHECK_S, ENOUGH = 3600.0, 300.0, (22, 8), 10.0, 512 << 10
#: Как часто смотреть, не пора ли качать следующий выпуск, и на сколько вперёд. Какой он, неизвестно и узнать не вышло —
#: спросить снова через столько.
PROVIDE_S, FOLLOWING, LEARN_S = 2.0, 6, 60.0
#: Столько после паузы «дальше» и «выключи» — ещё о передаче.
NEAR_S = 600.0
#: Дослушано, если осталось меньше этой доли; к начатому возвращаемся на столько секунд раньше.
DONE_SHARE, BACK_S = 0.97, 5
#: Место пишем не чаще: память у колонки — флеш. И помним о стольких выпусках.
SAVE_S, REMEMBER = 60.0, 80
#: Записи на сервере больше нет: столько следующих проверяем в этой передаче и в каждой из стольких других. Молчит сам
#: сервер — столько раз берём другую передачу, а потом ждём.
TRY, INSTEAD, SWAPS = 2, 5, 2
#: 128 кбит/с: пока темп этого выпуска не измерен.
USUAL_PACE = 16000.0
#: Модель ждёт ответа тула недолго: ищется дольше — итог колонка скажет, когда он будет.
PATIENCE_S = 3.0
#: Что включит сама, когда связь станет лучше: молчание ленты — не повод просить ещё раз.
_KEPT = frozenset("start other next previous".split())
_ONCE_MORE = re.compile(r"(?:(?:ну|а|давай|и) )*(?:(?:попробуй|попытайся|поищи|ищи|попробуем|включи|найди)(?: (?:его|ее|это|их))?"
                        r"(?: (?:еще(?: раз(?:ок)?)?|снова|опять|дальше|заново))+|(?:еще раз|снова|опять)"
                        r" (?:попробуй|поищи|попытайся|найди|включи))")
_GIVE_UP = re.compile(r"(?:(?:все|уже|ладно|да) )*(?:не (?:надо|нужно|ищи|включай|пробуй)|отмена|отмени|прекрати|перестань"
                      r"|хватит)(?: (?:искать|уже|больше|пробовать|его|ничего|включать))*")

_KINDS = PODCAST, RADIO, BOOK, TALE, SONG, NOISE
_WHAT = {PODCAST: "подкаст", BOOK: "книгу", TALE: "сказку"}
#: То же — для дневника (:mod:`station_diary`): у шума имя говорит само.
_NOTED = {**_WHAT, RADIO: "радио", SONG: "песню"}
_NONE = {PODCAST: "Такого подкаста я не нашёл.", RADIO: "Такого радио я не нашёл.", BOOK: "Такой книги у меня нет.",
         TALE: "Такой сказки я не нашёл.", SONG: "Такой песни я не нашёл.",
         NOISE: "Шуметь я пока не умею: обнови меня."}
#: Чего нет здесь, то есть у телевизора, а сказку расскажет модель: чем предложить и какая это была бы просьба.
_ON_TV = " Поискать на телевизоре?", " Могу поискать на телевизоре. Поискать?"
_BY_HEART = " Хочешь, расскажу своими словами?", " А своими словами — рассказать?"
#: Отрывок песни: что включили и, если дома есть телевизор, где её можно послушать всю.
_PIECE = "Включаю отрывок: «{title}», {by}.", "«{title}», {by}. У меня — полминуты."
_WHOLE = " Целиком могу на телевизоре.", " А целиком — на телевизоре, только скажи."
#: Телевизора рядом нет — в машине, в гостях: целиком песня есть у телефона.
_BY_PHONE = (" Целиком — с телефона: подключи его ко мне по блютузу и включи там.",
             " А всю — с телефона, по блютузу: я её сыграю.")
_LOST = {PODCAST: "Этого выпуска на сервере уже нет, ищу другой.", BOOK: "Этой главы на сервере уже нет, ищу дальше.",
         TALE: "Этой сказки на сервере уже нет, ищу другую.", SONG: "Этой записи на сервере уже нет, ищу другую."}
IDLE = "Сейчас ничего не играет."
_NO_OTHER = "Другого на эту просьбу я не нашёл."
#: Станция не та, что назвали: какая вместо неё.
_ANOTHER = {station_radio.NEARBY: "другая оттуда же", station_radio.ALIKE: "похожая по музыке"}
#: После этих просьб играть должно уже другое: то, что ищут до сих пор, опоздало.
_TURNS_ON = frozenset("start other next previous resume again pause stop".split())
#: У них нет ни конца, ни места: эфир идёт сам, а шум не кончается. Песня кончается, но она — полминуты.
_ENDLESS = RADIO, NOISE
_WHOLE_AT_ONCE = *_ENDLESS, SONG


class Player:
    """Одна передача за раз. Просьбы (:meth:`do`) ждут сети — звать не из цикла событий; :meth:`hold`, :meth:`pause` и
    :meth:`near` — откуда угодно."""

    #: Пока звучим, микрофон заглушён (``media``); ``quiet`` — никто не говорит, и колонке сказать нечего; ``tell`` —
    #: сказать человеку то, что выяснилось уже после ответа; ``screen`` — есть ли дома телевизор. Даёт их хост, когда
    #: начал слушать.
    mic = None
    quiet: Callable[[], bool] = staticmethod(lambda: True)
    screen: Callable[[], bool] = staticmethod(lambda: False)
    tell: Callable[[str], object] = staticmethod(lambda said: None)
    #: Интернета сейчас нет: слова придётся брать готовые.
    lost: Callable[[], bool] = staticmethod(lambda: False)
    #: Зазвучало: что именно — в дневник (``station_diary``).
    began: Callable[[str], object] = staticmethod(lambda what: None)
    #: Колонка предлагает сделать и другое: просьба словами и ждать ли ответа сразу (``station_offer``).
    offer: Callable[..., object] = staticmethod(lambda phrase, asks=False: None)

    def __init__(self, base: Path, log: Callable[[str], None], command: list, finder=None, judge=None, hint=None, *,
                 catalogue=media, stream=Stream, larder=None, feeds=None, online=station_net.online,
                 clock=time.monotonic, nap=time.sleep) -> None:
        """``command`` — чем играть звук: s16le моно 48 кГц; ``finder`` — кто ищет станции, которых нет в комплекте;
        ``judge`` — кто решает, тот ли подкаст, что просили (``station_media.ABOUT``), ``hint`` — кто подскажет, какими
        словами его искать (``station_media.TERMS``)."""
        self.log, self._command, self._finder, self._judge, self._hint = log, command, finder, judge, hint
        self._folder, self._catalogue, self._stream = base / "assets" / "player", catalogue, stream
        self._larder, self._online = larder or station_ahead.Larder(log), online
        self._feeds = feeds or station_feeds.Feeds(log, catalogue, clock)
        self._program, self._path = str(base / PROGRAM), base / "player.json"
        self._noise = station_noise.program(base)
        self._clock, self._nap = clock, nap
        self._book = self._read()
        self._lock, self._wake = threading.RLock(), threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hand = ThreadPoolExecutor(1)
        self._deeds = {"start": self._start, "pause": self._stop, "stop": self._stop, "resume": self._resume,
                       "next": self._next, "previous": self._previous, "other": self._other, "back": self._back,
                       "ahead": self._ahead, "again": self._from_start, "now": self._now, "stock": self._stocked,
                       "sleep": self._sleep,
                       "suggest": lambda order: self.choice.suggest(order.kind, order.what)}
        #: «Найди подкаст про Китай»: три варианта — и «второй» в ответ.
        self.choice = station_choice.Choice(
            self._folder, log, self.choose, lambda what: self.do(Order("start", RADIO, what)),
            lambda what: catalogue.podcasts(what, True, judge=judge, hint=hint),
            lambda show: [spoken(item.title) for item in catalogue.latest(show, 2)], clock)
        #: Что включено: передача и выпуск.
        self.show: Optional[Show] = None
        self.item: Optional[Item] = None
        #: Человек хочет слушать; ``_held`` — но сейчас говорят, ``_holds`` — сколько раз просили помолчать.
        self.playing = self._held = False
        self._holds = 0
        #: Ждём интернета: вернётся — передача пойдёт дальше сама. Докуда было скачано и когда смотрели в последний раз.
        self.waiting = False
        self._loaded, self._checked, self._provided = 0, 0.0, 0.0
        self._fed = 0.0  # когда динамик в последний раз получил кусок
        self._told_of_net = float("-inf")  # когда сказали, что интернет вернулся
        #: Что ещё нашлось на ту же просьбу — «другой подкаст», «другая станция»: передача и выпуск или ``None``.
        self._others: list = []
        #: Станцию на эту просьбу нашли в комплекте, а по миру ещё не искали: слова просьбы.
        self._beyond = ""
        #: Сколько раз включали и велели молчать: пока искали другую станцию, могли попросить о другом.
        self._turns = 0
        #: Подкасты, от которых осталась одна лента: записей на сервере больше нет. И какими словами просили этот.
        self._empty: set = set()
        self._about = ""
        #: О чём просили в последний раз; велели молчать — ни о чём.
        self._wanted: Optional[Order] = None
        #: Просьба, на которой подвела связь: сделаю сама, когда выйдет. Что по ней уже нашли; и когда она не вышла.
        self._promise = station_promise.Promise(self._try_again, lambda: not self.lost() and self._online(),
                                                lambda: WAIT_NIGHT_S if _night() else WAIT_S, clock, nap)
        self._found: tuple = None, []
        self._failed: tuple = None, float("-inf")
        #: Выпуски этой передачи, которые уже видели: «следующий» сети не ждёт. Нет их — когда спросить снова.
        self._items: list = []
        self._learn_at = 0.0
        self._source: Optional[Stream] = None
        self._out: Optional[subprocess.Popen] = None
        #: Последнее, что прозвучало, по 0,1 с: сюда его кладём, если просят (``station_follow``).
        self.tap: Optional[collections.deque] = None
        #: Куски, которые ждут динамика, и последние прозвучавшие; ``_over`` — новых не будет.
        self._ready: collections.deque = collections.deque()
        self._heard: collections.deque = collections.deque(maxlen=AGAIN)
        self._over = False
        #: Место в потоке, темп — байт в секунде — и по чему он измерен: первое место и сколько кусков сыграно.
        self._at, self._pace, self._first, self._played = 0, 0.0, 0, 0
        #: Сколько раз звук этой записи не поспел за динамиком и сколько раз по этой просьбе сменили молчащий сервер.
        self._hungry = self._swaps = 0
        self._saved = self._since = 0.0
        self._off_at = 0.0  # когда замолчать самой: «выключи через полчаса»

    # ---------------------------------------------------------------- состояние

    @property
    def sounding(self) -> bool:
        return self._out is not None

    @property
    def left_at(self) -> float:
        """Когда передача замолчала до «продолжи»."""
        return self._since

    @property
    def song(self) -> str:
        """Что в эфире, по словам самой станции: обычно «Исполнитель - Песня»."""
        return self._source.title if self._source else ""

    def about(self) -> dict:
        """Что играет или чем продолжить — странице. ``at`` и ``long`` — секунды; у радио длины нет."""
        last = self._book["last"].get(self._book.get("kind"))
        show, item = (self.show, self.item) if self.show or not last else (Show(*last[0]), Item(*last[1]))
        if show is None:
            return {}
        if show.kind == RADIO:
            return {"playing": self.playing, "title": self.song or show.title,
                    "show": f"Радио «{show.title}»" if self.song else "Радио"}
        if show.kind == NOISE:
            return {"playing": self.playing, "title": show.title.capitalize(), "show": "Шум для сна"}
        whose = {BOOK: f"Книга «{show.title}»", PODCAST: f"Подкаст «{show.title}»",
                 SONG: f"Отрывок песни, {show.by}"}.get(show.kind, "Сказка")
        long = self._size() / self._tempo() if self._size() else item.seconds
        return {"playing": self.playing, "title": item.title, "show": whose, "at": round(self._at / self._tempo()),
                "long": round(long)}

    def near(self) -> bool:
        """Передача играет, недавно стоит на паузе или обещана: «дальше» и «выключи» — о ней."""
        return self.playing or self._promise.order is not None or (
            self.show is not None and self._clock() - self._since < NEAR_S)

    def asked(self, text: str) -> Optional[Order]:
        """Фраза человека → просьба или ``None``. Радио не назвали («включи джаз») — слушаемся, только если такое
        есть. «Попробуй ещё раз» — о том, что не вышло."""
        line, (failed, when) = " ".join(words_of(text)), self._failed
        if failed and self._clock() - when < NEAR_S and _ONCE_MORE.fullmatch(line):
            return failed._replace()  # просьба та же, а попытка новая
        if self._promise.order and _GIVE_UP.fullmatch(line):
            return Order("stop")
        order = asked(text, self.near())
        if order and order.guess and not self._catalogue.known_radio(self._folder, order.what):
            return None
        return order

    def can(self, deed: str, whole: str) -> bool:
        """Включит ли — или выключит — он это, когда придёт час. «Выключи радио через полчаса» он помнит сам."""
        order, own = asked(deed), asked(whole)
        if not order or order.do not in ("start", "stop") or own and own.do in ("sleep", "back", "ahead"):
            return False
        return not order.guess or bool(self._catalogue.known_radio(self._folder, order.what))

    def hold(self) -> None:
        """Замолчать сейчас же: колонку назвали или она сама заговорит. Дальше пойдёт сама, когда станет тихо."""
        self._held, self._holds = True, self._holds + 1
        self._cut()

    def pause(self) -> None:
        """Замолчать до «продолжи»."""
        self._wanted = None
        self._promise.drop()
        with self._lock:
            self._turns += 1
            self.waiting = False
            if self.playing:
                self.playing, self._since, self._off_at = False, self._clock(), 0.0
                self._save()
                self.log(f"📻 пауза: {self._line()}")
        self._cut()
        self._wake.set()

    def _cut(self) -> None:
        out = self._out
        if out is not None and out.poll() is None:
            out.terminate()  # мягко: от SIGKILL ломается общий микшер (station_host.stop_player)

    # ---------------------------------------------------------------- просьбы

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло; пусто — говорить нечего."""
        self._want(order)
        return self._carry_out(order)

    def _want(self, order: Order) -> None:
        if order.do in _TURNS_ON:
            self._wanted, self._swaps = order, 0
            if order.do != "stop":  # «стоп» ещё скажет, что больше не ищет
                self._promise.drop()

    def _late(self, order: Order) -> bool:
        """Искали долго, а просят уже о другом или велели молчать. 30.12 найденная через десять секунд сказка перебила
        радио, которое включили после неё."""
        late = self._wanted is not order
        if late:
            self.log(f"📻 опоздало: {quoted(order.what or order.do)}")
        return late

    def _carry_out(self, order: Order) -> str:
        try:
            said = self._deeds[order.do](order)
            self._failed = (None, float("-inf")) if order.do in _KEPT else self._failed
        except station_radio.Unheard as exc:
            self.log(f"📻 {order.do}: {exc}")
            said = "Станции я нашёл, но звук от них сюда не доходит. Попробуй другую."
        except Offline as exc:
            self.log(f"📻 {order.do}: {exc}")
            said = self._later(order)
        self.log(f"📻 {order.do}: {quoted(said)}")
        return said

    def _later(self, order: Order) -> str:
        """Не вышло: связь. Пробовать дальше самой, а мелкую просьбу — пусть повторят."""
        if self._late(order):
            return ""
        self._failed = order, self._clock()
        there = not self.lost() and self._online()
        if order.do not in _KEPT:
            return ("Сервер, где я это ищу, не отвечает. Попробуй чуть позже." if there
                    else "Интернет не отвечает. Попробуй чуть позже.")
        self._promise.give(order)
        return random.choice(PHRASES["keeps_trying" if there else "keeps_waiting"])

    def _try_again(self, order: Order) -> bool:
        """Сдержать обещание. ``True`` — вышло или уже незачем."""
        if self._wanted is not order:
            return True
        try:
            said = self._deeds[order.do](order)
        except Offline as exc:
            self.log(f"📻 {order.do}, ещё раз: {exc}")
            return False
        self.log(f"📻 {order.do}, ещё раз: {quoted(said)}")
        self._failed = None, float("-inf")
        if said:
            self.tell(said)
        return True

    def answer(self, order: Order) -> str:
        """То же для тула модели: не нашлось сразу — итог колонка скажет, когда он будет."""
        self._want(order)
        job = self._hand.submit(self._carry_out, order)
        try:
            return job.result(PATIENCE_S) or "Хорошо."
        except Slow:
            job.add_done_callback(lambda done: done.result() and self.tell(done.result()))
            return {"start": "Ищу, сейчас включу.", "other": "Ищу, сейчас включу.", "suggest": "Сейчас подберу."}.get(
                order.do, "Хорошо.")

    def _start(self, order: Order) -> str:
        kind = order.kind or PODCAST
        if kind == SONG and not order.what:
            return "Какую песню включить?"
        if not order.what and self._unfinished(kind):  # «включи подкаст» — тот, что не дослушан
            return self._go_on(kind)
        found = self._found[1] if self._found[0] is order else self._find(kind, order.what, order.topic, order.said)
        self._found = order, found  # ленты промолчат — в другой раз искать заново не придётся
        if self._late(order):
            return ""
        if not found:
            return self._instead(kind, order.what)
        said = self._open_first(found, order)
        if not said:
            return ""
        self._others, self._about = found, order.what if kind == PODCAST else ""
        another = _ANOTHER.get(found[0][0].by) if kind == RADIO else None
        return f"Такой станции я не нашёл, но есть {another}. {said}" if another else said

    def _open_first(self, found: list, order: Order) -> str:
        """Включить первую из найденных, чья лента откроется. Пока ждали, попросили о другом — пусто."""
        show, item = found[0]
        if item is not None or show.kind in _WHOLE_AT_ONCE:
            return self._open(show, item)
        show, items = self._feeds.first([show for show, _ in found])
        return "" if self._late(order) else self._open(show, None, items)

    def _instead(self, kind: str, what: str) -> str:
        """Такого нет — и что можно вместо."""
        if kind == TALE and what:
            self.offer(f"расскажи сказку {what}", True)
            return _NONE[kind] + random.choice(_BY_HEART)
        if kind in (BOOK, SONG) and what and self.screen():
            self.offer(f"включи на телевизоре {'аудиокнига' if kind == BOOK else 'песня'} {what}", True)
            return _NONE[kind] + random.choice(_ON_TV)
        if kind == SONG:
            return f"{_NONE[kind]} Включи её на телефоне и подключи его ко мне по блютузу — сыграю."
        if kind == BOOK:
            two = random.sample(self._catalogue.books(self._folder, ""), 2)
            return f"{_NONE[kind]} Мои — старая классика: «{two[0].title}», «{two[1].title}»."
        return _NONE[kind]

    def _find(self, kind: str, what: str, topic: bool, said: str = "") -> list:
        """``[(передача, выпуск или None)]``, лучшая — первой."""
        look = self._catalogue
        if kind == NOISE:  # названный — первым, а за ним остальные: «другой»
            named = station_noise.NOISES.index(station_noise.by_name(what))
            shelf = [*station_noise.NOISES[named:], *station_noise.NOISES[:named]] if self._noise else []
            return [(Show(NOISE, one.title, one.name), Item(one.title, one.name, one.name)) for one in shelf]
        if kind == TALE:
            return look.tales(self._folder, what)
        if kind == PODCAST:
            found = [show for show in self._podcasts(what, topic) if show.link not in self._empty]
        elif kind == RADIO:
            found = look.radios(self._folder, what)
            self._beyond = what if found else ""
            if not found and self._finder and what:
                found = self._finder(what)
        elif kind == SONG:
            found = look.of_songs(self._folder, what) or look.songs(what, said)
        else:
            found = look.books(self._folder, what)
            if not found:  # «книгу Винни-Пух» читают в детской передаче
                return look.tales(self._folder, what)
        return [(show, None) for show in found]

    def _podcasts(self, what: str, topic: bool) -> list:
        """С полки — не дожидаясь сети; нет там — у Apple, а молчит и он — похожее с полки."""
        shelf = self.choice.shelf
        found = self._catalogue.known_podcasts(self._folder, what, topic) or shelf.shows(what, topic)
        try:
            return found or self._catalogue.podcasts(what, topic, judge=self._judge, hint=self._hint)
        except Offline:
            found = shelf.shows(what, True)
            if not found:
                raise
            return found

    def choose(self, show: Show, others: list) -> str:
        """Включить выбранное из предложенного. Остальное — на «другой»."""
        order = Order("start", show.kind, show.title)
        self._found = order, [(show, None)]
        said = self.do(order)
        if self.show == show:
            self._others = [(one, None) for one in (show, *others)]
        return said

    def _open(self, show: Show, item: Optional[Item] = None, items: Optional[list] = None) -> str:
        """Включить передачу: названный выпуск, а нет — первый недослушанный из ``items``."""
        places = self._book["places"]
        self._items, self._learn_at = [], 0.0
        if item is None:
            self._items = items = self._feeds.first([show])[1] if items is None else items
            item = next((one for one in items if not places.get(one.key, {}).get("done")), items[0] if items else None)
        if item is None:
            return f"В передаче «{spoken(show.title)}» нечего играть."
        place = 0 if show.kind in _WHOLE_AT_ONCE else places.get(item.key, {}).get("at", 0)
        self._begin(show, item, place)
        if show.kind == SONG:
            said = random.choice(_PIECE).format(title=spoken(show.title), by=spoken(show.by) or "исполнителя не знаю")
            if self.screen():
                self.offer(f"включи на телевизоре {show.by} {show.title}")
            return said + random.choice(_WHOLE if self.screen() else _BY_PHONE)
        begin = "Продолжаю" if place else "Включаю"
        if show.kind == RADIO:
            return f"{begin} {'' if 'радио' in show.title.lower() else 'радио '}«{show.title}»."
        if show.kind == TALE:
            return f"{begin} сказку «{spoken(item.title)}»."
        if show.kind == NOISE:
            return f"{begin} {show.title}."
        return f"{begin} {_WHAT[show.kind]} «{spoken(show.title)}»: «{spoken(item.title)}»."

    def _begin(self, show: Show, item: Item, place: int) -> None:
        """Сменить выпуск: прежний запомнить, новый — открыть. Зазвучит, когда колонка договорит."""
        with self._lock:
            self._turns += 1
            self._save()
            self._drop()
            self._pace = self._pace if item == self.item else 0.0
            if self.tap:
                self.tap.clear()
            self.show, self.item, self._at, self.playing, self._held = show, item, place, True, True
            self.waiting, self._hungry = False, 0
            self._promise.drop()
            self._book["kind"] = show.kind
            self._book["last"][show.kind] = [list(show)[:4], list(item)]
            self._book["apple"] = {**self._book.get("apple", {}), show.kind: show.apple}
            self._write()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        self._cut()
        self._wake.set()

    def _unfinished(self, kind: str) -> bool:
        last = self._book["last"].get(kind)
        return bool(last) and not self._book["places"].get(last[1][2], {}).get("done")

    def _go_on(self, kind: str) -> str:
        known, item = self._book["last"][kind]
        show = Show(*known[:4], apple=self._book.get("apple", {}).get(kind, 0))
        self._others = [(show, None)]
        self._beyond = show.title if kind == RADIO else ""
        return self._open(show, Item(*item))

    def can_resume(self, order: Order) -> bool:
        """Есть ли что продолжить."""
        kind = order.kind or self._book.get("kind")
        return self.show is not None and kind == self.show.kind or kind in self._book["last"]

    def _resume(self, order: Order) -> str:
        kind = order.kind or self._book.get("kind")
        if self.show is None or kind != self.show.kind:  # после перезапуска; «продолжи книгу», когда играло радио
            return self._go_on(kind) if kind in self._book["last"] else (
                "Продолжать пока нечего. Скажи, что включить: подкаст, радио, книгу или сказку.")
        self.playing, self._held, self.waiting = True, True, False
        self._wake.set()
        return "Продолжаю."

    def _stop(self, _order: Order) -> str:
        searching = self._promise.drop()
        self.pause()
        return "Хорошо, больше не ищу." if searching else ""

    def _next(self, order: Order) -> str:
        return self._other(order) if self.show and self.show.kind in _ENDLESS else self._step(1)

    def _previous(self, order: Order) -> str:
        return self._other(order, -1) if self.show and self.show.kind in _ENDLESS else self._step(-1)

    def _step(self, step: int) -> str:
        """Соседний выпуск, глава или сказка."""
        if self.show is None:
            return IDLE
        found = self._beside(self._items, step)
        if found is None:
            self._items = self._feeds.whole(self.show)
            found = self._beside(self._items, step)
        if found is None:
            return "Дальше ничего нет: это последнее." if step > 0 else "Раньше ничего нет: это первое."
        self._begin(self.show, found, self._book["places"].get(found.key, {}).get("at", 0))
        return f"«{spoken(found.title)}»."

    def _beside(self, items: list, step: int) -> Optional[Item]:
        keys = [item.key for item in items]
        at = keys.index(self.item.key) + step if self.item.key in keys else -1
        return items[at] if 0 <= at < len(items) else None

    def _other(self, order: Order, step: int = 1) -> str:
        """Другая передача на ту же просьбу, другая станция."""
        if self.show is None:
            return IDLE
        links = [(show.link, item and item.key) for show, item in self._others]
        if len(links) < 2 and self.show.kind == TALE:  # «другую сказку», а с таким именем она одна, — любую
            others = [row for row in self._find(TALE, "", False) if row[0].link != self.show.link]
            self._others = [(self.show, self.item), *others]
            return self._open(*others[0]) if others else _NO_OTHER
        if len(links) < 2 and self.show.kind in _ENDLESS:
            further = self._further()
            if self._late(order):
                return ""
            if further:
                self._others = [(self.show, None), *further]
                return self._open(*further[0])
            self._others = self._find(self.show.kind, "" if self.show.kind == RADIO else self.show.title, False)
            return self._other(order, step)
        if len(links) < 2:
            return _NO_OTHER
        now = next((number for number, (link, key) in enumerate(links)
                    if link == self.show.link and key in (None, self.item.key)), -1)
        return self._open_first([self._others[(now + step * more) % len(links)]
                                 for more in range(1, len(links) + (now < 0))], order)

    def _further(self) -> list:
        """Станции со всего света на ту же просьбу, когда из комплекта на неё есть одна. Второй раз не ищет."""
        words, self._beyond = self._beyond, ""
        try:
            return [(show, None) for show in (self._finder(words) if self._finder and words else [])
                    if show.link != self.show.link]
        except Offline as exc:
            self.log(f"📻 другая станция: {exc}")
            return []

    def _back(self, order: Order) -> str:
        return self._seek(int(self._at - order.seconds * self._tempo()))

    def _ahead(self, order: Order) -> str:
        return self._seek(int(self._at + order.seconds * self._tempo()))

    def _from_start(self, _order: Order) -> str:
        return self._seek(0)

    def _seek(self, place: int) -> str:
        if self.show is None:
            return IDLE
        if self.show.kind in _ENDLESS:
            return "Радио идёт в эфире, его не перемотать." if self.show.kind == RADIO else "Шум не перемотать."
        if self._size() and place >= self._size():
            return "До конца осталось меньше."
        self._begin(self.show, self.item, max(0, place))
        return ""

    def _now(self, _order: Order) -> str:
        if self._promise.order and not self.playing:
            return "Ещё ищу: связь плохая. Найду — включу."
        if self.show is None:
            return IDLE
        if self.show.kind == RADIO:
            return f"Радио «{self.show.title}»" + (f", в эфире — {self.song}." if self.song else ".")
        if self.show.kind == NOISE:
            return f"{self.show.title.capitalize()}. Выключить через час — скажи «выключи через час»."
        left = self._left()
        if self.show.kind == SONG:
            return f"Песня «{spoken(self.show.title)}», {spoken(self.show.by)}."
        name = {BOOK: f"Книга «{spoken(self.show.title)}», ", PODCAST: f"Подкаст «{spoken(self.show.title)}», "}.get(
            self.show.kind, "Сказка ")
        return f"{name}«{spoken(self.item.title)}»" + (f". До конца — {span_words(left, left=True)}." if left else ".")

    def _stocked(self, _order: Order) -> str:
        """На сколько хватит скачанного, если интернет сейчас кончится."""
        source = self._source
        if self.show is None or not self.near():
            return IDLE
        if self.show.kind == RADIO:
            return "Радио впрок не накачать: оно идёт в эфире. Подкаст или книгу — могу."
        if source is None or self.show.kind not in (PODCAST, BOOK, TALE):
            return "Пока ничего не накачал."
        ahead, more = max(0, source.loaded - self._at) / self._tempo(), 0
        lengths = {item.url: item.seconds for item in self._items}
        for load in self._larder.following():
            whole = lengths.get(load.url, 0) if load.size else 0
            ahead += whole * load.at / load.size if whole else load.at / USUAL_PACE
            more += load.whole
        kept = f"на {span_words(round(ahead / 60) * 60)}" if ahead >= 60 else "меньше чем на минуту"
        if not source.whole:
            return f"Накачал {kept}." + (" Интернета сейчас нет." if self.lost() or source.dry else " Качаю дальше.")
        rest = {0: "", 1: " и следующий тоже"}.get(more, f" и ещё {more} за ним")
        return f"Накачал {kept}: этот выпуск целиком{rest}."

    def _sleep(self, order: Order) -> str:
        if not self.near():
            return IDLE
        self._off_at = self._clock() + order.seconds
        return f"Хорошо, замолчу через {span_words(order.seconds)}."

    # ---------------------------------------------------------------- место

    def _size(self) -> int:
        return self._source.size if self._source else 0

    def _tempo(self) -> float:
        """Сколько байт потока в секунде звука: измерено, а выпуск только начат — по его длине."""
        length = self.item.seconds if self.item else 0
        return self._pace or (self._size() / length if self._size() and length else USUAL_PACE)

    def _left(self) -> int:
        """Сколько секунд осталось, с точностью до минуты; неизвестно — 0."""
        left = (self._size() - self._at) / self._tempo() if self._size() else self.item.seconds
        return max(60, round(left / 60) * 60) if left > 0 else 0

    def _read(self) -> dict:
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            book = {}
        book = book if isinstance(book, dict) else {}
        for part in ("places", "last"):
            if not isinstance(book.get(part), dict):
                book[part] = {}
        return book

    def _save(self) -> None:
        """Записать место этого выпуска."""
        self._saved = self._clock()
        if self._source is None or self.show.kind in _WHOLE_AT_ONCE:
            return  # поток закрыт — место уже записано
        places, done = self._book["places"], bool(self._size()) and self._at >= self._size() * DONE_SHARE
        places.pop(self.item.key, None)  # последний — в конец: забываем самые давние
        places[self.item.key] = {"done": True} if done else {"at": max(0, int(self._at - BACK_S * self._tempo()))}
        for old in list(places)[:-REMEMBER]:
            del places[old]
        self._write()

    def _write(self) -> None:
        try:
            keep_json(self._path, self._book)
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self.log(f"📻 player.json не записан: {exc}")

    def _line(self) -> str:
        return f"{self.show.kind} {quoted(self.show.title)}, байт {self._at} из {self._size()}"

    # ---------------------------------------------------------------- звук: свой поток

    def _run(self) -> None:
        while True:
            try:
                self._turn()
            except Exception as exc:  # noqa: BLE001 — кончится этот поток — не станет подкастов до перезапуска
                self.log(f"📻 сбой: {type(exc).__name__}: {exc}")
                self.playing = False
                self._silence()

    def _turn(self) -> None:
        """Один шаг: помолчать, подождать или сыграть кусок."""
        if not self.playing:
            self._silence()
            self._rest()
        elif self.waiting:
            self._await_net()
        elif self._held:
            holds = self._holds
            self._silence()
            self._source_now()  # колонка ещё говорит, а поток уже копится
            if self._settled() and holds == self._holds:
                self._held = False
        elif self._off_at and self._clock() > self._off_at:
            self.pause()
        else:
            self._play()

    def _rest(self) -> None:
        """На паузе: спать до просьбы. Затянулась — поток закрыть, а радио — сразу: эфир ждать не будет."""
        live = self.show is not None and self.show.kind in _ENDLESS
        source, until = self._source, self._clock() + (1.0 if live else KEEP_S)
        while source is None or self._clock() < until:
            if self._wake.wait(None if source is None else min(PROVIDE_S, max(0.01, until - self._clock()))):
                self._wake.clear()
                return
            self._provide(source)  # на заправке: пауза, а выпуски в дорогу копятся
        with self._lock:
            if not self.playing:
                self._at = max(0, int(self._at - BACK_S * self._tempo()))
                self._drop()
                self._larder.clear()

    def _settled(self) -> bool:
        """Тихо уже :data:`SETTLE_S`: никто не говорит, и колонке сказать нечего."""
        until = self._clock() + SETTLE_S
        while self.playing and self.quiet():
            if self._clock() >= until:
                return True
            self._nap(0.1)
        self._nap(0.1)
        return False

    def _source_now(self) -> Stream:
        with self._lock:
            if self._source is None and self.show.kind == NOISE:
                self._source = station_noise.Source(self._noise, self.item.url)
                self._played, self._over = 0, False
            elif self._source is None:
                air = self.show.kind == RADIO
                if air:
                    self._larder.clear()
                self._source = self._stream(self._program, self.item.url, self._at, air, self.log,
                                            None if air else self._larder.open(self.item.url, self._at))
                self._played, self._over = 0, False
            return self._source

    def _play(self) -> None:
        source = self._source_now()
        if self._gathers(source):
            self._nap(0.25)
            return
        if not self._over and len(self._ready) < (1 if self.sounding else START):
            block = source.read()
            if self._source is not source:
                return  # пока ждали, выпуск сменили
            if block:
                self._ready.append(block)
            elif block is None and source.dry and not (self.sounding and self._ready):
                self._run_dry(source)
                return
            elif block is None and self.sounding and self._clock() - self._fed > HUNGRY_S:
                self.log(f"📻 звук не поспевает: {self._line()}")
                self._silence(finish=True)
                self._hungry += 1
                if self._hungry == 1 and self.show.kind not in _WHOLE_AT_ONCE and not self.lost():
                    self.tell(random.choice(PHRASES["gathers"]))
                return
            self._over = block == b""
            if not self.sounding and len(self._ready) < START and not self._over:
                return
        if not self._ready:
            if self._over:
                self._ended(source)
            return
        if not self.sounding:
            self.log(f"📻 играю: {self._line()}")
            kind = _NOTED.get(self.show.kind)
            self.began(f"{kind} «{self.show.title}»" if kind else self.show.title.lower())
            self._sound()
        block, self._fed = self._ready.popleft(), self._clock()
        try:
            self._out.stdin.write(block[HEAD:])
        except (OSError, ValueError):  # велели молчать: этот кусок прозвучит, когда можно будет
            self._ready.appendleft(block)
            self._silence()
            return
        with self._lock:
            if self._source is source:  # пока кусок звучал, могли включить другое
                self._mark(source, block)
        self._provide(source)

    def _gathers(self, source: Stream) -> bool:
        """Связь медленнее звука: копить, а не играть по секунде. 30.12 подкаст шёл по капле две минуты."""
        if self.sounding or not self._hungry or self.show.kind in _WHOLE_AT_ONCE or source.whole or source.dry \
                or source.trouble:
            return False
        enough = min(GATHER_MOST, GATHER_S * 2 ** (self._hungry - 1) * self._tempo())
        return source.loaded - self._at < enough

    # ---------------------------------------------------------------- впрок

    def _provide(self, source: Stream) -> None:
        """Этот выпуск скачан целиком — качать следующие, пока есть память: проехали посёлок, а слушать хватит до
        другого."""
        if self.show.kind not in (PODCAST, BOOK) or self._clock() - self._provided < PROVIDE_S or not source.whole:
            return
        self._provided, places = self._clock(), self._book["places"]
        keys = [item.key for item in self._items]
        if self.item.key not in keys:
            self._learn()
            return
        after = self._items[keys.index(self.item.key) + 1:][:FOLLOWING]
        self._larder.provide((item.url, places.get(item.key, {}).get("at", 0)) for item in after)

    def _learn(self) -> None:
        """Продолжили начатое, и что за ним, неизвестно: узнать, пока есть связь."""
        if self._clock() < self._learn_at:
            return
        self._learn_at, show = self._clock() + LEARN_S, self.show

        def ask() -> None:
            try:
                items = self._feeds.whole(show)
            except Offline as exc:
                self.log(f"📻 что дальше, пока не знаю: {exc}")
                return
            with self._lock:
                if self.show is show:
                    self._items = items

        threading.Thread(target=ask, daemon=True).start()

    def _run_dry(self, source: Stream) -> None:
        """Скачанное кончилось, а сервер молчит: предупредить и ждать. Интернет есть, а запись и не начиналась — включить
        другую."""
        self._silence(finish=True)
        online = self._online()
        with self._lock:
            if self._source is not source or not self.playing:
                return
            self._save()
            another = online and not self._played and not self._at and len(self._others) > 1 and self._swaps < SWAPS
            if another:
                show, item, turns, self._swaps = self.show, self.item, self._turns, self._swaps + 1
                self.playing, self._since = False, self._clock()
                self._drop()
            else:
                self._wait_for_net(source.loaded)
        if another:
            self._feeds.silent(item.url)
            self.tell("Сервер с этой записью молчит, ищу другую.")
            threading.Thread(target=self._instead_of_lost, args=(show, item, turns, False), daemon=True).start()
            return
        self.tell(random.choice(PHRASES["server_mute" if online else "ran_dry" if self._played else "air_lost"]))

    def _wait_for_net(self, loaded: int = 0) -> None:
        self.playing, self.waiting, self._loaded = True, True, loaded
        self._since = self._checked = self._clock()

    def tells_of_net(self) -> bool:
        """Что интернет вернулся, скажет — или только что сказала — сама передача."""
        return self.waiting or self._clock() - self._told_of_net < 180.0

    def _await_net(self) -> None:
        """Ждать интернета. Вернулся — продолжить с того же места и сказать об этом."""
        self._nap(1.0)
        source, now = self._source, self._clock()
        if source is not None:
            back = source.whole or source.loaded - self._loaded >= ENOUGH
        else:
            back = now - self._checked >= CHECK_S and self._online()
            self._checked = now if now - self._checked >= CHECK_S else self._checked
        with self._lock:
            if not self.waiting or self._source is not source:
                return
            if back:
                self.waiting, self._held = False, True
            elif now - self._since > (WAIT_NIGHT_S if _night() else WAIT_S):
                self.playing = self.waiting = False
                self._since = now
                self._drop()
                self._larder.clear()
        if back:
            self._told_of_net = now
            self.log(f"📻 интернет вернулся через {now - self._since:.0f} с")
            self.tell(random.choice(PHRASES["goes_on"]))

    def _mark(self, source: Stream, block: bytes) -> None:
        """Кусок прозвучал: запомнить место и темп."""
        self._heard.append(block)
        if self.tap is not None:
            self.tap.append(block[HEAD:])
        self._at = source.place(block)
        self._first = self._first if self._played else self._at  # обложка в начале файла — не звук
        self._played += 1
        if self._played > 50:
            self._pace = 10 * (self._at - self._first) / (self._played - 1)
        if self._clock() - self._saved > SAVE_S:
            self._save()

    def _sound(self) -> None:
        if self.mic:
            self.mic.media = True
        # снятый посреди куска, aplay жалуется — в журнале это не новость
        self._out = subprocess.Popen(self._command, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        pipe_size(self._out.stdin, 2 * SOUND)  # чем короче труба, тем точнее место

    def _silence(self, finish: bool = False) -> None:
        """Снять звук и открыть микрофон. ``finish`` — дать доиграть, иначе последние куски прозвучат ещё раз."""
        out, self._out = self._out, None
        if out is None:
            return
        if not finish:
            self._ready.extendleft(reversed(self._heard))
            self._played -= len(self._heard)
            out.terminate()
        self._heard.clear()
        try:
            out.stdin.close()
        except OSError:
            pass
        try:
            out.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            self.log("📻 ⚠ aplay не вышел за 2 с — снимаю")
            _put_down(out)
        if not finish:
            with self._lock:
                self._save()
        if self.mic:
            self._nap(0.3)  # хвост эха комнаты
            self.mic.flush()
            self.mic.media = False

    def _drop(self) -> None:
        """Закрыть поток: выпуск сменили или пауза затянулась."""
        source, self._source = self._source, None
        if source is not None:
            source.close()
        self._ready.clear()
        self._heard.clear()

    def _ended(self, source: Stream) -> None:
        """Выпуск кончился: за ним — следующий. Не вышло — сказать почему."""
        self._silence(finish=True)
        show, item = self.show, self.item
        with self._lock:
            if self._source is not source:
                return
            turns = self._turns
            if source.trouble:
                self._save()
            else:
                self.log(f"📻 доиграно: {self._line()}")
                if show.kind != SONG:
                    self._book["places"][item.key] = {"done": True}
                    self._write()
            self._drop()
            if source.trouble or show.kind in (TALE, SONG):  # после сказки — тишина: могли и уснуть
                self.playing, self._since = False, self._clock()
        if source.trouble:
            said = self._troubled(show, item, source.trouble, turns)
            if said:
                self.tell(said)
        elif self.playing:
            self._go_next(show, item)

    def _troubled(self, show: Show, item: Item, trouble: str, turns: int) -> str:
        """Почему тихо. Молчит сама станция — включить следующую из найденных на ту же просьбу, а нет таких — поискать;
        тогда пусто: и это, и что нашлось, скажет сама."""
        if trouble == "gone":
            self.tell(_LOST[show.kind])
            threading.Thread(target=self._instead_of_lost, args=(show, item, turns), daemon=True).start()
            return ""
        if trouble == "offline" and not self._online():
            with self._lock:
                if turns == self._turns:
                    self._wait_for_net()
            return random.choice(PHRASES["air_lost"])
        if show.kind != RADIO:
            return "Этот звук я играть не умею."
        if self._played > LASTED:
            return "Радио замолчало."
        if self._finder:
            self._finder.forget(show.link)
        self._others = [found for found in self._others if found[0].link != show.link]
        self.log(f"📻 станция молчит ({trouble}): {quoted(show.title)}, осталось {len(self._others)}")
        if not self._others and self._finder and self._beyond:
            self.tell("Эта станция молчит, ищу другую.")
            threading.Thread(target=self._replace, args=(turns,), daemon=True).start()
            return ""
        return "Эта станция молчит. " + (
            self._open(*self._others[0]) if self._others else "Назови другую, и я её поищу.")

    def _replace(self, turns: int) -> None:
        """Найти замену замолчавшей станции. Пока искали, включили другое или велели молчать — не мешать."""
        found = self._further()
        if turns != self._turns:
            return
        self._others = found
        self.tell(self._open(*found[0]) if found else "Другой не нашлось. Назови какую-нибудь, и я её поищу.")

    def _instead_of_lost(self, show: Show, item: Item, turns: int, gone: bool = True) -> None:
        """Записи на сервере больше нет (``gone``): включить следующую в этой передаче, а пропали и они или молчит сам
        сервер — другую передачу на ту же просьбу. 30.12 на «включи подкаст китайский» первым нашёлся тот, чьи записи
        удалили годы назад, и колонка сказала «интернет пропал». Пока искали, включили другое или велели молчать — не
        мешать."""
        found, net = None, True
        if gone:
            self._forget(item)
        for other, one in itertools.chain([(show, None)] if gone else [], self._instead_of(show, item)):
            try:
                alive = self._alive([one] if one else self._after(other, item) if other is show
                                    else self._feeds.first([other])[1])
            except Offline as exc:
                self.log(f"📻 {quoted(other.title)}: {exc}")
                net = False
                continue
            net = True
            if alive:
                found = other, alive
                break
            if other.kind == PODCAST:
                self._empty.add(other.link)
        if turns != self._turns:
            return
        if found:
            self.tell(self._open(*found))
        elif not gone:  # другие молчат тоже: ждать эту
            self._swaps = SWAPS
            self._begin(show, item, 0)
        elif net:
            self.tell("Другой не нашлось. Назови какую-нибудь, и я её поищу.")
        elif self._wanted:
            self.tell(self._later(self._wanted))

    def _instead_of(self, show: Show, item: Item) -> list:
        """Что ещё есть на ту же просьбу. Подкасты — по смыслу: у пропавшего «Китайские» соседом по каталогу был
        «Великий китайский диджитал», а просили-то уроки."""
        others = [(other, one) for other, one in self._others
                  if (other.link, one and one.key) not in ((show.link, None), (show.link, item.key))]
        if show.kind == PODCAST and self._about and self._judge:
            try:
                meant = self._find(PODCAST, self._about, True)
            except Offline as exc:
                self.log(f"📻 {quoted(self._about)}: {exc}")
                meant = []
            links = {other.link for other, _ in meant}
            others = [*meant, *(row for row in others if row[0].link not in links)]
            self._others = others or self._others
        return others[:INSTEAD]

    def _after(self, show: Show, item: Item) -> list:
        """Что в этой передаче после этой записи."""
        items = self._items or self._feeds.first([show])[1]
        return items[1 + next((at for at, one in enumerate(items) if one.key == item.key), -1):]

    def _alive(self, items) -> Optional[Item]:
        """Первая ещё не слышанная запись, которая на сервере есть."""
        fresh = (one for one in items if not self._book["places"].get(one.key, {}).get("done")
                 and not self._feeds.mute(one.url))
        for one in itertools.islice(fresh, TRY):
            try:
                self._catalogue.fetch(one.url).close()
                return one
            except Gone as exc:
                self.log(f"📻 и этой записи нет: {exc}")
                self._forget(one)
        return None

    def _forget(self, item: Item) -> None:
        """Этой записи больше нет: считать дослушанной, чтобы не включить её снова."""
        with self._lock:
            self._book["places"][item.key] = {"done": True}

    def _go_next(self, show: Show, item: Item) -> None:
        order = Order("next")
        self._wanted = order
        try:
            said = self._step(1)
        except Offline as exc:
            self.log(f"📻 следующий выпуск: {exc}")
            self.playing, self._since = False, self._clock()
            said = self._later(order)
            if said:
                self.tell(said)
            return
        if self.item == item:  # следующего нет
            self.playing, self._since = False, self._clock()
        elif show.kind == PODCAST:
            self.tell(random.choice(PHRASES["next_part"]) if self.lost() else f"Дальше — {said}")


def _night() -> bool:
    return not NIGHT[1] <= time.localtime().tm_hour < NIGHT[0]


def _put_down(out: subprocess.Popen) -> None:
    """Снять ``aplay`` мягко: после SIGKILL общий микшер ломается, и следующий ``aplay`` висит (``station_host.stop_player``)."""
    out.terminate()
    try:
        out.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        out.kill()


def spoken(title: str) -> str:
    """Название, как его говорят: без пометок в скобках и после черты; «Сказка "Имя"» — это имя."""
    line = title.split(" | ")[0].split(" (")[0].replace("#", "номер ").strip()
    for left, right in ("«»", '""', "“”"):
        first, last = line.find(left), line.rfind(right)
        whole = not line[last + 1:].strip(" .!?") and line[:first].strip().lower() in ("", "сказка", "аудиосказка")
        if 0 <= first < last and whole:
            line = line[first + 1:last]
    if len(line) > 60:  # название с пояснением: хватит первой фразы
        line = re.split(r"(?<=[.?!…])\s", line, maxsplit=1)[0]
    return line[:100].strip(" .,-–—«»\"") or title[:60]


def open_player(base: Path, log: Callable[[str], None], command: list,
                search: Optional[Callable[[str], list]] = None) -> Optional[Player]:
    """Проигрыватель колонки. ``search`` — поиск в интернете: по нему находятся станции, которых нет в каталогах.
    ``None`` — в установке нет его программы (выпуск постарше)."""
    program = base / PROGRAM
    if not program.exists():
        return None
    if not os.access(program, os.X_OK):
        program.chmod(0o755)  # обновление кладёт файлы без права запуска
    think = station_deepseek.asker(station_radio.ASK, timeout=15, temperature=0, max_tokens=200)
    judge = station_deepseek.asker(media.ABOUT, timeout=8, temperature=0, max_tokens=120)
    hint = station_deepseek.asker(media.TERMS, timeout=6, temperature=0, max_tokens=80)
    return Player(base, log, command, station_radio.Finder(
        base / "radio_found.json", log, think, search, lambda link: Stream(str(program), link, 0, True, log)), judge, hint)


# ------------------------------------------------------------------ тул модели

PLAY_TOOL = "play"
#: Что тул умеет, кроме «включить», и что ему для этого передать.
_DEEDS = {
    "start": "turn something on: `kind` and `what`", "pause": "", "resume": "go on from the same place",
    "stop": "", "next": "the next episode, chapter or station", "previous": "",
    "other": "another show on the same subject", "back": "rewind by `seconds`", "ahead": "skip `seconds` forward",
    "again": "from the beginning", "now": "tell what is playing and how much is left",
    "stock": "tell for how many minutes it is loaded ahead", "sleep": "fall silent in `seconds`",
    "suggest": "name three to choose from and ask which one: `kind` and `what`, a subject, a mood or for whom, empty — "
               "anything good",
}
PLAYER_FACTS = (
    f"- You play podcasts, internet radio, audiobooks, children's tales and songs from the internet: the `{PLAY_TOOL}` "
    "tool; never say you cannot. Any station of the world: the tool finds it by name, country, language or genre and "
    "sets the stream up itself. One song by its title is `song`, and it is half a minute of it: no more is free. Music "
    "without a title — a genre, an artist, a mood — is radio. To fall asleep there is `noise`, made by the speaker "
    "itself, endless: rain, sea, fire, a stream, crickets, wind, a fan, white noise, a hen house with all the farm, "
    "a forest with birds, a swamp with frogs. Your name makes it wait: you "
    "answer, and it goes on by itself. A podcast or a book is loaded ahead while there is the internet, some 25 minutes "
    "and the next episodes, so on the road it goes on without it, paused or not; no separate download is needed. "
    "Over a thousand Russian podcasts and three hundred stations of the world you know by meaning, without the internet: "
    "when the person does not know what there is, asks to find, pick or advise («посоветуй», «что послушать», «что-нибудь "
    "в дорогу»), use `suggest`, never a list of your own.\n")


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "Plays from the internet: a podcast, a radio station, an audiobook (Russian classics), a fairy tale for "
        "children, half a minute of a song by its title, noise to sleep to. Call it whenever the person wants "
        "something to listen to, however they put it («включи что-нибудь про космос», «поставь музыку для работы», "
        "«ребёнку бы сказку», «включи песню про коня», «под шум дождя бы уснуть»), or wants something of what is "
        "playing, and say nothing yourself: the speaker does it and answers. Never call it for a song the person wants "
        "you to sing, or for a story you are asked to tell yourself.")
    deeds = "; ".join(f"`{do}` — {meaning}" for do, meaning in _DEEDS.items() if meaning)
    return PLAY_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": list(_DEEDS), "description": deeds},
        "kind": {"type": "string", "enum": list(_KINDS), "description": "for `start` and `suggest`"},
        "what": {"type": "string", "description": (
            "for `start`: the name the person said, in Russian, or the subject in one or two words («космос», "
            "«нейросети»); for the radio — a station, a genre («джаз», «спокойная»), a country or a language "
            "(«Японии», «на испанском»); for a song — its artist and title as a shop spells them, whether it was "
            "misheard («коффин дернс» — «Coffin Dance») or only described («про коня» — «Любэ Конь»); for noise — "
            f"{', '.join(noise.title for noise in station_noise.NOISES)}; empty — whatever was on last")},
        "about": {"type": "boolean", "description": "`what` is a subject, not a name"},
        "seconds": {"type": "integer", "description": "for `back`, `ahead`, `sleep`"}}}, "action.local", "say"


def install_tool(stand, player: Player, heard: Callable[[], str] = str) -> None:
    """Обработчик тула: отвечает человеку сама колонка (``say``), а не модель. ``heard`` — что он сейчас сказал."""

    def play(args: dict) -> tuple:
        do, kind = str(args.get("do") or ""), str(args.get("kind") or "")
        if do not in _DEEDS or kind not in ("", *_KINDS):
            return False, {"status": "rejected", "detail": f"проигрыватель не умеет «{do} {kind}»"}
        try:
            seconds = int(args.get("seconds") or 30)
        except (TypeError, ValueError):
            return False, {"status": "rejected", "detail": "seconds — целое число"}
        order = Order(do, kind, str(args.get("what") or "").strip(), bool(args.get("about")), max(1, seconds),
                      said=heard() if kind == SONG else "")
        return True, {"status": "done", "say": player.answer(order)}

    setattr(stand.tools, f"_t_{PLAY_TOOL}", play)
