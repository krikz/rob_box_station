"""Стенд Bluetooth машины: на hci1 — поддельный адаптер ELM327, на hci0 — код колонки, между ними настоящий BlueZ.

Запускает его ``run.sh`` в виртуальной машине. Эфир здесь без помех: на живом адаптере всё это медленнее."""

import argparse
import asyncio
import ctypes
import json
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path[:0] = ["/bench/scripts", "/bench/tests"]
import car_kit  # noqa: E402
import station_car  # noqa: E402
import station_car_told as told  # noqa: E402
from dbus_next import BusType, Message, MessageType, Variant  # noqa: E402
from dbus_next.aio import MessageBus  # noqa: E402
from station_car_ask import Order  # noqa: E402

THERE, DONGLE = "00:AA:01:01:00:01", "/bench/dongle"
#: Команды ядру: питание, новое сопряжение и шифр к нему, обычный Bluetooth.
POWER, SSP, SECURE, BREDR = 0x0005, 0x000B, 0x002D, 0x002A


def manage(index: int, *orders) -> None:
    """Команды ядру напрямую: btmgmt без терминала молчит."""
    port = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI)
    place = struct.pack("<HHH", socket.AF_BLUETOOTH, 0xFFFF, 3)
    if ctypes.CDLL(None).bind(port.fileno(), place, len(place)):
        raise OSError("нет доступа к управлению Bluetooth")
    port.settimeout(5)
    for opcode, value in orders:
        port.send(struct.pack("<HHHB", opcode, index, 1, value))
        while True:
            raw = port.recv(1024)
            if struct.unpack("<H", raw[:2])[0] in (1, 2) and struct.unpack("<H", raw[6:8])[0] == opcode:
                assert raw[8] == 0, f"ядро отказало: {opcode:#x}, {raw[8]}"
                break
    port.close()


