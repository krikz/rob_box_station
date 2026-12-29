"""Чем колонка слушает: какая обработка есть на этой прошивке, каналы и заводские слова."""
import os
import stat
import struct
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_hearing as sg  # noqa: E402

ON_LINUX = pytest.mark.skipif(os.name == "nt", reason="программы — скрипты с #!")


def _tool(path: Path, body: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(path.stat().st_mode & ~stat.S_IXUSR)  # так файлы кладёт обновление
    return str(path)


def test_channels_are_taken_apart():
    block = struct.pack("<6h", 1, 20, 300, 4, 50, 600)
    assert [struct.unpack("<2h", sg.channel(block, number, 3)) for number in range(3)] == [(1, 4), (20, 50), (300, 600)]
    assert sg.channel(block, 0, 1) is block


@pytest.mark.parametrize("line, own", [
    ("Скажи «стоп», и я замолчу.", True), ("Хватит, наверное, на сегодня.", True), ("Сделал тише.", True),
    ("Хватает ли молока?", False), ("Доброе утро!", False), ("", False),
    ("Четыре числа через точку: 192, 168, 1, 73.", True), ("Яркость лампы сто из ста.", True),
    ("Ещё 2112 шагов.", True), ("Стоит он 150000 рублей.", True), ("До дачи 1200 м.", False),
    ("Сегодня 15 градусов, 29 декабря 2026 года.", False)])
def test_own_words_are_noticed(line, own):
    assert sg.names_a_word(line) is own


@ON_LINUX
@pytest.mark.parametrize("answers, found", [((0, 0), ["hearing", "echo"]), ((2, 0), ["echo"]), ((0, None), ["hearing"]),
                                            ((None, None), [])])
def test_only_what_works_on_this_firmware_is_used(tmp_path, answers, found):
    """Библиотека обработки лежит в прошивке: на другой колонке ``hearing check`` ответит отказом."""
    for name, code in zip((sg.HEARING, sg.ECHO), answers):
        if code is not None:
            _tool(tmp_path / name, f"import sys\nsys.exit({code} if 'check' in sys.argv else 1)\n")
    fronts = sg.fronts(tmp_path)
    assert [Path(front.program).name for front in fronts] == found
    assert [front.channels for front in fronts] == [{"hearing": 3, "echo": 1}[name] for name in found]


def _until(condition) -> bool:
    deadline = time.time() + 10
    while not condition() and time.time() < deadline:
        time.sleep(0.01)
    return condition()


@ON_LINUX
def test_word_is_told_from_the_program(tmp_path):
    program = _tool(tmp_path / "hearing", "import sys\nwhile len(sys.stdin.buffer.read(2880)) == 2880:\n"
                                          "    print('стоп', flush=True)\n")
    os.chmod(program, 0o755)
    said: list = []
    words = sg.Words(program, said.append, print)
    words.hear(bytes(2880))
    assert _until(lambda: said == ["стоп"])
    words.close()


@ON_LINUX
def test_deaf_program_does_not_hold_the_microphone(tmp_path):
    """Процессор занят хором, слушатель слов не поспевает: кадры теряет он, а не микрофон."""
    program = _tool(tmp_path / "hearing", "import time\ntime.sleep(60)\n")
    os.chmod(program, 0o755)
    words, began = sg.Words(program, print, print), time.monotonic()
    for _ in range(300):
        words.hear(bytes(2880))
    assert time.monotonic() - began < 5
    words.close()


@ON_LINUX
def test_dead_program_is_started_again_later(tmp_path):
    program, log = _tool(tmp_path / "hearing", "import sys\nsys.exit(2)\n"), []
    os.chmod(program, 0o755)
    words = sg.Words(program, print, log.append)
    assert _until(lambda: words.hear(bytes(2880)) or bool(log))
    count = len(log)
    words.hear(bytes(2880))
    assert words.proc is None and len(log) == count == 1  # до срока не дёргаем и в журнал не пишем
    words.retry_at = 0.0
    words.hear(bytes(2880))
    assert words.proc is not None
    words.close()
