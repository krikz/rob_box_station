"""Машина у колонки: ответы на вопросы, дорога, тишина без нужды и работа без интернета."""

import asyncio
import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import car_kit
import pytest
import station_car as sc
import station_car_told as told
import station_trace as st
from station_elm import CarError, Elm

ADDRESS = "AA:00:00:00:00:02"
ASSETS = Path(sc.__file__).resolve().parents[1] / "assets" / "car"


class Link:
    """Bluetooth понарошку: соединяет с машиной ``car`` или отказывает (``trouble``)."""

    channel = 2

    def __init__(self, car, trouble=""):
        self.car, self.trouble, self.address, self.low_energy, self.asked, self.pipe = car, trouble, "", False, [], None

    async def open(self, known="", low_energy=False, channel=1):
        self.asked.append(known)
        if self.trouble:
            raise CarError(self.trouble)
        self.address, self.pipe = ADDRESS, car_kit.Pipe(self.car)
        elm = Elm(self.pipe, lambda line: None)
        await elm.hello()
        return elm


class Clock:
    """Часы, которые идут, только пока колонка ждёт. ``at`` — что случится в такую секунду дороги."""

    def __init__(self, until=0.0, at=None):
        self.now, self.until, self.at = 1000.0, 1000.0 + until, dict(at or {})

    def __call__(self):
        return self.now

    async def pause(self, seconds):
        self.now += seconds
        for when in [when for when in self.at if self.now >= 1000.0 + when]:
            self.at.pop(when)()
        if self.now >= self.until:
            raise asyncio.CancelledError
        await asyncio.sleep(0)  # и у других есть дела: вопрос человека ждать не должен


@pytest.fixture
def station(tmp_path):
    """Колонка: ``make(машина, книга, …)`` → ``Car``; ``said`` — что она сказала сама."""
    shutil.copytree(ASSETS, tmp_path / "assets" / "car")

    def make(car=None, book=None, trouble="", clock=None):
        if book is not None:
            (tmp_path / "car.json").write_text(json.dumps(book), encoding="utf-8")
        clock = clock or Clock()
        one = sc.Car(tmp_path, make.log.append, link=Link(car or car_kit.Car(), trouble), clock=clock,
                     pause=clock.pause)
        one.tell, one.learn = make.said.append, make.learnt.append
        return one

    make.said, make.log, make.learnt, make.path = [], [], [], tmp_path / "car.json"
    return make


def _drive(car):
    """Дорога до конца часов."""
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(car._drive())


KNOWN = {"address": ADDRESS, "language": "6", "make": "Lada"}


# ---------------------------------------------------------------- вопросы


def test_first_meeting_is_remembered(station):
    car = station()
    assert not car.known() and car.asked("какой расход") is None
    assert car.do(car.asked("подключись к машине")) == [told.KNOWN, "Ошибок нет.", "Двигатель прогрет.",
                                                        "В баке половина."]
    book = json.loads(station.path.read_text(encoding="utf-8"))
    assert (book["address"], book["language"], book["make"], book["channel"]) == (ADDRESS, "6", "Lada", 2)
    assert "2766389" not in station.path.read_text(encoding="utf-8") + "".join(station.log)  # номер кузова — личное
    assert car.known() and station.learnt and car.asked("какой расход").do == "burn"


def test_short_questions_right_after_a_talk_about_the_car(station):
    clock = Clock()
    car = station(book=KNOWN, clock=clock)
    assert car.asked("бензин") is None
    assert car.asked("что с машиной") and car.asked("а бензин?").do == "fuel"
    clock.now += sc.NEAR_S + 1
    assert car.asked("бензин") is None


def test_in_the_car_one_word_is_a_question(station):
    """30.12, из машины: «Игорёк, расход», «Игорёк, ошибки» — и каждый раз она шла к модели, в облако."""
    clock = Clock()
    car = station(book=KNOWN, clock=clock)
    assert car.asked("расход") is None  # машины рядом нет — слово может быть о чём угодно
    car.do(sc.Order("speed"))
    clock.now += sc.NEAR_S + 1
    assert [car.asked(word).do for word in ("расход", "ошибки", "машина", "скорость")] == [
        "burn", "errors", "check", "speed"]
    assert car.asked("привет") is None and car.asked("бензин").do == "fuel"  # заговорили о другом, а машина всё рядом
    car.do(sc.Order("leave"))
    assert car.asked("громче") is None and car.asked("бензин") is None


def test_try_again_is_about_the_last_question(station):
    clock = Clock()
    car = station(book=KNOWN, clock=clock, trouble="absent")
    assert car.asked("попробуй ещё раз") is None
    assert car.do(car.asked("сколько бензина")) == [told.TROUBLE["absent"]]
    car._link.trouble = ""
    assert car.do(car.asked("попробуй ещё раз")) == ["В баке половина."]
    assert car.asked("включи радио") is None and car.asked("попробуй ещё раз") is None  # это уже о радио


def test_asked_to_join_once_more_the_speaker_does_not_lose_the_old_adapter(station):
    """Связь в дороге пропала, «подключись к машине» не вышло — и колонка забыла адаптер: больше сама не искала."""
    car = station(book={**KNOWN, "channel": 2}, trouble="absent")
    assert car.do(car.asked("подключись к машине")) == [told.TROUBLE["absent"]]
    assert car._link.asked == [ADDRESS, ""] and (car._book["address"], car._book["channel"]) == (ADDRESS, 2)
    car._link.trouble, car._link.asked = "", []
    assert car.do(car.asked("подключись к машине"))[0] == "Ошибок нет." and car._link.asked == [ADDRESS]


def test_another_adapter_is_met_when_the_old_one_is_gone(station):
    car = station(book={**KNOWN, "address": "AA:00:00:00:00:99"})
    ready = car._link.open

    async def open_only_the_new(known="", *more):
        if known:
            car._link.asked.append(known)
            raise CarError("absent")
        return await ready(known, *more)

    car._link.open = open_only_the_new
    assert car.do(car.asked("подключись к машине"))[0] == told.KNOWN and car._book["address"] == ADDRESS


