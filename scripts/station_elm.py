"""Адаптер ELM327 в разъёме OBD2: вопрос машине → её ответ числами. Только чтение: команд, которые что-то в машине
меняют, здесь нет.

Трубу по Bluetooth даёт :mod:`station_car_link`, словами отвечает :mod:`station_car`. Команды адаптера — из описания
ELM327, вопросы машине — из SAE J1979.

Спрашиваем с заголовками (``ATH1``): на один вопрос отвечают и двигатель, и коробка, а без заголовков их длинные ответы
перемешаны."""

from __future__ import annotations

import asyncio
import re
from typing import Callable, NamedTuple, Optional

#: Столько ждём ответа: на обычный вопрос, на сброс адаптера и на первый вопрос машине. Первый раз адаптер перебирает
#: её языки по очереди, и на старых машинах это до двадцати секунд.
ANSWER_S, RESET_S, SEARCH_S = 5.0, 4.0, 25.0
#: Адаптер работает и от 12, и от 24 вольт. Чего в бортовой сети не бывает, то дешёвый адаптер выдумал.
VOLTS = (6.0, 32.0)
#: Языки машин по номерам ``ATSP``: 3–5 — старая линия, 6–9 — CAN. Его и называем: просьбу «начни с шестого, а нет —
#: ищи» (``ATSPA6``) копия понимает как язык «A», грузовой (30.12).
LANGUAGE = re.compile("[3-9]")
_HEX = re.compile(r"(?:[0-9A-F]{2})+")


class CarError(Exception):
    """``kind``: ``absent`` — адаптера рядом нет, ``busy`` — он есть, но не соединяется, ``adapter`` — соединился и
    молчит, ``asleep`` — сам он жив, а машина не отвечает: выключено зажигание, ``radio`` — подвёл Bluetooth колонки."""

    def __init__(self, kind: str, why: str = "") -> None:
        super().__init__(why or kind)
        self.kind = kind


class Sensor(NamedTuple):
    """Что спросить у машины (``pid``), сколько в ответе байт и что они значат."""

    pid: int
    size: int
    value: Callable[[int], float]


#: Какие самопроверки понятны: катализатор первого и второго ряда — и пропуски зажигания в цилиндрах, с первого по
#: двенадцатый. Пропуски машина считает дважды: в среднем за десять поездок и за одну.
CATALYST, CYLINDERS, MISSES = (0x21, 0x22), tuple(range(0xA2, 0xAE)), (0x0B, 0x0C)
#: Такой верхний предел — «предела нет».
_NO_LIMIT = (0x7FFF, 0xFFFF)


class Proof(NamedTuple):
    """Самопроверка двигателя: что машина мерила (``monitor``), каким опытом (``test``), что вышло и в каких пределах
    это ещё хорошо. Числа — сырые: единиц у изготовителей сотня, а важно одно — далеко ли до порога."""

    monitor: int
    test: int
    value: int
    low: int
    high: int

    @property
    def done(self) -> bool:
        """Прошла ли хоть раз с тех пор, как ошибки стирали. Нет — машина отвечает одними нулями."""
        return any(self[2:])

    @property
    def strain(self) -> float:
        """Сколько дозволенного израсходовано: 1 — ровно порог, больше — проверка не пройдена, а бесконечность — и во
        сколько раз, не сказать: бывают числа и меньше нуля."""
        spent = [self.value / self.high] if self.high > 0 and self.high not in _NO_LIMIT else []
        spent += [self.low / self.value] if self.low > 0 and self.value > 0 else []
        worst = max(0.0, *spent) if spent else 0.0
        return worst if (worst <= 1) == (self.low <= self.value <= self.high) else float("inf")


