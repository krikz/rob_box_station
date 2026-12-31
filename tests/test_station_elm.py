"""Язык адаптера ELM327: вопрос машине, её ответ числами, ошибки, поломки связи."""

import asyncio

import car_kit
import pytest
import station_elm as se


def _talk(car, work, **pipe):
    """Соединиться с машиной ``car`` и сделать ``work(elm)``; ответ — что вышло и труба."""
    async def run():
        elm = se.Elm(car_kit.Pipe(car, **pipe), lambda line: None)
        await elm.open()
        await elm.wake()
        return await work(elm)

    return asyncio.run(run())


@pytest.mark.parametrize("car", [
    car_kit.Car("6"), car_kit.Car("7"), car_kit.Car("3"), car_kit.Car("5"),
    car_kit.Car("6", deaf=["S0", "E0"]),  # дешёвый адаптер: пробелы и эхо не отключаются
], ids=["CAN", "CAN с длинными адресами", "линия", "KWP", "дешёвый"])
def test_every_language_of_a_car_is_read_the_same(car):
    async def look(elm):
        return {name: await elm.read(name) for name in se.SENSORS}

    told = _talk(car, look)
    assert told["coolant"] == 90 and told["rpm"] == 2300 and told["speed"] == 90 and told["air"] == 16
    assert round(told["fuel"]) == 48 and told["volts"] == 14.1 and told["outside"] == -5
    assert told["burn"] is None and told["mileage"] is None  # такого эта машина не говорит


def test_mixture_oxygen_and_throttle_are_read():
    car = car_kit.Car(pids={0x06: "80", 0x07: "87", 0x0E: "94", 0x11: "28", 0x14: "8A80", 0x15: "10FF", 0x44: "8000"})
    names = "short_trim long_trim timing throttle before_cat after_cat lambda short_trim_2".split()

    async def look(elm):
        return [await elm.read(name) for name in names]

    assert _talk(car, look) == [0, pytest.approx(5.5, abs=0.05), 10, pytest.approx(15.7, abs=0.05), 0.69, 0.08, 1, None]


@pytest.mark.parametrize("before, named", [("6", True), ("3", True), ("A", False), ("0", False), ("", False)])
def test_language_is_named_outright_and_searched_for_when_the_car_is_another(before, named):
    """Живой адаптер-копия, 30.12: «ATSPA6» — «начни с шестого» — он понял как язык «A», и колонка его запомнила."""
    car = car_kit.Car("6")

    async def look():
        elm = se.Elm(car_kit.Pipe(car), lambda line: None)
        await elm.open(before)
        await elm.wake()
        return elm.protocol, await elm.read("coolant")

    assert asyncio.run(look()) == ("6", 90)
    assert (f"ATSP{before}" in car.asked and before != "0") == named and ("ATSP0" in car.asked) == (before != "6")


def test_what_the_car_does_not_know_is_not_asked():
    car = car_kit.Car(pids={0x05: "82"})

    async def look(elm):
        return await elm.read("coolant"), await elm.read("fuel"), elm.can("fuel")

    assert _talk(car, look) == (90, None, False) and "012F" not in car.asked


def test_what_the_car_knows_is_logged_by_numbers_and_once():
    """Живая машина: «вопросов понимает 27», а каких — в журнале не было, и чего мы ещё не читаем, не узнать."""
    lines = []

    async def look():
        elm = se.Elm(car_kit.Pipe(car_kit.Car(pids={0x05: "82", 0x0C: "23F0", 0x2E: "00"})), lines.append)
        await elm.open()
        await elm.wake()
        await elm.wake()

    asyncio.run(look())
    assert [line for line in lines if "на связи" in line] == [
        "🚗 машина на связи: язык 6, вопросов понимает 4: 05 0C 20 2E"]


@pytest.mark.parametrize("protocol, engine, gearbox", [("6", "7E8", "7E9"), ("7", "18DAF110", "18DAF118"),
                                                       ("3", "486B10", "486B18")])
def test_errors_of_the_engine_and_the_gearbox_are_told_apart_and_joined(protocol, engine, gearbox):
    many = [f"P030{cylinder}" for cylinder in range(1, 9)]
    car = car_kit.Car(protocol, errors={engine: many, gearbox: ["P0730", "U0100"]}, maybe={engine: ["P0171", "P0301"]})
    stored, fresh = _talk(car, lambda elm: elm.errors())
    assert stored == [*many, "P0730", "U0100"]
    assert fresh == ["P0171"]  # P0301 уже в памяти: второй раз не называем


def test_no_errors_is_an_answer_too():
    assert _talk(car_kit.Car(), lambda elm: elm.errors()) == ([], [])
    assert _talk(car_kit.Car("3"), lambda elm: elm.errors()) == ([], [])


def test_check_lamp_is_seen():
    assert not _talk(car_kit.Car(), lambda elm: elm.lamp())
    assert _talk(car_kit.Car(pids={0x01: "82076500"}), lambda elm: elm.lamp())


