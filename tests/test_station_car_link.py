"""Bluetooth до адаптера: кого выбрать, какой код назвать и что делать, когда не пускают. BlueZ здесь понарошку, с
настоящим сверяли отдельно (README)."""

import asyncio
import socket
import sys

import car_kit
import pytest
import station_car_link as sl
from station_elm import CarError

PHONE = {"Address": "AA:00:00:00:00:01", "Name": "Redmi Note 12S", "RSSI": -40, "Class": 0x5A020C}
ADAPTER = {"Address": "AA:00:00:00:00:02", "Name": "OBDII", "RSSI": -60, "Class": 0x1F00, "UUIDs": [sl.SPP]}
HERE = "/org/bluez/hci0/dev_AA_00_00_00_00_02"


class Air:
    """BlueZ понарошку. ``shown`` — через сколько секунд поиска адаптер виден, ``code`` — его код."""

    def __init__(self, car, devices, shown=0, code="1234", port=True, services=None, slips=()):
        self.car, self.devices, self.shown, self.code, self.port = car, devices, shown, code, port
        self.services, self.pin, self.done, self.heard, self.pipe = services or {}, "", [], {}, None
        #: На чём сорвутся первые попытки спариться; включено ли радио самой колонки — и сколько раз ещё не включится.
        self.slips, self.on, self.sleepy = list(slips), True, 0

    async def power(self):
        self.done.append("power")
        self.on, self.sleepy = self.sleepy <= 0, self.sleepy - 1

    async def objects(self):
        self.shown -= "StartDiscovery" in self.done
        found = {f"/org/bluez/hci0/dev_{one['Address'].replace(':', '_')}": {sl.DEVICE: dict(one)}
                 for one in self.devices if self.shown <= 0 or not sl.is_adapter(one["Name"])}
        return {**found, **self.services, sl.HCI: {sl.ADAPTER: {"Powered": self.on}}}

    async def call(self, path, interface, member, signature="", *body, wait=0, to=""):
        self.done.append(member)
        if member == "Pair" and self.slips:
            raise sl.AirError(f"Pair: {self.slips.pop(0)}")
        if member == "Pair" and self.pin != self.code:
            raise sl.AirError("Pair: org.bluez.Error.AuthenticationFailed Authentication Failed")
        if member == "Connect":
            self.devices[0]["ServicesResolved"] = True
        if member == "WriteValue":
            await self._told(path, body[0])
        return []

    async def serial(self, path):
        self.done.append("serial")
        if not self.port:
            raise sl.AirError("ConnectProfile: org.bluez.Error.NotAvailable Operation currently not available")
        return 7

    async def _told(self, path, data):
        if path != self.right[0]:
            return
        self.pipe = self.pipe or car_kit.Pipe(self.car)
        await self.pipe.write(data)
        while not self.pipe._came.empty():
            self.heard.get(self.right[1], lambda _raw: None)(self.pipe._came.get_nowait())


async def _no_wait(_seconds):
    return None


def _open(air, known="", low_energy=False, channel=None, place=1):
    """``channel`` — что выйдет, если постучаться прямо в порт; ``place`` — на каком канале он был в прошлый раз."""
    told = []

    def straight(address, number):
        air.done.append("channel" if number == 1 else f"channel {number}")
        if channel is None:
            raise OSError(111, "Connection refused")
        if isinstance(channel, OSError):
            raise channel
        return channel

    link = sl.Link(air, told.append, channel=straight, serial=lambda fd: car_kit.Pipe(air.car), pause=_no_wait,
                   which={7: 2, 9: 1}.get)
    elm = asyncio.run(link.open(known, low_energy, place))
    return link, elm


@pytest.mark.parametrize("name", ["OBDII", "OBD2", "V-LINK", "Android-Vlink", "vLinker MC-Android", "VEEPEAK", "OBDBLE",
                                  "KONNWEI", "Viecar", "OBDLink MX+ 12345", "ELM327 v1.5", "Rokodil ScanX", "Carista"])
def test_adapters_are_known_by_name(name):
    assert sl.is_adapter(name)


@pytest.mark.parametrize("name", ["Redmi Note 12S", "JBL Flip 5", "Dell WM527 Mouse", "Mi Band 7", "CAR KIT", "",
                                  "LG TV", "HP Scanner"])
def test_phones_and_headphones_are_not_adapters(name):
    assert not sl.is_adapter(name)


def test_adapter_is_found_paired_and_opened():
    air = Air(car_kit.Car(), [PHONE, ADAPTER], shown=3, code="0000")
    link, elm = _open(air)
    assert elm.name == "ELM327 v1.5" and (link.address, link.low_energy) == (ADAPTER["Address"], False)
    assert air.done.count("Pair") == 2 and air.done.index("StopDiscovery") < air.done.index("Pair")


