"""Настоящая программа ``fields``: каждая картинка движется, видна с обеих сторон лампы и не слепит. Собирает её
``tools/fields/build.sh``."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_fields as sf  # noqa: E402
import station_lux as lux  # noqa: E402

PROGRAM = os.environ.get("FIELDS_RUN", "")
pytestmark = pytest.mark.skipif(not PROGRAM, reason="нет FIELDS_RUN — программы, собранной tools/fields/build.sh")
NAMES = [field.draws for field in sf.FIELDS if " " not in field.draws]
FRAME, ROW, FPS = 1536, 96, 25


def _frames(name: str, seed: int, seconds: float) -> list:
    done = subprocess.run([PROGRAM, "-", name, str(seed), str(seconds)], capture_output=True, check=True, timeout=120)
    assert len(done.stdout) == round(seconds * FPS) * FRAME
    return [done.stdout[at:at + FRAME] for at in range(0, len(done.stdout), FRAME)]


def _lit(frame: bytes, half: int) -> int:
    """Сколько огоньков горит на этой половине лампы."""
    return sum(max(frame[row * ROW + column * 3:][:3]) > 24 for row in range(16)
               for column in range(16 * half, 16 * half + 16))


def test_program_knows_the_same_names():
    told = subprocess.run([PROGRAM, "-"], capture_output=True, check=True, text=True, timeout=10).stdout.split()
    assert sorted(told) == sorted(NAMES)
    assert subprocess.run([PROGRAM, "-", "nobody", "1", "1"], capture_output=True, timeout=10).returncode == 2


@pytest.mark.parametrize("seed", [1, 7, 424242])
@pytest.mark.parametrize("name", NAMES)
def test_picture_lives(name, seed):
    frames = _frames(name, seed, 90)
    settled = frames[10 * FPS:]
    loads = [lux.load(frame) for frame in settled]
    assert max(map(lux.load, frames)) <= lux.LOAD_MAX, "перегружает диоды"
    assert sum(loads) / len(loads) > 0.015, "почти ничего не видно"
    assert all(max(_lit(frame, half) for frame in settled[at:at + 8 * FPS]) >= 4
               for half in (0, 1) for at in range(0, len(settled) - 8 * FPS, 8 * FPS)), "с одной стороны темно"
    moved = [sum(abs(one - other) for one, other in zip(settled[at], settled[at + FPS])) / FRAME
             for at in range(0, len(settled) - FPS, FPS)]
    assert sorted(moved)[len(moved) // 5] > 0.35, "стоит на месте"


def test_same_seed_is_the_same_picture():
    assert _frames("coral", 5, 3) == _frames("coral", 5, 3) != _frames("coral", 6, 3)


def test_lamp_gets_frames_and_a_goodbye():
    """Кадр — два пакета DDP, у последнего метка; двадцать пять в секунду; закрыли ввод — пакет без света."""
    lamp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    lamp.bind(("127.0.0.1", 4048))
    lamp.settimeout(3)
    artist = subprocess.Popen([PROGRAM, "127.0.0.1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        artist.stdin.write(b"nobody 1\nlife 3\n")
        artist.stdin.flush()
        assert artist.stdout.readline() == b"?nobody\n" and artist.stdout.readline() == b"+life\n"
        began, packets = time.monotonic(), []
        while time.monotonic() - began < 2:
            packets.append(lamp.recv(2000))
        artist.stdin.write(b"coral 3\n")
        artist.stdin.close()
        while packets[-1][8:10] != b"\0\0":
            packets.append(lamp.recv(2000))
        assert artist.wait(3) == 0
    finally:
        artist.kill()
        lamp.close()
    first, last = packets[0], packets[1]
    assert first[:10] == bytes([0x40, 0, 0x0B, 1, 0, 0, 0, 0]) + (1440).to_bytes(2, "big") and len(first) == 1450
    assert last[:10] == bytes([0x41, 0, 0x0B, 1, 0, 0]) + (1440).to_bytes(2, "big") + (96).to_bytes(2, "big")
    assert 42 <= sum(packet[0] == 0x41 for packet in packets) <= 58
    assert packets[-1] == bytes([0x41, 0, 0x0B, 1, 0, 0, 0, 0, 0, 0])