#: Что вокруг двигателя было в миг, когда загорелась лампа: эти показания машина запоминает вместе с ошибкой.
FROZEN = ("speed", "rpm", "load", "coolant", "intake", "pressure", "air", "throttle", "short_trim", "long_trim", "runs")
#: Самопроверки, о которых машина говорит «ещё не закончила»: по битам ответа — у бензинового двигателя и у дизеля.
_ALWAYS = ("misfire", "fuel", "parts")
_PETROL = ("catalyst", "cat_heat", "vapour", "second_air", "filter", "oxygen", "oxygen_heat", "egr")
_DIESEL = ("catalyst", "nox", "", "boost", "", "oxygen", "soot", "egr")


def _percent(raw: int) -> float:
    return raw * 100 / 255


def _trim(raw: int) -> float:
    return raw * 100 / 128 - 100


def _oxygen(raw: int) -> float:
    return (raw >> 8) / 200


#: Температуры — в градусах, ``air`` — воздух в двигатель, г/с, ``pressure`` — давление во впуске, ``around`` — снаружи,
#: ``rail`` — топлива перед форсунками, кПа, ``burn`` — расход, л/ч, ``runs`` — секунды с запуска, ``lamp_km`` и
#: ``clear_km`` — сколько проехали с лампой «чек» и с тех пор, как ошибки стёрли. ``…_trim`` — на сколько процентов
#: машина льёт больше задуманного: сейчас и по привычке, ``_2`` — второй ряд цилиндров. ``before_cat`` и ``after_cat`` —
#: датчики кислорода до и после катализатора, В, ``lambda`` — какой смеси она хочет: 1 — ровно столько воздуха, сколько
#: нужно, а ``loop`` — держит ли её по датчику: 2 — да. ``fill`` — сколько воздуха в цилиндрах против полного,
#: ``pedal`` — педаль, ``opens`` — какой заслонку велено держать, ``egr`` и ``purge`` — сколько пускают назад выхлопа и
#: паров бензина, %. Дальше — что отвечают немногие: ``torque`` — сколько двигатель тянет, а ``asked`` — сколько просит
#: водитель, % от наибольшего (``torque_top``, Н·м); ``mix_1`` и ``mix_volts`` — смесь по широкополосному датчику, двух
#: разных пород; ``warmups``, ``lamp_min`` и ``clear_min`` — прогревы и минуты с лампой и с очистки; ``gear`` — во
#: сколько раз понижает коробка.
SENSORS = {
    "loop": Sensor(0x03, 2, lambda raw: raw >> 8),
    "load": Sensor(0x04, 1, _percent),
    "coolant": Sensor(0x05, 1, lambda raw: raw - 40),
    "short_trim": Sensor(0x06, 1, _trim),
    "long_trim": Sensor(0x07, 1, _trim),
    "short_trim_2": Sensor(0x08, 1, _trim),
    "long_trim_2": Sensor(0x09, 1, _trim),
    "pressure": Sensor(0x0B, 1, float),
    "rpm": Sensor(0x0C, 2, lambda raw: raw / 4),
    "speed": Sensor(0x0D, 1, float),
    "timing": Sensor(0x0E, 1, lambda raw: raw / 2 - 64),
    "intake": Sensor(0x0F, 1, lambda raw: raw - 40),
    "air": Sensor(0x10, 2, lambda raw: raw / 100),
    "throttle": Sensor(0x11, 1, _percent),
    "before_cat": Sensor(0x14, 2, _oxygen),
    "after_cat": Sensor(0x15, 2, _oxygen),
    "runs": Sensor(0x1F, 2, float),
    "lamp_km": Sensor(0x21, 2, float),
    "rail": Sensor(0x23, 2, lambda raw: raw * 10),
    "egr": Sensor(0x2C, 1, _percent),
    "purge": Sensor(0x2E, 1, _percent),
    "fuel": Sensor(0x2F, 1, _percent),
    "clear_km": Sensor(0x31, 2, float),
    "around": Sensor(0x33, 1, float),
    "cat_heat": Sensor(0x3C, 2, lambda raw: raw / 10 - 40),
    "volts": Sensor(0x42, 2, lambda raw: raw / 1000),
    "fill": Sensor(0x43, 2, _percent),
    "lambda": Sensor(0x44, 2, lambda raw: raw / 32768),
    "outside": Sensor(0x46, 1, lambda raw: raw - 40),
    "pedal": Sensor(0x49, 1, _percent),
    "opens": Sensor(0x4C, 1, _percent),
    "fuel_kind": Sensor(0x51, 1, float),
    "oil": Sensor(0x5C, 1, lambda raw: raw - 40),
    "burn": Sensor(0x5E, 2, lambda raw: raw / 20),
    "mileage": Sensor(0xA6, 4, lambda raw: raw / 10),
    "fuel_press": Sensor(0x0A, 1, lambda raw: raw * 3),
    "rail_vacuum": Sensor(0x22, 2, lambda raw: raw * 0.079),
    "egr_error": Sensor(0x2D, 1, _trim),
    "warmups": Sensor(0x30, 1, float),
    "mix_volts": Sensor(0x24, 4, lambda raw: (raw >> 16) / 32768),
    "mix_1": Sensor(0x34, 4, lambda raw: (raw >> 16) / 32768),
    "cat_heat_2": Sensor(0x3D, 2, lambda raw: raw / 10 - 40),
    "cat_out": Sensor(0x3E, 2, lambda raw: raw / 10 - 40),
    "throttle_rel": Sensor(0x45, 1, _percent),
    "throttle_b": Sensor(0x47, 1, _percent),
    "pedal_2": Sensor(0x4A, 1, _percent),
    "lamp_min": Sensor(0x4D, 2, float),
    "clear_min": Sensor(0x4E, 2, float),
    "ethanol": Sensor(0x52, 1, _percent),
    "rail_abs": Sensor(0x59, 2, lambda raw: raw * 10),
    "pedal_rel": Sensor(0x5A, 1, _percent),
    "hybrid": Sensor(0x5B, 1, _percent),
    "injects": Sensor(0x5D, 2, lambda raw: raw / 128 - 210),
    "asked": Sensor(0x61, 1, lambda raw: raw - 125),
    "torque": Sensor(0x62, 1, lambda raw: raw - 125),
    "torque_top": Sensor(0x63, 2, float),
    "gear": Sensor(0xA4, 4, lambda raw: (raw & 0xFFFF) / 1000),
}
#: Это не показания: карты вопросов, лампа с самопроверками, стоп-кадр, где какие датчики и по какому стандарту машина.
_NOT_READINGS = frozenset((0x01, 0x02, 0x13, 0x1C, 0x1D, 0x1E, 0x41, 0x4F, 0x50, *range(0, 0x100, 0x20)))