@pytest.mark.parametrize("question, reply", [
    ("какая температура двигателя", ["Двигатель прогрет.", "Девяносто градусов."]),
    ("сколько бензина", ["В баке половина."]),
    ("как аккумулятор", ["Аккумулятор заряжается.", "Около четырнадцати вольт."]),
    ("какие обороты", ["Две тысячи триста оборотов в минуту."]),
    ("с какой скоростью едем", ["Девяносто километров в час."]),
    ("какая температура за бортом", ["За бортом минус пять градусов."]),
    ("какой пробег", [told.NOT_TOLD["mileage"]]), ("сбрось ошибки", [told.READ_ONLY]), ("какой расход", [told.EARLY]),
])
def test_answers(station, question, reply):
    car = station(book=KNOWN)
    assert car.do(car.asked(question)) == reply


def test_error_in_plain_words(station):
    car = station(car_kit.Car(errors={"7E8": ["P0302"]}), KNOWN)
    assert car.do(car.asked("почему горит чек")) == [
        "Есть ошибка.", "Пропуски зажигания во втором цилиндре.", "Код пэ ноль триста два.",
        "Ехать можно, но без спешки, а на днях загляни в сервис.",
        "Не газуй резко, а замигает «чек» — лучше встать: пострадает катализатор."]


@pytest.mark.parametrize("trouble", ["absent", "busy", "adapter", "radio"])
def test_why_there_is_no_answer(station, trouble):
    car = station(book=KNOWN, trouble=trouble)
    assert car.do(car.asked("что с машиной")) == [told.TROUBLE[trouble]]


def test_car_with_the_ignition_off_still_tells_about_the_battery(station):
    car = station(car_kit.Car(ignition=False, volts="12.1V"), KNOWN)
    assert car.do(car.asked("что с машиной")) == [told.TROUBLE["asleep"], told._RESTING[1][1],
                                                  "Около двенадцати вольт."]
    assert car.do(car.asked("сколько бензина")) == [told.TROUBLE["asleep"]]


def test_line_that_died_in_silence_is_opened_again(station):
    car = station(book=KNOWN)
    car.do(car.asked("сколько бензина"))
    car._link.pipe.cut()
    assert car.do(car.asked("сколько бензина")) == ["В баке половина."] and len(car._link.asked) == 2


def test_adapter_is_let_go_and_forgotten(station):
    car = station(book=KNOWN)
    car.do(car.asked("что с машиной"))
    assert car.here  # едем в ней: своему уху можно верить, что «температура» — о двигателе
    assert car.do(car.asked("отключись от машины")) == [told.FREE] and car._link.pipe.closed and car.known()
    assert not car.here
    assert car.do(car.asked("забудь адаптер")) == [told.FORGOT] and not car.known()


def test_volume_of_the_engine_makes_consumption_possible(station):
    pids = {pid: value for pid, value in car_kit.CRUISE.items() if pid != 0x10}
    clock = Clock()
    car = station(car_kit.Car(pids=pids), KNOWN, clock=clock)
    assert car.asked("один и шесть") is None and not car.asking()
    assert car.do(car.asked("какой расход")) == [told.NOT_TOLD["burn"]] and car.asking() and not car.asking()
    clock.now += 10
    assert car.do(car.asked("один и шесть")) == [told.NOTED]  # спросила — и двигатель называть уже не нужно
    assert car.do(car.asked("какой расход")) == [told.EARLY] and car._book["volume"] == 1.6 and not car.asking()
    assert car.do(car.asked("двигатель два литра")) == [told.NOTED] and car._book["volume"] == 2.0
    assert car.asked("один и шесть") is None


def _went(base, name, minutes, **seen):
    """Запись прошлой поездки: столько минут таких показаний."""
    rows = [[f"30.12.2026 19:{second // 60:02d}:{second % 60:02d}", *map(str, seen.values())]
            for second in range(60 * minutes)]
    (base / st.FOLDER).mkdir(exist_ok=True)
    st.Trace._store(base / st.FOLDER / f"{name}.csv.gz", [[st.WHEN, *(st.COLUMNS[one].title for one in seen)], *rows], "wb")


COUNTRY = {"speed": 90, "rpm": 2800, "pressure": 43, "intake": 15}


def test_engine_is_known_by_the_body_number_and_the_past_ways_are_counted(station):
    """30.12: проехали 213 километров, а на «какой расход» она просила объём двигателя."""
    _went(station.path.parent, "2026-12-30_19-00-00", 20, **COUNTRY)
    _went(station.path.parent, "2026-12-30_20-00-00", 3, **{**COUNTRY, "rpm": 5000})  # короче десяти километров — не в счёт
    pids = {pid: value for pid, value in car_kit.CRUISE.items() if pid != 0x10}
    car = station(car_kit.Car(pids=pids, number="Z8T4C5FS0AM000000"), {"address": ADDRESS, "maker": "Mitsubishi"})
    assert car.do(car.asked("какой расход")) == [told.EARLY, told.USUALLY, "Четыре с половиной литра на сто."]
    book = json.loads(station.path.read_text(encoding="utf-8"))
    assert (book["make"], book["volume"], book["averages"]) == ("Peugeot или Citroen", 1.6, [pytest.approx(4.43, abs=0.02)])
    assert "maker" not in book and "AM000000" not in str(book) + "".join(station.log)


def test_at_home_the_engine_is_noted_and_the_past_consumption_is_told(station):
    """31.12: дома «машину не слышу» — и названный объём пропадал, и о вчерашнем расходе она молчала."""
    _went(station.path.parent, "2026-12-30_19-00-00", 20, **COUNTRY)
    car = station(book=KNOWN, trouble="absent")
    past = [told.USUALLY, "Четыре с половиной литра на сто."]
    assert car.do(car.asked("какой расход автомобиля")) == [told.TROUBLE["absent"]]
    assert car.do(car.asked("двигатель один и шесть")) == [told.NOTED, *past]
    assert car.do(car.asked("какой расход автомобиля")) == [told.TROUBLE["absent"], *past]
    assert car.do(car.asked("сколько бензина")) == [told.TROUBLE["absent"]]


