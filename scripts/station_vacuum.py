"""Пылесос дома: просьба словами или от модели → что он сделал → что ответить человеку (ADR-0148).

Слова разбирает :mod:`station_vacuum_ask`, разговор по домашней сети — :mod:`station_miio`, ключ и план дома добывает
:mod:`station_xiaomi`, места на плане — :mod:`station_places`, страница «Пылесос» — :mod:`station_vacuum_page`.

Уборку колонка начинает, только переспросив: на полу бывают провода и носки. Остановить, вернуть на базу, позвать и
отправить на место — сразу."""

from __future__ import annotations

import json
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_keep import keep_json
from station_miio import Device, MiioError, find
from station_offline import PHRASES
from station_places import Place, Places
from station_vacuum_ask import Order, answered, asked, asked_there
from station_words import plural, quoted, words_of
from station_xiaomi import Found


class Plan(NamedTuple):
    """Где у модели что лежит: пары MIoT, свойства — ``(siid, piid)``, действия — ``(siid, aiid)``."""

    charge: tuple
    state: tuple
    #: Берёт ли он ток с базы.
    dock: tuple
    fault: tuple
    power: tuple
    brush: tuple
    side: tuple
    filter: tuple
    start: tuple
    stop: tuple
    home: tuple
    locate: tuple
    #: Уборка места: действие, номера его просьб «как убирать» и «где».
    part: tuple
    #: «Выложи карту в облако»: действие; номер просьбы — 2.
    chart: tuple
    #: Доделана ли уборка: 0 — ещё нет. Есть не у всех.
    whole: tuple = ()


_1C = Plan(charge=(2, 1), state=(3, 2), dock=(2, 2), fault=(3, 1), power=(18, 6), brush=(26, 2), side=(28, 2),
           filter=(27, 1), start=(3, 1), stop=(3, 2), home=(2, 1), locate=(17, 1), part=((18, 1), 1, 21),
           chart=(23, 1), whole=(18, 18))
_F9 = Plan(charge=(3, 1), state=(2, 1), dock=(3, 2), fault=(2, 2), power=(4, 4), brush=(9, 2), side=(10, 2),
           filter=(11, 1), start=(4, 1), stop=(4, 2), home=(3, 1), locate=(7, 1), part=((4, 1), 1, 10),
           chart=(6, 1))
#: Модель → где у неё что. Числа — из https://home.miot-spec.com и python-miio. ``…1808`` — это STYTJ01ZHM, Mi Robot
#: Vacuum-Mop 1C: ``mc`` — китайский, остальные — для других стран (на наклейке SKV4093GL он ``mb``).
PLANS = {f"dreame.vacuum.{model}": plan for plan, models in (
    (_1C, ("mc1808", "mb1808", "ma1808", "md1808")),
    (_F9, ("p2008", "p2009", "p2028", "p2041o", "p2150a", "p2150o")),
) for model in models}
#: Чем он занят. ``HALTED`` — тоже пауза: у ``mc1808`` её зовут так же, а остальные встают в неё с жалобой.
CLEANS, IDLE, PAUSED, HALTED, RETURNS, CHARGES, MOPS = range(1, 8)
#: ``dock``: берёт ток — значит, на базе. Наевшийся доверху ``mb1808`` про себя говорит ``IDLE``, а здесь — 4.
DOCKED = (1, 4)
#: На что жалуется: коды одни у всей семьи. Чего здесь нет — назовём номером.
_FAULTS = {1: "его подняли или он повис", 2: "под ним обрыв", 3: "заклинило бампер", 5: "заклинило бампер",
           6: "его подняли или он повис", 7: "он не видит пол под собой", 8: "нет контейнера для пыли",
           9: "нет бака для воды", 10: "кончилась вода", 11: "контейнер для пыли полон", 12: "застряла главная щётка",
           13: "застряла боковая щётка", 14: "барахлит вентилятор", 15: "застряло левое колесо",
           16: "застряло правое колесо", 17: "он застрял и не может повернуть", 18: "он застрял и не может проехать",
           19: "он не нашёл базу", 20: "села батарея", 21: "он не может зарядиться", 24: "ему закрыли камеру",
           25: "сломалась камера", 28: "сбился гироскоп"}
