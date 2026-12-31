"""Кто рисует живые картинки (``station_fields``): программа одна, картинки — по очереди, прощается сама."""
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_fields as sf  # noqa: E402
from station_words import words_of  # noqa: E402


class _Program:
    """Запущенная программа: что ей сказали и чем кончилось."""

    def __init__(self, words, **_pipes) -> None:
        self.words, self.asked, self.left, self.stuck = words, [], False, False
        self.said, self.stdin = threading.Event(), self

    def write(self, line: bytes) -> None:
        if self.left:
            raise BrokenPipeError
        self.asked.append(line.decode().split())
        self.said.set()

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.left = not self.stuck

    def kill(self) -> None:
        self.left, self.stuck = True, False

    def poll(self):
        return 0 if self.left else None

    def wait(self, seconds) -> int:
        if self.stuck:
            raise subprocess.TimeoutExpired("fields", seconds)
        return 0


@pytest.fixture
def studio(tmp_path):
    (tmp_path / "assets/fields").mkdir(parents=True)
    (tmp_path / sf.PROGRAM).write_bytes(b"")
    started, log, waited, now = [], [], [], [100.0]

    def start(words, **pipes):
        started.append(_Program(words, **pipes))
        return started[-1]

    def pause(seconds):
        waited.append(round(seconds, 1))
        now[0] += seconds

    fields = sf.Fields(tmp_path, log.append, start=start, clock=lambda: now[0], pause=pause)
    fields.started, fields.log, fields.waited, fields.now = started, log, waited, now
    yield fields
    fields.stop()


def test_one_program_draws_one_picture_after_another(studio):
    studio.show("http://10.1.1.50", "lorenz")
    studio.show("http://10.1.1.50", "coral")
    assert len(studio.started) == 1 and studio.on
    assert studio.started[0].words[1:] == ["10.1.1.50"]
    assert [name for name, _ in studio.started[0].asked] == ["lorenz", "coral"]
    assert all(int(seed) > 0 for _, seed in studio.started[0].asked)


def test_lamp_has_moved_to_another_address(studio):
    studio.show("http://10.1.1.50", "lorenz")
    studio.show("http://10.1.1.51:80", "lorenz")
    assert [program.words[1] for program in studio.started] == ["10.1.1.50", "10.1.1.51"] and studio.started[0].left


def test_pictures_take_turns_until_another_is_asked_for(studio, monkeypatch):
    monkeypatch.setattr(sf, "TURN_S", 0.01)
    studio.show("http://10.1.1.50", "life sand")
    program = studio.started[0]
    for _ in range(500):
        if len(program.asked) >= 4:
            break
        program.said.wait(0.02)
        program.said.clear()
    assert [name for name, _ in program.asked][:4] == ["life", "sand", "life", "sand"]
    studio.show("http://10.1.1.50", "pond")
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and thread.daemon:
            thread.join(0.2)
    assert program.asked[-1][0] == "pond"


def test_new_one_waits_until_the_lamp_forgets_the_last(studio):
    """Лампа, на которой выбрали другую картинку, не слушает того, кто рисует, пока он не помолчит две с
    половиной секунды."""
    studio.show("http://10.1.1.50", "lorenz")
    assert studio.waited == [0.0]
    studio.stop()
    assert not studio.on and studio.started[0].left
    studio.now[0] += 1
    studio.show("http://10.1.1.50", "coral")
    assert studio.waited == [0.0, sf.HUSH_S - 1] and len(studio.started) == 2


def test_dancer_gets_the_picture_and_is_not_waited_for(studio):
    """Танцор сначала сам молчит и слушает: лампе, на которой только что зажгли картинку, он не мешает."""
    studio.show("http://10.1.1.50", "lorenz")
    studio.stop()
    studio.dance("http://10.1.1.50", 'effect "Кот"')
    studio.dance("http://10.1.1.50", 'effect "Пёс"')
    (name, seed, path), (_, _, same) = studio.started[1].asked
    assert name == sf.DANCE and int(seed) > 0 and path == same
    assert Path(path).read_text(encoding="utf-8") == 'effect "Пёс"'
    assert studio.waited == [0.0] and len(studio.started) == 2


