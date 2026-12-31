"""Настоящая программа ``fields``: каждая картинка движется, видна с обеих сторон лампы и не слепит. Собирает её
``tools/fields/build.sh``."""
import math
import os
import random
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


def _hum(seconds: int, loud: float) -> array:
    """Вентилятор или просто тихая комната: шумит ровно."""
    luck = random.Random(5)
    return array("h", (int(luck.gauss(0, loud)) for _ in range(HZ * seconds)))


def _frames(name: str, seed: int, seconds: float, sound: bytes = b"", about: tuple = (), room: bytes = b"") -> list:
    """``sound`` — что играет сама колонка, ``room`` — что слышно вокруг. ``about`` — отсчёту: сколько до полуночи и
    какой год."""
    if room:
        both = array("h", bytes(2 * max(len(sound), len(room))))
        both[:len(sound):2], both[1:len(room) + 1:2] = array("h", sound), array("h", room)
        sound = both.tobytes()
    words = [PROGRAM, "both" if room else "-", name, *map(str, (seed, seconds, *about))]
    done = subprocess.run(words, input=sound, capture_output=True, check=True, timeout=120)
    assert len(done.stdout) == round(seconds * FPS) * FRAME
    return [done.stdout[at:at + FRAME] for at in range(0, len(done.stdout), FRAME)]


def _lit(frame: bytes, half: int) -> int:
    """Сколько огоньков горит на этой половине лампы."""
    return sum(max(frame[row * ROW + column * 3:][:3]) > 24 for row in range(16)
               for column in range(16 * half, 16 * half + 16))


def _apart(one: bytes, other: bytes) -> float:
    """Насколько кадры разные, в среднем на число."""
    return sum(abs(left - right) for left, right in zip(one, other)) / len(one)


