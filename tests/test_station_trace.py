"""Чёрный ящик машины: запись поездки, таблица для Excel, графики и отправка (``station_trace``, ``station_chart``)."""
import csv
import io
import math
import struct
import sys
import time
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_chart as chart  # noqa: E402
import station_trace as st  # noqa: E402

BASE = Path(__file__).resolve().parents[1]
START = time.mktime((2026, 12, 30, 18, 10, 0, 0, 0, -1))


class _Road:
    """Поездка: часы, показания и то, что понесли в Телеграм."""

    def __init__(self, base: Path) -> None:
        self.base, self.now, self.log, self.told, self.parcels, self.free = base, START, [], [], [], 10 ** 9
        self.chat = "Шифу"
        self.start()

    def start(self) -> None:
        self.trace = st.Trace(self.base, self.log.append, clock=lambda: self.now, free=lambda: self.free,
                              draw=lambda path, base, since, log: [b"PNG", b"PNG 2"])
        self.trace.tell = self.told.append
        self.trace.deliver = lambda words, files: files and self.parcels.append((words, files)) or self.chat

    def drive(self, seconds: int, **seen) -> None:
        for _ in range(seconds):
            self.trace.put({"speed": 90.0, "rpm": 2300.4, "coolant": None, **seen})
            self.now += 1

    def rows(self) -> list:
        self.trace._write()
        head, rows = st.read(self.trace.files()[0])
        return [["Время", *head], *rows]

    def parcel(self) -> tuple:
        until = time.time() + 5
        while not self.parcels and time.time() < until:
            time.sleep(0.005)
        words, files = self.parcels.pop()
        return words, dict(files)


@pytest.fixture
def road(tmp_path) -> _Road:
    return _Road(tmp_path)


def test_every_second_is_a_line_that_excel_opens(road):
    road.drive(3)
    road.trace.put({"speed": 91, "errors": ["P0420"], "greeted": True, "fuel_kind": 1.0})
    road.trace.put({"speed": 99})  # в ту же секунду — лишнее
    assert road.rows() == [["Время", "Скорость, км/ч", "Обороты, об/мин"], ["30.12.2026 18:10:00", "90", "2300"],
                           ["30.12.2026 18:10:01", "90", "2300"], ["30.12.2026 18:10:02", "90", "2300"],
                           ["30.12.2026 18:10:03", "91", ""]]
    body = st.table(road.rows())
    assert body.startswith("\ufeffВремя;Скорость, км/ч;".encode()) and body.endswith(b";91;\r\n")


def test_power_goes_off_with_the_ignition(road):
    """Выключили зажигание — колонка погасла на полуслове: пропала не вся поездка, а минута."""
    road.drive(150, volts=14.12)
    path = road.trace.files()[0]
    path.write_bytes(path.read_bytes()[:-7])  # последний кусочек не дописан
    road.start()
    head, rows = st.read(road.trace.files()[0])
    assert head[-1] == "Напряжение, В" and 60 <= len(rows) <= 120 and rows[0][-1] == "14,12"
    assert path.stat().st_size < 1000


def test_new_instrument_adds_a_column_to_the_same_trip(road):
    road.drive(70)
    road.drive(5, coolant=89.6, turbo=1.25)
    rows = road.rows()
    assert rows[0] == ["Время", "Скорость, км/ч", "Обороты, об/мин", "Антифриз, °C", "turbo"] and len(rows) == 76
    assert rows[1][1:] == ["90", "2300", "", ""] and rows[-1][1:] == ["90", "2300", "90", "1,2"]
    assert len(road.trace.files()) == 1


def test_another_trip_is_another_record_and_old_ones_are_forgotten(road):
    for _ in range(st.KEEP + 3):
        road.drive(61)
        road.now += st.GAP_S + 5
    names = [path.name for path in road.trace.files()]
    assert len(names) == st.KEEP and names == sorted(names, reverse=True) and names[0].startswith("2026-12-30_")


def test_full_flash_is_left_alone(road):
    road.free = st.SPARE - 1
    road.drive(200)
    assert not road.trace.files() and len(road.log) == 1 and "тесно" in road.log[0]


def test_charts_of_the_last_trip_are_sent(road):
    assert road.trace.send() == st.EMPTY and road.trace.start() == st.EMPTY
    road.drive(130, burn=7.2)
    assert road.trace.send() == st.SENDING
    words, files = road.parcel()
    assert words == "Поездка 30 декабря: 18:10 – 18:12, 3,2 км, 0,3 л."
    assert list(files) == [f"2026-12-30_18-10-00{end}" for end in ("_1.png", "_2.png", ".csv")]
    lines = list(csv.reader(io.StringIO(files["2026-12-30_18-10-00.csv"].decode("utf-8-sig")), delimiter=";"))
    assert len(lines) == 131 and lines[0][0] == "Время"


