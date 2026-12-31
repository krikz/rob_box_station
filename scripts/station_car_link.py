"""Bluetooth до адаптера в машине: найти, спарить, открыть трубу. BlueZ — через D-Bus.

Адаптеры бывают двух пород. Обычный Bluetooth — последовательный порт (SPP) и код 1234 или 0000. Bluetooth LE — пара
характеристик: в одну пишут, из другой приходит ответ; какие именно, у каждого производителя своё, поэтому пробуем все,
начиная со знакомых.

Адаптер говорит только с одним: пока открыта труба, телефон к нему не подключится, и наоборот."""

from __future__ import annotations

import asyncio
import os
import re
import socket
from typing import Callable, Optional

from station_elm import CarError, Elm

HCI, OURS = "/org/bluez/hci0", "/ru/robbox/car"
ADAPTER, DEVICE, GATT = "org.bluez.Adapter1", "org.bluez.Device1", "org.bluez.GattCharacteristic1"
SPP = "00001101-0000-1000-8000-00805f9b34fb"
#: ``AF_BLUETOOTH`` и ``BTPROTO_RFCOMM``: в Питоне колонки этих имён нет.
_BLUETOOTH, _RFCOMM = 31, 3
#: Как такие адаптеры зовутся в эфире. По имени же колонка отличает его от телефона.
_NAMES = re.compile(r"obd|elm.?327|v-?link|vgate|\bi-?car\b|veepeak|konnwei|\bkw ?9\d\d|carista|viecar|scan ?tool"
                    r"|scan ?x|rokodil|lelink|car ?scanner|torque", re.I)
PINS = ("1234", "0000", "6789", "1111")
#: Столько ищем в эфире, ждём сопряжения и соединения, с. Имя старые адаптеры отдают только в самом конце поиска.
#: Столько включается радио самой колонки.
FIND_S, PAIR_S, JOIN_S, WAKE_S = 24, 25.0, 20.0, 10
#: Столько ждём, что отзовётся порт, с: рядом хватает и двух. Сам Linux ждёт двадцать, а потом говорит «ещё соединяюсь»
#: (115): 31.12 это сошло за отказ, искать начинали с начала, и «машину не слышу» звучало через полминуты.
CALL_S = 8
#: Где у адаптеров с Bluetooth LE труба: первые знаки службы. Прочие пробуем после них, а общие для всех — никогда.
_TUBES = ("0000fff0", "0000ffe0", "000018f0", "e7810a71", "6e400001", "0000ffb0", "0000ae00")
_NOT_TUBES = ("00001800", "00001801", "0000180a", "0000180f", "0000fe59")
#: Не отозвался: так это зовёт BlueZ — и номера ошибок самого Linux (вышло время, выключен, не достать, вышло наше время).
_FAR = re.compile(r"page.?timeout|host is down|no route|timed? ?out|connectionattemptfailed", re.I)
_AWAY = (110, 112, 113, 115)
#: Дело не в адаптере: Bluetooth самой колонки ещё поднимается (30.12, сразу после включения).
_NOT_YET = re.compile(r"NotReady|not.?powered|create.?socket", re.I)


def is_adapter(name: str) -> bool:
    return bool(_NAMES.search(name or ""))


class AirError(Exception):
    """BlueZ отказал: имя ошибки и его слова."""


