"""Разговор с устройством Xiaomi: шифр — по эталонам, обмен — по настоящему UDP с устройством понарошку."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_miio import Aes, Device, MiioError, Sealer, find  # noqa: E402
from vacuum_kit import CHARGE, POWER, STATE, TOKEN, Robot  # noqa: E402

#: Ответ ``{"id": 7, "result": ["ok"]}``, собранный чужой библиотекой: python-miio 0.5.12, 27.12.2026.
THEIRS = bytes.fromhex("21310040000000001a2b3c4d000004d21236ce51149303e584bdb4fc56f59677"
                       "f703b7fda91a1f739f8a08f5a6108812d8db069198ce895040f5ea1e6fb0cb08")


@pytest.fixture
def robot():
    made = Robot()
    yield made
    made.close()


def _device(robot: Robot, token: str = TOKEN, device: int = 0) -> Device:
    return Device("127.0.0.1", token, device, port=robot.port, wait=0.3)


def test_cipher_is_the_standard_one():
    """FIPS-197, приложение C.1, и NIST SP 800-38A, F.2.1."""
    plain, aes = bytes.fromhex("00112233445566778899aabbccddeeff"), Aes(bytes(range(16)))
    assert bytes(aes.block(plain)).hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
    assert bytes(aes.unblock(aes.block(plain))) == plain
    chain = Aes(bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")).seal(
        bytes.fromhex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51"), bytes(range(16)))
    assert chain[:32].hex() == "7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2"


@pytest.mark.parametrize("size", [0, 1, 15, 16, 17, 200])
def test_any_length_comes_back(size):
    aes, text = Aes(b"k" * 16), bytes(range(200))[:size]
    assert aes.open(aes.seal(text, b"i" * 16), b"i" * 16) == text


def test_packet_of_another_library_is_read():
    assert Sealer(TOKEN).unpack(THEIRS) == {"id": 7, "result": ["ok"]}


@pytest.mark.parametrize("packet, kind", [
    (THEIRS[:-1] + b"\0", "token"), (THEIRS[:40], "error"), (THEIRS[:32], "error"), (b"", "error")])
def test_spoiled_packet_is_refused(packet, kind):
    with pytest.raises(MiioError) as caught:
        Sealer(TOKEN).unpack(packet)
    assert caught.value.kind == kind


@pytest.mark.parametrize("token", ["", "00", "zz" * 16, TOKEN + "00"])
def test_wrong_token_is_seen_at_once(token):
    with pytest.raises(ValueError):
        Device("10.0.0.1", token)


def test_it_reads_sets_and_acts(robot):
    device = _device(robot)
    assert device.get({"charge": CHARGE, "state": STATE, "none": (99, 1)}) == {"charge": 100, "state": 6}
    device.set(POWER, 3)
    device.act((3, 1))
    assert robot.props[POWER] == 3 and robot.done == ["start"]


def test_lost_packet_is_asked_again_and_done_once(robot):
    """Пакет в эфире пропал — спрашиваем ещё раз. Дело при этом не делается дважды."""
    robot.deaf = 1
    _device(robot).act((3, 1))
    assert robot.done == ["start"]


def test_silent_device_is_offline(robot):
    robot.deaf = 99
    with pytest.raises(MiioError) as caught:
        _device(robot).get({"charge": CHARGE})
    assert caught.value.kind == "offline"


def test_foreign_token_is_told_from_silence(robot):
    """Здоровается, а на просьбу молчит: дело в ключе, а не в сети."""
    with pytest.raises(MiioError) as caught:
        _device(robot, "ff" * 16).get({"charge": CHARGE})
    assert caught.value.kind == "token" and robot.asked == []


def test_refusal_is_not_success(robot):
    robot.refuses.add("start")
    with pytest.raises(MiioError) as caught:
        _device(robot).act((3, 1))
    assert caught.value.kind == "rejected"
    with pytest.raises(MiioError) as caught:
        _device(robot).call("no_such_method", [])
    assert caught.value.kind == "rejected" and "Method not found" in str(caught.value)


def test_another_device_at_the_address_is_not_ours(robot):
    """Роутер поселил по этому адресу чужое устройство: просьба к нему уйти не должна."""
    with pytest.raises(MiioError) as caught:
        _device(robot, device=robot.device + 1).act((3, 1))
    assert caught.value.kind == "offline" and robot.done == []
    long = robot.device + (5 << 32)  # в пакете от номера только 32 бита
    assert _device(robot, device=long).hail().device == robot.device


def test_devices_are_found_in_the_network(robot):
    assert [(hail.host, hail.device) for hail in find("127.0.0.1", wait=0.5, port=robot.port)] == [
        ("127.0.0.1", robot.device)]


def test_nobody_in_the_network(robot):
    robot.close()
    assert find("127.0.0.1", wait=0.1, port=robot.port) == [] and find("", wait=0.1, port=robot.port) == []


def test_request_is_plain_json_with_a_zero_byte(robot):
    """Нулевой байт в конце ставят и приложение, и чужие библиотеки: часть устройств без него молчит."""
    sealer = Sealer(TOKEN)
    packet = sealer.pack(1, 2, {"id": 1, "method": "miIO.info", "params": []})
    plain = sealer._aes.open(packet[32:], sealer._first)
    assert plain.endswith(b"\0") and json.loads(plain[:-1])["method"] == "miIO.info" and len(packet) == packet[3]