def test_question_does_not_wait_for_the_search_that_goes_on(station):
    """31.12: «машину не слышу» прозвучало через полминуты — спросивший уже отвернулся."""
    clock = Clock()
    car = station(book=KNOWN, trouble="absent", clock=clock)

    async def ask():
        with pytest.raises(CarError):
            await car._reach(asked=False)
        async with car._lock:  # уже искали, не нашли — и ищем снова
            with pytest.raises(CarError) as failed:
                await asyncio.wait_for(car._answer(sc.Order("burn")), 1)
            assert failed.value.kind == "absent" and len(car._link.asked) == 1
            clock.now += sc.MISSED_S + 1  # давно: может быть, уже в машине — подождать
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(car._answer(sc.Order("burn")), 0.05)

    asyncio.run(ask())


def test_asked_about_the_car_it_goes_on_searching(station):
    clock = Clock()
    car = station(book=KNOWN, trouble="absent", clock=clock)
    clock.now += 2 * sc.SEEK_S  # дома: сама уже не ищет
    assert car.do(car.asked("сколько бензина")) == [told.TROUBLE["absent"]]
    clock.until, car._link.asked = clock.now + sc.SEEK_S / 2, []
    _drive(car)
    assert len(car._link.asked) > 5  # спросили — видно, собираются ехать


def test_consumption_of_a_diesel_is_not_counted_by_the_air(station):
    _went(station.path.parent, "2026-12-30_19-00-00", 20, **COUNTRY)
    car = station(car_kit.Car(pids={**car_kit.CRUISE, 0x51: "04"}), KNOWN)
    car.do(sc.Order("speed"))
    assert car._book["diesel"] and car.do(car.asked("двигатель два литра")) == [told.NOTED]


def test_consumption_now_and_the_usual_one(station):
    """30.12, из машины: «расход автомобиля какой сейчас?»"""
    clock = Clock(until=600)
    car = station(book={**KNOWN, "averages": [7.9, 8.1, 9.0]}, clock=clock)
    car.do(sc.Order("speed"))
    early = car.do(car.asked("какой расход"))  # только что сели: о прошлых поездках сказать уже можно
    assert early == [told.EARLY, told.USUALLY, "Восемь литров на сто."]
    _drive(car)
    now = asyncio.run(car._answer(car.asked("расход автомобиля какой сейчас")))
    assert now == [(told.LATELY,), ("Шесть литров на сто.",), (told.MEAN,), ("Шесть литров на сто.",),
                   (told._USUAL["less"],)]


# ---------------------------------------------------------------- без интернета


def test_without_the_internet_only_voiced_phrases_are_said(station):
    car = station(car_kit.Car(errors={"7E8": ["P0380"]}), KNOWN)
    voiced = set(told.phrases(car._faults).values())
    car.ready, car.online = voiced.__contains__, lambda: False
    said = car.do(car.asked("какие ошибки у машины"))
    assert said[:2] == ["Есть ошибка.", "Дело в зажигании."] and set(said) <= voiced
    assert car.do(car.asked("какие обороты")) == ["Около двух с половиной тысяч оборотов."]
    assert car.do(car.asked("с какой скоростью едем")) == ["Около девяноста километров в час."]
    assert car.do(car.asked("какой пробег")) == [told.ONLINE_ONLY]
    car.online = lambda: True
    assert car.do(car.asked("почему горит чек"))[1] == "Свечи накала."


@pytest.mark.parametrize("request_of_the_own_ear", [
    "какой расход", "какие ошибки у машины", "какая температура двигателя", "как аккумулятор", "сколько бензина",
    "что с машиной"])
def test_words_the_own_ear_knows_are_answered_without_the_internet(station, request_of_the_own_ear):
    """Без облака колонка сама узнаёт слово и превращает его в такую просьбу."""
    car = station(book=KNOWN)
    voiced = set(told.phrases(car._faults).values())
    car.ready, car.online = voiced.__contains__, lambda: False
    said = car.do(car.asked(request_of_the_own_ear))
    assert said and set(said) <= voiced and told.ONLINE_ONLY not in said


# ---------------------------------------------------------------- дорога


def test_the_way_begins_with_a_word_and_goes_on_in_silence(station):
    clock = Clock(until=1800)
    car = station(book=KNOWN, clock=clock)
    _drive(car)
    assert station.said == [told.HELLO, "Ошибок нет.", "В баке половина."]
    assert car._trip.average == pytest.approx(5.84, abs=0.05) and car._trip.km == pytest.approx(45, abs=0.5)


def test_new_error_on_the_way_is_told_once_and_the_next_day_it_is_an_old_one(station):
    machine = car_kit.Car()
    car = station(machine, KNOWN, clock=Clock(until=900, at={200: lambda: machine.errors.update({"7E8": ["P0420"]})}))
    _drive(car)
    assert station.said[3:6] == [told.NEW_ERROR, "Катализатор плохо чистит выхлоп.", "Код пэ ноль четыреста двадцать."]
    assert station.said.count(told.NEW_ERROR) == 1
    station.said.clear()
    _drive(station(machine, clock=Clock(until=300)))
    assert station.said == [told.HELLO, told.OLD_ERROR, "В баке половина."]


def test_overheating_is_told_without_a_question(station):
    machine = car_kit.Car()
    _drive(station(machine, KNOWN, clock=Clock(until=200, at={100: lambda: machine.pids.update({0x05: "A5"})})))
    assert station.said[3:] == [told.ALARMS["over"]]


def test_tunnel_does_not_end_the_trip(station):
    clock = Clock(until=1200)
    car = station(book=KNOWN, clock=clock)
    clock.at[600] = lambda: car._link.pipe.cut()
    _drive(car)
    assert station.said.count(told.HELLO) == 1 and len(car._link.asked) == 2 and car._trip.km > 27


def test_arrival_ends_the_trip_and_its_consumption_is_remembered(station):
    machine = car_kit.Car()

    def ignition(on):
        machine.ignition, machine.volts = on, "14.1V" if on else "12.4V"

    clock = Clock(until=6000, at={1200: lambda: ignition(False), 1300: machine.asked.clear,
                                  4700: lambda: (parked.extend(machine.asked), ignition(True))})
    parked = []
    car = station(machine, {**KNOWN, "averages": [5.0, 5.0, 5.0]}, clock=clock)
    _drive(car)
    assert station.said.count(told.HELLO) == 2  # стояли час: это уже новая поездка
    assert "ATRV" in parked and not [one for one in parked if not one.startswith("AT")]  # спящую машину не будим
    assert car._book["averages"] == [5.0, 5.0, 5.0, pytest.approx(5.84, abs=0.05)]


