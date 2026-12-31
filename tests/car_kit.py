"""Машина и адаптер ELM327 понарошку: на той же строке отвечают то же, что настоящие. Ими же проверяли настоящий
Bluetooth: байты те же, а трубу держит BlueZ."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

#: Обычная бензиновая машина на ходу: двигатель прогрет, 90 км/ч, бак наполовину.
CRUISE = {0x01: "00076500", 0x04: "4D", 0x05: "82", 0x0B: "2D", 0x0C: "23F0", 0x0D: "5A", 0x0F: "41", 0x10: "0640",
          0x1F: "0E10", 0x21: "0000", 0x2F: "7A", 0x31: "03E8", 0x42: "3714", 0x46: "23", 0x51: "01", 0x5C: "87"}


class Car:
    """Машина с адаптером. ``protocol`` — язык: 6 и 8 — CAN, 7 — CAN с длинными адресами, 3 и 5 — старая линия.
    ``errors`` и ``maybe`` — по блокам: ``{"7E8": ["P0301"]}``, ``proofs`` — самопроверки двигателя: что проверял →
    опыты, у каждого номер, единицы, значение и пределы: ``{0x21: [(0x80, 0x20, 120, 0, 100)]}``. ``lasting`` — ошибки,
    которых не стереть, ``blamed`` и ``frozen`` — стоп-кадр: какая зажгла лампу и показания, ``names`` — блок → имя."""

    def __init__(self, protocol="6", pids=None, errors=None, maybe=None, number="XTA210990Y2766389", ignition=True,
                 volts="14.1V", name="ELM327 v1.5", deaf=(), wide=False, proofs=None, lasting=None, blamed="",
                 frozen=None, names=None):
        self.protocol, self.pids, self.proofs = protocol, dict(CRUISE if pids is None else pids), proofs or {}
        self.lasting, self.blamed, self.frozen, self.names = lasting or {}, blamed, frozen or {}, names or {}
        self.errors, self.maybe, self.number = errors or {}, maybe or {}, number
        self.ignition, self.volts, self.name = ignition, volts, name
        #: Команды, которых этот адаптер не знает; что у него спросили; команда, на которой он задумался насовсем.
        self.deaf, self.asked, self.stuck = set(deaf), [], ""
        self.echo, self.spaces, self.headers = True, True, False
        self.wide = wide  # короткий адрес блока печатает четырьмя цифрами: «07E8»
        self.fixed = ""  # какой язык велели, пусто — ищет сам; «A6» он понимает как «A», грузовой, — так и копия
        self.main = {"7": "18DAF110", "9": "18DAF110"}.get(protocol, "7E8" if protocol in "68" else "486B10")

    def answer(self, command: str) -> str:
        """Что напишет адаптер, без приглашения."""
        self.asked.append(command)
        said = "\r".join(self._adapter(command[2:]) if command.startswith("AT") else self._car(command))
        return f"{command}\r{said}\r\r" if self.echo else f"{said}\r\r"

    # ---------------------------------------------------------------- адаптер

    def _adapter(self, command: str) -> list:
        if command in self.deaf:
            return ["?"]
        if command == "Z":
            self.echo, self.spaces, self.headers = True, True, False
            return ["", "", self.name]
        if command == "I":
            return [self.name]
        if command == "RV":
            return [self.volts]
        if command.startswith("SP"):
            self.fixed = command[2:3].strip("0")
            return ["OK"]
        if command == "DPN":
            return [self.fixed or (f"A{self.protocol}" if self.ignition else "A0")]
        for start, name in (("E", "echo"), ("S", "spaces"), ("H", "headers")):
            if command in (f"{start}0", f"{start}1"):
                setattr(self, name, command.endswith("1"))
        return ["OK"]

    # ---------------------------------------------------------------- машина

    def _car(self, question: str) -> list:
        if not self.ignition:
            return ["SEARCHING...", "UNABLE TO CONNECT"]
        if self.fixed not in ("", self.protocol):
            return ["CAN ERROR"]
        asked = bytes.fromhex(question)
        answers = {}
        if asked[0] == 0x01:
            mask = self._mask(asked[1], self.pids) if asked[1] % 0x20 == 0 else self.pids.get(asked[1])
            answers = {self.main: [bytes([0x41, asked[1]]) + bytes.fromhex(mask)]} if mask else {}
        elif asked[0] == 0x06 and self.protocol in "6789" and self.proofs:
            if asked[1] % 0x20 == 0:
                rows = bytes([asked[1]]) + bytes.fromhex(self._mask(asked[1], self.proofs))
            else:
                rows = b"".join(bytes([asked[1], test, units]) + b"".join(number.to_bytes(2, "big", signed=number < 0)
                                                                          for number in numbers)
                                for test, units, *numbers in self.proofs.get(asked[1], ()))
            answers = {self.main: [b"\x46" + rows]} if len(rows) > 1 else {}
        elif asked[0] in (0x03, 0x07):
            for ecu, codes in (self.errors if asked[0] == 0x03 else self.maybe or {self.main: []}).items():
                answers[ecu] = self._codes(asked[0] + 0x40, codes)
        elif question == "020200":
            answers = {self.main: [b"\x42\x02\0" + (self._codes(0, [self.blamed])[0][2:4] if self.blamed else b"\0\0")]}
        elif asked[0] == 0x02 and asked[1] in self.frozen:
            answers = {self.main: [bytes([0x42, asked[1], 0]) + bytes.fromhex(self.frozen[asked[1]])]}
        elif question == "0A" and self.lasting:
            answers = {ecu: self._codes(0x4A, codes) for ecu, codes in self.lasting.items()}
        elif question == "090A":
            answers = {ecu: [b"\x49\x0A\x01" + name.encode().ljust(20, b"\0")] for ecu, name in self.names.items()}
        elif question == "0902":
            answers = {self.main: self._number()}
        lines = [line for ecu, parts in answers.items() for part in parts for line in self._frames(ecu, part)]
        first = ["SEARCHING..."] if question == "0100" else []
        return first + (lines or ["NO DATA"])

    def _mask(self, first: int, asks: dict) -> str:
        """Карта: на какие вопросы этого режима машина отвечает. Последний номер в ней — есть ли и следующая."""
        known = set(asks) | {0x20 * place for place in range(1, 8) if any(number > 0x20 * place for number in asks)}
        bits = sum(1 << (32 - pid + first) for pid in known if first < pid <= first + 0x20)
        return f"{bits:08X}" if bits else ""

    def _codes(self, mode: int, codes: list) -> list:
        packed = b"".join(bytes(["PCBU".index(code[0]) << 6 | int(code[1]) << 4 | int(code[2], 16),
                                 int(code[3:], 16)]) for code in codes)
        if self.protocol in "6789":
            return [bytes([mode, len(codes)]) + packed]
        parts = [packed[start:start + 6].ljust(6, b"\0") for start in range(0, len(packed) or 1, 6)]
        return [bytes([mode]) + part for part in parts]

    def _number(self) -> list:
        if self.protocol in "6789":
            return [b"\x49\x02\x01" + self.number.encode()]
        whole = self.number.encode().rjust(20, b"\0")
        return [bytes([0x49, 0x02, place + 1]) + whole[4 * place:4 * place + 4] for place in range(5)]

    def _frames(self, ecu: str, payload: bytes) -> list:
        if self.protocol not in "6789":
            body = bytes.fromhex(ecu) + payload
            return [self._line("", body + bytes([sum(body) & 0xFF]))]
        if len(payload) < 8:
            return [self._line(ecu, (bytes([len(payload)]) + payload).ljust(8, b"\xAA"))]
        frames = [bytes([0x10 | len(payload) >> 8, len(payload) & 0xFF]) + payload[:6]]
        for place, start in enumerate(range(6, len(payload), 7), 1):
            frames.append((bytes([0x20 | place % 16]) + payload[start:start + 7]).ljust(8, b"\xAA"))
        return [self._line(ecu, frame) for frame in frames]

    def _line(self, ecu: str, data: bytes) -> str:
        ecu = ecu.zfill(4) if ecu and self.wide else ecu
        parts = ([ecu] if ecu else []) + [f"{byte:02X}" for byte in data]
        return " ".join(parts) + " " if self.spaces else "".join(parts)


class Pipe:
    """Труба к такому адаптеру: ответ приходит кусками, как по Bluetooth."""

    def __init__(self, car: Car, piece: int = 7) -> None:
        self.car, self.closed, self._piece, self._rest = car, False, piece, b""
        self._came: asyncio.Queue = asyncio.Queue()

    async def write(self, data: bytes) -> None:
        if self.closed:
            raise RuntimeError("пишут в закрытую трубу")
        self._rest += data
        while b"\r" in self._rest:
            command, _, self._rest = self._rest.partition(b"\r")
            command = command.decode()
            if self.car.stuck:  # любой знак обрывает его раздумья
                said, self.car.stuck = "STOPPED\r\r", ""
            elif not command:
                said = ""
            else:
                said = self.car.answer(command)
                if self.car.stuck == command:
                    continue
            self.say(said + ">")

    def say(self, words: str) -> None:
        raw = words.encode()
        for start in range(0, len(raw), self._piece):
            self._came.put_nowait(raw[start:start + self._piece])

    def cut(self) -> None:
        """Связь оборвалась."""
        self._came.put_nowait(b"")

    async def read(self) -> bytes:
        return await self._came.get()

    async def close(self) -> None:
        self.closed = True