def test_a_way_with_stops_is_one_picture(road):
    """30.12: на остановках колонка гасла, и вечер в пути лёг в семь записей. Графики просят за дорогу, а не за кусок."""
    road.drive(100)  # утром — другая поездка
    road.now += st.WAY_S + 200
    began = road.now
    road.drive(120, volts=14.1)
    road.now += 200
    road.start()
    road.drive(180, volts=14.1, coolant=88.0)
    road.trace._write()
    right = road.now + 1800
    road.now = began + 330  # включилась без интернета: часы — с прошлого включения
    road.start()
    road.drive(20)
    road.trace._write()
    road.now = right
    road.start()
    road.drive(60, coolant=90.0)
    assert len(road.trace.files()) == 5 and road.trace.send() == st.SENDING
    words, files = road.parcel()
    clock = [time.strftime("%H:%M", time.localtime(moment)) for moment in (began, road.now - 1)]
    assert words.startswith(f"Поездка 30 декабря: {clock[0]} – {clock[1]}, 8,9 км")
    lines = list(csv.reader(io.StringIO(next(body for name, body in files.items() if name.endswith(".csv"))
                                        .decode("utf-8-sig")), delimiter=";"))
    assert lines[0] == ["Время", "Скорость, км/ч", "Обороты, об/мин", "Антифриз, °C", "Напряжение, В"]
    assert len(lines) == 1 + 120 + 180 + 60 and lines[1][3:] == ["", "14,10"] and lines[-1][3:] == ["90", ""]
    assert len({name[:19] for name in files}) == 1


def test_record_that_was_asked_for_ends_by_itself(road):
    road.drive(100)
    assert road.trace.start(2) == st.STARTED
    road.drive(120)
    assert not road.told
    road.drive(1)
    assert road.told == [st.SENDING]
    words, files = road.parcel()
    assert "18:11 – 18:13" in words and files["2026-12-30_18-10-00.csv"].count(b"\r\n") == 122
    road.drive(300)
    assert len(road.told) == 1


def test_enough_is_enough(road):
    road.drive(10)
    road.trace.start()
    road.drive(30)
    assert road.trace.stop() == st.SENDING
    assert road.parcel()[1]["2026-12-30_18-10-00.csv"].count(b"\r\n") == 31


def test_nobody_to_send_to(road):
    road.drive(10)
    road.chat = ""
    assert road.trace.send() == st.NO_CHAT and not road.parcels and road.trace.files()


# ------------------------------------------------------------------ графики


def _pixels(shot: bytes) -> tuple:
    """PNG → ширина, высота и строки точек."""
    assert shot[:8] == b"\x89PNG\r\n\x1a\n"
    wide, high = struct.unpack("!2I", shot[16:24])
    body, at = b"", 8
    while at < len(shot):
        size, kind = struct.unpack("!I4s", shot[at:at + 8])
        body += shot[at + 8:at + 8 + size] if kind == b"IDAT" else b""
        at += 12 + size
    rows = zlib.decompress(body)
    return wide, high, [rows[row * (wide * 3 + 1) + 1:(row + 1) * (wide * 3 + 1)] for row in range(high)]


def test_real_pictures_are_drawn_by_another_process(road, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "chart").symlink_to(BASE / "assets" / "chart") if sys.platform == "linux" else None
    for second in range(200):
        road.drive(1, coolant=20.0 + second / 4, burn=5 + math.sin(second / 9), volts=14.1, fuel=60.0, load=40.0)
    road.trace._write()
    shots = st.drawn(road.trace.files()[0], BASE, 0.0, road.log.append)
    assert len(shots) == 2 and not road.log
    for shot in shots:
        wide, high, _ = _pixels(shot)
        assert wide == 1080 and high <= 1290  # выше Telegram сожмёт
    assert st.drawn(tmp_path / "нет.csv.gz", BASE, 0.0, road.log.append) == []


def test_line_goes_where_the_numbers_are():
    red = (250, 10, 10)
    points = [(0.0, 0.0), (50.0, 0.0), (50.5, 100.0), (100.0, 100.0)]
    shot, = chart.charts(BASE, "Проба", "", [chart.Panel("Рост", [chart.Line("", red, points)], low=0, high=100)], START,
                         100.0)
    wide, high, rows = _pixels(shot)
    top, bottom = chart.HEAD + chart.CAP, chart.HEAD + chart.CAP + chart.HIGH

    def painted(across: int) -> list:
        return [row for row in range(top, bottom) if rows[row][across * 3:across * 3 + 3] == bytes(red)]

    left, right = painted(chart.LEFT + 100), painted(wide - chart.RIGHT - 100)
    assert left and min(left) > bottom - 6 and right and max(right) < top + 6
    middle = chart.LEFT + (wide - chart.LEFT - chart.RIGHT) // 2
    jump = {row for across in range(middle - 1, middle + 8) for row in painted(across)}
    assert len(jump) > chart.HIGH * 0.95  # скачок — линия, а не дыра


@pytest.mark.parametrize("low, high, marks", [(0, 100, [0, 25, 50, 75, 100]), (12, 15, [12, 13, 14, 15]),
                                              (-9.3, 0.6, [-7.5, -5, -2.5, 0]), (0, 3050, [0, 1000, 2000, 3000])])
def test_marks_of_the_scale_are_round(low, high, marks):
    assert chart.steps(low, high, 4) == marks


def test_where_there_was_no_data_there_is_no_line():
    spans = chart._columns([(0.0, 1.0), (10.0, 1.0), (10.0 + chart.GAP_S + 1, 1.0)], lambda moment: moment,
                           lambda value: value)
    assert 5 in spans and 60 not in spans
    assert chart.charts(BASE, "Пусто", "", [chart.Panel("Нет", [chart.Line("", (1, 2, 3), [])])], START, 10.0) == []
    assert chart.number(-3.25, 1) == "–3,2" and st.summed([(0, 60.0), (60, 60.0)]) == 0.0
