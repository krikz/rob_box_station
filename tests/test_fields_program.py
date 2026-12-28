"""Настоящая программа ``fields``: каждая картинка движется, видна с обеих сторон лампы и не слепит. Собирает её
``tools/fields/build.sh``."""
import math
import os
import select
import socket
import subprocess
import sys
import time
from array import array
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_fields as sf  # noqa: E402
import station_lux as lux  # noqa: E402

PROGRAM = os.environ.get("FIELDS_RUN", "")
pytestmark = pytest.mark.skipif(not PROGRAM, reason="нет FIELDS_RUN — программы, собранной tools/fields/build.sh")
NAMES = [field.draws for field in sf.FIELDS if " " not in field.draws]
DANCE = sf.MUSIC.split()
FRAME, ROW, FPS, HZ = 1536, 96, 25, 16000
TURN = 2 * math.pi


def _song(seconds: int, loud: float) -> bytes:
    """Удар два раза в секунду и нота, которая меняется с каждым ударом."""
    samples = array("h", bytes(2 * HZ * seconds))
    for i in range(len(samples)):
        beat, since = divmod(i / HZ, 0.5)
        note = 0.4 * math.sin(TURN * (330 + 110 * (beat % 4)) * since)
        samples[i] = int(loud * 20000 * (math.sin(TURN * 70 * since) * math.exp(-9 * since) + note))
    return samples.tobytes()


def _frames(name: str, seed: int, seconds: float, sound: bytes = b"") -> list:
    done = subprocess.run([PROGRAM, "-", name, str(seed), str(seconds)], input=sound, capture_output=True, check=True,
                          timeout=120)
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
@pytest.mark.parametrize("name", [name for name in NAMES if name not in DANCE])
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


@pytest.mark.parametrize("loud", [1.0, 0.05])
@pytest.mark.parametrize("name", DANCE)
def test_lamp_dances_to_a_loud_song_and_to_a_soft_one(name, loud):
    """Громкость подстраивается сама. Песня кончилась — лампа не гаснет, а еле дышит."""
    frames = _frames(name, 3, 26, _song(16, loud))
    loads = [lux.load(frame) for frame in frames]
    dance, after = frames[5 * FPS:16 * FPS], loads[-3 * FPS:]
    assert max(loads) <= lux.LOAD_MAX and sum(loads[5 * FPS:16 * FPS]) / len(dance) > 0.03
    steps = [sum(abs(one - other) for one, other in zip(frame, later)) / FRAME for frame, later in zip(dance, dance[3:])]
    assert sum(steps) / len(steps) > 1.0, "под музыку почти не движется"
    assert 0.004 < sum(after) / len(after) < 0.12, "в тишине — темно или слишком ярко"
    assert all(max(_lit(frame, half) for frame in dance) >= 12 for half in (0, 1))


def test_same_seed_is_the_same_picture():
    assert _frames("coral", 5, 3) == _frames("coral", 5, 3) != _frames("coral", 6, 3)


def test_sound_of_the_speaker_comes_by_itself():
    """Его шлют программы микрофона, пакетами на эту же машину: заиграло — лампа ожила."""
    lamp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    lamp.bind(("127.0.0.1", 4048))
    lamp.settimeout(3)
    singer, song = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), _song(3, 1.0)
    artist = subprocess.Popen([PROGRAM, "127.0.0.1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        artist.stdin.write(b"spectrum 1\n")
        artist.stdin.flush()
        assert artist.stdout.readline() == b"+spectrum\n"
        before = [sum(lamp.recv(2000)[10:]) for _ in range(16)]
        lit = []
        for at in range(0, len(song), 640):
            singer.sendto(song[at:at + 640], ("127.0.0.1", 4049))
            time.sleep(0.02)
            while select.select([lamp], [], [], 0)[0]:
                lit.append(sum(lamp.recv(2000)[10:]))
        assert max(before) < 2000 < max(lit) / 5
    finally:
        artist.stdin.close()
        artist.wait(3)
        singer.close()
        lamp.close()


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
