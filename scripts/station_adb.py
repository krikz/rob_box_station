"""ADB по домашней сети: команды приставке на Android.

Протокол: https://android.googlesource.com/platform/packages/modules/adb/+/main/protocol.txt. Сообщение — шапка из шести
чисел (команда, два аргумента, длина данных, их сумма, команда наоборот) и сами данные. Впускает приставка по ключу RSA:
присылает 20 случайных байт, колонка подписывает. Ключ незнаком — показывает на экране «Разрешить отладку?», и пока
человек не ответит с пульта, молчит.

Криптографии в рунтайме колонки нет, а нужны одна подпись на разговор и один ключ навсегда — RSA здесь свой."""

from __future__ import annotations

import base64
import secrets
import socket
import struct
from typing import NamedTuple, Optional

PORT = 5555
#: Ответ по Wi-Fi: задремавшая приставка отзывается не сразу.
WAIT_S = 8.0
#: А на команду — дольше: «VK Видео» с нуля открывается не за три секунды. 28.12 колонка столько и ждала — и сказала,
#: что приставка не отвечает.
TALK_S = 15.0
#: Столько ждём «Разрешить» с пульта.
ALLOW_S = 60.0
_BYTES = 256  # RSA-2048
_E = 65537
#: Перед подписью: «дальше 20 байт SHA-1» (PKCS#1, DigestInfo).
_SHA1 = bytes.fromhex("3021300906052b0e03021a05000414")
_VERSION, _MOST = 0x01000001, 256 * 1024
_TOKEN, _SIGNED, _PUBLIC = 1, 2, 3
_SMALL = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]


class AdbError(Exception):
    """``offline`` — не отвечает, ``stranger`` — ключ не знает и не впустила, ``broken`` — ответила не по протоколу."""

    def __init__(self, kind: str, text: str) -> None:
        super().__init__(text)
        self.kind = kind


# ------------------------------------------------------------------ ключ


def _prime(bits: int) -> int:
    """Случайное простое: отсев по маленьким и двенадцать проверок Миллера — Рабина."""
    while True:
        n = secrets.randbits(bits) | (3 << bits - 2) | 1
        if any(n % p == 0 for p in _SMALL) or n % _E == 1:
            continue
        odd, twos = n - 1, 0
        while odd % 2 == 0:
            odd, twos = odd // 2, twos + 1
        for _ in range(12):
            x = pow(secrets.randbelow(n - 3) + 2, odd, n)
            if x not in (1, n - 1) and not any((x := x * x % n) == n - 1 for _ in range(twos - 1)):
                break
        else:
            return n


class Key(NamedTuple):
    """Ключ колонки: ``n`` знает и приставка, ``d`` — только колонка."""

    n: int
    d: int

    @classmethod
    def make(cls) -> "Key":
        """Новый ключ: на колонке — секунды, нужен один раз."""
        p, q = _prime(_BYTES * 4), _prime(_BYTES * 4)
        return cls(p * q, pow(_E, -1, (p - 1) * (q - 1)))

    def sign(self, token: bytes) -> bytes:
        body = _SHA1 + token
        padded = b"\x00\x01" + b"\xff" * (_BYTES - 3 - len(body)) + b"\x00" + body
        return pow(int.from_bytes(padded, "big"), self.d, self.n).to_bytes(_BYTES, "big")

    def public(self) -> bytes:
        """Открытая часть, как её хранит Android (``RSAPublicKey``): числа младшим байтом вперёд и заготовки к счёту."""
        head = struct.pack("<II", _BYTES // 4, -pow(self.n, -1, 1 << 32) % (1 << 32))
        ready = pow(2, _BYTES * 16, self.n).to_bytes(_BYTES, "little")
        raw = head + self.n.to_bytes(_BYTES, "little") + ready + struct.pack("<I", _E)
        return base64.b64encode(raw) + b" igorek@home\0"


# ------------------------------------------------------------------ разговор


def message(command: bytes, first: int, second: int, data: bytes = b"") -> bytes:
    code = int.from_bytes(command, "little")
    return struct.pack("<6I", code, first, second, len(data), sum(data) % (1 << 32), code ^ 0xFFFFFFFF) + data


class Adb:
    """Один разговор: ``with Adb(host, key) as box: box.shell("input keyevent 26")``. ``ask`` — ключ незнаком: попросить
    человека впустить и ждать ответа с пульта."""

    def __init__(self, host: str, key: Key, *, port: int = PORT, wait: float = WAIT_S, ask: bool = False,
                 allow: float = ALLOW_S) -> None:
        self._where, self._key, self._wait, self._ask, self._allow = (host, port), key, wait, ask, allow
        self._socket: Optional[socket.socket] = None
        self._stream = 0
        #: Чем она назвалась: ``ro.product.model=DQ08;…``.
        self.about: dict = {}

    def __enter__(self) -> "Adb":
        try:
            self._socket = socket.create_connection(self._where, self._wait)
            self._socket.settimeout(self._wait)
            self._enter()
            self._socket.settimeout(max(self._wait, TALK_S))
        except OSError as exc:
            self.__exit__()
            raise AdbError("offline", f"{self._where[0]}: {type(exc).__name__}: {exc}") from exc
        except AdbError:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc) -> None:
        if self._socket:
            self._socket.close()
            self._socket = None

    def _enter(self) -> None:
        self._socket.sendall(message(b"CNXN", _VERSION, _MOST, b"host::features=cmd"))
        signed = False
        while True:
            command, kind, _second, data = self._read()
            if command == b"CNXN":
                self.about = dict(pair.split("=", 1) for pair in data.decode("utf-8", "replace").strip("\0")
                                  .partition("::")[2].split(";") if "=" in pair)
                return
            if command != b"AUTH" or kind != _TOKEN:
                raise AdbError("broken", f"вместо входа ответила {command!r}")
            if not signed:
                self._socket.sendall(message(b"AUTH", _SIGNED, 0, self._key.sign(data)))
                signed = True
            elif self._ask:
                self._socket.sendall(message(b"AUTH", _PUBLIC, 0, self._key.public()))
                self._socket.settimeout(self._allow)
                self._ask = False
            else:
                raise AdbError("stranger", "ключ не знает")

    def _read(self) -> tuple:
        head = self._exactly(24)
        command, first, second, size, _sum, _mirror = struct.unpack("<6I", head)
        return command.to_bytes(4, "little"), first, second, self._exactly(size)

    def _exactly(self, size: int) -> bytes:
        got = b""
        while len(got) < size:
            piece = self._socket.recv(size - len(got))
            if not piece:
                raise AdbError("offline", "закрыла разговор на полуслове")
            got += piece
        return got

    def shell(self, command: str) -> str:
        """Команда в оболочке приставки и всё, что она напечатала."""
        return self.raw(f"shell:{command}").decode("utf-8", "replace")

    def raw(self, service: str) -> bytes:
        """Услуга ADB как есть: ``exec:screencap -p`` отдаёт картинку."""
        self._stream += 1
        mine, out = self._stream, b""
        try:
            self._socket.sendall(message(b"OPEN", mine, 0, service.encode("utf-8") + b"\0"))
            while True:
                kind, theirs, ours, data = self._read()
                if ours != mine:
                    continue  # хвост прошлой команды
                if kind == b"WRTE":
                    out += data
                    self._socket.sendall(message(b"OKAY", mine, theirs))
                elif kind == b"CLSE":
                    self._socket.sendall(message(b"CLSE", mine, theirs))
                    return out
        except OSError as exc:
            raise AdbError("offline", f"{type(exc).__name__}: {exc}") from exc