def test_power_cut_at_the_end_of_a_trip_does_not_lose_it(station):
    _drive(station(book=KNOWN, clock=Clock(until=1000)))
    assert station(clock=Clock())._book["averages"] == [pytest.approx(5.84, abs=0.05)]


def test_car_left_with_the_ignition_on_is_let_go(station):
    """Двигатель заглушён, а блоки ещё отвечают: вопросами не держать их всю ночь."""
    machine = car_kit.Car()

    def stop():
        machine.pids.update({0x0C: "0000", 0x0D: "00"})
        machine.volts = "12.4V"

    car = station(machine, KNOWN, clock=Clock(until=1500, at={300: stop, 1000: machine.asked.clear}))
    _drive(car)
    assert not [one for one in machine.asked if not one.startswith("AT")] and car._elm is None


def test_after_a_question_there_is_no_greeting(station):
    clock = Clock()
    car = station(book=KNOWN, clock=clock)
    assert asyncio.run(car._answer(sc.Order("fuel"))) == [("В баке половина.",)]
    clock.until = clock.now + 300
    _drive(car)
    assert station.said == []


def test_answers_are_voiced_even_before_the_first_meeting(station):
    car = station(trouble="absent")
    car.start()
    assert station.learnt == []  # о машине не спрашивали — место на колонке не занимаем
    assert car.do(car.asked("подключись к машине")) == [told.TROUBLE["absent"]]
    assert station.learnt and json.loads(station.path.read_text(encoding="utf-8")) == {"wanted": True}


def test_nobody_is_searched_for_long_at_home(station):
    car = station(book=KNOWN, trouble="absent", clock=Clock(until=3 * 3600))
    _drive(car)
    assert len(car._link.asked) == sc.SEEK_S / sc.AGAIN_S and station.said == []


def test_unknown_or_freed_car_is_not_searched_for(station):
    car = station(book={}, clock=Clock(until=600))
    _drive(car)
    assert car._link.asked == []
    car = station(book=KNOWN, clock=Clock(until=600))
    asyncio.run(car._answer(sc.Order("leave")))
    _drive(car)
    assert car._link.asked == []


# ---------------------------------------------------------------- передачи

#: Коробка, которую колонка уже знает: обороты на км/ч у пяти передач, 30.12.2026.
BOX = {"cells": [[496, 60], [436, 63], [398, 1570], [368, 4329], [343, 4678]], "all": 11276, "clutch": 122, "stops": 6}
#: Четвёртая, 68 км/ч, 2700 оборотов, полгаза: пора повыше.
FOURTH = {0x04: "66", 0x0C: "2A30", 0x0D: "44"}


def _gears_told(station):
    return [line for line in station.said if line in told.HINTS.values()]


def test_asked_to_the_speaker_tells_when_to_change_gear(station):
    machine = car_kit.Car(pids={**car_kit.CRUISE, **FOURTH})
    car = station(machine, {**KNOWN, "gears": BOX}, clock=Clock(until=300))
    assert car.do(car.asked("подсказывай передачи")) == [told.COACH["hand"]] and car._book["coach"]
    _drive(car)
    assert _gears_told(station) == [told.HINTS["up"]]  # один раз, а дальше водителю виднее
    station.said.clear()
    _drive(station(machine, clock=Clock(until=300)))  # назавтра просьба ещё в силе
    assert _gears_told(station) == [told.HINTS["up"]]


def test_the_sleeper_is_told_only_of_trouble(station):
    """Велели спать, и в машине дремлют: ни «здравствуй», ни советов. А о перегреве — и сквозь сон."""
    machine = car_kit.Car(pids={**car_kit.CRUISE, **FOURTH})
    car = station(machine, {**KNOWN, "gears": BOX, "coach": True},
                  clock=Clock(until=300, at={200: lambda: machine.pids.update({0x05: "A5"})}))
    car.resting = lambda: True
    _drive(car)
    assert station.said == [told.ALARMS["over"]]


def test_nobody_asked_and_the_speaker_keeps_silent_about_gears(station):
    car = station(car_kit.Car(pids={**car_kit.CRUISE, **FOURTH}), {**KNOWN, "gears": BOX}, clock=Clock(until=300))
    assert car.asked("не подсказывай") is None  # это и об игре в загадки
    _drive(car)
    assert _gears_told(station) == []


def test_enough_of_hints(station):
    car = station(car_kit.Car(pids={**car_kit.CRUISE, **FOURTH}), {**KNOWN, "gears": BOX, "coach": True},
                  clock=Clock(until=300))
    assert car.do(car.asked("хватит подсказывать")) == [told.HUSH] and "coach" not in car._book
    _drive(car)
    assert _gears_told(station) == []


def test_gearbox_is_learnt_on_the_way_and_forgotten_with_the_adapter(station):
    machine = car_kit.Car()
    third = {0x0C: "3390", 0x0D: "3C"}  # 60 км/ч, 3300 оборотов
    car = station(machine, KNOWN, clock=Clock(until=700, at={300: lambda: machine.pids.update(third)}))
    assert car.do(sc.Order("coach")) == [told.COACH[""]]  # коробки ещё не знает — присмотрится
    _drive(car)
    assert len(car._gears.lines) == 2 and car._book["gears"]["cells"] and car._gears.kind == "hand"
    assert car.facts()["gearbox"]["gears_seen_so_far"] == 2
    asyncio.run(car._answer(sc.Order("forget")))
    assert not {"gears", "coach"} & set(car._book) and car._gears.lines == []


def test_automatic_gearbox_needs_no_hints(station):
    own = {"cells": [[436, 60], [398, 90]], "all": 4000, "clutch": 0, "stops": 9}
    car = station(book={**KNOWN, "gears": own})
    assert car.do(car.asked("говори, когда переключать передачи")) == [told.COACH["self"]]


# ---------------------------------------------------------------- диагноз по датчикам


def _with(**pids):
    """Та же машина, а такие показания — другие: ``p06`` — вопрос 06."""
    return car_kit.Car(pids={**car_kit.CRUISE, **{int(name[1:], 16): value for name, value in pids.items()}})