#: Что двигатель намерил в себе сам: датчик кислорода, катализатор и пропуски зажигания в двух цилиндрах.
PROOFS = {0x01: [(0x01, 0x0A, 3690, 0, 3690), (0x05, 0x10, 60, 0, 100)], 0x21: [(0x80, 0x20, 288, 0, 240)],
          0xA2: [(0x0B, 0x24, 0, 0, 0xFFFF), (0x0C, 0x24, 0, 0, 0xFFFF)],
          0xA3: [(0x0B, 0x24, 4, 0, 0xFFFF), (0x0C, 0x24, 131, 0, 0xFFFF)]}


@pytest.mark.parametrize("protocol", ["6", "7"])
def test_engine_tells_how_it_tested_itself(protocol):
    car = car_kit.Car(protocol, proofs=PROOFS)
    found = _talk(car, lambda elm: elm.proofs())
    assert [tuple(proof) for proof in found] == [
        (monitor, test, *numbers) for monitor, rows in PROOFS.items() for test, _units, *numbers in rows]
    assert "0620" in car.asked and "06C0" not in car.asked  # дальше карт нет


def test_moment_when_the_lamp_came_on_is_remembered_by_the_car():
    """Стоп-кадр: «почему загорелся чек» понятнее, когда видно, что в тот миг делал двигатель."""
    car = car_kit.Car(blamed="P0420", frozen={0x0C: "2328", 0x0D: "57", 0x05: "84", 0x07: "86"})
    blamed, seen = _talk(car, lambda elm: elm.frozen())
    assert blamed == "P0420" and seen == {"rpm": 2250, "speed": 87, "coolant": 92, "long_trim": pytest.approx(4.7, abs=0.05)}
    healthy = car_kit.Car()
    assert _talk(healthy, lambda elm: elm.frozen()) == ("", {}) and "020C00" not in healthy.asked


def test_errors_that_cannot_be_erased():
    car = car_kit.Car(lasting={"7E8": ["P0420"], "7E9": ["P0741"]})
    assert _talk(car, lambda elm: elm.lasting()) == ["P0420", "P0741"]
    assert _talk(car_kit.Car(), lambda elm: elm.lasting()) == []
    old = car_kit.Car("3", lasting={"486B10": ["P0420"]})
    assert _talk(old, lambda elm: elm.lasting()) == [] and "0A" not in old.asked  # на старых линиях такой памяти нет


@pytest.mark.parametrize("raw, waits", [
    ("00076500", []), ("00076521", ["catalyst", "oxygen"]), ("00776565", [
        "misfire", "fuel", "parts", "catalyst", "vapour", "oxygen", "oxygen_heat"]),
    ("000F4A4A", ["nox", "boost", "soot"])], ids=["всё проверено", "не всё", "ошибки только что стёрли", "дизель"])
def test_what_the_car_has_not_checked_yet(raw, waits):
    """Ошибки стёрли — машина проверяет себя заново. По этому и видно, что стирали их недавно."""
    assert _talk(car_kit.Car(pids={0x01: raw}), lambda elm: elm.unfinished()) == waits


def test_blocks_of_the_car_name_themselves():
    car = car_kit.Car(names={"7E8": "ECM\0-EngineControl", "7E9": "TCM\0-TransmisCtrl"})
    assert _talk(car, lambda elm: elm.blocks()) == {"7E8": "ECM -EngineControl", "7E9": "TCM -TransmisCtrl"}
    assert _talk(car_kit.Car("3"), lambda elm: elm.blocks()) == {"10": ""}  # старая машина о себе не говорит


def test_readings_nobody_knows_yet_are_kept_as_they_are():
    """«Вывести все датчики, какие можно»: чего колонка не понимает, то идёт бригаде сырым."""
    car = car_kit.Car(pids={**car_kit.CRUISE, 0x13: "03", 0x65: "1B0C", 0x9D: "00290029"})
    assert _talk(car, lambda elm: elm.strange()) == {"65": "1B0C", "9D": "00290029"}  # 13 — это где какие датчики


def test_rare_readings():
    car = car_kit.Car(pids={0x34: "80418000", 0x5D: "6900", 0x61: "8B", 0x62: "7D", 0x63: "00D2", 0xA4: "00000E74"})

    async def look(elm):
        return [await elm.read(name) for name in ("mix_1", "injects", "asked", "torque", "torque_top", "gear")]

    assert _talk(car, look) == [pytest.approx(1.002, abs=0.0005), 0, 14, 0, 210, pytest.approx(3.7)]


def test_only_the_asked_self_tests_are_read():
    car = car_kit.Car(proofs=PROOFS)
    found = _talk(car, lambda elm: elm.proofs(*se.CATALYST))
    assert [proof.strain for proof in found] == [pytest.approx(1.2)]
    assert "06A2" not in car.asked and "0622" not in car.asked


def test_old_line_and_a_car_without_self_tests_say_nothing():
    old = car_kit.Car("3", proofs=PROOFS)
    assert _talk(old, lambda elm: elm.proofs()) == [] and "0600" not in old.asked
    assert _talk(car_kit.Car(), lambda elm: elm.proofs()) == []