def frames(lines: list, protocol: str) -> dict:
    """Строки адаптера → что сказал каждый блок машины: ``{блок: [ответ, …]}``. Строки не из цифр («SEARCHING…», «NO
    DATA») и ответы, от которых дошло не всё, пропадают.

    ``protocol`` — номер языка из ``ATDPN``: с 6 по C — CAN, прочие старше, и длинный ответ они присылают порознь.
    Короткий адрес блока в CAN — три цифры, но адаптер-копия печатает и четыре, «07E8»: 30.12 машина отвечала, а
    колонка велела включить зажигание. Байты — всегда парами, поэтому лишний ноль виден по длине строки."""
    can = protocol in "6789ABC"
    digits = (8 if protocol in "79" else 3) if can else 6
    said, long = {}, {}
    for line in lines:
        line = line.replace(" ", "").upper()
        if digits == 3 and len(line) % 2 == 0:
            line = line.removeprefix("0")
        ecu, body = line[:digits], line[digits:]
        if not re.fullmatch("[0-9A-F]+", ecu) or not _HEX.fullmatch(body):
            continue
        data = bytes.fromhex(body)
        if not can:
            said.setdefault(ecu[4:], []).append(data[:-1])  # последний байт — контрольная сумма
            continue
        kind, low = data[0] >> 4, data[0] & 15
        if kind == 0:
            said.setdefault(ecu, []).append(data[1:1 + low])
        elif kind == 1 and len(data) > 2:
            long[ecu] = [low << 8 | data[1], 1, data[2:]]
        elif kind == 2 and ecu in long and long[ecu][1] % 16 == low:
            long[ecu][1] += 1
            long[ecu][2] += data[1:]
            if len(long[ecu][2]) >= long[ecu][0]:
                whole, _, parts = long.pop(ecu)
                said.setdefault(ecu, []).append(parts[:whole])
    return said