def test_sensors_tell_what_the_lamp_does_not_and_only_once(station):
    machine = _with(p06="83", p07="96")  # +2 и +17 %
    _drive(station(machine, KNOWN, clock=Clock(until=900)))
    lean = list(told.SIGNS["lean"])
    assert station.said == [told.HELLO, "Ошибок нет.", "В баке половина.", *lean]
    station.said.clear()
    car = station(machine, clock=Clock(until=900))
    _drive(car)
    assert station.said == [told.HELLO, "Ошибок нет.", "В баке половина."]  # второй раз сама не скажет
    assert asyncio.run(car._answer(car.asked("проведи диагностику"))) == [("Ошибок нет.",), *[(line,) for line in lean]]
    assert car.do(sc.Order("check"))[-1] == lean[0]
    assert car.facts()["sensors"]["trim_road"] == pytest.approx(19.5, abs=0.1)


def test_check_up_of_a_healthy_car(station):
    machine = _with(p06="80", p07="82")
    car = station(machine, KNOWN, clock=Clock(until=400))
    assert car.do(car.asked("проведи диагностику")) == ["Ошибок нет.", told.SENSORS_LATER]  # только что сели
    _drive(car)
    assert asyncio.run(car._answer(sc.Order("doctor"))) == [("Ошибок нет.",), (told.SENSORS_FINE,)]
    machine.errors = {"7E8": ["P0301"]}
    assert car.do(sc.Order("doctor"))[-1] == told.REST_FINE


# ---------------------------------------------------------------- самопроверки двигателя

#: Катализатор хуже порога на пятую часть, четвёртый цилиндр пропускает.
PROOFS = {0x21: [(0x80, 0x20, 288, 0, 240)], 0xA2: [(0x0C, 0x24, 0, 0, 0xFFFF)], 0xA5: [(0x0C, 0x24, 412, 0, 0xFFFF)]}


def test_engine_is_asked_how_it_tested_itself(station):
    machine = car_kit.Car(errors={"7E8": ["P0420"]}, proofs=PROOFS)
    car = station(machine, KNOWN)
    assert car.do(car.asked("как там катализатор")) == [
        "Катализатор плохо чистит выхлоп.", told.CAT_BAD, "Хуже порога на двадцать процентов.",
        "Ехать можно, это не срочно."]
    assert "06A2" not in machine.asked  # о чём не спросили, того не спрашивает и она: каждый вопрос — это время
    assert car.do(car.asked("какой цилиндр троит"))[:2] == ["Пропуски зажигания в четвёртом цилиндре.",
                                                            "За поездку их четыреста двенадцать."]
    machine.errors.clear()
    assert "не прошли: катализатор." in " ".join(car.do(car.asked("проведи диагностику")))
    told_to_model = car.facts()
    assert told_to_model["self_tests"] == {"катализатор": "failed"}
    assert told_to_model["misfires_of_the_trip"] == {"verdict": "too many: see a mechanic", "cylinder 4": 412}


def _inspected(station, machine, book=None, monkeypatch=None, chat=True):
    """Полная проверка: что сказала вслух, лист и что понесла в Телеграм."""
    sheets, parcels = [], []
    monkeypatch.setattr(sc.sheet, "drawn", lambda exam, base, log: sheets.append(exam) or [b"one", b"two"])
    car = station(machine, book or KNOWN)
    car.trace.deliver = lambda words, files: "Шифу" * bool(parcels.append((words, files)) or chat)
    said = car.do(car.asked("проверь машину полностью"))
    until = time.monotonic() + 5
    while chat and not any(files for _, files in parcels) and time.monotonic() < until:
        time.sleep(0.01)
    return car, said, sheets, [(words, files) for words, files in parcels if files]


def test_full_inspection_is_short_aloud_and_whole_on_the_sheet(station, monkeypatch):
    """Шифу 31.12: «вывести все датчики, какие можно… прям хорошую, капитальную диагностику»."""
    machine = car_kit.Car(errors={"7E8": ["P0420"]}, proofs=PROOFS, lasting={"7E8": ["P0420"]}, blamed="P0420",
                          frozen={0x0D: "57"}, names={"7E8": "ECM", "7E9": "TCM"},
                          pids={**car_kit.CRUISE, 0x21: "04D8", 0x65: "1B0C"})
    car, said, sheets, parcels = _inspected(station, machine, monkeypatch=monkeypatch)
    assert station.said[0] == told.INSPECTING  # сперва предупредила, что это не мигом
    assert said[:2] == ["Есть ошибка.", "Катализатор плохо чистит выхлоп."] and said[-1] == told.SHEET
    assert told.LASTS not in said and told.WIPED not in said  # ошибка на месте: о погашенной лампе и речи нет
    exam = sheets[0]
    assert exam.grade == 1 and exam.verdict.startswith("Есть ошибка. Катализатор плохо чистит выхлоп.")
    assert exam.errors == [(2, "P0420", "Катализатор плохо чистит выхлоп.")]
    assert exam.tests == {"катализатор": 1.2} and exam.misses == {1: 0, 4: 412}
    assert exam.blamed == "P0420" and exam.frozen == {"speed": 87} and exam.strange == {"65": "1B0C"}
    assert exam.blocks == {"двигатель": "ECM", "коробка передач": "TCM"}
    assert exam.seen["rpm"] == 2300 and exam.seen["fuel"] and "errors" not in exam.seen
    remarks = " ".join(words for _, words in exam.remarks)
    assert "Стереть нельзя: P0420." in remarks and "С лампой «чек» проехали 1240 км." in remarks
    words, files = parcels[0]
    assert words.startswith("Проверка машины, ") and [name[-6:] for name, _ in files] == ["_1.png", "_2.png"]
    assert "2766389" not in str(exam) + "".join(station.log)  # номер кузова — личное


def test_errors_wiped_before_the_sale_are_seen(station, monkeypatch):
    """Продавец погасил лампу: ошибок нет, а машина ещё не успела проверить себя и причину помнит."""
    fresh = {**car_kit.CRUISE, 0x01: "00776565", 0x31: "0007"}
    _, said, sheets, _ = _inspected(station, car_kit.Car(pids=fresh), monkeypatch=monkeypatch)
    assert said[:2] == ["Ошибок нет.", told.WIPED]  # сразу, а не после «по датчикам всё в порядке»
    assert sheets[0].grade == 1 and "катализатор" in sheets[0].waits
    assert sheets[0].verdict == f"Ошибок нет. {told.WIPED}"
    station.log.clear()
    remembers = car_kit.Car(pids=fresh, lasting={"7E8": ["P0300"]})
    _, said, sheets, _ = _inspected(station, remembers, monkeypatch=monkeypatch)
    assert said[:2] == [told.LASTS, "Пропуски зажигания в разных цилиндрах."]  # какую именно — спросят первым делом
    assert "Ошибок нет." not in said and told.WIPED not in said  # об одном и том же дважды не говорит
    assert (sheets[0].grade, sheets[0].verdict) == (1, " ".join(said[:2]))