#: Столько секунд после разговора о пылесосе «хватит» и «на базу» — о нём, и столько ждём «да» на «запустить?».
NEAR_S, OFFER_S = 120.0, 60.0
#: Меньше этого уборку не начинать: на полпути встанет.
LOW = 15
#: Как часто смотреть, как идёт уборка, сколько раз подряд он может промолчать и дольше чего не убирают.
WATCH_S, SILENT_MOST, WATCH_MOST_S = 30.0, 20, 4 * 3600.0
#: Уборка комнат и уборка квадрата — «как убирать» для :attr:`Plan.part`.
ROOMS, SQUARES = 18, 19
#: «Подъедь» у него нет. Просим убрать такой квадрат, мм, и останавливаем, едва он соберётся назад. Смотреть за ним —
#: чаще: за тридцать секунд он уедет. Не съехал с базы за столько взглядов — не поедет.
SPOT, ARRIVE_S, ARRIVE_MOST_S, STARTS_IN = 400, 2.0, 300.0, 20
#: За столько взглядов он должен съехать с базы. А вернулся с зарядкой меньше этой — подзарядиться: доделает.
LEAVES_IN, HUNGRY = 4, 30
#: Столько ждёт тул модели: он держит всю колонку, а искать пылесос по сети — секунды.
PATIENCE_S = 1.5
#: Не ответил странице — столько секунд не искать его снова. 30.12 колонка ехала в машине, а страница была открыта, и
#: домашний пылесос искали каждые пять секунд, по пять секунд — на связи, которой и так еле хватало.
SILENT_S = 120.0
_POWERS = ("тихо", "как обычно", "сильнее обычного", "в полную силу")
#: Сменить пора, когда осталось меньше, процентов.
_WORN = 10
_JOIN = "Пылесос я ещё не знаю. Открой мою страницу настроек, раздел «Пылесос»: там нужно один раз войти в Xiaomi."


