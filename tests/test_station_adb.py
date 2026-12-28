"""ADB по сети: вход по ключу, команды, отказы. Приставка здесь понарошку, а протокол и подпись — настоящие."""

import base64
import struct
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_adb import Adb, AdbError, Key  # noqa: E402
from tv_kit import Box  # noqa: E402

KEY = Key.make()


@pytest.fixture
def box():
    made = Box()
    yield made
    made.close()


def _adb(box: Box, key: Key = KEY, **more) -> Adb:
    return Adb("127.0.0.1", key, port=box.port, wait=2.0, **more)


def test_the_key_is_a_working_pair():
    message = 0x1234567890
    assert KEY.n.bit_length() == 2048 and pow(pow(message, 65537, KEY.n), KEY.d, KEY.n) == message
    assert Key.make() != KEY


def test_the_public_key_is_written_as_android_keeps_it():
    """``RSAPublicKey``: длина в словах, заготовка для счёта, числа младшим байтом вперёд."""
    raw = base64.b64decode(KEY.public().split()[0])
    words, ready = struct.unpack_from("<II", raw)
    assert (len(raw), words, raw[-4:]) == (524, 64, b"\1\0\1\0") and int.from_bytes(raw[8:264], "little") == KEY.n
    assert (ready * KEY.n + 1) % (1 << 32) == 0
    assert int.from_bytes(raw[264:520], "little") == pow(2, 4096, KEY.n)


def test_the_known_key_is_let_in(box):
    box.trusts.add(KEY.n)
    with _adb(box) as talk:
        assert talk.about["ro.product.model"] == "DQ08" and talk.shell("getprop ro.product.model") == "DQ08\n"
        assert talk.shell("pm list packages").count("package:") == len(box.packages)  # вторая — в том же разговоре
    assert box.met == []


def test_a_strange_key_is_shown_only_when_asked_to(box):
    with pytest.raises(AdbError) as trouble, _adb(box):
        pass
    assert trouble.value.kind == "stranger" and box.met == []
    with _adb(box, ask=True) as talk:
        assert talk.shell("getprop ro.product.model")
    assert box.met == [KEY.n]
    with _adb(box):  # с пульта разрешили — дальше пускает сама
        pass


def test_a_refusal_from_the_remote_is_told(box):
    box.allows = False
    with pytest.raises(AdbError) as trouble, _adb(box, ask=True):
        pass
    assert trouble.value.kind == "offline"


def test_nobody_there_is_told_apart(box):
    box.close()
    with pytest.raises(AdbError) as trouble, _adb(box):
        pass
    assert trouble.value.kind == "offline"


def test_long_answers_come_whole(box):
    box.trusts.add(KEY.n)
    box.packages = [f"app.number{number}" for number in range(400)]
    with _adb(box) as talk:
        assert len(talk.shell("pm list packages").split()) == 400


def test_a_command_may_take_longer_than_the_way_in(box):
    """28.12: «VK Видео» открывалось дольше трёх секунд, и колонка решила, что приставка пропала."""
    box.trusts.add(KEY.n)
    slow, box._shell = box._shell, lambda command: time.sleep(1.7) or slow(command)  # noqa: SLF001
    with Adb("127.0.0.1", KEY, port=box.port, wait=1.5) as talk:
        assert talk.shell("getprop ro.product.model") == "DQ08\n"