def test_sheet_says_the_same_as_the_voice(station, monkeypatch):
    """В памяти одна ошибка, вторую машина ещё проверяет: вслух — «есть ошибка», и на листе не «ошибок две»."""
    machine = car_kit.Car(errors={"7E8": ["P0128"]}, maybe={"7E8": ["P0171"]})
    _, said, sheets, _ = _inspected(station, machine, monkeypatch=monkeypatch)
    assert said[0] == "Есть ошибка." and sheets[0].verdict.startswith(f"Есть ошибка. {said[1]}")
    assert [(grade, code) for grade, code, _ in sheets[0].errors] == [(2, "P0128"), (1, "P0171")]
    assert sheets[0].errors[1][2].endswith(sc.UNSURE)
    machine.errors.clear()
    station.log.clear()
    _, said, sheets, _ = _inspected(station, machine, monkeypatch=monkeypatch)
    assert said[0] == told.MAYBE and sheets[0].verdict.startswith(told.MAYBE) and sheets[0].grade == 1


@pytest.mark.parametrize("proofs, flags, words", [
    ({0x21: [(0x80, 0x20, 100, 0, 240)]}, "00070500", "Всё в порядке: ошибок нет, самопроверки пройдены."),
    ({0x21: [(0x80, 0x20, 100, 0, 240)]}, "00076520", "Ошибок нет. Самопроверки, какие двигатель успел закончить, пройдены."),
    ({}, "00070500", "Ошибок нет. О самопроверках двигателя машина не рассказывает.")])
def test_sheet_does_not_praise_what_nobody_tested(station, monkeypatch, proofs, flags, words):
    machine = car_kit.Car(proofs=proofs, pids={**car_kit.CRUISE, 0x01: flags})
    _, _, sheets, _ = _inspected(station, machine, monkeypatch=monkeypatch)
    assert (sheets[0].grade, sheets[0].verdict) == (0, words)


def test_tests_unfinished_for_a_thousand_kilometres_are_not_a_wiped_memory(station, monkeypatch):
    """Ездят по чуть-чуть, двигателю некогда себя проверить: никто ничего не стирал."""
    pids = {**car_kit.CRUISE, 0x01: "00776565", 0x31: "1388"}
    _, said, sheets, _ = _inspected(station, car_kit.Car(pids=pids), monkeypatch=monkeypatch)
    assert told.WIPED not in said and sheets[0].waits and sheets[0].grade == 0
    assert (-1, "С тех пор как ошибки стирали, проехали 5000 км.") in sheets[0].remarks


def test_inspection_is_compared_with_the_last_one(station, monkeypatch):
    was = {"at": 1, "codes": ["P0128"], "tests": {"катализатор": 0.6}, "volts": 14.2}
    machine = car_kit.Car(proofs={0x21: [(0x80, 0x20, 216, 0, 240)]})
    car, said, sheets, _ = _inspected(station, machine, {**KNOWN, "exams": [was]}, monkeypatch)
    assert told.WORSENED in said
    assert sheets[0].changes == [(True, "Катализатор: было 60 % от порога, стало 90 %."),
                                 (False, "Ошибки P0128 больше нет.")]
    assert len(car._book["exams"]) == 2 and car._book["exams"][-1]["tests"] == {"катализатор": 0.9}
    _, said, sheets, _ = _inspected(station, machine, monkeypatch=monkeypatch, book=car._book)
    assert sheets[0].changes == [] and told.WORSENED not in said and told.BETTER not in said


def test_without_telegram_the_inspection_is_only_aloud(station, monkeypatch):
    _, said, sheets, _ = _inspected(station, car_kit.Car(), monkeypatch=monkeypatch, chat=False)
    assert said[-1] == told.NO_SHEET and not sheets


def test_rare_readings_are_written_down_on_the_way(station):
    """Что отвечают немногие машины, тоже идёт в таблицу поездки — по одному, важному не мешая."""
    machine = _with(p62="8B", p34="80418000")
    clock = Clock(until=200)
    car = station(machine, KNOWN, clock=clock)
    car.trace._clock = lambda: 1767200000.0 + clock.now
    _drive(car)
    car.trace._write()
    head, rows = st.read(car.trace.files()[0])
    assert {"Тяга двигателя, %", "Смесь по датчику, λ"} <= set(head) and len(rows) > 60


def test_model_may_ask_for_every_instrument_of_the_car(station):
    machine = _with(p03="0200", p06="83", p0E="94", p43="0040", p49="28")
    car = station(machine, KNOWN)
    assert car.do(sc.Order("everything"))[0] == "Ошибок нет."
    told_to_model = car.facts()
    assert told_to_model["rpm"] == 2300 and told_to_model["engine_temperature_c"] == 90
    assert {"Нагрузка, %": 30, "Зажигание, °": 10, "Педаль газа, %": 16, "Смесь по датчику: 2 — да": 2,
            "Поправка топлива, %": 2.3, "Расход воздуха, г/с": 16}.items() <= told_to_model["other_readings"].items()


def test_question_about_the_car_brings_its_instruments_to_the_model(station):
    """На десять вопросов о приборах живая модель позвала тул дважды, а в остальных ответила: «я не подключён»."""
    machine = car_kit.Car(errors={"7E8": ["P0420"]}, proofs=PROOFS)
    car = station(machine, KNOWN)
    car.do(sc.Order("doctor"))
    assert car.asked("что показывает датчик коленвала") is None  # отвечать модели — и вот ей показания
    told_to_model = car.doing()
    assert told_to_model["joined"] and told_to_model["errors"][0]["code"] == "P0420"
    assert "trip_litres_per_100_km" not in told_to_model  # чего не знаем, того и не говорим
    assert car.asked("почему трава зелёная") is None and car.doing() == {}
    # колонку включили дома: машины рядом нет, а что с ней было — известно
    home = station(trouble="absent")
    assert home.asked("доедет ли наша машина до Казани") is None
    told_to_model = home.doing()
    assert not told_to_model["joined"] and not told_to_model["engine_running"]
    assert told_to_model["errors"][0]["code"] == "P0420" and told_to_model["self_tests"] == {"катализатор": "failed"}
    stranger = station(book={}, trouble="absent")
    assert stranger.asked("доедет ли наша машина до Казани") is None and stranger.doing() == {}


