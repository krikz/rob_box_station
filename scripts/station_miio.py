"""Разговор с устройством Xiaomi по домашней сети: протокол miIO, UDP, порт 54321. Облако для этого не нужно.

Пакет — шапка в 32 байта и JSON, зашифрованный AES-128-CBC ключом устройства (``token``). Шапка: метка, длина, номер
устройства, его часы и MD5 всего пакета вместе с ключом. Часы у каждого свои, поэтому сначала здороваемся: на
приветствие отвечают без ключа, и по ответам же устройство находится в сети. Команды — MIoT: у каждого свойства и
действия пара чисел, служба и номер в ней (``siid`` и ``piid`` либо ``aiid``).

Криптографии в рунтайме колонки нет, а пакеты короткие — AES здесь свой, по FIPS-197.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import random
import socket
import struct
import time
from typing import Iterable, NamedTuple, Optional

PORT = 54321
MAGIC = 0x2131
HEAD = struct.Struct("!HHIII16s")
#: Приветствие: вместо номера, часов и подписи — единицы.
HELLO = HEAD.pack(MAGIC, HEAD.size, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF, b"\xff" * 16)
#: Сколько ждать ответа и сколько раз спросить: пакет в эфире теряется, а устройство дремлет.
WAIT_S, TRIES = 1.5, 3
#: Сколько ждать откликов со всей сети.
FIND_S = 2.0


class MiioError(Exception):
    """Устройство не сделало, что просили. ``kind``: ``offline`` — молчит, ``token`` — ключ не тот, ``rejected`` —
    отказало, ``error`` — ответ не разобрать."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind, self.detail = kind, detail


class Hail(NamedTuple):
    """Отклик на приветствие."""

    host: str
    device: int
    stamp: int


# ------------------------------------------------------------------ AES-128-CBC


def _twice(value: int) -> int:
    """Умножить на два в поле AES."""
    return (value << 1) ^ (0x11B if value & 0x80 else 0)


def _boxes() -> tuple:
    """Таблица замены и обратная к ней."""
    box, one, other = [0x63] * 256, 1, 1
    while True:
        one ^= _twice(one)  # на три
        for shift in (1, 2, 4):  # и обратно: на три разделить
            other ^= other << shift & 0xFF
        other ^= 0x09 if other & 0x80 else 0
        spread = other * 0x101
        box[one] = 0x63 ^ (other ^ spread >> 7 ^ spread >> 6 ^ spread >> 5 ^ spread >> 4) & 0xFF
        if one == 1:
            return box, [box.index(value) for value in range(256)]


_BOX, _BACK = _boxes()
#: Откуда берётся каждый байт после сдвига строк: блок лежит столбцами.
_SHIFT = [(place + 4 * (place % 4)) % 16 for place in range(16)]
_UNSHIFT = [_SHIFT.index(place) for place in range(16)]


def _times(value: int, by: int) -> int:
    total = 0
    while by:
        total ^= value if by & 1 else 0
        value, by = _twice(value), by >> 1
    return total


#: Умножение на числа, которые нужны перемешиванию столбцов, — таблицами.
_TIMES = {by: [_times(value, by) for value in range(256)] for by in (1, 2, 3, 9, 11, 13, 14)}


def _mixed(block: list, row: tuple) -> list:
    """Перемешать столбцы; ``row`` — первая строка матрицы, остальные — она же со сдвигом."""
    return [_TIMES[row[0]][block[4 * column + line]] ^ _TIMES[row[1]][block[4 * column + (line + 1) % 4]]
            ^ _TIMES[row[2]][block[4 * column + (line + 2) % 4]] ^ _TIMES[row[3]][block[4 * column + (line + 3) % 4]]
            for column in range(4) for line in range(4)]


def _xor(one: Iterable[int], other: Iterable[int]) -> list:
    return [left ^ right for left, right in zip(one, other)]