@pytest.mark.parametrize("numbers, strain", [
    ((60, 0, 100), 0.6), ((120, 0, 100), 1.2), ((50, 40, 0xFFFF), 0.8), ((30, 45, 0xFFFF), 1.5),  # порог снизу
    ((90, 60, 100), 0.9), ((7, 0, 0xFFFF), 0), ((-20, -100, 100), 0),
    ((-150, -100, 100), float("inf")), ((0, 10, 100), float("inf")),  # не прошла, а во сколько раз — не сказать
])
def test_how_close_to_the_limit(numbers, strain):
    proof = se.Proof(0x21, 0x80, *numbers)
    assert proof.done and proof.strain == pytest.approx(strain)


def test_self_test_that_has_not_run_yet_is_all_zeros_and_units_may_be_signed():
    car = car_kit.Car(proofs={0x21: [(0x80, 0x20, 0, 0, 0)], 0x35: [(0x81, 0x9C, -300, -500, 500)]})
    waits, signed = _talk(car, lambda elm: elm.proofs())
    assert not waits.done and (signed.value, signed.low, signed.high) == (-300, -500, 500)


def test_a_long_answer_with_a_lost_piece_is_dropped_whole():
    whole = ["7E8 10 14 49 02 01 58 54 41", "7E8 21 32 31 30 39 39 30 59", "7E8 22 32 37 36 36 33 38 39"]
    assert se.frames(whole, "6")["7E8"][0][3:] == b"XTA210990Y2766389"
    assert se.frames([whole[0], whole[2]], "6") == {} and se.frames(["SEARCHING...", "NO DATA", "<RX ERROR"], "6") == {}


def test_block_named_with_four_digits_is_the_same_block():
    """Живая машина, 30.12: адаптер-копия написал «07E8», ответ выбросили, и колонка велела включить зажигание."""
    assert se.frames(["07E8064100BE3EB81133"], "6") == {"7E8": [bytes.fromhex("4100BE3EB811")]}
    car = car_kit.Car(errors={"7E8": ["P0420"]}, wide=True)

    async def look(elm):
        return await elm.read("coolant"), await elm.errors(), await elm.number()

    assert _talk(car, look) == (90, (["P0420"], []), "XTA21099")


def test_only_the_maker_and_the_engine_are_taken_from_the_body_number():
    for protocol in ("6", "3"):
        assert _talk(car_kit.Car(protocol), lambda elm: elm.number()) == "XTA21099"  # дальше — сама машина
    assert _talk(car_kit.Car(number="XTA"), lambda elm: elm.number()) == ""


def test_silent_car_is_told_from_a_silent_adapter():
    car = car_kit.Car(ignition=False, volts="12.4V")

    async def look():
        elm = se.Elm(car_kit.Pipe(car), lambda line: None)
        await elm.open()
        with pytest.raises(se.CarError) as failed:
            await elm.wake()
        return failed.value.kind, await elm.volts()

    assert asyncio.run(look()) == ("asleep", 12.4)


def test_adapter_lost_in_thought_is_interrupted(monkeypatch):
    monkeypatch.setattr(se, "SEARCH_S", 0.05)
    car = car_kit.Car()
    car.stuck = ""

    async def look():
        elm = se.Elm(car_kit.Pipe(car), lambda line: None)
        await elm.open()
        car.stuck = "0100"
        with pytest.raises(se.CarError) as failed:
            await elm.wake()
        assert failed.value.kind == "asleep"
        await elm.wake()  # прервали — и он снова отвечает
        return await elm.read("coolant")

    # «0100» он «обдумывает» молча: первый знак после него — STOPPED
    pipe_write = car_kit.Pipe.write

    async def write(self, data):
        if self.car.stuck == "0100" and data == b"0100\r":
            self.car.stuck = "думает"
            return
        await pipe_write(self, data)

    monkeypatch.setattr(car_kit.Pipe, "write", write)
    assert asyncio.run(look()) == 90


def test_cut_line_is_an_error_and_not_an_endless_wait():
    async def look():
        pipe = car_kit.Pipe(car_kit.Car())
        elm = se.Elm(pipe, lambda line: None)
        await elm.open()
        pipe.write = _nothing
        pipe.cut()
        with pytest.raises(se.CarError) as failed:
            await elm.ask("0100")
        return failed.value.kind

    async def _nothing(_data):
        return None

    assert asyncio.run(asyncio.wait_for(look(), 5)) == "adapter"


def test_something_else_on_the_port_is_not_an_adapter():
    async def look(name):
        return await se.Elm(car_kit.Pipe(car_kit.Car(name=name)), lambda line: None).hello()

    assert asyncio.run(look("ELM327 v2.1")) and asyncio.run(look("OBDII v1.5"))
    assert not asyncio.run(look("AT command error"))


def test_voltage_nobody_has_is_not_believed():
    async def look(elm):
        return await elm.volts()

    assert _talk(car_kit.Car(volts="0.0V"), look) is None and _talk(car_kit.Car(volts="?"), look) is None