def test_oil_lamp_is_explained_without_the_car(station):
    """Лампа давления масла мигала в поворотах — в разъёме такого показания нет, а ответ нужен сразу."""
    car = station(book=KNOWN, trouble="absent")
    assert car.do(car.asked("почему мигает лампочка масла")) == [told.OIL_LAMP] and not car._link.asked
    assert told.OIL_LAMP in told.phrases(car._faults).values()


def test_self_tests_are_read_on_the_way_and_go_with_the_charts(station):
    machine = car_kit.Car(errors={"7E8": ["P0420"]}, proofs=PROOFS, pids={**car_kit.CRUISE, 0x21: "04D8"})
    clock, parcels = Clock(until=700), []
    car = station(machine, KNOWN, clock=clock)
    _boxed(car, clock, parcels)
    _drive(car)
    raw = [line for line in station.log if "самопроверки" in line]  # раз в десять минут
    assert raw == ["🚗 самопроверки: 21/80 288 (0…240), A2/0C 0 (0…65535), A5/0C 412 (0…65535)"] * 2
    car.do(car.asked("пришли графики"))
    words, _files = _came(parcels)[0]
    assert words.startswith("Поездка") and "С лампой «чек» проехали 1240 км." in words
    assert "катализатор — не в норме, 120 % от порога" in words
    # дома, без машины и после перезапуска: что она намерила, колонка помнит
    home = station(trouble="absent")
    assert home.do(home.asked("как там катализатор"))[:4] == [
        told.TROUBLE["absent"], told.USUALLY, "Катализатор плохо чистит выхлоп.", told.CAT_BAD]
    home.do(home.asked("забудь адаптер"))
    assert home.facts()["self_tests"] == {} and home.trace.more() == "" and not {"proofs", "lamp_km"} & set(home._book)


def test_adapter_that_chokes_on_self_tests_is_not_asked_about_them_again(station):
    machine = car_kit.Car(proofs=PROOFS)
    car = station(machine, KNOWN, clock=Clock(until=400))
    asks = Elm.proofs

    async def choke(elm, *only):
        machine.asked.append("06")
        raise CarError("adapter", "молчит на 0600")

    Elm.proofs = choke
    try:
        _drive(car)
    finally:
        Elm.proofs = asks
    assert machine.asked.count("06") == 1 and car._trip.km > 5  # связь вернулась, поездка идёт
    assert car.do(car.asked("проведи диагностику"))[0] == "Ошибок нет."


# ---------------------------------------------------------------- чёрный ящик


def _boxed(car, clock, parcels):
    """Чёрный ящик по тем же часам, что и дорога; рисовать здесь нечем и незачем."""
    trace = st.Trace(car._path.parent, car.log, clock=lambda: 1_800_000_000 + clock.now, free=lambda: 1 << 30,
                     draw=lambda path, base, since, log: [b"png"])
    trace.deliver = lambda words, files: files and parcels.append((words, files)) or "Хозяин"
    trace.tell, trace.more, car.trace = car.tell, car.trace.more, trace
    return trace


def _came(parcels, how_many=1):
    """Посылку собирает свой поток."""
    until = time.monotonic() + 5
    while len(parcels) < how_many and time.monotonic() < until:
        time.sleep(0.005)
    return parcels


def test_the_whole_way_is_written_down_with_the_consumption_counted(station):
    pids = {pid: value for pid, value in car_kit.CRUISE.items() if pid != 0x10}
    pids.update({0x06: "83", 0x07: "87", 0x11: "28", 0x14: "8A80", 0x15: "2AFF"})
    clock = Clock(until=130)
    car = station(car_kit.Car(pids=pids), {**KNOWN, "volume": 1.6}, clock=clock)
    trace = _boxed(car, clock, [])
    _drive(car)
    trace._write()
    titles, rows = st.read(trace.files()[0])
    last = dict(zip(titles, rows[-1][1:]))
    assert len(rows) > 100 and last["Скорость, км/ч"] == "90" and last["Обороты, об/мин"] == "2300"
    assert last["Поправка топлива долгая, %"] == "5,5" and last["Кислород до катализатора, В"] == "0,69"
    assert last["Кислород после, В"] == "0,21" and last["Дроссель, %"] == "16" and float(
        last["Расход, л/ч"].replace(",", ".")) == pytest.approx(3.4, abs=0.1)


def test_the_way_is_written_for_as_long_as_asked_and_sent(station):
    clock, parcels = Clock(until=400), []
    car = station(book=KNOWN, clock=clock)
    _boxed(car, clock, parcels)
    order = car.asked("запиши показания на две минуты")
    clock.at[100] = lambda: asyncio.ensure_future(_ask())

    async def _ask():
        station.said.append(await car._answer(order))

    _drive(car)
    assert [(st.STARTED,)] in station.said and station.said[-1] == st.SENDING
    words, files = _came(parcels)[0]
    rows = files[-1][1].decode("utf-8-sig").splitlines()  # до записи — сто секунд дороги: их здесь нет
    assert files[0] == (files[-1][0].replace(".csv", "_1.png"), b"png") and 110 <= len(rows) < 300
    assert "Поездка" in words


def test_recorded_way_is_sent_when_the_car_is_far_away(station):
    clock, parcels = Clock(until=70), []
    car = station(book=KNOWN, clock=clock)
    trace = _boxed(car, clock, parcels)
    assert car.do(car.asked("пришли графики")) == [st.EMPTY] and not car._link.asked
    _drive(car)
    car._link.trouble, asked = "absent", len(car._link.asked)
    assert car.do(sc.Order("enough")) == [st.SENDING] and _came(parcels) and len(car._link.asked) == asked
    clock.now += 2 * 86400
    assert car.do(sc.Order("enough")) == [st.IDLE] and len(parcels) == 1  # позавчерашнюю поездку слать не просили
    trace.deliver = lambda words, files: ""
    assert car.do(sc.Order("charts")) == [st.NO_CHAT]


