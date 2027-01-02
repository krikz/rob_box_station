"""Настоящая программа голосовых: что записал микрофон, доезжает в чат, а что записали там — звучит дома.

Нужна собранная ``voice`` для этой машины: ``VOICE_RUN=tools/voice/out/voice.x86_64`` (``bash tools/voice/build.sh``).
Есть ``ffmpeg`` — сверяемся и с ним: Telegram читает и пишет такие же файлы."""

import array
import math
import os
import shutil
import struct
import subprocess

import pytest

PROGRAM = os.environ.get("VOICE_RUN", "")
pytestmark = pytest.mark.skipif(not PROGRAM, reason="нет VOICE_RUN — собранной программы voice")
FFMPEG = shutil.which("ffmpeg")


def _run(do: str, data: bytes) -> bytes:
    done = subprocess.run([PROGRAM, *do.split()], input=data, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout


def _refused(do: str, data: bytes) -> str:
    done = subprocess.run([PROGRAM, *do.split()], input=data, capture_output=True, timeout=60)
    assert done.returncode == 1 and done.stdout == b""
    return done.stderr.decode()


def _speech(rate: int, seconds: float) -> array.array:
    """Похоже на гласные: основной тон плывёт, громкость дышит слогами."""
    sound = array.array("h")
    for at in range(int(rate * seconds)):
        moment = at / rate
        phase = 2 * math.pi * (180 * moment - 30 / 2.2 * math.cos(moment * 2.2))
        voice = sum(math.sin(phase * part) / part for part in (1, 2, 3, 5))
        sound.append(int(6000 * voice * (0.55 + 0.45 * math.sin(moment * 9))))
    return sound


def _alike(one: array.array, other: array.array) -> float:
    """Насколько похожи два звука, 0–1, — с лучшим сдвигом до полусотни отсчётов."""
    def at(shift: int) -> float:
        pairs = [(one[i], other[i + shift]) for i in range(60, min(len(one), len(other)) - 60, 3)]
        top = sum(a * b for a, b in pairs)
        return top / (math.sqrt(sum(a * a for a, _ in pairs) * sum(b * b for _, b in pairs)) or 1)
    return max(at(shift) for shift in range(-50, 51))


@pytest.mark.parametrize("seconds", [0.31, 1.0, 7.3])
def test_there_and_back(seconds):
    said = _speech(16000, seconds)
    letter = _run("pack", said.tobytes())
    heard = array.array("h", _run("open", letter))
    assert letter.startswith(b"OggS") and len(letter) < 5000 * seconds + 400
    assert len(heard) == len(said) * 3 // 2  # ни тишины в начале, ни хвоста
    assert _alike(_speech(24000, seconds), heard) > 0.8  # форму волны Opus не бережёт, а слышно то же самое


def test_ready_phrases_are_packed_tighter():
    """Фраз впрок — полторы тысячи: плотнее, а слышно то же самое."""
    said = _speech(16000, 5.0).tobytes()
    usual, tight = _run("pack", said), _run("pack 16000", said)
    assert len(tight) < 0.75 * len(usual) and len(_run("pack 32000", said)) == len(usual)
    assert _alike(_speech(24000, 5.0), array.array("h", _run("open", tight))) > 0.8


def test_pages_are_whole():
    """Номера страниц подряд, часы идут вперёд, контрольная сумма сходится: битое Telegram не играет."""
    letter, at, seen = _run("pack", _speech(16000, 3.5).tobytes()), 0, []
    while at < len(letter):
        assert letter[at:at + 4] == b"OggS"
        flags, clock, _serial, number, told = struct.unpack_from("<xxxxxBqIII", letter, at)
        laces = letter[at + 27:at + 27 + letter[at + 26]]
        size = 27 + len(laces) + sum(laces)
        assert _crc(letter[at:at + 22] + bytes(4) + letter[at + 26:at + size]) == told
        seen.append((number, flags, clock))
        at += size
    assert [number for number, _, _ in seen] == list(range(len(seen))) and len(seen) == 6
    assert seen[0][1] == 2 and seen[-1][1] == 4 and [clock for *_, clock in seen] == sorted(clock for *_, clock in seen)


def _crc(data: bytes) -> int:
    total = 0
    for byte in data:
        total ^= byte << 24
        for _ in range(8):
            total = (total << 1 ^ (0x04C11DB7 if total >> 31 else 0)) & 0xFFFFFFFF
    return total


def test_what_arrived_is_played():
    """Связь оборвалась на середине: звучит то, что дошло. Битый пакет — пропуск, а не отказ."""
    letter = _run("pack", _speech(16000, 4).tobytes())
    half = _run("open", letter[:len(letter) // 2])
    assert 24000 < len(half) // 2 < 80000
    second = letter.index(b"OggS", letter.index(b"OggS", 200) + 1)  # страница с середины речи, а в ней — её пакеты
    inside = second + 27 + letter[second + 26] + 300
    spoilt = letter[:inside] + bytes(range(60)) + letter[inside + 60:]
    assert len(_run("open", spoilt)) > 24000 * 2 * 3


@pytest.mark.parametrize("do, data, why", [
    ("open", b"", "это не Ogg"), ("open", b"ID3" + bytes(100), "это не Ogg"),
    ("open", b"OggS" + bytes(22) + b"\1\x05hello", "не Opus"), ("open", b"OggS" + bytes(24), "пустое"),
    ("pack", b"", "звука нет"), ("sing", b"", "open | pack"), ("open pack", b"", "open | pack"),
    ("open 16000", b"", "open | pack"), ("pack 16000 2", b"", "open | pack"),
    ("speech", b"", "нет речи"), ("speech", b"ID3", "нет речи"), ("speech", b"OggS" + bytes(5000), "нет речи"),
    ("speech", b"ID3\4\0\0\0\0\x7f\x7f" + bytes(300), "нет речи")])
def test_the_rest_is_refused(do, data, why):
    assert why in _refused(do, data)


@pytest.mark.skipif(not FFMPEG, reason="нет ffmpeg")
def test_others_understand_it_and_it_understands_others(tmp_path):
    """Телефон пишет 48 кГц, бывает и стерео; и чужая программа читает наше."""
    said, phone = _speech(16000, 5), _speech(24000, 5)
    ours, theirs = tmp_path / "ours.ogg", tmp_path / "theirs.ogg"
    ours.write_bytes(_run("pack", said.tobytes()))
    raw = ["-f", "s16le", "-ar", "24000", "-ac", "1"]
    read = subprocess.run([FFMPEG, "-v", "error", "-i", str(ours), *raw, "-"], capture_output=True, check=True)
    told = array.array("h", read.stdout)
    assert read.stderr == b"" and _alike(phone, told) > 0.8
    assert _alike(told, array.array("h", _run("open", ours.read_bytes()))) > 0.99
    subprocess.run([FFMPEG, "-v", "error", *raw, "-i", "-", "-ac", "2", "-c:a", "libopus", "-b:a", "32k", str(theirs)],
                   input=phone.tobytes(), check=True)
    heard = array.array("h", _run("open", theirs.read_bytes()))
    assert abs(len(heard) - len(phone)) < 30 and _alike(phone, heard) > 0.8


# ------------------------------------------------------------------ речь из облака


def _mp3(speech: array.array, rate: int, *how: str) -> bytes:
    """То же, что шлёт облако: LAME, метка ID3, потом кадры."""
    raw = ["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-"]
    done = subprocess.run([FFMPEG, "-v", "error", *raw, *how, "-f", "mp3", "-"], input=speech.tobytes(), capture_output=True,
                          check=True)
    return done.stdout


def _spoken(data: bytes) -> tuple:
    """Частота и отсчёты."""
    heard = _run("speech", data)
    return int.from_bytes(heard[:4], "little"), array.array("h", heard[4:])


def test_silence_is_understood():
    """Этим кадром колонка при запуске проверяет, умеет ли программа речь."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from station_mp3 import SILENCE

    assert _spoken(SILENCE) == (24000, array.array("h", bytes(1152)))


@pytest.mark.skipif(not FFMPEG, reason="нет ffmpeg")
@pytest.mark.parametrize("rate, how", [
    (24000, ["-b:a", "64k"]), (24000, ["-b:a", "32k"]), (48000, ["-b:a", "64k"]), (24000, ["-b:a", "64k", "-ac", "2"])],
    ids=["обычно", "медленная связь", "Яндекс", "стерео"])
def test_speech_from_the_cloud_is_heard(rate, how):
    said = _speech(rate, 3.0)
    got, heard = _spoken(_mp3(said, rate, *how))
    late = len(heard) - len(said)
    assert got == rate and 0 < late < 0.12 * rate, "кодировщик добавляет тишину по краям, не больше"
    start = next(at for at in range(0, 4 * 1152, 1) if _alike_at(said, heard, at) > 0.97)
    assert start < 0.1 * rate


def _alike_at(one: array.array, other: array.array, shift: int) -> float:
    pairs = [(one[i], other[i + shift]) for i in range(2000, 14000, 37)]
    return sum(a * b for a, b in pairs) / (math.sqrt(sum(a * a for a, _ in pairs) * sum(b * b for _, b in pairs)) or 1)


@pytest.mark.skipif(not FFMPEG, reason="нет ffmpeg")
def test_every_piece_is_heard_at_once():
    """Кусок дошёл — его кадры уже звучат, даже если следующий придёт через секунду. Разрезать поток можно где угодно."""
    speech = _mp3(_speech(24000, 3.0), 24000, "-b:a", "64k")
    whole = _run("speech", speech)
    program = subprocess.Popen([PROGRAM, "speech"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    heard, at = b"", 0
    for size in (700, 1, 191, 2000, 7):
        program.stdin.write(speech[at:at + size])
        at += size
        due = 4 + 1152 * ((at - 45) // 192 - 2)  # кадр — 192 байта; первые два ещё ждут своих данных
        while len(heard) < due:
            heard += os.read(program.stdout.fileno(), 1 << 16)
    rest, _ = program.communicate(speech[at:], timeout=30)
    assert program.returncode == 0 and heard + rest == whole
