"""Машина у колонки: вопрос словами или от модели → показания → что ответить; а в дороге — сказать самой, если что не
так (ADR-0148).

Шифу 30.12: «чтобы Игорёк к нему коннектился и рассказывал мне всякие штуки, которые у меня с автомобилем», «в офлайне,
как штурман», «давать рекомендации по расходу» — и без карт.

Слова разбирает :mod:`station_car_ask`, Bluetooth — :mod:`station_car_link`, язык адаптера — :mod:`station_elm`, счёт
поездки — :mod:`station_trip`, передачи — :mod:`station_gears`, фразы — :mod:`station_car_told`. Интернет нужен, только чтобы расслышать вопрос: ответы
озвучены заранее. Колонка машину лишь читает.

У машины свой поток и свой цикл событий: Bluetooth отвечает секундами, а хост в это время слушает и говорит."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import station_car_sheet as sheet
import station_car_told as told
import station_rattle
import station_vin
from station_car_ask import Order, again, asked
from station_car_link import Air, Link, is_adapter
from station_clock import steady
from station_doctor import Doctor
from station_elm import CATALYST, CYLINDERS, LANGUAGE, SENSORS, CarError, Elm, Proof
from station_gears import Coach, Gears
from station_keep import keep_json
from station_trace import COLUMNS, Trace
from station_trip import (DIESEL, FAIR_KM, GOES_KMH, LONG_KM, REMEMBERED, RUNS_RPM, Guard, Trip, burning,
                          compared, usually)
from station_words import quoted, words_of

#: Столько после разговора о машине «а бензин?» — о ней. Дольше ответа не ждём: знакомство с адаптером — до полуминуты.
NEAR_S, MOST_S = 120.0, 80.0
#: Столько ждёт тул модели: ядро даёт ему пятнадцать секунд. Не успел — ответ колонка скажет сама.
PATIENCE_S = 12.0
#: Включили в розетку — столько ищем машину сами и так часто; дальше только по просьбе: дома искать некого. Приехали —
#: ждём, что поедем дальше, столько.
SEEK_S, AGAIN_S, WAIT_S = 15 * 60.0, 45.0, 4 * 3600.0
#: Не нашли машину раньше, чем столько секунд назад, и ищем сейчас — на вопрос отвечаем сразу, а ищем дальше молча.
MISSED_S = 180.0
#: Ниже этого напряжения двигатель, скорее всего, заглушён. Тогда, приехав, саму машину без просьбы не трогаем: вопрос
#: будит её блоки, и за ночь стоянки они посадят аккумулятор.
RUNS_V = 13.0
#: В дороге: как часто смотреть на приборы; на какой по счёту раз — температуру, а на какой — топливо и ошибки. Столько
#: раз подряд молчит или столько секунд стоит заглушённая — приехали.
TICK_S, WARM_EVERY, SLOW_EVERY, SILENT_MOST, STILL_S = 1.0, 10, 60, 8, 600.0
#: Разрыв короче этого поездку не кончает, с: тоннель, встряска адаптера.
GAP_S = 600.0
#: Это — чёрному ящику и диагносту, по столько за взгляд: спросить всё разом — секунды две, а скорость важнее. Датчики
#: кислорода — рядом, с ними и нагрузка: их сравнивают между собой.
ALSO, AT_ONCE = ("before_cat", "after_cat", "load", "short_trim", "long_trim", "throttle", "timing", "lambda", "intake",
                 "pressure", "short_trim_2", "long_trim_2", "oil", "outside", "mileage", "pedal", "opens", "fill",
                 "loop", "purge", "egr", "rail", "cat_heat"), 4
#: Самопроверки двигателя: на какой вопрос какие (пусто — все) — и раз во сколько взглядов спрашивать их без просьбы: в
#: начале дороги и раза три в час, двигатель проверяет себя и на ходу.
PROOFS, PROOFS_EVERY = {"doctor": (), "catalyst": CATALYST, "misfire": CYLINDERS}, 600
#: То, что отвечают немногие машины, в дороге спрашиваем по одному, раз в столько взглядов: важному это не мешает.
RARE_EVERY = 3
RARE = ("mix_1", "mix_volts", "torque", "asked", "gear", "fuel_press", "rail_vacuum", "rail_abs", "cat_heat_2", "cat_out",
        "egr_error", "throttle_rel", "throttle_b", "pedal_2", "pedal_rel", "injects", "ethanol", "hybrid", "torque_top")
#: Ошибки стирали недавно: столько самопроверок ещё не закончено — или столько километров с тех пор проехали. А после
#: ``WIPED_LONG_AGO``, км, незаконченное значит другое: одни только короткие поездки.
WIPED_TESTS, WIPED_KM, WIPED_LONG_AGO = 3, 100.0, 1000.0
#: Рядом с ошибкой, в которой машина ещё не уверена.
UNSURE = "Под вопросом: машина это ещё проверяет."
#: Сколько проверок помнить: сравнивать с прошлой.
EXAMS = 12


class Car:
    """Одна машина. Что о ней помнить — в ``car.json``: адрес адаптера, язык, объём двигателя, прошлый расход и ошибки,
    о которых уже сказано."""

    def __init__(self, base: Path, log: Callable[[str], None], *, link: Optional[Link] = None, clock=time.monotonic,
                 pause=asyncio.sleep) -> None:
        self.log, self._clock, self._pause = log, clock, pause
        #: Сказать самой, не дожидаясь вопроса; какие фразы озвучить заранее; озвучена ли уже такая; есть ли интернет.
        self.tell: Callable[[str], object] = log
        self.learn: Callable[[dict], object] = lambda phrases: None
        self.ready: Callable[[str], bool] = lambda line: True
        self.online: Callable[[], bool] = lambda: True
        #: Колонка спит: о беде сказать и ей, а здороваться и советовать незачем.
        self.resting: Callable[[], bool] = lambda: False
        #: Чёрный ящик: показания раз в секунду, а по просьбе — графики. Кому нести, скажет хост.
        self.trace = Trace(base, log)
        self._base, self._path = base, base / "car.json"
        self._faults = told.Faults(base / "assets" / "car" / "codes.txt")
        self._book: dict = {}
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
            self._book = book if isinstance(book, dict) else {}
        except (OSError, ValueError):
            pass
        self._link = link or Link(Air(), log)
        self._elm: Optional[Elm] = None
        self._loop, self._lock, self._door = None, asyncio.Lock(), threading.Lock()
        #: До какого часа «а бензин?» — о машине, а «два литра» — ответ о двигателе; ждёт ли колонка этого ответа.
        self._until = self._wonders = 0.0
        self._asks = False
        #: О чём спросили в прошлый раз: «попробуй ещё раз» — об этом; и слова последней фразы, о машине она или нет.
        self._last: Optional[Order] = None
        self._words: list = []
        self._free = self._greeted = self._parked = False
        self._seek_until, self._missed = clock() + SEEK_S, float("-inf")
        #: Показания: последние, какие были, — и какие из них спросили в этот взгляд.
        self._seen: dict = {}
        self._fresh: set = set()
        #: Самопроверки двигателя: (что, каким опытом) → :class:`station_elm.Proof`; помнит их и сама машина, и книжка.
        #: Замолчал на них адаптер — больше не спрашиваем: без них остальное работало.
        self._proofs = {(row[0], row[1]): Proof(*row) for row in self._book.get("proofs") or []}
        self._no_proofs = False
        self.trace.more = self._report
        self._gears = self._gearbox()
        self._begin()
        self._count_last_trip()

    # ---------------------------------------------------------------- просьба

    @property
    def base(self) -> Path:
        return self._base

    def known(self) -> bool:
        return bool(self._book.get("address"))

    @property
    def here(self) -> bool:
        """Колонка едет в этой машине: адаптер на связи — или был только что, посреди поездки."""
        return self._elm is not None or self._trip.km > 0 and self._clock() - self._ticked < GAP_S

    def doing(self) -> dict:
        """Что с машиной — модели, вместе с вопросом о ней: тул она зовёт через раз, а без него «я не подключён»."""
        about = any(word.startswith(CAR_WORDS) for word in self._words)
        facts = {name: value for name, value in self.facts().items() if value not in (None, "", [], {})}
        return {"joined": self.here, **facts} if about and self.known() else {}

    def owns(self, name: str) -> bool:
        """Подключилась машина, а не телефон: так его зовут — или это адрес адаптера."""
        address = name.removeprefix("dev_").replace("_", ":").replace("-", ":").upper()
        return is_adapter(name) or address in (self._book.get("address"), self._link.address)

    def asked(self, text: str) -> Optional[Order]:
        """Фраза человека → вопрос или ``None``: решит модель. В машине вопрос — и одно слово: «расход», «ошибки»
        (30.12 с ними она ходила к модели, в облако)."""
        order = asked(text, near=self._clock() < self._until or self.here, volumes=self._clock() < self._wonders)
        if order and (order.guess and not (self.here if order.do == "noise" else self.known())
                      or order.do == "hush" and not self._book.get("coach")):
            order = None  # «не подсказывай» — это и об игре в загадки, а «что это шумит» дома — не о машине
        if order is None and self._clock() < self._until and again(text):
            order = self._last
        self._until, self._last, self._words = self._clock() + NEAR_S if order else 0.0, order, words_of(text)
        return order

    def asking(self) -> bool:
        """Спросила ли сейчас сама — об объёме двигателя. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    def do(self, order: Order) -> list:
        """Ответить: строки, каждая — отдельной фразой. Ждёт машину — звать не из цикла событий."""
        job = self._work(self._answer(order))
        try:
            lines = job.result(MOST_S)
        except CarError as exc:
            self.log(f"🚗 {order.do}: {exc.kind}: {exc}")
            lines = [(told.TROUBLE[exc.kind],)] + (self._used_to() if order.do == "burn" else [])
            if order.do in ("catalyst", "misfire") and self._proofs:  # что двигатель намерил, известно и без него
                lines += [(told.USUALLY,)] + self._about_proofs(order.do)
        except TimeoutError:
            job.cancel()
            self.log(f"🚗 {order.do}: не дождался")
            lines = [(told.TROUBLE["adapter"],)]
        except Exception as exc:  # noqa: BLE001 — человек ждёт ответа, чем бы машина ни удивила
            self.log(f"🚗 {order.do}: {type(exc).__name__}: {exc}")
            lines = [(told.TROUBLE["radio"],)]
        said = self._said(lines) or [told.ONLINE_ONLY]
        self.log(f"🚗 {order.do}: {quoted(' '.join(said))}")
        return said

    def watch(self, seconds: float, enough: Callable[[], bool] = lambda: False) -> list:
        """Обороты и скорость так часто, как успевает адаптер: ``[(когда, об/мин, км/ч), …]`` по :func:`station_clock.steady`.
        Машина не отвечает — что успели. Звать не из цикла событий."""
        rows: list = []
        job = self._work(self._watch(rows, steady() + seconds, enough))
        try:
            job.result(seconds + 10.0)
        except Exception as exc:  # noqa: BLE001 — звук уже записан, и без показаний он тоже нужен
            job.cancel()
            self.log(f"🚗 обороты рядом со звуком: {type(exc).__name__}: {exc}")
        return rows

    async def _watch(self, rows: list, until: float, enough: Callable[[], bool]) -> None:
        async with self._lock:
            while self._elm is not None and steady() < until and not enough():
                asked, rpm = steady(), await self._elm.read("rpm")
                speed = await self._elm.read("speed")
                rows.append(((asked + steady()) / 2, rpm, speed))

    def start(self) -> None:
        """Искать машину и смотреть за ней: зовёт хост, когда поднялся."""
        self._voice()
        self._work(self._drive())

    def _voice(self) -> None:
        """Озвучить ответы заранее — у кого о машине уже спрашивали: в дороге интернета может и не быть."""
        if self._book:
            self.learn(told.phrases(self._faults, self._book.get("codes") or []))

    def _work(self, coroutine):
        with self._door:
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                threading.Thread(target=self._loop.run_forever, daemon=True, name="car").start()
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop)

    def _said(self, lines: list) -> list:
        """Что из этого можно сказать сейчас: без интернета — только озвученное заранее."""
        if all(self.ready(line[0]) for line in lines) or self.online():
            return [line[0] for line in lines]
        return [ready for ready in (next(filter(self.ready, line), None) for line in lines) if ready]

    # ---------------------------------------------------------------- ответ

    async def _answer(self, order: Order) -> list:
        if order.do in ("erase", "oil_lamp"):  # это известно и без машины
            return [(told.READ_ONLY if order.do == "erase" else told.OIL_LAMP,)]
        if order.do in ("coach", "hush"):
            return self._coaching(order.do == "coach")
        if order.do in ("enough", "charts"):  # записанное уже здесь, машина для этого не нужна
            return [(self.trace.stop() if order.do == "enough" else self.trace.send(),)]
        if order.do == "volume":  # назвали дома — тоже запомнить: до 31.12 «машину не слышу», и объём пропадал
            self._wonders = 0.0
            await self._engine(order.litres)
            return [(told.NOTED,)] + self._used_to()
        if order.do not in ("join", "leave", "forget") and self._elm is None and self._lock.locked() and (
                self._clock() - self._missed < MISSED_S):
            raise CarError("absent", "только что искали — и сейчас ищем")
        async with self._lock:
            if order.do in ("leave", "forget"):
                self._free = True
                await self._part()
                if order.do == "leave":
                    return [(told.FREE,)]
                self._proofs.clear()
                self._keep(address=None, language=None, make=None, told=None, channel=None, volume=None, averages=None,
                           signs=None, proofs=None, lamp_km=None, clear_km=None, gears=None, exams=None,
                           coach=None)  # другой адаптер — другая и машина
                self._gears = self._gearbox()
                return [(told.FORGOT,)]
            met, self._free = not self.known(), False
            try:
                if order.do == "join":
                    met = await self._rejoin()
                await self._reach()
            except CarError as exc:
                if met:  # адаптера ещё не видели, но он будет: ответы озвучить, пока есть сеть
                    self._keep(wanted=True)
                    self._voice()
                self._seek_until = max(self._seek_until, self._clock() + SEEK_S)  # спросили — видно, собираются ехать
                if exc.kind != "asleep" or order.do not in ("check", "join", "battery"):
                    raise
                self._seen = {"volts": await self._elm.volts(), "rpm": 0.0}
                return [(told.KNOWN,)] * met + [(told.TROUBLE["asleep"],)] + (
                    told.battery(self._seen) if self._seen["volts"] else [])
            lines = [(told.KNOWN,)] * met + await self._about(order)
            self._greeted = True  # уже поговорили: здороваться ни к чему
            return lines

    async def _about(self, order: Order) -> list:
        """Спросить у машины, что нужно для ответа, и сложить его."""
        do = "check" if order.do in ("join", "everything") else order.do
        if order.do == "everything":  # спросили о том, о чём спрашивают редко: ответит модель, по числам
            await self._read(*filter(self._elm.can, SENSORS))
        if do == "record":
            await self._read("speed", "rpm", "coolant", "volts")
            self._write_down()
            return [(self.trace.start(order.minutes),)]
        if do == "inspect":
            return await self._inspect()
        if do in ("check", "errors", *PROOFS):
            await self._read_errors()
        if do in PROOFS:
            await self._read_proofs(*PROOFS[do])
            return self._about_proofs(do)
        names = {"check": ("coolant", "fuel", "volts", "rpm"), "engine": ("coolant",), "battery": ("volts", "rpm"),
                 "burn": ("rpm", *self._fuel_from()), "trip": ("rpm",), "errors": ()}.get(do, (do,))
        seen = await self._read(*names)
        if do == "check":
            return told.check(seen, self._faults, self._signs())
        if do == "errors":
            return told.errors(seen["errors"], seen["maybe"], self._faults)
        if do in ("burn", "trip"):
            return (told.trip(self._trip.km, self._trip.seconds) if do == "trip" else []) + self._burnt(seen, order.now)
        return getattr(told, do)(seen)

    def _coaching(self, on: bool) -> list:
        """Подсказывать ли передачи. Просьбу помнит и в следующих поездках: сказать «хватит» просто."""
        self._keep(coach=on or None)
        self._gears.asked = on
        return [(told.COACH[self._gears.kind] if on else told.HUSH,)]

    def _gearbox(self) -> Gears:
        """Коробка, какой её помнит книжка."""
        gears = Gears(self._book.get("gears"))
        gears.asked = bool(self._book.get("coach"))
        return gears

    def _signs(self, codes: list = ()) -> list:
        """Подозрения: что видно по датчикам и по коробке."""
        return self._doctor.signs(codes) + ["slips"] * self._gears.slips()

    def _about_proofs(self, do: str) -> list:
        """Ответ, для которого двигатель проверял себя сам."""
        codes, proofs = self._codes(), list(self._proofs.values())
        if do == "misfire":
            return told.misfire(codes, proofs, self._faults)
        signs = self._signs(codes)
        if do == "catalyst":
            return told.catalyst(codes, proofs, [name for name in signs if name in ("worn", "copes")], self._faults)
        return told.doctor(self._seen, self._faults, signs, self._doctor.ready(), proofs)

    async def _inspect(self) -> list:
        """Полная проверка: спросить у машины всё, что она о себе знает. Вслух — коротко, подробности — листом."""
        elm = self._elm
        await self._call([(told.INSPECTING,)])
        await self._read_errors()
        await self._read_proofs()
        lasting, (blamed, frozen), waits, blocks = (await elm.lasting(), await elm.frozen(), await elm.unfinished(),
                                                    await elm.blocks())
        await self._read(*filter(elm.can, SENSORS), "volts")
        seen, codes, proofs, cleared = self._seen, self._codes(), list(self._proofs.values()), self._seen.get("clear_km") or 0
        strange, signs, tests = await elm.strange(), self._signs(codes), told.strains(proofs)
        self.log(f"🚗 полная проверка: блоки {blocks}, не стереть {lasting}, стоп-кадр {blamed or 'пуст'}, не закончено "
                 f"{waits}, непонятное {strange}")
        before, now = (self._book.get("exams") or [{}])[-1], sheet.summary(seen, tests, codes, time.time())
        self._keep(exams=[*(self._book.get("exams") or []), now][-EXAMS:])
        shifts = sheet.changes(before, now)
        wiped = 0 < cleared < WIPED_KM or len(waits) >= WIPED_TESTS and cleared < WIPED_LONG_AGO
        grade, verdict = told.verdict(seen["errors"], seen["maybe"], signs, tests, waits, self._faults, lasting, wiped)
        remarks = [(1, f"Стереть нельзя: {', '.join(lasting)}. Машина забудет об этом сама, когда убедится, что причины "
                       "больше нет.")] * bool(lasting) + [(1, told.WIPED)] * wiped
        remarks += [(1, " ".join(told.SIGNS[name])) for name in signs]
        if self._doctor.ready() and not signs:
            remarks.append((0, told.SENSORS_FINE))
        for name, words in (("lamp_km", "С лампой «чек» проехали"), ("clear_km", "С тех пор как ошибки стирали, проехали")):
            remarks += [(-1, f"{words} {seen[name]:.0f} км.")] if seen.get(name) else []
        state = "двигатель работает" if (seen.get("rpm") or 0) >= RUNS_RPM else "двигатель не работает"
        exam = sheet.Exam(
            "Проверка машины", " · ".join(filter(None, (sheet.day(now["at"]), self._book.get("make"), state))), verdict,
            max(grade, *(mark for mark, _ in remarks), 0),
            [(2, code, self._faults.find(code).what) for code in seen["errors"]]
            + [(1, code, f"{self._faults.find(code).what} {UNSURE}") for code in seen["maybe"]],
            remarks, tests, told.misses(proofs),
            {name: value for name, value in seen.items() if isinstance(value, (int, float))}, blamed, frozen,
            [told.WAITS[name] for name in waits],
            {told.BLOCKS.get(who, f"блок {who}"): name for who, name in blocks.items()}, strange, shifts)
        self._bring(exam, f"{exam.title}, {sheet.day(now['at'])}. {verdict}")
        worse = None if not shifts else shifts[0][0]
        lines = told.inspected(seen, self._faults, signs, self._doctor.ready(), proofs, wiped, lasting, worse)
        return lines + [(told.SHEET if self.trace.deliver("", []) else told.NO_SHEET,)]

    def _bring(self, exam: "sheet.Exam", words: str) -> None:
        """Нарисовать лист и отнести в Телеграм: в своём потоке, ответ вслух его не ждёт."""
        def bring() -> None:
            name = time.strftime("proverka_%Y-%m-%d_%H-%M", time.localtime())
            shots = sheet.drawn(exam, self._base, self.log)
            if shots:
                self.trace.deliver(words, [(f"{name}_{place}.png", shot) for place, shot in enumerate(shots, 1)])

        if self.trace.deliver("", []):
            threading.Thread(target=bring, daemon=True, name="exam").start()

    def _burnt(self, seen: dict, now: bool) -> list:
        average, before, why = self._trip.average, self._book.get("averages") or [], ""
        if average is None and (seen.get("rpm") or 0) > 0 and burning(seen, self._book.get("volume", 0.0)) is None:
            why = "diesel" if seen.get("fuel_kind") == DIESEL else "burn"
        if why == "burn":  # «скажи объём двигателя» — и ждёт ответа
            self._asks, self._wonders = True, self._clock() + NEAR_S
        usual = compared(average, before) if average else ""
        return told.burn(average, self._trip.habits(), usual, why, self._trip.lately if now else None, usually(before))

    def _used_to(self) -> list:
        """Каким расход был в прошлых поездках: это она скажет и без машины."""
        usual = usually(self._book.get("averages") or [])
        return [(told.USUALLY,), (told.litres(usual),)] if usual else []

    async def _engine(self, litres: float) -> None:
        """Объём двигателя узнали — посчитать и прошлые поездки: показания записаны."""
        self._keep(volume=litres)
        past = [] if self._book.get("diesel") else await asyncio.to_thread(self._past, litres)
        self._keep(averages=past[-REMEMBERED:] or self._book.get("averages"))

    def _past(self, litres: float) -> list:
        """Расход записанных поездок, старые — первыми. Нынешняя ещё идёт: её считает :class:`Trip`."""
        averages = []
        for looks in self.trace.past():
            trip, before = Trip(), None
            for when, seen in looks:
                trip.feed(min(when - (before or when), 5.0), seen, litres)
                before = when
            averages += [round(trip.average, 2)] if trip.average and trip.km >= LONG_KM else []
        return averages

    # ---------------------------------------------------------------- связь

    async def _reach(self, asked: bool = True) -> None:
        """Машина на связи и отвечает. Труба оборвалась, пока молчали, — открыть её ещё раз. ``asked`` — о ней спросил
        человек; сама колонка заглушённую машину не будит (:data:`RUNS_V`)."""
        for attempt in (1, 2):
            fresh = self._elm is None
            if fresh:
                try:
                    elm = await self._link.open(self._book.get("address") or "", bool(self._book.get("low_energy")),
                                                self._book.get("channel") or 1)
                except CarError as exc:
                    self._missed = self._clock() if exc.kind == "absent" else self._missed
                    raise
                self._elm, self._missed = elm, float("-inf")
                self._keep(address=self._link.address, low_energy=self._link.low_energy, channel=self._link.channel)
                await elm.open(self._book.get("language") or "")
            try:
                if self._parked and not asked and (await self._elm.volts() or RUNS_V) < RUNS_V:
                    raise CarError("asleep", "двигатель заглушён")
                await self._elm.wake()
                self._parked = False
                break
            except CarError as exc:
                if exc.kind != "asleep":
                    await self._part()
                    if not fresh and attempt == 1:
                        continue
                raise
        language = self._elm.protocol
        self._keep(language=language if LANGUAGE.fullmatch(language) else None)
        if "make" not in self._book:
            make, litres = station_vin.known(await self._elm.number())
            self._keep(maker=None, make=make, signs=None)  # и подозрения прежней версии: «плавают» было ложным
            if litres and not self._book.get("volume"):
                self.log(f"🚗 двигатель по номеру кузова: {litres} л")
                await self._engine(litres)
        if fresh:
            self._resume()
            await self._read("fuel_kind")
            self._keep(diesel=self._seen["fuel_kind"] == DIESEL or None)
            self._voice()

    async def _rejoin(self) -> bool:
        """«Подключись к машине» → новый ли это адаптер. Сперва — прежний; не отозвался — может быть, купили другой:
        ищем любой. Не нашли — помним прежний: забытого в дороге колонка больше не поищет."""
        await self._part()
        old = {name: self._book.get(name) for name in ("address", "low_energy", "channel")}
        if old["address"]:
            try:
                await self._reach()
                return False
            except CarError as exc:
                if self._elm is not None:  # он на месте, а молчит машина
                    raise
                self.log(f"🚗 прежний адаптер не отозвался: {exc}; ищу любой")
                self._keep(address=None, low_energy=None, channel=None)
        try:
            await self._reach()
        except CarError:
            if self._elm is None and old["address"]:
                self._keep(**old)
            raise
        return self._book.get("address") != old["address"]

    async def _part(self) -> None:
        """Отпустить адаптер: он говорит только с одним."""
        elm, self._elm = self._elm, None
        if elm:
            await elm.pipe.close()

    def _keep(self, **facts) -> None:
        """Запомнить; ``None`` — забыть."""
        book = {name: value for name, value in {**self._book, **facts}.items() if value is not None}
        if book != self._book:
            self._book = book
            try:
                keep_json(self._path, book, 0o600)
            except OSError as exc:
                self.log(f"🚗 не записал: {exc}")

    # ---------------------------------------------------------------- показания

    def _fuel_from(self) -> tuple:
        """Из чего считать расход: что машина говорит, то и спрашиваем."""
        if self._elm.can("burn"):
            return ("burn",)
        return ("air",) if self._elm.can("air") else ("pressure", "intake") if self._book.get("volume") else ()

    async def _read(self, *names: str) -> dict:
        """Показания сейчас, вместе с прежними; чего машина больше не говорит, того нет."""
        for name in names:
            value = await self._elm.read(name) if name in SENSORS else None
            if name == "volts" and not value:
                value = await self._elm.volts()
            self._seen[name] = value
        self._fresh.update(names)
        return self._seen

    def _write_down(self) -> None:
        """Показания — чёрному ящику, вместе с расходом: сказанным машиной или посчитанным."""
        self.trace.put({**self._seen, "burn": burning(self._seen, self._book.get("volume", 0.0))})

    async def _read_errors(self) -> list:
        """Ошибки — и те из них, о которых колонка ещё не говорила."""
        stored, maybe = await self._elm.errors()
        self._seen.update(errors=stored, maybe=maybe)
        before = self._book.get("told") or []
        new = [code for code in stored if code not in before]
        if stored != before:
            seen = list(dict.fromkeys([*stored, *(self._book.get("codes") or [])]))[:20]
            self._keep(told=stored, codes=seen)
            self._voice()
        return new

    async def _read_proofs(self, *only: int) -> None:
        """Самопроверки двигателя, все или только ``only``. В журнал — сырыми: по ним бригаде учиться."""
        if self._no_proofs:
            return
        self._no_proofs = True
        fresh = await self._elm.proofs(*only)
        self._no_proofs = False
        if fresh and not only:
            self.log("🚗 самопроверки: " + ", ".join(
                f"{proof.monitor:02X}/{proof.test:02X} {proof.value} ({proof.low}…{proof.high})" for proof in fresh))
            seen = await self._read("lamp_km", "clear_km")
            self._keep(lamp_km=seen["lamp_km"], clear_km=seen["clear_km"])
        self._proofs.update({(proof.monitor, proof.test): proof for proof in fresh})
        self._keep(proofs=[*map(list, self._proofs.values())] or None)

    def _codes(self) -> list:
        """Ошибки: нынешние, а не спрашивали ещё — из прошлой поездки."""
        return [*self._seen.get("errors", self._book.get("told") or []), *self._seen.get("maybe", [])]

    def _report(self) -> str:
        """К графикам — письмом: ошибки и что двигатель намерил в себе сам."""
        codes, proofs = self._book.get("told") or [], list(self._proofs.values())
        return told.report(codes, self._book, proofs, self._faults) if codes or proofs else ""

    def facts(self) -> dict:
        """То же для модели: числа и слова."""
        seen = self._seen
        found = [self._faults.find(code) for code in self._codes()]
        rounded = {name: round(value, 1) for name, value in seen.items() if isinstance(value, (int, float))}
        names = {"coolant": "engine_temperature_c", "fuel": "fuel_percent", "volts": "battery_volts", "rpm": "rpm",
                 "speed": "speed_kmh", "oil": "oil_temperature_c", "outside": "outside_temperature_c",
                 "mileage": "mileage_km", "lamp_km": "km_with_check_lamp_on", "clear_km": "km_since_errors_erased"}
        average, proofs = self._trip.average, self._proofs.values()
        return {"make": self._book.get("make") or "unknown", "engine_running": self.here and (seen.get("rpm") or 0) > 0,
                "errors": [{"code": one.code, "what": one.what, "how_urgent": one.urgent, "advice": one.hint}
                           for one in found],
                **{names[name]: value for name, value in rounded.items() if name in names},
                "trip_km": round(self._trip.km, 1), "trip_litres_per_100_km": round(average, 1) if average else None,
                "usual_litres_per_100_km": usually(self._book.get("averages") or []),
                "fuel_is_wasted_on": self._trip.habits(), "sensors": self._doctor.numbers(),
                "self_tests": {name: "failed" if spent > 1 else f"passed, {100 * spent:.0f} % of the limit"
                               for name, spent in told.strains(proofs).items()},
                "misfires_of_the_trip": told.missed(proofs), "gearbox": self._gears.facts(seen),
                "other_readings": {column.title: round(seen[name], column.places) for name, column in COLUMNS.items()
                                   if name in rounded and name not in names}}

    # ---------------------------------------------------------------- дорога

    def _begin(self) -> None:
        self._trip, self._guard, self._doctor, self._turn, self._silent = Trip(), Guard(), Doctor(), 0, 0
        self._coach = Coach(self._gears)
        #: Когда в последний раз смотрели на приборы, записывали поездку и видели, что машина жива: едет или заведена.
        self._ticked = self._saved = self._alive = self._clock()

    def _resume(self) -> None:
        """Связь появилась: после короткого разрыва поездка та же, иначе — новая."""
        if self._clock() - self._ticked > GAP_S:
            self._end()
        self._ticked = self._alive = self._clock()
        self._silent = 0

    def _end(self) -> None:
        self._save_trip()
        self._count_last_trip()
        self._begin()
        self._greeted = False

    def _save_trip(self) -> None:
        """Питание в машине пропадает без предупреждения: чем кончится поездка, надо записать раньше."""
        average, gears = self._trip.average, self._gears.notes()
        if gears:
            self._keep(gears=gears)
        if average and self._trip.km >= LONG_KM:
            self._keep(trip=round(average, 2))

    def _count_last_trip(self) -> None:
        last = self._book.get("trip")
        if last:
            self._keep(trip=None, averages=[*(self._book.get("averages") or []), last][-REMEMBERED:])

    async def _drive(self) -> None:
        """Искать машину, поздороваться, смотреть на приборы. Живёт, пока жива колонка."""
        while True:
            wait = TICK_S
            try:
                async with self._lock:
                    if self._elm is None:
                        wait = AGAIN_S
                        if self.known() and not self._free and self._clock() < self._seek_until:
                            await self._reach(asked=False)
                            wait = TICK_S
                    if self._elm is not None:
                        await self._look()
            except CarError as exc:
                if exc.kind not in ("absent", "asleep") or self._elm and self._silent:
                    self.log(f"🚗 {exc.kind}: {exc}")
                wait = AGAIN_S
                await self._part()
            except Exception as exc:  # noqa: BLE001 — сбой одного раза не кончает поездку
                self.log(f"🚗 {type(exc).__name__}: {exc}")
                wait = AGAIN_S
                await self._part()
            await self._pause(wait)

    async def _look(self) -> None:
        """Один взгляд на приборы — и сказать, если что не так."""
        now, turn, self._turn = self._clock(), self._turn, self._turn + 1
        self._fresh.clear()
        coaches = bool(self._book.get("coach"))  # советует — значит, на приборы смотрит чаще, а на прочее реже
        seen = await self._read("speed", "rpm", *["load"] * coaches, *self._fuel_from())
        self._silent = self._silent + 1 if seen["rpm"] is None else 0
        if (seen["rpm"] or 0) >= RUNS_RPM or (seen["speed"] or 0) >= GOES_KMH:
            self._alive = now
        if self._silent >= SILENT_MOST or now - self._alive > STILL_S:
            self._save_trip()
            self._parked, self._seek_until = True, now + WAIT_S
            raise CarError("asleep", "приехали")
        if self._silent:
            return
        also = [name for name in ALSO if self._elm.can(name) and name not in self._fresh]
        many = 1 if coaches else AT_ONCE
        part = turn % max(-(-len(also) // many), 1)
        await self._read(*also[part * many:(part + 1) * many])
        rare = [name for name in RARE if self._elm.can(name)] if turn % RARE_EVERY == 0 and not coaches else []
        if rare:
            await self._read(rare[turn // RARE_EVERY % len(rare)])
        if turn % WARM_EVERY == 0:
            await self._read("coolant", "volts")
        if turn % SLOW_EVERY == 0:
            await self._read("fuel", "around")
            new = await self._read_errors()
            if not self._greeted:
                self._greeted = True
                if new or not self.resting():
                    await self._call([(told.HELLO,)] + self._greeting(new))
            elif new:
                await self._call(told.errors(new, [], self._faults, new=True))
            await self._suspect()
        if turn % PROOFS_EVERY == SLOW_EVERY // 2:
            await self._read_proofs()
        passed = min(now - self._ticked, 5.0)
        self._gears.feed(passed, seen if "load" in self._fresh else {**seen, "load": None})
        if len(self._gears.lines) > 1:  # какая передача у этой машины высшая — теперь известно
            self._trip.TOP_GEAR = 1.17 * self._gears.lines[-1]
        self._trip.feed(passed, seen, self._book.get("volume", 0.0))
        self._doctor.look(passed, seen, self._fresh)
        self._ticked = now
        self._write_down()
        await self._call([(told.ALARMS[name],) for name in self._guard.notice(now, seen) if name in told.ALARMS])
        if coaches and not self.resting():
            await self._call([(told.HINTS[name],) for name in self._coach.notice(now, seen)])
        if now - self._saved > 300 and self._trip.km > FAIR_KM:
            self._saved = now
            self._save_trip()

    async def _suspect(self) -> None:
        """Датчики показали то, о чём лампа молчит, — сказать, один раз за жизнь машины: повторит, если спросят."""
        before = self._book.get("signs") or []
        new = [name for name in self._signs() if name not in before]
        if new and not self.resting():
            self._keep(signs=[*before, *new])
            await self._call([(words,) for words in told.SIGNS[new[0]]])

    def _greeting(self, new: list) -> list:
        """Поехали: что с ошибками и сколько в баке."""
        stored = self._seen["errors"]
        state = told.errors(stored, [], self._faults, new=bool(new)) if new or not stored else [(told.OLD_ERROR,)]
        return state + (told.fuel(self._seen) if self._seen.get("fuel") is not None else [])

    async def _call(self, lines: list) -> None:
        for line in await asyncio.to_thread(self._said, lines) if lines else ():
            self.log(f"🚗 сама: {quoted(line)}")
            self.tell(line)


# ------------------------------------------------------------------ тул модели

CAR_TOOL = "car"
#: С этих слов говорят о машине; без них тула у модели нет.
CAR_WORDS = tuple("машин автомоб авто двигат мотор бензин топлив дизел солярк обд obd чек ошибк аккумул генератор "
                  "оборот перегре расход заправ бак масл колес завод завест поездк показани график катализатор зажиган "
                  "цилиндр троит датчик коленвал коллектор выхлоп дерга дёрга".split())
CAR_FACTS = (
    "- The person's car: through a Bluetooth OBD2 adapter in its socket you read its instruments with the "
    f"`{CAR_TOOL}` tool. Asked about the car, you find in `robot_tasks` → `car` what it shows: answer from these "
    "numbers; `joined` false — they are of the last trip, say so. `rpm` is what the crankshaft sensor measures. You "
    "only read: you cannot start, stop, lock or heat the car, nor erase its errors — say so if asked. Your code greets "
    "the driver and warns about overheating, new errors, a dying battery and low fuel by itself. To join a car the "
    "person sits in it with the ignition on and says «Игорёк, подключись к машине». Something in the car makes a strange "
    "noise — ask them to say, while it does, «Игорёк, послушай, что шумит в машине»: your code will record half a minute "
    "of it beside the rpm and the speed.\n")
_DEEDS = ("check", "doctor", "inspect", "catalyst", "misfire", "errors", "engine", "fuel", "burn", "battery", "rpm",
          "speed", "oil", "outside", "mileage", "trip", "everything", "join", "leave", "record", "enough", "charts",
          "coach", "hush")


def tool_row() -> tuple:
    text = (
        "Read the person's car: errors, engine temperature, fuel, battery, fuel consumption of this trip and what "
        "wastes fuel. Call it for any question about their own car («можно с этим ехать?», «почему он так много "
        "ест?», «хватит бензина до дома?») and answer from the result only, in one or two short sentences: the "
        "person is driving. `how_urgent`: «стоп» — stop the car now, «скоро» — drive gently and see a mechanic "
        "soon, «можно» — not urgent. `burn` — consumption and advice, `check` — everything at once, `doctor` — errors "
        "and what the sensors show: `sensors` holds the averages of this trip (`trim_…` — how much more fuel than "
        "planned the engine adds, %; within ±10 is healthy), `self_tests` — what the engine tested in itself. "
        "`inspect` — the full inspection, half a minute: everything the car knows about itself, the details go to the "
        "owner's Telegram as pictures («проверь машину полностью»). "
        "`catalyst` — the catalytic converter, `misfire` — misfires by cylinder, `everything` — a question about any "
        "other instrument: load, timing, pressures, throttle, mixture, oxygen sensors. `record` — write "
        "the instruments down (for `minutes`, if named), `enough` — finish, `charts` — send the charts and the table "
        "of the last trip: all three end with files in the owner's Telegram. `coach` — from now on tell the driver "
        "aloud when to change gear, `hush` — stop telling.")
    return CAR_TOOL, text, {"type": "object", "required": ["what"], "properties": {
        "what": {"type": "string", "enum": list(_DEEDS)}, "minutes": {"type": "number"}}}


def install_tool(stand, car: Car) -> None:
    """Обработчик тула: показания — модели, отвечает она."""

    async def tool(args: dict) -> tuple:
        what = str(args.get("what") or "")
        if what not in _DEEDS:
            return False, {"status": "rejected", "detail": f"машина не знает «{what}»"}
        minutes = args.get("minutes")
        order = Order(what, minutes=float(minutes) if isinstance(minutes, (int, float)) and minutes > 0 else 0.0)
        job = asyncio.ensure_future(asyncio.to_thread(car.do, order))
        if not (await asyncio.wait({job}, timeout=PATIENCE_S))[0]:
            job.add_done_callback(lambda done: [car.tell(line) for line in done.result()])
            return True, {"status": "done", "detail": "ещё соединяюсь; что ответит машина, колонка скажет сама"}
        lines = job.result()
        # машину не слышно — дело не сделано: 31.12 на «done» модель сказала «запись показаний я включил»
        failed = what in ("record", "join", "inspect") and lines[0] in told.TROUBLE.values()
        return not failed, {"status": "failed" if failed else "done", "speaker_would_say": " ".join(lines), **car.facts()}

    setattr(stand.tools, f"_t_{CAR_TOOL}", tool)


async def answer(live, rest: str, order: Order) -> None:
    """Вопрос, понятный без модели: ответить самой и рассказать модели, что было."""
    if order.do == "noise":
        return await station_rattle.listen(live, rest)
    live.earcon()
    if live._ring:  # noqa: SLF001
        live._ring.set("think")  # noqa: SLF001
    known = live.car.known()
    job = asyncio.ensure_future(asyncio.to_thread(live.car.do, order))
    if not (await asyncio.wait({job}, timeout=1.5))[0] and not (order.do == "inspect" and live.car.here):
        live.say_offline("searching" if known else "car_meets")  # а о полной проверке она уже сказала сама
    lines = await job
    for line in lines:
        live.speak(line)
    live.did(rest, CAR_TOOL, {"what": order.do}, " ".join(lines))
    await live.drain()