def test_program_knows_the_same_names():
    told = subprocess.run([PROGRAM, "-"], capture_output=True, check=True, text=True, timeout=10).stdout.split()
    assert sorted(told) == sorted([*NAMES, sf.DANCE])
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
    moved = [_apart(settled[at], settled[at + FPS]) for at in range(0, len(settled) - FPS, FPS)]
    assert sorted(moved)[len(moved) // 5] > 0.35, "стоит на месте"


@pytest.mark.parametrize("loud", [1.0, 0.05])
@pytest.mark.parametrize("name", DANCE)
def test_lamp_dances_to_a_loud_song_and_to_a_soft_one(name, loud):
    """Громкость подстраивается сама. Песня кончилась — лампа не гаснет, а еле дышит."""
    frames = _frames(name, 3, 26, _song(16, loud))
    loads = [lux.load(frame) for frame in frames]
    dance, after = frames[5 * FPS:16 * FPS], loads[-3 * FPS:]
    assert max(loads) <= lux.LOAD_MAX and sum(loads[5 * FPS:16 * FPS]) / len(dance) > 0.03
    steps = [_apart(frame, later) for frame, later in zip(dance, dance[3:])]
    assert sum(steps) / len(steps) > 1.0, "под музыку почти не движется"
    assert 0.004 < sum(after) / len(after) < 0.12, "в тишине — темно или слишком ярко"
    assert all(max(_lit(frame, half) for frame in dance) >= 12 for half in (0, 1))


@pytest.mark.parametrize("name", DANCE)
def test_lamp_dances_to_music_nearby_while_the_speaker_is_silent(name):
    """31.12, хозяин: «чтоб светомузыка была от внешнего источника». Телевизор через комнату тихий, и слышно его вместе с
    шумом комнаты."""
    far = array("h", (spot // 100 + noise for spot, noise in zip(array("h", _song(20, 1.0)), _hum(20, 30))))
    dance = _frames(name, 3, 20, room=far.tobytes())[6 * FPS:]
    loads = [lux.load(frame) for frame in dance]
    assert max(loads) <= lux.LOAD_MAX and sum(loads) / len(loads) > 0.03
    steps = [_apart(frame, later) for frame, later in zip(dance, dance[3:])]
    assert sum(steps) / len(steps) > 1.0, "под чужую музыку почти не движется"


@pytest.mark.parametrize("loud", [10, 45, 300])
@pytest.mark.parametrize("name", DANCE)
def test_a_fan_is_not_music(name, loud):
    """Тишина микрофону — тоже шум, а вытяжка — громкий. Лампа под него не мельтешит, а дышит, как всегда в тишине."""
    calm = _frames(name, 3, 20, room=_hum(20, loud).tobytes())[8 * FPS:]
    assert max(map(lux.load, calm)) < 0.12
    assert max(_apart(frame, later) for frame, later in zip(calm, calm[3:])) < 1.5


def test_own_music_comes_first(name="spectrum"):
    """Играет сама — танцует под своё, кто бы ни шумел рядом; смолкла — под то, что рядом."""
    song, other = _song(10, 1.0), array("h", (spot // 60 for spot in array("h", _song(20, 1.0)))).tobytes()
    alone, both = _frames(name, 3, 10, song, room=bytes(2)), _frames(name, 3, 20, song, room=other)
    assert both[:10 * FPS] == alone
    after = both[13 * FPS:]
    steps = [_apart(frame, later) for frame, later in zip(after, after[3:])]
    assert sum(steps) / len(steps) > 1.0


#: Столбик на полу, по одному с каждой стороны. Сам он не движется — всё движение от музыки.
POST = '''effect "Столбик"

clock {
  enabled = 0
}

sprite post {
  bitmap """
  ###
  ###
  ###
  ###
  ###
  ###
  ###
  ###
  ###
  ###
  """
}

layer one {
  use post
  color rgb(255, 120, 0)
  x = 6
  y = 6
}

layer two {
  use post
  color rgb(255, 120, 0)
  x = 22
  y = 6
}
'''


@pytest.fixture
def post(tmp_path) -> Path:
    (tmp_path / "post.lux").write_text(POST, encoding="utf-8")
    return tmp_path / "post.lux"


def _top(frame: bytes) -> float:
    """Где верх столбика по кругу: середина оранжевого на верхних его строках."""
    spots = [(max(0, frame[row * ROW + column * 3] - frame[row * ROW + column * 3 + 2]), column)
             for row in range(5, 9) for column in range(16)]
    return sum(light * column for light, column in spots) / max(1, sum(light for light, _ in spots))


def test_picture_stands_still_without_music_and_dances_to_it(post):
    """Раз в долю — в другую сторону: через две доли столбик там же, через одну — там, где его не было. Песня
    кончилась — стоит, как стоял."""
    frames = _frames("dance", 3, 34, bytes(4 * 2 * HZ) + _song(20, 1.0), about=(post,))
    calm, dance, after = frames[3 * FPS], frames[14 * FPS:24 * FPS], frames[33 * FPS]
    assert _apart(calm, frames[2 * FPS]) < 1 and _apart(calm, after) < 1
    leans = [_top(frame) for frame in dance]
    beat, half = FPS, round(FPS / 2)  # две доли — секунда
    assert sum(abs(lean - 7) for lean in leans) / len(leans) > 0.6
    assert sum(abs(leans[at] - leans[at + beat]) for at in range(100)) < 0.5 * sum(
        abs(leans[at] - leans[at + half]) for at in range(100))
    assert max(map(lux.load, frames)) <= lux.LOAD_MAX


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_picture_does_not_dance_to_talk(post, seed):
    """Слоги громкие, но ритма в них нет: паузы и длина — какие придутся."""
    luck, sound = random.Random(seed), array("h")
    while len(sound) < 24 * HZ:
        sound.extend(luck.randrange(-9000, 9000) for _ in range(int(HZ * luck.uniform(0.06, 0.35))))
        sound.extend(bytes(int(HZ * luck.uniform(0.04, 0.5))))
    leans = [_top(frame) for frame in _frames("dance", 3, 24, sound.tobytes(), about=(post,))[8 * FPS:]]
    assert sum(abs(lean - 7) for lean in leans) / len(leans) < 0.3


def test_what_is_not_a_picture_is_refused(tmp_path):
    (tmp_path / "bad.lux").write_text("effect без программы", encoding="utf-8")
    for path in (tmp_path / "bad.lux", tmp_path / "none.lux"):
        assert subprocess.run([PROGRAM, "-", "dance", "1", "1", path], capture_output=True, timeout=10).returncode == 2


def test_dancer_sends_nothing_until_it_hears_music(post):
    lamp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    lamp.bind(("127.0.0.1", 4048))
    singer, song = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), _song(12, 1.0)
    artist = subprocess.Popen([PROGRAM, "127.0.0.1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        artist.stdin.write(f"dance 1 {post}\n".encode())
        artist.stdin.flush()
        assert artist.stdout.readline() == b"+dance\n"
        assert not select.select([lamp], [], [], 1.5)[0]
        for at in range(0, len(song), 640):
            singer.sendto(song[at:at + 640], ("127.0.0.1", 4049))
            time.sleep(0.02)
            if select.select([lamp], [], [], 0)[0]:
                break
        assert at > 2 * 2 * HZ and len(lamp.recv(2000)) == 1450
    finally:
        artist.stdin.close()
        artist.wait(3)
        singer.close()
        lamp.close()


def _halves(frame: bytes) -> tuple:
    rows = [frame[at:at + ROW] for at in range(0, FRAME, ROW)]
    return b"".join(row[:ROW // 2] for row in rows), b"".join(row[ROW // 2:] for row in rows)


def test_last_seconds_are_counted_and_midnight_is_a_salute():
    """Каждую секунду — новая цифра, одна и та же с обеих сторон; в полночь — вспышка, а за ней салют."""
    frames = _frames("newyear", 3, 40, about=(10.5, 2027))
    digits = [frames[round((10.5 - left) * FPS)] for left in (8.5, 7.5, 6.5, 5.5, 4.5, 3.5, 2.5, 1.5, 0.5)]
    assert all(_apart(*_halves(frame)) < 1.01 for frame in digits)
    assert all(_apart(one, other) > 8 for at, one in enumerate(digits) for other in digits[at + 1:])
    before, flash = (max(lux.load(frame) for frame in frames[at:at + 5]) for at in (257, 263))
    assert flash > 0.6 and flash > 1.5 * before
    later = [lux.load(frame) for frame in frames[14 * FPS:]]
    assert max(map(lux.load, frames)) <= lux.LOAD_MAX
    assert min(sum(later[at:at + FPS]) / FPS for at in range(0, len(later) - FPS)) > 0.02, "праздник гаснет"


@pytest.mark.parametrize("left", [364 * 86400, 12 * 86400 + 7, 3 * 86400 + 50000, 50000, 3601, 3599, 61, 45, 11])
def test_time_left_is_seen_from_both_sides(left):
    frames = _frames("newyear", 5, 2, about=(left + 0.5, 2027))
    assert all(0.02 < lux.load(frame) <= lux.LOAD_MAX and min(_lit(frame, 0), _lit(frame, 1)) > 20 for frame in frames)


def _sand(frame: bytes, rows: range) -> int:
    """Сколько огоньков песочных на этих строках одной стороны: красного в них больше, чем синего, — и не стекло."""
    cells = (frame[row * ROW + column * 3:][:3] for row in rows for column in range(16))
    return sum(red > 40 and red > 3 * blue for red, _, blue in cells)


@pytest.mark.parametrize("span", [90, 300, 3600])
def test_sand_runs_out_together_with_the_timer(span):
    """Наверху песка — на столько, сколько осталось, внизу — сколько прошло."""
    share = {left: _frames("hourglass", 3, 0.2, about=(left * span, span))[1] for left in (1.0, 0.75, 0.5, 0.25)}
    above, below = ([_sand(frame, rows) for frame in share.values()] for rows in (range(1, 8), range(8, 15)))
    assert above == sorted(above, reverse=True) and below == sorted(below)
    assert above[0] > 38 and 18 <= above[2] <= 27 and below[0] < 8 and 18 <= below[2] <= 27  # внизу ещё и струйка


def test_timer_ends_with_a_countdown_and_a_bell():
    frames = _frames("hourglass", 3, 14, about=(10.5, 300))
    counted = _frames("newyear", 3, 14, about=(10.5, 2027))
    assert all(_apart(frames[at], counted[at]) < 1 for at in range(FPS, 10 * FPS))  # цифры — те же, что под Новый год
    bell = frames[11 * FPS:]
    assert all(0.02 < lux.load(frame) <= lux.LOAD_MAX and _sand(frame, range(16)) > 40 for frame in bell)


def test_time_left_is_told_in_figures_now_and_then():
    frames = _frames("hourglass", 3, 10, about=(280, 300))
    glass, figures = frames[3 * FPS], frames[8 * FPS]
    assert _apart(glass, figures) > 8 and _apart(glass, frames[4 * FPS]) < 3


def test_midnight_comes_by_the_clock_of_the_speaker():
    lamp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    lamp.bind(("127.0.0.1", 4048))
    lamp.settimeout(3)
    midnight = time.time() + 2.5
    artist = subprocess.Popen([PROGRAM, "127.0.0.1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        artist.stdin.write(f"newyear 1 {midnight} 2027\n".encode())
        artist.stdin.flush()
        assert artist.stdout.readline() == b"+newyear\n"
        flash = 0.0
        while time.time() < midnight + 1 and not flash:
            packet = lamp.recv(2000)
            flash = time.time() if len(packet) > 1000 and sum(packet[10:]) > 50 * len(packet) else 0.0
        assert abs(flash - midnight) < 0.25
    finally:
        artist.stdin.close()
        artist.wait(3)
        lamp.close()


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
