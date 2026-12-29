"""Настоящая программа ``noise``: каждый шум звучит, не хрипит, не кончается и похож на себя. Собирает её
``tools/noise/build.sh``. 29.12 её звуки слушал и чужой классификатор (YAMNet, 521 класс): дождь он назвал дождём,
море — океаном, костёр — треском, сверчков — сверчками, вентилятор — вентилятором; здесь — то, что видно без него."""
import array
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_noise import NOISES, voices  # noqa: E402

RATE, HEAD, SOUND = 48000, 8, 9600
CRIES = Path(__file__).resolve().parents[1] / "assets" / "chimera"
pytestmark = pytest.mark.skipif(not os.environ.get("NOISE_RUN"), reason="нет собранной программы (NOISE_RUN)")


def _run(*argv, seconds: int = 0, seed: int = 7, cries=()) -> "subprocess.CompletedProcess":
    more = (str(seconds), str(seed), *map(str, cries)) if seconds else ()
    return subprocess.run([os.environ["NOISE_RUN"], *argv, *more], stdout=subprocess.PIPE, check=False)


@pytest.fixture(scope="module")
def sounds() -> dict:
    """По двадцать секунд каждого."""
    made = {}
    for noise in NOISES:
        done = _run(noise.name, seconds=20, cries=voices(CRIES, noise))
        assert done.returncode == 0 and len(done.stdout) == 200 * (HEAD + SOUND)
        blocks = [done.stdout[at:at + HEAD + SOUND] for at in range(0, len(done.stdout), HEAD + SOUND)]
        assert not any(any(block[:HEAD]) for block in blocks), "места у шума нет"
        made[noise.name] = array.array("h", b"".join(block[HEAD:] for block in blocks))
    return made


def _level(sound) -> float:
    return 20 * math.log10(math.sqrt(sum(value * value for value in sound) / len(sound)) / 32768 + 1e-9)


def _power(sound, hz: float) -> float:
    """Сколько в звуке этой частоты: Гёрцель по кускам в 0,1 с, полоса — десять герц."""
    size, total = RATE // 10, 0.0
    turn = 2 * math.cos(2 * math.pi * hz / RATE)
    for at in range(RATE, 6 * RATE, size * 2):
        one = two = 0.0
        for value in sound[at:at + size]:
            one, two = value + turn * one - two, one
        total += one * one + two * two - turn * one * two
    return 10 * math.log10(total + 1)


def test_names_are_the_ones_the_speaker_asks_for():
    done = _run()
    assert done.returncode == 0 and sorted(done.stdout.decode().split()) == sorted(noise.name for noise in NOISES)
    assert _run("тишина").returncode == 1


def test_all_are_as_loud_as_a_quiet_radio_and_never_clip(sounds):
    for name, sound in sounds.items():
        assert -33 < _level(sound[2 * RATE:]) < -14, name
        assert max(max(sound), -min(sound)) < 28000, name


def test_starts_out_of_silence(sounds):
    for name, sound in sounds.items():
        assert _level(sound[:RATE // 20]) < _level(sound[2 * RATE:]) - 15, name


def test_never_repeats(sounds):
    other = _run("rain", seconds=2, seed=9).stdout
    size = HEAD + SOUND
    again = array.array("h", b"".join(other[at + HEAD:at + size] for at in range(0, len(other), size)))
    assert again != sounds["rain"][:2 * RATE]
    first, last = sounds["rain"][2 * RATE:3 * RATE], sounds["rain"][12 * RATE:13 * RATE]
    alike = abs(sum(one * two for one, two in zip(first, last))) / math.sqrt(
        sum(one * one for one in first) * sum(two * two for two in last))
    assert alike < 0.05


def test_each_is_like_itself(sounds):
    white, pink, brown = (
        _power(sounds[name], 250) - _power(sounds[name], 4000) for name in ("white", "pink", "brown"))
    assert abs(white) < 4 and pink == pytest.approx(12, abs=3) and brown > 20, "на сколько низ громче верха"
    assert _power(sounds["night"], 4440) - _power(sounds["night"], 1500) > 20, "сверчок звенит на одной ноте"
    assert _power(sounds["rain"], 5000) > _power(sounds["rain"], 300), "дождь шуршит, а не гудит"


def test_beasts_are_heard_from_their_files(tmp_path):
    """Без файлов — одни куры, с ними — весь двор; чужой формат и пропавший файл сценку не портят."""
    farm = next(noise for noise in NOISES if noise.name == "farm")
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")
    alone = _run("farm", seconds=5).stdout
    assert _run("farm", seconds=5, cries=[tmp_path / "нет.wav", broken]).stdout == alone
    assert _run("farm", seconds=5, cries=voices(CRIES, farm)).stdout != alone


def test_birds_sing_above_the_leaves(sounds):
    """Птицы свистят в верхней октаве, лягушек и сверчков в лесу нет."""
    birds = max(_power(sounds["forest"], hz) for hz in range(2600, 5200, 200))
    assert birds > _power(sounds["forest"], 1200) + 6


def test_waves_come_and_go(sounds):
    """Громкость моря ходит волнами, а белого шума — стоит."""
    def swing(sound) -> float:
        levels = [_level(sound[at:at + RATE // 2]) for at in range(2 * RATE, len(sound) - RATE, RATE // 2)]
        return max(levels) - min(levels)

    assert swing(sounds["sea"]) > 5 > 1 > swing(sounds["white"])


def test_goes_quietly_when_nobody_listens():
    process = subprocess.Popen([os.environ["NOISE_RUN"], "sea"], stdout=subprocess.PIPE)
    assert len(process.stdout.read(HEAD + SOUND)) == HEAD + SOUND
    process.stdout.close()
    assert process.wait(timeout=10) in (0, -13)  # сама или по SIGPIPE