class Aes:
    """AES-128: блок в 16 байт и цепочка блоков (CBC) с добивкой PKCS#7."""

    def __init__(self, key: bytes) -> None:
        words, turn = [list(key[at:at + 4]) for at in range(0, 16, 4)], 1
        for at in range(4, 44):
            word = words[-1]
            if at % 4 == 0:
                word = [_BOX[value] for value in word[1:] + word[:1]]
                word[0] ^= turn
                turn = _twice(turn)
            words.append(_xor(word, words[at - 4]))
        self._keys = [sum(words[at:at + 4], []) for at in range(0, 44, 4)]

    def block(self, plain: Iterable[int]) -> list:
        state = _xor(plain, self._keys[0])
        for number, key in enumerate(self._keys[1:], 1):
            state = [_BOX[state[place]] for place in _SHIFT]
            state = _xor(state if number == 10 else _mixed(state, (2, 3, 1, 1)), key)
        return state

    def unblock(self, sealed: Iterable[int]) -> list:
        state = list(sealed)
        for number in range(10, 0, -1):
            state = _xor(state, self._keys[number])
            state = state if number == 10 else _mixed(state, (14, 11, 13, 9))
            state = [_BACK[state[place]] for place in _UNSHIFT]
        return _xor(state, self._keys[0])

    def seal(self, plain: bytes, first: bytes) -> bytes:
        spare = 16 - len(plain) % 16
        plain, before, sealed = plain + bytes([spare]) * spare, list(first), bytearray()
        for at in range(0, len(plain), 16):
            before = self.block(_xor(plain[at:at + 16], before))
            sealed += bytes(before)
        return bytes(sealed)

    def open(self, sealed: bytes, first: bytes) -> bytes:
        plain, before = bytearray(), first
        for at in range(0, len(sealed), 16):
            piece = sealed[at:at + 16]
            plain += bytes(_xor(self.unblock(piece), before))
            before = piece
        return bytes(plain[:-plain[-1]]) if plain and 1 <= plain[-1] <= 16 else bytes(plain)


# ------------------------------------------------------------------ пакеты


class Sealer:
    """Пакеты одного устройства: собрать и разобрать его ключом."""

    def __init__(self, token: str) -> None:
        self.token = bytes.fromhex(token)
        if len(self.token) != 16:
            raise ValueError("ключ устройства — 32 знака, цифры и буквы от a до f")
        key = hashlib.md5(self.token).digest()
        self._first = hashlib.md5(key + self.token).digest()
        self._aes = Aes(key)

    def _sign(self, head: bytes, sealed: bytes) -> bytes:
        return hashlib.md5(head[:16] + self.token + sealed).digest()

    def pack(self, device: int, stamp: int, message: dict) -> bytes:
        plain = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\0"
        sealed = self._aes.seal(plain, self._first)
        head = HEAD.pack(MAGIC, HEAD.size + len(sealed), 0, device, stamp, b"")[:16]
        return head + self._sign(head, sealed) + sealed

    def unpack(self, packet: bytes) -> dict:
        """Сообщение из пакета; подпись не сошлась — ключ не тот."""
        sealed = packet[HEAD.size:]
        if not sealed or len(sealed) % 16:
            raise MiioError("error", f"пакет в {len(packet)} байт")
        if self._sign(packet, sealed) != packet[16:HEAD.size]:
            raise MiioError("token", "подпись не сошлась")
        try:
            message = json.loads(self._aes.open(sealed, self._first).rstrip(b"\0"))
        except ValueError as exc:
            raise MiioError("error", "ответ не JSON") from exc
        if not isinstance(message, dict):
            raise MiioError("error", "ответ не объект")
        return message


# ------------------------------------------------------------------ сеть


def _hail(packet: bytes, host: str) -> Optional[Hail]:
    if len(packet) != HEAD.size:
        return None
    magic, _, _, device, stamp, _ = HEAD.unpack(packet)
    return Hail(host, device, stamp) if magic == MAGIC and packet != HELLO else None


def find(own_ip: str = "", wait: float = FIND_S, port: int = PORT) -> list:
    """Все устройства Xiaomi, которые откликнулись в домашней сети: :class:`Hail` на каждое. ``own_ip`` — адрес
    колонки в ней: у колонки бывает и вторая сеть, Tailscale. Вопрос «всем» роутер пускает не всегда, поэтому
    спрашиваем и соседей по адресу."""
    heard: dict = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        until, everyone = time.monotonic() + wait, ["255.255.255.255"]
        if own_ip:
            everyone.append(own_ip.rpartition(".")[0] + ".255")
            with contextlib.suppress(OSError):  # адрес уже сменился — спросим с любого
                link.bind((own_ip, 0))
        for address in everyone * 2:
            with contextlib.suppress(OSError):  # сети нет — и откликаться некому
                link.sendto(HELLO, (address, port))
        while (left := until - time.monotonic()) > 0:
            link.settimeout(left)
            try:
                packet, (host, _port) = link.recvfrom(1024)
            except (TimeoutError, OSError):
                break
            hail = _hail(packet, host)
            if hail:
                heard[hail.device] = hail
    return list(heard.values())