class Dongle:
    """Адаптер в машине: байты из эфира — машине, её ответ — в эфир."""

    def __init__(self, car, pin="1234"):
        self.car, self.pin, self.asked, self.opened, self.lines = car, pin, 0, 0, []

    async def call(self, path, interface, member, signature="", *body):
        reply = await self.bus.call(Message(destination="org.bluez", path=path, interface=interface, member=member,
                                            signature=signature, body=list(body)))
        assert reply.message_type is not MessageType.ERROR, f"{member}: {reply.error_name} {reply.body}"
        return reply.body

    async def set(self, name, signature, value):
        await self.call("/org/bluez/hci1", "org.freedesktop.DBus.Properties", "Set", "ssv", "org.bluez.Adapter1", name,
                        Variant(signature, value))

    async def start(self, channel):
        self.bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()
        self.bus.add_message_handler(self.came)
        for member, signature, body in (("RegisterAgent", "os", (DONGLE, "KeyboardDisplay")),
                                        ("RequestDefaultAgent", "o", (DONGLE,))):
            await self.call("/org/bluez", "org.bluez.AgentManager1", member, signature, *body)
        # порт — мимо BlueZ: один профиль он двоим не отдаёт, а второй здесь — колонка
        subprocess.run(["sdptool", "add", f"--channel={channel}", "SP"], check=True, capture_output=True)
        port = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        port.setsockopt(274, 4, struct.pack("BB", 2, 0))  # SOL_BLUETOOTH, BT_SECURITY: пускать только спаренных
        port.bind((THERE, channel))
        port.listen(1)
        port.setblocking(False)
        asyncio.get_running_loop().create_task(self.accept(port))
        for name, signature, value in (("Alias", "s", "OBDII"), ("Powered", "b", True), ("DiscoverableTimeout", "u", 0),
                                       ("Discoverable", "b", True), ("Pairable", "b", True)):
            await self.set(name, signature, value)

    def came(self, msg):
        if msg.message_type is not MessageType.METHOD_CALL or msg.path != DONGLE:
            return None
        if msg.member == "RequestPinCode":
            self.asked += 1
            return Message.new_method_return(msg, "s", [self.pin])
        return Message.new_method_return(msg)

    async def accept(self, port):
        while True:
            line, _ = await asyncio.get_running_loop().sock_accept(port)
            self.opened += 1
            asyncio.get_running_loop().create_task(self.serve(line))

    async def serve(self, line):
        loop, pipe = asyncio.get_running_loop(), car_kit.Pipe(self.car, piece=20)
        self.lines.append(line)

        async def tell():
            while True:
                await loop.sock_sendall(line, await pipe.read())

        teller = loop.create_task(tell())
        try:
            while data := await loop.sock_recv(line, 1024):
                await pipe.write(data)
        except OSError:
            pass  # на том конце повесили
        teller.cancel()
        line.close()
        self.lines.remove(line)

    def pulled_out(self):
        """Адаптер вынули из разъёма."""
        for line in self.lines:
            line.shutdown(socket.SHUT_RDWR)

    async def forget(self):
        """Обе стороны забыли друг друга."""
        found = (await self.call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"))[0]
        for path in [path for path, faces in found.items() if "org.bluez.Device1" in faces]:
            await self.call(path.rsplit("/", 1)[0], "org.bluez.Adapter1", "RemoveDevice", "o", path)


async def low_energy(machine):
    """Адаптер LE: служба FFF0, в одну характеристику пишут, из другой приходит ответ. Рядом — чужая служба."""
    from dbus_next.service import PropertyAccess, ServiceInterface, dbus_property, method  # noqa: PLC0415

    class Face(ServiceInterface):
        def __init__(self, name, **values):
            super().__init__(name)
            self.values = values

    class Service(Face):
        UUID = dbus_property(access=PropertyAccess.READ)(_typed("UUID", "s"))
        Primary = dbus_property(access=PropertyAccess.READ)(_typed("Primary", "b"))

    class Characteristic(Face):
        UUID = dbus_property(access=PropertyAccess.READ)(_typed("UUID", "s"))
        Service = dbus_property(access=PropertyAccess.READ)(_typed("Service", "o"))
        Flags = dbus_property(access=PropertyAccess.READ)(_typed("Flags", "as"))
        Value = dbus_property(access=PropertyAccess.READ)(_typed("Value", "ay"))

        @method()
        async def WriteValue(self, value: "ay", options: "a{sv}"):
            if self.values["hear"]:
                await self.values["hear"](bytes(value))

        @method()
        def StartNotify(self):
            self.values["told"] = True

        @method()
        def StopNotify(self):
            self.values["told"] = False

    class Advert(Face):
        Type = dbus_property(access=PropertyAccess.READ)(_typed("Type", "s"))
        LocalName = dbus_property(access=PropertyAccess.READ)(_typed("LocalName", "s"))

        @method()
        def Release(self):
            pass

    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    pipe, base = car_kit.Pipe(machine, piece=20), "-0000-1000-8000-00805f9b34fb"
    for number, (service, out, into) in enumerate((("abcd", "abce", "abcf"), ("fff0", "fff1", "fff2"))):
        path = f"/bench/app/service{number}"
        bus.export(path, Service("org.bluez.GattService1", UUID=f"0000{service}{base}", Primary=True))
        for place, (one, flags) in enumerate(((out, ["notify"]), (into, ["write", "write-without-response"]))):
            face = Characteristic("org.bluez.GattCharacteristic1", UUID=f"0000{one}{base}", Service=path, Flags=flags,
                                  Value=b"", told=False, hear=pipe.write if one == "fff2" else None)
            bus.export(f"{path}/char{place}", face)
            answers = face if one == "fff1" else (answers if number else None)
    bus.export("/bench/app", Face("ru.robbox.bench"))
    bus.export("/bench/advert", Advert("org.bluez.LEAdvertisement1", Type="peripheral", LocalName="OBDBLE"))
    hci = bus.get_proxy_object("org.bluez", "/org/bluez/hci1", await bus.introspect("org.bluez", "/org/bluez/hci1"))
    await hci.get_interface("org.bluez.GattManager1").call_register_application("/bench/app", {})
    await hci.get_interface("org.bluez.LEAdvertisingManager1").call_register_advertisement("/bench/advert", {})

    async def tell():
        while True:
            data = await pipe.read()
            if answers.values["told"]:
                answers.emit_properties_changed({"Value": data})

    asyncio.get_running_loop().create_task(tell())


def _typed(name, signature):
    """Свойство D-Bus: dbus-next читает его вид из аннотации."""
    def read(self):
        return self.values[name]

    read.__name__, read.__annotations__ = name, {"return": signature}
    return read


async def main(args):
    proofs = {monitor: [(test, 0x24, 412 * (monitor == 0xA3), 0, 0xFFFF) for test in (0x0B, 0x0C)]
              for monitor in range(0xA2, 0xA6)}
    machine = car_kit.Car("7" if args.kind == "le" else "6", errors={"7E8": ["P0302"], "18DAF110": ["P0302"]},
                          proofs={0x01: [(test, 0x0A, 60, 0, 100) for test in range(1, 9)], **proofs})
    dongle, base, warned = Dongle(machine, args.pin), Path("/tmp/station"), []
    if args.kind == "le":
        manage(1, (POWER, 0), (BREDR, 0), (POWER, 1))
        await low_energy(machine)
    else:
        if not args.modern:
            manage(1, (POWER, 0), (SECURE, 0), (SSP, 0), (POWER, 1))
            # виртуальный модуль помнит новый способ и сам: выключить и ему
            subprocess.run(["hcitool", "-i", "hci1", "cmd", "0x03", "0x0056", "0x00"], check=True, capture_output=True)
        await dongle.start(args.channel)
    shutil.copytree("/bench/assets", base / "assets")
    car = station_car.Car(base, lambda line: print("   ", line))
    car.tell = warned.append

    async def ask(do, *expected):
        began = time.monotonic()
        lines = await asyncio.to_thread(car.do, Order(do))
        print(f"{do}: {time.monotonic() - began:.1f} с → {' '.join(lines)}")
        assert not expected or lines[:len(expected)] == list(expected), f"ждали {expected}"

    await ask("join", told.KNOWN, "Есть ошибка.", "Пропуски зажигания во втором цилиндре.")
    book = json.loads((base / "car.json").read_text(encoding="utf-8"))
    assert book["address"] == THERE and book["low_energy"] == (args.kind == "le") and book["make"] == "Lada"
    await ask("fuel", "В баке половина.")
    await ask("misfire", "Пропуски зажигания во втором цилиндре.", "За поездку их четыреста двенадцать.")
    await ask("doctor", "Есть ошибка.")  # ответ датчика кислорода — одиннадцать кусков подряд
    assert car.facts()["self_tests"] == {"датчики кислорода": "passed, 60 % of the limit"}
    await ask("leave", told.FREE)
    await asyncio.sleep(3)
    await ask("engine", "Двигатель прогрет.", "Девяносто градусов.")  # отпустили — значит, пустит снова
    if args.kind == "classic":
        assert args.modern or dongle.asked >= 1, "код не спрашивали"
        assert json.loads((base / "car.json").read_text(encoding="utf-8"))["channel"] == args.channel
        await ask("leave", told.FREE)
        await asyncio.sleep(3)
        manage(0, (POWER, 0))  # колонку только что включили, и радио её ещё спит
        codes = dongle.asked
        await ask("fuel", "В баке половина.")
        assert dongle.asked == codes, "знакомились заново, а ключ был цел"
        dongle.pulled_out()
        await asyncio.sleep(2)
        await ask("fuel", "В баке половина.")  # вставили обратно
    car.start()
    await asyncio.sleep(8)
    machine.pids[0x05] = "A5"
    await asyncio.sleep(14)
    assert warned == [told.ALARMS["over"]] and car._trip.km > 0.3, warned  # перегрелся — сказала сама, один раз
    await ask("leave", told.FREE)
    if args.kind == "classic":
        await asyncio.sleep(3)
        await dongle.forget()
        await asyncio.sleep(1)
        await ask("fuel", "В баке половина.")  # забыла ключ — спарилась заново
        await ask("leave", told.FREE)
        await dongle.set("Powered", "b", False)
        await asyncio.sleep(1)
        await ask("fuel", told.TROUBLE["absent"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("classic", "le"))
    parser.add_argument("--pin", default="1234")
    parser.add_argument("--channel", type=int, default=1)
    parser.add_argument("--modern", action="store_true")
    asyncio.run(main(parser.parse_args()))