def test_the_nearest_of_two_adapters():
    other = {**ADAPTER, "Address": "AA:00:00:00:00:03", "RSSI": -90}
    link, _ = _open(Air(car_kit.Car(), [other, ADAPTER]))
    assert link.address == ADAPTER["Address"]


def test_port_that_is_not_the_first_is_found_by_bluez():
    air = Air(car_kit.Car(), [ADAPTER])
    link, elm = _open(air)
    assert elm.name and air.done[-2:] == ["channel", "serial"] and link.channel == 2
    air.done.clear()
    link, elm = _open(air, known=ADAPTER["Address"], channel=7, place=2)  # во второй раз — сразу туда
    assert elm.name and air.done == ["channel 2"] and link.channel == 2


def test_radio_of_the_speaker_is_not_up_yet():
    """30.12, сразу после включения колонки: «not-powered» — и она решила, что адаптер забыл ключ, и забыла его сама."""
    air = Air(car_kit.Car(), [ADAPTER])
    air.on, air.sleepy = False, 3
    assert _open(air, known=ADAPTER["Address"], channel=9)[1].name and air.done == ["power"] * 4 + ["channel"]
    air = Air(car_kit.Car(), [{**ADAPTER, "Paired": True}])
    ready, times = air.serial, []

    async def serial(path):
        times.append(path)
        if len(times) == 1:
            raise sl.AirError("ConnectProfile: org.bluez.Error.NotReady br-connection-adapter-not-powered")
        return await ready(path)

    air.serial = serial
    assert _open(air, known=ADAPTER["Address"])[1].name and len(times) == 2
    assert not {"RemoveDevice", "Pair"} & set(air.done)


def test_radio_that_never_comes_up_is_called_so():
    air = Air(car_kit.Car(), [ADAPTER])
    air.on, air.sleepy = False, 99
    with pytest.raises(CarError) as failed:
        _open(air, known=ADAPTER["Address"], channel=9)
    assert failed.value.kind == "radio" and air.done == ["power"] * sl.WAKE_S


@pytest.mark.parametrize("slips, tries", [
    (["org.bluez.Error.AuthenticationCanceled"], 2), (["org.bluez.Error.InProgress", "timeout"], 3),
    (["org.bluez.Error.AlreadyExists"], 1),
])
def test_pairing_that_slipped_is_tried_again(slips, tries):
    air = Air(car_kit.Car(), [ADAPTER], slips=slips)
    assert _open(air)[1].name and air.done.count("Pair") == tries


def test_nobody_waits_for_a_minute_and_a_half():
    air = Air(car_kit.Car(), [ADAPTER], slips=["timeout"] * 5)
    with pytest.raises(CarError) as failed:
        _open(air)
    assert failed.value.kind == "absent" and air.done.count("Pair") == 2


def test_known_adapter_is_called_by_address_without_a_search():
    air = Air(car_kit.Car(), [])
    link, elm = _open(air, known=ADAPTER["Address"], channel=9)
    assert elm.name and link.address == ADAPTER["Address"] and air.done == ["channel"]


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("trouble", [OSError(112, "Host is down"), OSError(115, "Operation now in progress")])
def test_adapter_far_away_is_not_tried_in_every_way(known, trouble):
    """31.12, дома: порт не отозвался за двадцать секунд, и ещё полминуты колонка пробовала другие способы."""
    air = Air(car_kit.Car(), [] if known else [{**ADAPTER, "Paired": True}])
    with pytest.raises(CarError) as failed:
        _open(air, known=ADAPTER["Address"] if known else "", channel=trouble)
    assert failed.value.kind == "absent" and "channel" in air.done and "serial" not in air.done


def test_known_adapter_that_forgot_the_speaker_is_paired_again():
    air = Air(car_kit.Car(), [ADAPTER], shown=2)
    link, elm = _open(air, known=ADAPTER["Address"], channel=OSError(13, "Permission denied"))
    assert elm.name and air.done[0] == "channel" and "Pair" in air.done and link.address == ADAPTER["Address"]


def test_key_lost_on_one_side_is_made_anew():
    """Колонка его помнит, а он её — нет, и спаренным больше не пускает: забыть и познакомиться ещё раз."""
    air = Air(car_kit.Car(), [dict(ADAPTER)], slips=["org.bluez.Error.AuthenticationFailed"] * len(sl.PINS))
    link, elm = _open(air, known=ADAPTER["Address"], channel=None)
    assert elm.name and air.done.count("Pair") == len(sl.PINS) + 1
    assert air.done.index("RemoveDevice") < len(air.done) - 1 - air.done[::-1].index("Pair")


def test_adapter_that_is_gone_meanwhile_is_still_called_busy():
    air = Air(car_kit.Car(), [ADAPTER], code="7777")
    forgotten = air.call

    async def call(path, interface, member, *more, **options):
        if member == "RemoveDevice":
            air.devices = []
        return await forgotten(path, interface, member, *more, **options)

    air.call = call
    with pytest.raises(CarError) as failed:
        _open(air, known=ADAPTER["Address"])
    assert failed.value.kind == "busy"