class Air:
    """BlueZ: вызовы, свойства и то, о чём он спрашивает сам, — код для адаптера и готовая труба к нему."""

    def __init__(self) -> None:
        self._bus, self.pin = None, PINS[0]
        self._tubes: asyncio.Queue = asyncio.Queue()
        #: Кому отдать байты характеристики: её путь → труба.
        self.heard: dict = {}

    async def _open(self):
        if self._bus and self._bus.connected:
            return self._bus
        from dbus_next import BusType  # noqa: PLC0415
        from dbus_next.aio import MessageBus  # noqa: PLC0415

        self._bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()
        self._bus.add_message_handler(self._came)
        await self.call("/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s", "type='signal',"
                        "sender='org.bluez',interface='org.freedesktop.DBus.Properties',"
                        f"member='PropertiesChanged',arg0='{GATT}'", to="org.freedesktop.DBus")
        # агент только для сопряжений, которые начали мы: телефонам отвечает прежний, заводской
        await self.call("/org/bluez", "org.bluez.AgentManager1", "RegisterAgent", "os", OURS, "KeyboardDisplay")
        return self._bus

    async def call(self, path: str, interface: str, member: str, signature: str = "", *body, wait: float = 10.0,
                   to: str = "org.bluez") -> list:
        from dbus_next import Message, MessageType  # noqa: PLC0415

        bus = await self._open() if to == "org.bluez" and member != "RegisterAgent" else self._bus
        call = Message(destination=to, path=path, interface=interface, member=member, signature=signature,
                       body=[self._wrapped(part) if isinstance(part, dict) else part for part in body])
        try:
            reply = await asyncio.wait_for(bus.call(call), wait)
        except asyncio.TimeoutError as exc:
            raise AirError(f"{member}: timeout") from exc
        if reply.message_type is MessageType.ERROR:
            raise AirError(f"{member}: {reply.error_name} {reply.body[0] if reply.body else ''}".strip())
        return reply.body

    @staticmethod
    def _wrapped(options: dict) -> dict:
        from dbus_next import Variant  # noqa: PLC0415

        return {name: Variant({bool: "b", str: "s", int: "q"}[type(value)], value) for name, value in options.items()}

    async def power(self) -> None:
        """Включить радио колонки."""
        from dbus_next import Variant  # noqa: PLC0415

        await self.call(HCI, "org.freedesktop.DBus.Properties", "Set", "ssv", ADAPTER, "Powered", Variant("b", True))

    async def objects(self) -> dict:
        """Всё, что BlueZ знает: ``{путь: {интерфейс: {свойство: значение}}}``."""
        told = (await self.call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"))[0]
        return {path: {interface: {name: value.value for name, value in properties.items()}
                       for interface, properties in interfaces.items()} for path, interfaces in told.items()}

    def _came(self, msg):
        """Сообщение шины → ответ BlueZ, если спрашивал он."""
        from dbus_next import Message, MessageType  # noqa: PLC0415

        if msg.message_type is MessageType.SIGNAL and msg.path in self.heard and msg.body[0] == GATT:
            if "Value" in msg.body[1]:
                self.heard[msg.path](bytes(msg.body[1]["Value"].value))
            return None
        if msg.message_type is not MessageType.METHOD_CALL or msg.path != OURS:
            return None
        if msg.member == "RequestPinCode":
            return Message.new_method_return(msg, "s", [self.pin])
        if msg.member == "RequestPasskey":
            return Message.new_method_return(msg, "u", [int(self.pin)])
        if msg.member == "NewConnection":
            self._tubes.put_nowait(msg.unix_fds[msg.body[1]])
        return Message.new_method_return(msg)  # остальное — «согласен?»: сопряжение начали мы сами

    async def serial(self, path: str) -> int:
        """Последовательный порт там, где его находит BlueZ, — не на первом канале. Профиль живёт, пока жива шина:
        второй раз — отказ, и это не ошибка."""
        while not self._tubes.empty():
            os.close(self._tubes.get_nowait())
        try:
            await self.call("/org/bluez", "org.bluez.ProfileManager1", "RegisterProfile", "osa{sv}", OURS, SPP, {
                "Name": "Car", "Role": "client", "RequireAuthentication": False, "RequireAuthorization": False})
        except AirError as exc:
            if "AlreadyExists" not in str(exc) and "already registered" not in str(exc):
                raise
        for _ in range(5):
            try:
                await self.call(path, DEVICE, "ConnectProfile", "s", SPP, wait=JOIN_S)
                break
            except AirError as exc:
                if "InProgress" not in str(exc):  # BlueZ ещё дочитывает список услуг
                    raise
                await asyncio.sleep(1)
        return await asyncio.wait_for(self._tubes.get(), 5.0)


def by_channel(address: str, channel: int = 1) -> int:
    """Последовательный порт напрямую: у дешёвых адаптеров список услуг бывает пуст, а порт почти всегда первый. Питон
    колонки собран без Bluetooth, поэтому ``connect`` зовём у libc."""
    import ctypes  # noqa: PLC0415
    import struct  # noqa: PLC0415

    port = socket.socket(_BLUETOOTH, socket.SOCK_STREAM, _RFCOMM)
    port.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", CALL_S, 0))
    place = struct.pack("=H6sBx", _BLUETOOTH, bytes.fromhex(address.replace(":", ""))[::-1], channel)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.connect(port.fileno(), place, len(place)):
        code = ctypes.get_errno()
        port.close()
        raise OSError(code, os.strerror(code))
    return port.detach()


def channel_of(fd: int) -> int:
    """На каком канале открылась труба: в другой раз — сразу туда."""
    import ctypes  # noqa: PLC0415

    place, size = ctypes.create_string_buffer(10), ctypes.c_uint(10)
    return 1 if ctypes.CDLL(None).getpeername(fd, place, ctypes.byref(size)) else place.raw[8] or 1


class Serial:
    """Труба обычного Bluetooth."""

    def __init__(self, fd: int) -> None:
        self._fd, self._bytes = fd, asyncio.Queue()
        os.set_blocking(fd, False)
        os.set_inheritable(fd, False)  # колонка обновляется через exec: новый хост не должен держать старую трубу
        asyncio.get_running_loop().add_reader(fd, self._came)

    def _came(self) -> None:
        try:
            data = os.read(self._fd, 4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            asyncio.get_running_loop().remove_reader(self._fd)
        self._bytes.put_nowait(data)

    async def read(self) -> bytes:
        return await self._bytes.get()

    async def write(self, data: bytes) -> None:
        try:
            os.write(self._fd, data)
        except OSError as exc:
            raise CarError("adapter", f"связь оборвалась: {exc}") from exc

    async def close(self) -> None:
        """Повесить трубку. Просто закрыть файл мало: BlueZ держит на него вторую ссылку, и адаптер остался бы занят."""
        if self._fd >= 0:
            asyncio.get_running_loop().remove_reader(self._fd)
            line, self._fd = socket.socket(_BLUETOOTH, socket.SOCK_STREAM, _RFCOMM, fileno=self._fd), -1
            try:
                line.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # на том конце повесили раньше
            line.close()


class Tube:
    """Труба Bluetooth LE: ``into`` — куда писать, ``out`` — откуда приходит."""

    MOST = 20

    def __init__(self, air: Air, device: str, into: str, out: str) -> None:
        self._air, self._device, self._into, self._out, self._bytes = air, device, into, out, asyncio.Queue()

    async def open(self) -> None:
        self._air.heard[self._out] = self._bytes.put_nowait
        await self._air.call(self._out, GATT, "StartNotify")

    async def read(self) -> bytes:
        return await self._bytes.get()

    async def write(self, data: bytes) -> None:
        try:
            for start in range(0, len(data), self.MOST):
                await self._air.call(self._into, GATT, "WriteValue", "aya{sv}", data[start:start + self.MOST], {})
        except AirError as exc:
            raise CarError("adapter", str(exc)) from exc

    async def leave(self) -> None:
        """Не та пара: отпустить её, с адаптера не уходя."""
        self._air.heard.pop(self._out, None)
        try:
            await self._air.call(self._out, GATT, "StopNotify")
        except AirError:
            pass  # и так не слушали

    async def close(self) -> None:
        await self.leave()
        try:
            await self._air.call(self._device, DEVICE, "Disconnect")
        except AirError:
            pass  # уже далеко


class Link:
    """Адаптер машины: найти, спарить, соединить."""

    def __init__(self, air, log: Callable[[str], None], *, channel=by_channel, serial=Serial, which=channel_of,
                 pause=asyncio.sleep) -> None:
        self._air, self._log, self._channel, self._serial, self._pause = air, log, channel, serial, pause
        self._which = which
        #: С кем соединились, какой он породы и на каком канале его порт: это и помнить.
        self.address, self.low_energy, self.channel = "", False, 1

    async def open(self, known: str = "", low_energy: bool = False, channel: int = 1) -> Elm:
        """Соединиться и убедиться, что это он. ``known`` — адрес того, с кем говорили раньше, ``channel`` — где тогда
        был его порт."""
        self.channel = channel if known else 1
        try:
            await self._radio()
            try:
                return await self._opened(known, low_energy)
            except CarError as exc:
                if exc.kind != "radio":
                    raise
                self._log(f"🚗 Bluetooth колонки ещё поднимается: {exc}")
                await self._pause(3)
                await self._radio()
                return await self._opened(known, low_energy)
        except AirError as exc:
            raise CarError("absent" if _FAR.search(str(exc)) else "radio", str(exc)) from exc

    async def _radio(self) -> None:
        """Радио колонки включено. После перезагрузки оно поднимается не сразу: 30.12 она спросила раньше времени и
        решила, что адаптер забыл ключ, — и зря забыла его сама."""
        for _ in range(WAKE_S):
            if (await self._air.objects()).get(HCI, {}).get(ADAPTER, {}).get("Powered"):
                return
            try:
                await self._air.power()
            except AirError as exc:
                self._log(f"🚗 радио не включилось: {exc}")
            await self._pause(1)
        raise CarError("radio", "Bluetooth колонки не включается")

    async def _opened(self, known: str, low_energy: bool) -> Elm:
        elm = await self._straight(known) if known and not low_energy else None
        if elm:
            self.address, self.low_energy = known, False
            return elm
        path, device = await self._find(known)
        try:
            elm = await self._joined(path, device)
        except CarError as exc:
            if not known or exc.kind != "busy":
                raise
            path, device = await self._afresh(path, known, exc)
            elm = await self._joined(path, device)
        self.address = device["Address"]
        return elm

    async def _joined(self, path: str, device: dict) -> Elm:
        """Соединиться тем способом, какой у него есть. Не сказал какой (30.12 живой «OBDII»: ни класса, ни служб, а умеет
        оба) — постучаться в обычный порт: не отзовётся — значит, LE."""
        ways = _ways(device)
        if not ways:
            try:
                elm = await self._straight(device["Address"])
            except CarError:
                ways = [True]
            else:
                self.low_energy, ways = False, [False, True]
                if elm:
                    return elm
        for low_energy in ways:
            self.low_energy = low_energy
            try:
                return await (self._low_energy if low_energy else self._classic)(path, device)
            except (AirError, CarError) as exc:
                if low_energy is ways[-1]:
                    raise
                self._log(f"🚗 обычным Bluetooth не вышло: {exc}; пробую LE")
        raise AssertionError  # способ есть всегда

    async def _afresh(self, path: str, known: str, why: CarError) -> tuple:
        """Знакомый, а не пускает: один из двоих забыл ключ. Забыть и самой, а потом найти его как в первый раз."""
        self._log(f"🚗 знакомлюсь заново: {why}")
        try:
            await self._air.call(HCI, ADAPTER, "RemoveDevice", "o", path)
            await self._pause(3)  # пока прошлое соединение не закрылось, новое сорвётся
            return await self._find(known)
        except (AirError, CarError) as exc:
            self._log(f"🚗 заново не вышло: {exc}")
            raise why from exc

    async def _straight(self, address: str) -> Optional[Elm]:
        """Прежний адаптер — сразу по адресу, без поиска: секунды вместо полуминуты. ``None`` — так не пускает: после
        перезагрузки колонка могла забыть ключ, и он просит спариться заново."""
        try:
            fd = await asyncio.to_thread(self._channel, address, self.channel)
        except OSError as exc:
            if exc.errno in _AWAY:
                raise CarError("absent", str(exc)) from exc
            self._log(f"🚗 сразу не пустил: {exc}")
            return None
        return await self._proven(fd)

    async def _proven(self, fd: int) -> Optional[Elm]:
        """Труба открыта; ELM327 ли на том конце."""
        elm = Elm(self._serial(fd), self._log)
        if await elm.hello():
            return elm
        await elm.pipe.close()
        return None

    # ---------------------------------------------------------------- найти

    async def _find(self, known: str) -> tuple:
        """Путь адаптера в BlueZ и что тот о нём знает. Кого уже видит — сразу, иначе ищем в эфире."""
        seen = _pick(await self._air.objects(), known)
        if seen:
            return seen
        # без фильтра BlueZ молчит о тех LE, что не назвались «меня можно найти»: у дешёвых этой метки бывает и нет
        await self._air.call(HCI, ADAPTER, "SetDiscoveryFilter", "a{sv}", {"Transport": "auto"})
        try:
            await self._air.call(HCI, ADAPTER, "StartDiscovery")
        except AirError as exc:
            if "InProgress" not in str(exc):
                raise
        objects: dict = {}
        try:
            for _ in range(FIND_S):
                await self._pause(1)
                objects = await self._air.objects()
                seen = _pick(objects, known)
                if seen:
                    return seen
        finally:
            try:
                await self._air.call(HCI, ADAPTER, "StopDiscovery")
            except AirError as exc:
                self._log(f"🚗 поиск не остановился: {exc}")
        seen = _pick(objects, "")  # прежнего нет — может быть, купили другой
        if not seen:
            around = [faces[DEVICE].get("Name", "") for faces in objects.values() if DEVICE in faces]
            self._log(f"🚗 адаптера нет; рядом «{', '.join(filter(None, around)) or 'никого'}»")
            raise CarError("absent")
        return seen

    # ---------------------------------------------------------------- обычный Bluetooth

    async def _classic(self, path: str, device: dict) -> Elm:
        if not device.get("Paired"):
            await self._pair(path)
        why = ""
        for way in (lambda: asyncio.to_thread(self._channel, device["Address"], 1), lambda: self._air.serial(path)):
            try:
                fd = await way()
                self.channel = self._which(fd)
                elm = await self._proven(fd)
            except (AirError, OSError, asyncio.TimeoutError) as exc:
                why = f"{type(exc).__name__}: {exc}"
                self._log(f"🚗 порт не открылся: {why}")
                if getattr(exc, "errno", None) in _AWAY:  # его нет рядом, а не порт закрыт: другой способ не поможет
                    raise CarError("absent", why) from exc
                continue
            if elm:
                return elm
            why = "порт открыт, а отвечает не ELM327"
        raise CarError("radio" if _NOT_YET.search(why) else "absent" if _FAR.search(why) else "busy", why)

    async def _pair(self, path: str) -> None:
        """Сопряжение. Старые адаптеры спрашивают код; новым хватает согласия. Попытка срывается и без причины — той же
        ещё раз: прошлое, оборванное соединение ещё не закрылось."""
        why, codes, slips = "", list(PINS), 2
        while codes:
            self._air.pin = codes[0]
            try:
                await self._air.call(path, DEVICE, "Pair", wait=PAIR_S)
                self._log("🚗 адаптер спарен")
                return
            except AirError as exc:
                why = str(exc)
                self._log(f"🚗 не спарился: {why}")
            if "AlreadyExists" in why:
                return
            if re.search("AuthenticationFailed|AuthenticationRejected", why):
                codes.pop(0)  # код не тот
            elif slips > 0 and re.search("AuthenticationCanceled|InProgress|Pair: timeout", why):
                slips -= 2 if "timeout" in why else 1  # ждать полминуты больше двух раз человек не станет
                await self._quietly(path, "CancelPairing")
            else:
                break
            await self._pause(2)
        raise CarError("absent" if _FAR.search(why) else "busy", why)

    async def _quietly(self, path: str, member: str) -> None:
        """Попросить об устройстве, не огорчаясь отказу: оно уже далеко или просить не о чем."""
        try:
            await self._air.call(path, DEVICE, member)
        except AirError as exc:
            self._log(f"🚗 {exc}")

    # ---------------------------------------------------------------- Bluetooth LE

    async def _low_energy(self, path: str, device: dict) -> Elm:
        if not device.get("Connected"):
            await self._air.call(path, DEVICE, "Connect", wait=JOIN_S)
        objects: dict = {}
        for _ in range(int(JOIN_S)):
            objects = await self._air.objects()
            if objects.get(path, {}).get(DEVICE, {}).get("ServicesResolved"):
                break
            await self._pause(1)
        for into, out in _pairs(objects, path):
            tube = Tube(self._air, path, into, out)
            elm = Elm(tube, self._log)
            try:
                await tube.open()
                if await elm.hello():
                    return elm
            except AirError as exc:
                self._log(f"🚗 характеристика не слушает: {exc}")
            await tube.leave()
        await self._quietly(path, "Disconnect")
        raise CarError("busy", "ни одна характеристика не отвечает как ELM327")


def _ways(device: dict) -> list:
    """Каким способом соединяться: ``False`` — обычный Bluetooth, ``True`` — LE; пусто — по нему не видно."""
    if "Class" in device or SPP in device.get("UUIDs", ()):
        return [False]
    return [True] if device.get("AddressType") == "random" else []


def _pick(objects: dict, known: str) -> Optional[tuple]:
    """Адаптер среди устройств: прежний (``known``), а без него — чьё имя похоже, кто слышен сейчас и ближе."""
    devices = [(path, faces[DEVICE]) for path, faces in objects.items() if DEVICE in faces]
    if known:
        return next((one for one in devices if one[1].get("Address") == known), None)
    alike = [(path, device) for path, device in devices
             if is_adapter(device.get("Name", "")) and ("RSSI" in device or device.get("Connected"))]
    return max(alike, key=lambda one: one[1].get("RSSI", 0)) if alike else None


def _pairs(objects: dict, device: str) -> list:
    """Пары «куда писать, откуда слушать» одной службы: знакомые службы — первыми."""
    services = {path: faces["org.bluez.GattService1"]["UUID"].lower() for path, faces in objects.items()
                if path.startswith(device + "/") and "org.bluez.GattService1" in faces}
    pairs = []
    for service, uuid in services.items():
        if uuid.startswith(_NOT_TUBES):
            continue
        rank = next((place for place, known in enumerate(_TUBES) if uuid.startswith(known)), len(_TUBES))
        flags = {path: set(faces[GATT].get("Flags", ())) for path, faces in objects.items()
                 if path.startswith(service + "/") and GATT in faces}
        outs = [path for path, able in flags.items() if able & {"notify", "indicate"}]
        intos = [path for path, able in flags.items() if able & {"write", "write-without-response"}]
        pairs += [(rank, into == out and len(outs) + len(intos) > 2, into, out) for out in outs for into in intos]
    return [(into, out) for _, _, into, out in sorted(pairs)]