class Device:
    """Одно устройство: адрес и ключ. Каждая просьба здоровается заново: часы устройства уходят, и чужих она не
    спутает. ``device`` — его номер: по этому адресу роутер мог поселить уже другого."""

    def __init__(self, host: str, token: str, device: int = 0, port: int = PORT, wait: float = WAIT_S) -> None:
        self.host, self.device, self._port, self._wait = host, device & 0xFFFFFFFF, port, wait
        self._sealer = Sealer(token)
        self._numbers = itertools.count(random.randrange(1, 1 << 20))

    def hail(self) -> Hail:
        """Поздороваться: тут ли устройство. Ключ для этого не нужен. Первое приветствие дремлющее устройство
        пропускает, поэтому их два."""
        with self._link() as link:
            try:
                return self._greeted(link)
            except MiioError:
                return self._greeted(link)

    def _link(self) -> socket.socket:
        link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        link.settimeout(self._wait)
        link.connect((self.host, self._port))
        return link

    def _greeted(self, link: socket.socket) -> Hail:
        hail = _hail(self._answer(link, HELLO), self.host)
        if not hail:
            raise MiioError("error", "на приветствие ответили не то")
        if self.device and hail.device != self.device:
            raise MiioError("offline", f"по адресу {self.host} теперь другое устройство")
        return hail

    def _answer(self, link: socket.socket, packet: bytes) -> bytes:
        try:
            link.send(packet)
            return link.recv(4096)
        except (TimeoutError, OSError) as exc:
            raise MiioError("offline", f"{type(exc).__name__} от {self.host}") from exc

    def _once(self, message: dict) -> dict:
        with self._link() as link:
            hail = self._greeted(link)
            try:
                packet = self._answer(link, self._sealer.pack(hail.device, hail.stamp + 1, message))
            except MiioError as exc:  # здоровается, а на просьбу молчит: чужой ключ устройство выбрасывает без ответа
                raise MiioError("token", "на просьбу с этим ключом не отвечает") from exc
            answer = self._sealer.unpack(packet)
        if answer.get("id") != message["id"]:
            raise MiioError("offline", "ответ на прошлую просьбу")
        return answer

    def call(self, method: str, params) -> object:
        """Попросить и дождаться итога. Повтор — с новым номером: на прежний устройство ответит прежним."""
        for attempt in range(1, TRIES + 1):
            try:
                answer = self._once({"id": next(self._numbers), "method": method, "params": params})
                break
            except MiioError as exc:
                if exc.kind == "error" or attempt == TRIES:
                    raise
        fault = answer.get("error")
        if fault or "result" not in answer:
            raise MiioError("rejected", str(fault or answer)[:200])
        return answer["result"]

    # ---------------------------------------------------------------- MIoT

    def get(self, wanted: dict) -> dict:
        """Свойства: ``{имя: (siid, piid)}`` → ``{имя: значение}``. Чего устройство не отдало, того в ответе нет."""
        rows = [{"did": name, "siid": siid, "piid": piid} for name, (siid, piid) in wanted.items()]
        answer = self.call("get_properties", rows)
        if not isinstance(answer, list):
            raise MiioError("error", f"свойства: {str(answer)[:100]}")
        return {row["did"]: row["value"] for row in answer
                if isinstance(row, dict) and row.get("code") == 0 and "value" in row and row.get("did") in wanted}

    def set(self, place: tuple, value) -> None:
        answer = self.call("set_properties", [{"did": "set", "siid": place[0], "piid": place[1], "value": value}])
        code = answer[0].get("code") if isinstance(answer, list) and answer and isinstance(answer[0], dict) else None
        if code != 0:
            raise MiioError("rejected", f"код {code}")

    def act(self, place: tuple, what: tuple = ()) -> None:
        """Действие. ``what`` — с чем: пары ``(piid, значение)``."""
        given = [{"piid": piid, "value": value} for piid, value in what]
        answer = self.call("action", {"did": "act", "siid": place[0], "aiid": place[1], "in": given})
        code = answer.get("code") if isinstance(answer, dict) else None
        if code != 0:
            raise MiioError("rejected", f"код {code}")