def codes(said: dict, mode: int, protocol: str) -> list:
    """Ответы на вопрос об ошибках (``03`` или ``07``) → «P0301»: по порядку и без повторов."""
    found = []
    for answer in (answer for ecu in sorted(said) for answer in said[ecu]):
        if answer[:1] != bytes([mode + 0x40]):
            continue
        pairs = answer[2 if protocol in "6789ABC" else 1:]  # в CAN перед ошибками стоит их число
        found += [_code(high, low) for high, low in zip(pairs[::2], pairs[1::2]) if high or low]
    return list(dict.fromkeys(found))


def _code(high: int, low: int) -> str:
    return f"{'PCBU'[high >> 6]}{high >> 4 & 3}{high & 15:X}{low:02X}"


class Elm:
    """Разговор с одним адаптером. ``pipe`` — труба: ``write(байты)``, ``read()`` (пусто — оборвалась)."""

    def __init__(self, pipe, log: Callable[[str], None]) -> None:
        self.pipe, self._log = pipe, log
        #: Кем назвался и на каком языке говорит машина.
        self.name, self.protocol = "", ""
        self._rest, self._known, self._fixed = b"", set(), False
        #: О каких самопроверках машина умеет рассказать; ``None`` — ещё не спрашивали.
        self._monitors: Optional[set] = None

    # ---------------------------------------------------------------- адаптер

    async def ask(self, command: str, wait: float = ANSWER_S) -> list:
        """Строки ответа. Не договорил за ``wait`` — прерываем: любой знак обрывает поиск, и он снова слушает."""
        await self.pipe.write(command.encode("ascii") + b"\r")
        said = await self._heard(wait)
        if said is None:
            await self.pipe.write(b"\r")
            if await self._heard(2.0) is None:
                raise CarError("adapter", f"молчит на {command}")
            return []
        lines = [line.strip() for line in re.split(r"[\r\n]+", said)]
        return [line for line in lines if line and line != command]

    async def _heard(self, wait: float) -> Optional[str]:
        """Всё, что он сказал до приглашения ``>``; ``None`` — не договорил."""
        clock = asyncio.get_running_loop().time
        until = clock() + wait
        while b">" not in self._rest:
            try:
                chunk = await asyncio.wait_for(self.pipe.read(), max(until - clock(), 0.001))
            except asyncio.TimeoutError:
                return None
            if not chunk:
                raise CarError("adapter", "связь оборвалась")
            self._rest += chunk
        said, _, self._rest = self._rest.partition(b">")
        return said.replace(b"\0", b"").decode("ascii", "replace")

    async def hello(self) -> bool:
        """Адаптер ли это: называет себя — да. Прежние недосказанные слова пропускаем."""
        for command, wait in (("ATZ", RESET_S), ("ATI", 2.0)):
            try:
                lines = await self.ask(command, wait)
            except CarError:
                continue
            name = next((line for line in lines if re.search(r"ELM|OBD|STN|\bv\d", line, re.I)), "")
            if name:
                self.name = name
                return True
        return False

    async def open(self, language: str = "") -> None:
        """Договориться, как отвечать, и спросить машину впервые. ``language`` — на чём она говорила в прошлый раз."""
        if not self.name and not await self.hello():
            raise CarError("adapter", "не назвался")
        for command in ("ATE0", "ATL0", "ATS0", "ATH1", "ATAT1"):
            await self.ask(command)
        self._fixed = bool(LANGUAGE.fullmatch(language)) and "OK" in await self.ask(f"ATSP{language}")
        if not self._fixed:
            await self.ask("ATSP0")
        self._log(f"🚗 адаптер {self.name}, спрашиваю машину")

    async def wake(self) -> None:
        """Отвечает ли машина и о чём её можно спросить."""
        lines = await self.ask("0100", SEARCH_S)
        self.protocol = (await self.ask("ATDPN") or ["0"])[-1][-1:].upper()
        before, self._known = self._known, await self._numbers(0x01, lines)
        if not self._known:
            if self._fixed:  # адаптер переставили в другую машину: пусть поищет её язык сам
                self._fixed = False
                await self.ask("ATSP0")
                return await self.wake()
            raise CarError("asleep", " | ".join(lines) or "молчит")
        if self._known != before:
            self._log(f"🚗 машина на связи: язык {self.protocol}, вопросов понимает {len(self._known)}: "
                      + bytes(sorted(self._known)).hex(" ").upper())

    async def _numbers(self, mode: int, lines: list) -> set:
        """О чём в этом режиме можно спросить: машина отвечает картами, по тридцать два номера в каждой. ``lines`` —
        первая."""
        known, first = set(), 0x00
        while True:
            answers = [answer for ecu in frames(lines, self.protocol).values() for answer in ecu]
            bits = [int.from_bytes(answer[2:6], "big") for answer in answers
                    if answer[:2] == bytes([mode + 0x40, first]) and len(answer) >= 6]
            here = {first + place for mask in bits for place in range(1, 33) if mask >> (32 - place) & 1}
            known |= here
            first += 0x20
            if first not in here or first > 0xE0:
                return known
            lines = await self.ask(f"{mode:02X}{first:02X}")

    # ---------------------------------------------------------------- машина

    async def _said(self, question: str) -> list:
        """Ответы блоков на вопрос, начиная с двигателя: у него младший адрес."""
        said = frames(await self.ask(question), self.protocol)
        good, echo = bytes([int(question[:2], 16) + 0x40]), bytes.fromhex(question[2:])
        return [answer[1 + len(echo):] for ecu in sorted(said) for answer in said[ecu]
                if answer[:1 + len(echo)] == good + echo]

    def can(self, name: str) -> bool:
        """Говорит ли машина такое показание."""
        return SENSORS[name].pid in self._known

    async def read(self, name: str) -> Optional[float]:
        """Показание из :data:`SENSORS`; ``None`` — этого машина не говорит."""
        sensor = SENSORS[name]
        if not self.can(name):
            return None
        answers = [answer for answer in await self._said(f"01{sensor.pid:02X}") if len(answer) >= sensor.size]
        return sensor.value(int.from_bytes(answers[0][:sensor.size], "big")) if answers else None

    async def lamp(self) -> bool:
        """Горит ли на панели «проверьте двигатель»."""
        return any(answer[0] & 0x80 for answer in await self._said("0101") if answer)

    async def errors(self) -> tuple:
        """Ошибки: записанные в память и те, что машина заметила, но ещё проверяет."""
        stored, fresh = [codes(frames(await self.ask(f"{mode:02X}"), self.protocol), mode, self.protocol)
                         for mode in (0x03, 0x07)]
        return stored, [code for code in fresh if code not in stored]

    async def lasting(self) -> list:
        """Ошибки, которых не стереть: машина забудет их сама, когда убедится, что причины больше нет. Память о них завели
        вместе с CAN."""
        if self.protocol not in "6789":
            return []
        return codes(frames(await self.ask("0A"), self.protocol), 0x0A, self.protocol)

    async def frozen(self) -> tuple:
        """Стоп-кадр: какая ошибка зажгла лампу и показания в тот миг. Не зажигала ни одна — пусто."""
        blamed = next((_code(*answer[:2]) for answer in await self._said("020200") if len(answer) >= 2 and any(answer[:2])),
                      "")
        seen = {}
        for name in FROZEN if blamed else ():
            sensor = SENSORS[name]
            answers = [answer for answer in await self._said(f"02{sensor.pid:02X}00") if len(answer) >= sensor.size]
            if answers:
                seen[name] = sensor.value(int.from_bytes(answers[0][:sensor.size], "big"))
        return blamed, seen

    async def unfinished(self) -> list:
        """Каких самопроверок двигатель ещё не закончил с тех пор, как ошибки стирали. Много — стирали недавно."""
        answer = next((answer for answer in await self._said("0101") if len(answer) >= 4), b"")
        if not answer:
            return []
        _, often, can, waits = answer[:4]
        names = _DIESEL if often & 8 else _PETROL
        return [name for bit, name in enumerate(_ALWAYS) if often >> bit & 1 and often >> bit + 4 & 1] + [
            name for bit, name in enumerate(names) if name and can >> bit & 1 and waits >> bit & 1]

    async def blocks(self) -> dict:
        """Кто в машине отвечает: адрес блока → как он себя назвал, двигатель — первым. Не назвался — пусто."""
        said = {ecu: "" for ecu in sorted(frames(await self.ask("0100"), self.protocol))}
        if self.protocol in "6789":
            for ecu, answers in frames(await self.ask("090A"), self.protocol).items():
                name = b"".join(answer[3:] for answer in answers if answer[:2] == b"\x49\x0A")
                said[ecu] = " ".join(name.replace(b"\0", b" ").decode("ascii", "replace").split())
        return said

    async def strange(self) -> dict:
        """Показания, которых колонка пока не понимает: номер вопроса → ответ как есть. По ним учиться бригаде."""
        ours = {sensor.pid for sensor in SENSORS.values()}
        found = {}
        for pid in sorted(self._known - ours - _NOT_READINGS):
            answer = next(iter(await self._said(f"01{pid:02X}")), b"")
            if answer:
                found[f"{pid:02X}"] = answer.hex().upper()
        return found

    async def proofs(self, *only: int) -> list:
        """Самопроверки двигателя, :class:`Proof`: все или только ``only``. Бывают у CAN: на старых линиях каждый
        изготовитель отвечал по-своему."""
        if self.protocol not in "6789":
            return []
        if self._monitors is None:
            self._monitors = await self._numbers(0x06, await self.ask("0600"))
        found = []
        for monitor in sorted(self._monitors.intersection(only) if only else self._monitors):
            for rest in await self._said(f"06{monitor:02X}") if monitor % 0x20 else ():  # кратные — это сами карты
                rows = bytes([monitor]) + rest
                for start in range(0, len(rows) - 8, 9):  # опытов бывает и несколько, каждый — со своим номером
                    row = rows[start:start + 9]
                    signed = row[2] >= 0x80  # третий байт — единицы: от него и знак
                    found.append(Proof(row[0], row[1], *(int.from_bytes(row[place:place + 2], "big", signed=signed)
                                                         for place in (3, 5, 7))))
        return found

    async def volts(self) -> Optional[float]:
        """Напряжение на разъёме. Его адаптер меряет сам — и когда зажигание выключено."""
        found = re.search(r"\d+(?:\.\d+)?", " ".join(await self.ask("ATRV")))
        value = float(found.group()) if found else 0.0
        return value if VOLTS[0] <= value <= VOLTS[1] else None

    async def number(self) -> str:
        """Первые восемь знаков номера кузова: чья машина и какой двигатель. Дальше в нём — сама машина: это личное, и из
        этого места оно не выходит."""
        said = frames(await self.ask("0902"), self.protocol)
        parts = [answer[3:] for ecu in sorted(said)[:1] for answer in said[ecu] if answer[:2] == b"\x49\x02"]
        number = b"".join(parts).replace(b"\0", b"").decode("ascii", "replace")
        return number[:8].upper() if len(number) == 17 else ""