class Vacuum:
    """Один пылесос. Кто он и его ключ — в ``vacuum.json``: ни перезапуск колонки, ни её обновление их не теряют.
    С пылесосом говорит один поток за раз (``_lock``)."""

    def __init__(self, base: Path, log: Callable[[str], None], own_ip: Callable[[], str], *, device=Device, search=find,
                 clock=time.monotonic, pause=time.sleep) -> None:
        self.log = log
        #: Сказать человеку то, что выяснилось уже после ответа. Динамик подставляет свою очередь.
        self.tell: Callable[[str], object] = log
        self._own_ip, self._device, self._search, self._clock, self._pause = own_ip, device, search, clock, pause
        self._path, self._book = base / "vacuum.json", {}
        self._lock, self._hand = threading.RLock(), ThreadPoolExecutor(1)
        self._until, self._offered, self._moving, self._asks, self._watch = 0.0, 0.0, False, False, 0
        #: С какого часа странице снова можно искать его; чем он не ответил в прошлый раз — об этом в журнале раз.
        self._look_from, self._trouble = 0.0, ""
        self.places, self._target = Places(base / "vacuum_map.json"), None
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
            self._book = book if isinstance(book, dict) and book.get("model") in PLANS else {}
        except (OSError, ValueError):
            pass

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str, aside: bool = False) -> Optional[Order]:
        """Фраза человека → просьба или ``None``: решит модель. ``aside`` — играет передача: «хватит» и «продолжай» — о
        ней."""
        offered, self._offered = self._clock() < self._offered, 0.0
        near = not aside and self._clock() < self._until
        place, rest = self.places.heard(text) if self.known() else (None, text)
        there = asked_there(rest, near) if place else None
        plain = there._replace(what=place.name) if there else asked(text)
        order = plain or (asked(text, True) if near else None)
        if order and order.do == "stop" and not plain and not self._moving:
            order = None  # он стоит, и «хватит» сказано не ему
        if order is None and offered and answered(text) is not None:
            order = Order("go" if answered(text) else "leave")
        if order and order.guess and not self.known():
            order = None
        self._until = self._clock() + NEAR_S if order else 0.0
        return order

    def can(self, deed: str, _whole: str) -> bool:
        """Исполнит ли он такую просьбу, когда придёт её час. Разговора она не продолжает."""
        if not self.known():
            return False
        place, rest = self.places.heard(deed)
        order = asked_there(rest) if place else asked(deed)
        return bool(order) and order.do in ("start", "goto", "home", "stop", "power")

    def now(self, order: Order) -> str:
        """Выполнить, не спрашивая «запускать?»: нажали кнопку или договорились заранее. Сел или застрял — скажет."""
        said = self.do(order)
        return self.do(Order("go")) if order.do == "start" and self.asking() else said

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло. Ждёт пылесос — звать не из цикла событий."""
        try:
            with self._lock:
                said = getattr(self, f"_{order.do}")(order.what) if self.known() else _JOIN
        except Exception as exc:  # noqa: BLE001 — человек ждёт ответа, чем бы пылесос ни удивил
            self.log(f"🧹 {order.do}: {type(exc).__name__}: {exc}")
            kind = exc.kind if isinstance(exc, MiioError) else "error"
            said = random.choice(PHRASES["vacuum_lost"]) if kind == "offline" else (
                "Пылесос меня больше не узнаёт: ключ сменился. Подключи его заново на странице настроек."
                if kind == "token" else "Пылесос не послушался. Попробуй ещё раз.")
        self.log(f"🧹 {order.do}: {quoted(said)}")
        return said

    def answer(self, order: Order) -> str:
        """То же для тула модели: пылесос задумался — итог колонка скажет, когда он будет."""
        self._until = self._clock() + NEAR_S
        job = self._hand.submit(self.do, order)
        try:
            return job.result(PATIENCE_S)
        except TimeoutError:
            job.add_done_callback(lambda done: self.tell(done.result()))
            return "Ищу пылесос, сейчас скажу."

    def asking(self) -> bool:
        """Спросили ли только что, запустить ли: ответ человек скажет без имени. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    def known(self) -> bool:
        return bool(self._book)

    # ---------------------------------------------------------------- книга и связь

    def adopt(self, found: Found) -> None:
        """Запомнить пылесос: дальше облако не нужно. Модель незнакома или ключ не того вида — ``ValueError``."""
        if found.model not in PLANS:
            raise ValueError(f"модель {found.model or 'без имени'} я ещё не умею")
        device = self._device(found.host, found.token, found.device)
        if self._book.get("device") not in (None, device.device):
            self.places.forget()
        self._keep({"device": device.device, "host": found.host, "token": found.token, "model": found.model,
                    "name": found.name})
        self.log(f"🧹 пылесос подключён: {found.model}")

    def owner_of(self, token: str) -> Found:
        """Чей это ключ: спросить о себе каждое устройство Xiaomi в сети. Не ответило ни одно — :class:`MiioError`."""
        hails = self._search(self._own_ip())
        for hail in hails:
            try:
                about = self._device(hail.host, token, hail.device).call("miIO.info", [])
                return Found("Пылесос", str(about.get("model") or ""), token, hail.device, hail.host)
            except MiioError as exc:
                self.log(f"🧹 {hail.host} ключ не принял: {exc.kind}")
        raise MiioError("token" if hails else "offline", f"устройств в сети: {len(hails)}")

    def forget(self) -> None:
        self._watch += 1
        self._keep({})
        self.places.forget()
        self.log("🧹 пылесос забыт")

    def about(self) -> dict:
        """Кто подключён, без ключа: ``name``, ``model``, ``host``."""
        return {field: self._book.get(field, "") for field in ("name", "model", "host")} if self._book else {}

    def glance(self) -> str:
        """Как у него дела — странице колонки. Она спрашивает каждые несколько секунд, поэтому в журнал не пишем, а не
        ответил — пока и не ищем."""
        if self._clock() >= self._look_from:
            try:
                with self._lock:
                    return _told(self._seen(self._reach()))
            except (MiioError, OSError):
                self._look_from = self._clock() + SILENT_S
        return "Не отвечает: выключен или вне вайфая."

    def _keep(self, book: dict) -> None:
        keep_json(self._path, book, 0o600)  # в книге ключ
        self._book = book

    def _reach(self) -> Device:
        """Пылесос по прежнему адресу, а сменил его роутер — по номеру: откликаются все, но номер у каждого свой."""
        book = self._book
        if book["host"]:
            device = self._device(book["host"], book["token"], book["device"])
            try:
                device.hail()
                self._look_from, self._trouble = 0.0, ""
                return device
            except MiioError as exc:
                if str(exc) != self._trouble:
                    self.log(f"🧹 по прежнему адресу его нет: {exc}")
                self._trouble = str(exc)
        for hail in self._search(self._own_ip()):
            if hail.device == book["device"]:
                self._keep({**book, "host": hail.host})
                self.log(f"🧹 пылесос нашёлся: {hail.host}")
                return self._device(hail.host, book["token"], book["device"])
        raise MiioError("offline", "в домашней сети его нет")

    @property
    def _plan(self) -> Plan:
        return PLANS[self._book["model"]]

    def _seen(self, device: Device, *what: str) -> dict:
        """Свойства по именам из :class:`Plan`; без имён — как у него дела."""
        what = what or ("state", "charge", "fault", *(["whole"] if self._plan.whole else []))
        what += ("dock",) if "state" in what else ()
        seen = device.get({name: getattr(self._plan, name) for name in what})
        if seen.get("state") == IDLE and seen.get("dock") in DOCKED:
            seen["state"] = CHARGES
        return seen

    # ---------------------------------------------------------------- что умеет: слова → ответ

    def _start(self, what: str) -> str:
        """Спросить, запускать ли, — и только если есть смысл. ``what`` — где убрать; пусто — везде."""
        self._target = self._place(what)
        if not self._target and not everywhere(what):
            return self._strange()
        seen = self._seen(self._reach())
        charge = seen.get("charge", 100)
        if seen.get("state") in (CLEANS, MOPS):
            return "Пылесос уже убирает."
        if charge < LOW:
            return f"У пылесоса зарядки {_percent(charge)}, на уборку не хватит. Пусть сначала зарядится."
        self._offered, self._asks = self._clock() + OFFER_S, True
        if seen.get("fault"):
            return f"{_trouble(seen)} Уже поправил? Тогда скажи «да», и я его запущу."
        if self._target:
            return f"Пылесос уберёт только здесь: {self._target.name}. Запускать?"
        return random.choice(PHRASES["vacuum_ask"])

    def _go(self, _what: str) -> str:
        """«Да» на вопрос."""
        place, self._target = self._target, None
        self._sweep(self._reach(), place)
        self._watched(self._follow)
        return f"Поехал убирать: {place.name}." if place else random.choice(PHRASES["vacuum_start"])

    def _sweep(self, device: Device, place: Optional[Place], side: int = 0) -> None:
        """Запустить: весь дом, комнату или квадрат. ``side`` — только подъехать: квадрат такой стороны, вполсилы."""
        if not place:
            device.act(self._plan.start)
            return
        deed, how, where = self._plan.part
        power = 0 if side else self._seen(device, "power").get("power", 1)
        room = place.room and not side
        task = {"selects": [[place.room, 1, power, 1, 1]]} if room else {"areas": [[*place.square(side), 1, power, 1]]}
        device.act(deed, ((how, ROOMS if room else SQUARES), (where, json.dumps(task, separators=(",", ":")))))

    def _watched(self, watcher, *about) -> None:
        """Смотреть за ним в своём потоке. Попросили другое — прежний взгляд сам уйдёт."""
        self._moving, self._watch = True, self._watch + 1
        threading.Thread(target=watcher, args=(self._watch, *about), daemon=True).start()

    def _place(self, what) -> Optional[Place]:
        """Место по имени. Страница даёт и само место: в точку на плане ткнули, а имени у неё нет."""
        return what if isinstance(what, Place) else self.places.find(what)

    def _strange(self) -> str:
        """Такого места нет. Показать его — дело страницы."""
        known = self.places.told()
        if known:
            return f"Такого места я не знаю. Знаю: {known}. Новое покажи на плане: моя страница, раздел «Пылесос»."
        return "Отдельных мест я пока не знаю. Покажи их на плане дома: моя страница, раздел «Пылесос»."

    def _goto(self, what: str) -> str:
        """Подъехать и встать. Спрашивать незачем: по дороге он не убирает."""
        place = self._place(what)
        if not place:
            return self._strange() if what else "Куда? Скажи так: «пылесос, подъедь на кухню»."
        device = self._reach()
        seen = self._seen(device)
        if seen.get("state") in (CLEANS, MOPS):
            return "Пылесос сейчас убирает. Сначала останови его: «пылесос, стоп»."
        if seen.get("charge", 100) < LOW:
            return f"У пылесоса зарядки {_percent(seen['charge'])}, далеко не уедет. Пусть сначала зарядится."
        self._sweep(device, place, SPOT)
        self._watched(self._arrive, place)
        return f"Поехал: {place.name}. Скажу, когда доедет."

    def _leave(self, _what: str) -> str:
        self._target = None
        return "Хорошо, не запускаю."

    def _join(self, _what: str) -> str:
        return "Пылесос у меня уже подключён. Сменить его можно на странице настроек."

    def _resume(self, _what: str) -> str:
        """Продолжить начатое: на полу всё то же, спрашивать незачем."""
        seen = self._seen(self._reach())
        paused, self._target = seen.get("state") in (PAUSED, HALTED) and not seen.get("fault"), None
        return self._go("") if paused else self._start("")

    def _halt(self, device: Device, deed: tuple) -> None:
        device.act(deed)
        self._moving, self._watch = False, self._watch + 1

    def _stop(self, _what: str) -> str:
        device = self._reach()
        if self._seen(device, "state").get("state") not in (CLEANS, MOPS, RETURNS):
            return "Пылесос и так стоит."
        self._halt(device, self._plan.stop)
        return random.choice(PHRASES["vacuum_stop"])

    def _home(self, _what: str) -> str:
        device = self._reach()
        if self._seen(device, "state").get("state") == CHARGES:
            return "Пылесос уже на базе."
        self._halt(device, self._plan.home)
        return random.choice(PHRASES["vacuum_home"])

    def _find(self, _what: str) -> str:
        self._reach().act(self._plan.locate)
        return "Слушай, он сейчас подаст голос."

    def _where(self, _what: str) -> str:
        """Где он, колонка не знает — но на базе ли, скажет, а нет — попросит отозваться."""
        device = self._reach()
        seen = self._seen(device)
        if seen.get("state") == CHARGES:
            return _told(seen)
        device.act(self._plan.locate)
        return f"{_told(seen)} Слушай, сейчас он подаст голос."

    def _status(self, _what: str) -> str:
        return _told(self._seen(self._reach()))

    def _power(self, what: str) -> str:
        level = int(what) if what in ("0", "1", "2", "3") else 1
        self._reach().set(self._plan.power, level)
        return f"Пылесос теперь убирает {_POWERS[level]}."

    def _wear(self, _what: str) -> str:
        """Сколько осталось щёткам и фильтру."""
        seen = self._seen(self._reach(), "brush", "side", "filter")
        parts = [(name, seen[key]) for key, name in (("brush", "главная щётка"), ("side", "боковая щётка"),
                                                     ("filter", "фильтр")) if key in seen]
        if not parts:
            return "Про щётки и фильтр он не рассказывает."
        said = "Осталось: " + ", ".join(f"{name} — {_percent(left)}" for name, left in parts) + "."
        worn = [name for name, left in parts if left < _WORN]
        return said + (f" Пора менять: {' и '.join(worn)}." if worn else "")

    # ---------------------------------------------------------------- план дома

    def number(self) -> int:
        """Номер подключённого пылесоса: по нему облако хранит карту."""
        return self._book.get("device", 0)

    def chart(self) -> None:
        """Попросить пылесос выложить карту в облако: по домашней сети он её не отдаёт."""
        with self._lock:
            self._reach().act(self._plan.chart, ((2, '{"frame_type":"I"}'),))

    # ---------------------------------------------------------------- пока убирает

    def _arrive(self, watch: int, place: Place) -> None:
        """Остановить, когда доехал: крошечный квадрат он убирает за секунды и сразу собирается назад."""
        left, looks, until, line = False, 0, self._clock() + ARRIVE_MOST_S, ""
        while not line:
            self._pause(ARRIVE_S)
            if self._clock() > until:
                line = f"Пылесос так и не доехал: {place.name}."
                break
            try:
                with self._lock:
                    if watch != self._watch:  # попросили уже другое
                        return
                    device = self._reach()
                    seen = self._seen(device)
                    if left and seen.get("state") == RETURNS:
                        self._halt(device, self._plan.stop)
            except MiioError as exc:  # задумался — спросим ещё раз
                self.log(f"🧹 едет и не отвечает: {exc}")
                continue
            looks, left = looks + 1, left or seen.get("state") in (CLEANS, MOPS)
            line = _arrived(seen, left, looks, place.name)
        self._moving = False
        self.log(f"🧹 поездка кончилась: {quoted(line)}")
        self.tell(line)

    def _follow(self, watch: int) -> None:
        """Смотреть за уборкой, которую начали здесь, и сказать, чем она кончилась. Свой поток: убирают час."""
        silent, looks, left, hungry, until = 0, 0, False, False, self._clock() + WATCH_MOST_S
        while silent < SILENT_MOST and self._clock() < until:
            self._pause(WATCH_S)
            try:
                with self._lock:
                    if watch != self._watch:  # попросили уже другое
                        return
                    seen = self._seen(self._reach())
            except MiioError:
                silent += 1
                continue
            silent, looks, state = 0, looks + 1, seen.get("state")
            left = left or state in (CLEANS, MOPS)
            line = ""
            if state in (IDLE, PAUSED, HALTED) and seen.get("fault"):
                line = _trouble(seen)
            elif state == CHARGES and not left:
                line = "Пылесос не поехал, так и стоит на базе." if looks >= LEAVES_IN else ""
            elif state == CHARGES and seen.get("whole") != 0:
                line = "Пылесос закончил и вернулся на базу."
            elif state == CHARGES and not hungry:
                hungry = seen.get("charge", 100) <= HUNGRY
                line = "" if hungry else "Пылесос вернулся на базу, но убрал не всё."
                if hungry:
                    self.tell("Пылесос уехал подзарядиться, потом доделает.")
            if line:
                self._moving = False
                self.log(f"🧹 уборка кончилась: {quoted(line)}")
                self.tell(line)
                return
        self.log("🧹 больше за пылесосом не смотрю")