def test_music_in_the_room_is_sent_only_to_those_who_dance(studio, monkeypatch):
    """Лампа танцует и под чужую музыку, а остальным картинкам, что слышно в комнате, знать незачем."""
    program = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    program.bind(("127.0.0.1", 0))
    program.settimeout(2)
    monkeypatch.setattr(sf, "ROOM", program.getsockname())
    studio.overhear(b"early")
    studio.show("http://10.1.1.50", "lorenz")
    studio.overhear(b"not for lorenz")
    studio.show("http://10.1.1.50", sf.MUSIC)
    studio.overhear(b"song 1")
    studio.dance("http://10.1.1.50", 'effect "Кот"')
    studio.overhear(b"song 2")
    studio.stop()
    studio.overhear(b"late")
    assert [program.recv(100), program.recv(100)] == [b"song 1", b"song 2"]
    program.setblocking(False)
    with pytest.raises(BlockingIOError):
        program.recv(100)
    program.close()
    studio.show("http://10.1.1.50", "spectrum")
    for _ in range(3):  # программы нет или она ещё не слушает: микрофон этого не замечает
        studio.overhear(b"to nobody")


def test_program_that_fell_or_hangs_is_not_a_trouble(studio):
    studio.show("http://10.1.1.50", "lorenz")
    studio.started[0].left = True  # упала сама
    assert not studio.on
    studio.show("http://10.1.1.50", "lorenz")
    assert studio.on and len(studio.started) == 2
    studio.started[1].stuck = True
    studio.stop()
    assert studio.started[1].left and not studio.on
    studio.stop()


@pytest.mark.parametrize("version, takes", [
    ("v0.4.0", True), ("v0.10.2", True), ("v1.0.0", True), ("0.1.0-dev-main-7", False), ("v0.3.0", False),
    (None, False), ("", False), ("main-7", True)])
def test_which_lamp_shows_frames_of_others(version, takes):
    assert sf.takes_frames(version) is takes


def _at(moment: str) -> float:
    return time.mktime(time.strptime(moment, "%Y-%m-%d %H:%M:%S"))


def test_countdown_is_told_when_midnight_is(studio, monkeypatch):
    monkeypatch.setattr(sf.time, "time", lambda: _at("2026-12-31 23:10:00"))
    studio.show("http://10.1.1.50", "newyear")
    name, seed, midnight, year = studio.started[0].asked[0]
    assert (name, float(midnight), year) == ("newyear", _at("2027-01-01 00:00:00"), "2027") and int(seed) > 0


def test_hourglass_is_told_about_the_timer(studio):
    studio.show("http://10.1.1.50", "hourglass")
    studio.timer = lambda: (1798750800.25, 300)
    studio.show("http://10.1.1.50", "hourglass")
    plain, timed = studio.started[0].asked
    assert len(plain) == 2 and timed[0] == "hourglass" and timed[2:] == ["1798750800.25", "300"]


@pytest.mark.parametrize("now, year, said", [
    ("2026-12-28 12:20:09", 2027, "До Нового года три дня одиннадцать часов. Отсчёт — на лампе."),
    ("2026-12-31 23:10:00", 2027, "До Нового года пятьдесят минут. Отсчёт — на лампе."),
    ("2026-12-31 23:59:30", 2027, "До Нового года меньше минуты. Отсчёт — на лампе."),
    ("2027-01-01 00:00:00", 2027, "С Новым годом! На лампе салют."),
    ("2027-01-01 21:00:00", 2027, "С Новым годом! На лампе салют."),
    ("2027-01-02 00:00:00", 2028, "До Нового года 364 дня. Отсчёт — на лампе."),
    ("2027-12-11 10:00:00", 2028, "До Нового года 20 дней. Отсчёт — на лампе.")])
def test_how_long_till_the_new_year(monkeypatch, now, year, said):
    """Первого января праздник весь день: перезапуск колонки его не кончает."""
    monkeypatch.setattr(sf.time, "time", lambda: _at(now))
    assert sf.new_year(_at(now)) == (_at(f"{year}-01-01 00:00:00"), year)
    assert next(field for field in sf.FIELDS if field.draws == sf.COUNTDOWN).line == said
    assert bool(sf.seasonal(_at(now))) is ("-12-" in now or "-01-01" in now)


def test_names_do_not_repeat():
    names = [" ".join(words_of(name)) for field in sf.FIELDS for name in (field.name, *field.also, *field.loose)]
    assert sorted(names) == sorted(set(names))
    alone = {field.draws for field in sf.FIELDS if " " not in field.draws}
    assert {name for field in sf.FIELDS for name in field.draws.split()} == alone