# ---------------------------------------------------------------- колонка и модель


def test_adapter_is_not_taken_for_a_phone(station):
    car = station(book=KNOWN)
    assert car.owns("OBDII") and car.owns("AA-00-00-00-00-02") and car.owns("dev_AA_00_00_00_00_02")
    assert not car.owns("Redmi Note 12S") and not station(book={}).owns("AA-00-00-00-00-02")


def test_model_gets_facts_and_answers_itself(station):
    car = station(car_kit.Car(errors={"7E8": ["P0420"]}), KNOWN)
    stand = SimpleNamespace(tools=SimpleNamespace())
    sc.install_tool(stand, car)
    done, data = asyncio.run(stand.tools._t_car({"what": "check"}))
    assert done and data["make"] == "Lada" and data["engine_temperature_c"] == 90 and data["fuel_percent"] == 47.8
    assert data["errors"] == [{"code": "P0420", "what": "Катализатор плохо чистит выхлоп.", "how_urgent": "можно",
                               "advice": ""}]
    assert asyncio.run(stand.tools._t_car({"what": "заведи"}))[0] is False
    written = asyncio.run(stand.tools._t_car({"what": "record", "minutes": 5}))[1]
    assert written["speaker_would_say"] == st.STARTED and car.trace._until - car.trace._since == 300


@pytest.mark.parametrize("what, done", [("record", False), ("join", False), ("burn", True)])
def test_model_knows_that_the_car_did_not_answer(station, what, done):
    """31.12 дома: машины рядом нет, тул ответил «done», и модель сказала «запись показаний я включил»."""
    car, stand = station(book=KNOWN), SimpleNamespace(tools=SimpleNamespace())
    car._link.trouble = "absent"
    sc.install_tool(stand, car)
    ok, data = asyncio.run(stand.tools._t_car({"what": what}))
    assert ok is done and data["status"] == ("done" if done else "failed")
    assert data["speaker_would_say"].startswith(told.TROUBLE["absent"])


def test_slow_car_answers_the_model_later_by_itself(station, monkeypatch):
    monkeypatch.setattr(sc, "PATIENCE_S", 0.05)
    car, stand = station(book=KNOWN), SimpleNamespace(tools=SimpleNamespace())
    slow = car.do
    car.do = lambda order: (sc.time.sleep(0.2), slow(order))[1]
    sc.install_tool(stand, car)

    async def ask():
        told_now = await stand.tools._t_car({"what": "fuel"})
        await asyncio.sleep(0.6)
        return told_now

    done, data = asyncio.run(ask())
    assert done and "скажет сама" in data["detail"] and station.said == ["В баке половина."]


def test_answer_is_spoken_phrase_by_phrase_and_told_to_the_model(station):
    spoken, deeds = [], []

    async def drain():
        return None

    live = SimpleNamespace(car=station(book=KNOWN), earcon=lambda: None, _ring=None, speak=spoken.append, drain=drain,
                           say_offline=spoken.append, did=lambda *deed: deeds.append(deed))
    asyncio.run(sc.answer(live, "какая температура двигателя", sc.Order("engine")))
    assert spoken == ["Двигатель прогрет.", "Девяносто градусов."]
    assert deeds == [("какая температура двигателя", "car", {"what": "engine"},
                      "Двигатель прогрет. Девяносто градусов.")]


@pytest.mark.parametrize("here, waited", [(True, []), (False, ["searching"])])
def test_a_long_inspection_is_announced_once(here, waited):
    """О проверке колонка говорит сама, как только машина ответила, — «сейчас посмотрю» вдогонку ни к чему."""
    spoken = []

    async def drain():
        return None

    car = SimpleNamespace(known=lambda: True, here=here, do=lambda order: (sc.time.sleep(1.8), ["Ошибок нет."])[1])
    live = SimpleNamespace(car=car, earcon=lambda: None, _ring=None, speak=lambda line: None, drain=drain,
                           say_offline=spoken.append, did=lambda *deed: None)
    asyncio.run(sc.answer(live, "проверь машину полностью", sc.Order("inspect")))
    assert spoken == waited


# ---------------------------------------------------------------- «послушай, что шумит»


def test_what_rattles_is_asked_about_the_car_only_in_the_car(station):
    """«Что это за звук» дома — не о машине, а с адаптером на связи — о ней. Назвали машину — слушаем и без адаптера."""
    clock = Clock()
    car = station(book=KNOWN, clock=clock)
    assert car.asked("что это за звук") is None and car.asked("что стучит под капотом") is None
    assert car.asked("послушай, что шумит в машине").do == "noise"
    clock.now += sc.NEAR_S + 1
    car.do(sc.Order("speed"))
    clock.now += sc.NEAR_S + 1
    assert car.here and car.asked("что это за звук").do == car.asked("что стучит под капотом").do == "noise"


def test_readings_beside_the_sound_come_as_fast_as_the_adapter_can(station):
    car = station(book=KNOWN)
    assert car.watch(0.1) == []  # машины нет — и показаний нет
    car.do(sc.Order("speed"))
    began = sc.steady()
    rows = car.watch(0.3)
    assert len(rows) > 3 and {row[1:] for row in rows} == {(2300.0, 90.0)}
    assert began <= rows[0][0] < rows[-1][0] <= sc.steady()
    assert not car.watch(30.0, lambda: True)  # сказали «хватит»


def test_readings_end_when_the_car_falls_silent(station):
    car = station(book=KNOWN)
    car.do(sc.Order("speed"))
    car._link.pipe.cut()
    assert car.watch(5.0) == [] and any("обороты рядом со звуком" in line for line in station.log)


def test_request_to_listen_is_not_answered_as_a_question(station, monkeypatch):
    heard = []

    async def listen(live, rest):
        heard.append(rest)

    monkeypatch.setattr(sc.station_rattle, "listen", listen)
    asyncio.run(sc.answer(SimpleNamespace(car=station(book=KNOWN)), "послушай, что шумит", sc.Order("noise")))
    assert heard == ["послушай, что шумит"]