def test_new_adapter_in_place_of_the_old_one():
    air = Air(car_kit.Car(), [ADAPTER], shown=2)
    link, _ = _open(air, known="AA:00:00:00:00:99")
    assert link.address == ADAPTER["Address"]


@pytest.mark.parametrize("air, kind", [
    (Air(car_kit.Car(), [PHONE]), "absent"),
    (Air(car_kit.Car(), [ADAPTER], code="7777"), "busy"),
    (Air(car_kit.Car(name="что-то другое"), [ADAPTER]), "busy"),
    (Air(car_kit.Car(), [ADAPTER], port=False), "busy"),
], ids=["нет рядом", "чужой код", "не ELM327", "порт занят"])
def test_why_it_did_not_work(air, kind):
    with pytest.raises(CarError) as failed:
        _open(air)
    assert failed.value.kind == kind


def _service(place, uuid, *characteristics):
    path = f"{HERE}/service{place:04x}"
    faces = {path: {"org.bluez.GattService1": {"UUID": uuid}}}
    for number, flags in enumerate(characteristics):
        faces[f"{path}/char{number:04x}"] = {sl.GATT: {"Flags": flags}}
    return faces


def test_adapter_that_did_not_say_what_it_is_is_tried_both_ways():
    """30.12, живой «OBDII»: ни класса, ни служб, адрес обычный — а порт у него есть. Колонка приняла его за LE и ушла."""
    device = {"Address": "AA:00:00:00:00:02", "Name": "OBDII", "RSSI": -60, "AddressType": "public", "UUIDs": []}
    air = Air(car_kit.Car(), [device])
    link, elm = _open(air, channel=9)
    assert elm.name and not link.low_energy and "Pair" not in air.done  # порт пустил и так
    air = Air(car_kit.Car(), [device])
    link, elm = _open(air)  # на первом канале пусто: спариться и спросить у BlueZ
    assert elm.name and not link.low_energy and air.done[-3:] == ["Pair", "channel", "serial"]
    assert sl._ways({**device, "AddressType": "random"}) == [True] and sl._ways(ADAPTER) == [False]


@pytest.mark.parametrize("kind", ["random", "public"])
def test_low_energy_adapter_finds_its_pair_of_characteristics(kind):
    device = {"Address": ADAPTER["Address"], "Name": "OBDBLE", "RSSI": -50, "AddressType": kind}
    services = {
        **_service(1, "00001801-0000-1000-8000-00805f9b34fb", ["indicate", "write"]),
        **_service(2, "0000abcd-0000-1000-8000-00805f9b34fb", ["notify"], ["write"]),
        **_service(3, "0000fff0-0000-1000-8000-00805f9b34fb", ["notify", "read"], ["write-without-response"]),
    }
    air = Air(car_kit.Car(), [device], services=services, port=False)
    air.right = (f"{HERE}/service0003/char0001", f"{HERE}/service0003/char0000")
    link, elm = _open(air, channel=OSError(112, "Host is down"))
    assert elm.name == "ELM327 v1.5" and link.low_energy and "Pair" not in air.done
    assert sl._pairs(services, HERE)[0] == air.right and len(sl._pairs(services, HERE)) == 2  # общую службу не трогаем


def test_low_energy_adapter_that_says_nothing_is_let_go():
    device = {"Address": ADAPTER["Address"], "Name": "OBDBLE", "RSSI": -50}
    services = _service(3, "0000fff0-0000-1000-8000-00805f9b34fb")
    air = Air(car_kit.Car(), [device], services=services, port=False)
    with pytest.raises(CarError) as failed:
        _open(air, channel=OSError(112, "Host is down"))
    assert failed.value.kind == "busy" and air.done[-1] == "Disconnect"


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or sys.platform == "win32", reason="цикл событий с трубами — Linux")
def test_line_is_hung_up_even_if_somebody_else_holds_it():
    """BlueZ держит вторую ссылку на порт: просто закрыть свою — и адаптер остался бы занят."""
    async def talk():
        ours, theirs = socket.socketpair()
        spare = ours.dup()  # это BlueZ
        line = sl.Serial(ours.detach())
        await line.write(b"ATI\r")
        assert theirs.recv(64) == b"ATI\r"
        theirs.sendall(b"ELM327 v1.5\r\r>")
        assert await line.read() == b"ELM327 v1.5\r\r>"
        await line.close()
        theirs.settimeout(2)
        assert theirs.recv(64) == b""  # на том конце слышно, что повесили
        spare.close()
        await line.close()  # второй раз — уже не о чем
        with pytest.raises(CarError):
            await line.write(b"ATI\r")

    asyncio.run(talk())