def everywhere(what: str) -> bool:
    """«Вся квартира», «весь пол» — это не место, а весь дом."""
    return all(re.fullmatch(r"вс[яею]\w*|весь|квартир\w*|дом\w*|пол\w*|везде|полностью|целиком|на|в|во|по", word)
               for word in words_of(what))


def _percent(value: int) -> str:
    return f"{value} {plural(value, 'процент', 'процента', 'процентов')}"


def _told(seen: dict) -> str:
    """Чем занят и сколько зарядки, словами."""
    state, charge = seen.get("state"), seen.get("charge")
    if state in (IDLE, PAUSED, HALTED) and seen.get("fault"):
        return _trouble(seen)
    if state == CHARGES and charge == 100:
        return "Пылесос на базе, заряжен полностью."
    doing = {CLEANS: "Пылесос убирает", MOPS: "Пылесос моет пол", PAUSED: "Пылесос на паузе",
             HALTED: "Пылесос на паузе", RETURNS: "Пылесос едет на базу", CHARGES: "Пылесос на базе, заряжается"
             }.get(state, "Пылесос стоит не на базе")
    return doing + (f", зарядки {_percent(charge)}." if charge is not None else ".")


def _arrived(seen: dict, left: bool, looks: int, name: str) -> str:
    """Чем кончилась поездка на место; пусто — ещё едет. ``left`` — с базы он уже съехал."""
    state = seen.get("state")
    if state in (IDLE, PAUSED, HALTED) and seen.get("fault"):
        return _trouble(seen)
    if not left:
        return "Пылесос не поехал, так и стоит на базе." if state == CHARGES and looks >= STARTS_IN else ""
    if state in (RETURNS, IDLE, PAUSED, HALTED):
        return f"Пылесос на месте: {name}."
    return "Пылесос доехал и уже вернулся на базу: остановить его я не успел." if state == CHARGES else ""


def _trouble(seen: dict) -> str:
    return f"Пылесос остановился: {_FAULTS.get(seen['fault'], 'ошибка номер ' + str(seen['fault']))}."


# ------------------------------------------------------------------ тул модели

VACUUM_TOOL = "vacuum"
_DEEDS = {"start": "", "goto": "", "stop": "", "resume": "", "home": "", "find": "", "where": "", "status": "",
          "wear": "", "power": "0 — quiet, 1 — usual, 2 — stronger, 3 — full power"}
VACUUM_FACTS = (
    f"- The robot vacuum cleaner at this home is yours to control: the `{VACUUM_TOOL}` tool; never say you cannot.\n")
#: Пылесоса нет. 28.12 модель на «начни уборку» отвечала «Запускаю общую уборку», и никто никуда не ехал.
NO_VACUUM_FACTS = (
    "- No robot vacuum is joined to you, so you cannot clean the floor: never say you start cleaning or send it "
    "anywhere. Asked for it, say it has to be joined once: your settings page, section «Пылесос».\n")


def deed(order: Order) -> dict:
    """Просьба — словами тула: модель должна знать, что код уже сделал. Уборка и отказ от неё — ответы на вопрос."""
    return {"do": {"go": "start", "leave": "start"}.get(order.do, order.do), "what": order.what}


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "The robot vacuum cleaner at this home. Call it whenever the person wants the floor cleaned or asks about "
        "the vacuum, however they put it («на полу крошки», «пол грязный, сделай что-нибудь», «чего он там "
        "застрял»), and say nothing yourself: the speaker does it and answers. `start` asks the person to confirm "
        "before it moves; the rest acts at once. `goto` — drive to a place and wait there, `home` — go and charge, "
        "`find` — make it give a sound, `where` — is it at the base, `status` — what it is doing and its charge, "
        "`wear` — what is left of the brushes and the filter. For one room or spot («на кухне», «под столом», «к "
        "дивану») pass its name in `what`: the speaker knows the places the person has shown it on the plan and says "
        "so if this one is new. It acts now; asked to do it later or on some days, call `alarm` with `deed` instead.")
    return VACUUM_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": list(_DEEDS)},
        "what": {"type": "string", "description": "For `start` and `goto`: the room or spot, in the person's own "
                 f"words; omit to clean everywhere. For `power`: {_DEEDS['power']}. Otherwise omit."}},
    }, "action.local", "say"


def install_tool(stand, vacuum: Vacuum) -> None:
    """Обработчик тула: отвечает человеку сама колонка (``say``), а не модель."""

    def tool(args: dict) -> tuple:
        do = str(args.get("do") or "")
        if do not in _DEEDS:
            return False, {"status": "rejected", "detail": f"пылесос не умеет «{do}»"}
        return True, {"status": "done", "say": vacuum.answer(Order(do, str(args.get("what") or "")))}

    setattr(stand.tools, f"_t_{VACUUM_TOOL}", tool)
