"""Чёрный ящик машины: показания раз в секунду — в таблицу, а по просьбе — графики и таблица в Телеграм.

Шифу 30.12, из машины: «чтобы Игорёк сделал запись показаний, какие можно снять, и прислал мне в телегу графики и CSV».

Пишется каждая поездка, а не только по просьбе: «что это сейчас было?» спрашивают уже потом. Показания кладёт
:mod:`station_car`, слова разбирает он же. Питание у колонки в машине пропадает вместе с зажиганием, поэтому на флешку
она пишет раз в минуту — сжатыми кусочками, час поездки занимает пятьдесят килобайт.

Рисует отдельная программа — этот же файл: у колонки на графики уходят секунды, а слушать и говорить ей надо и в это
время."""
from __future__ import annotations

import csv
import gzip
import io
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, NamedTuple, Optional

import station_chart
from station_chart import Line, Panel, number

FOLDER = "trips"
#: Сколько строк копить до записи на флешку; тишина дольше — это уже другая запись, с.
BATCH, GAP_S = 60, 600.0
#: Стояли не дольше — дорога та же, с. Колонка гаснет вместе с зажиганием: 30.12 вечер в пути лёг в семь записей, и
#: на «пришли графики» ушли бы последние полчаса из четырёх часов.
WAY_S = 5400.0
#: Сколько записей помнить, сколько байт им можно занять (десять часов дороги) и сколько места оставить колонке самой.
KEEP, MOST, SPARE = 24, 1 << 19, 3 << 19
#: Чаще не пишем: приборы можно спросить и дважды в секунду, а графику столько ни к чему, с.
EVERY_S = 0.9
#: Самая длинная запись по просьбе, мин; столько рисует программа, самое большее, с.
LONGEST, DRAW_S = 240, 120.0

STARTED = "Пишу показания. Закончу — пришлю графики и таблицу в Телеграм."
SENDING = "Рисую графики. Пришлю их в Телеграм вместе с таблицей."
EMPTY = "Показаний у меня ещё нет: сначала подключи меня к машине."
NO_CHAT = "Телеграм ко мне не подключён. Запись заберёт бригада и пришлёт сама."
#: 31.12 дома попросили «выключай запись», которой не было, — и в Телеграм ушли графики позавчерашней поездки.
IDLE = "Сейчас я ничего не записываю. А прошлую поездку пришлю, если скажешь «пришли графики»."
#: Всё, что она говорит: озвучить заранее, в дороге интернета может и не быть.
SAYS = STARTED, SENDING, EMPTY, NO_CHAT, IDLE


class Column(NamedTuple):
    """Показание: как зовётся в таблице и сколько в нём знаков после запятой."""

    title: str
    places: int = 0


#: Показания (``station_elm.SENSORS`` и посчитанные) по порядку столбцов. Незнакомое встанет в конец.
COLUMNS = {
    "speed": Column("Скорость, км/ч"), "rpm": Column("Обороты, об/мин"), "load": Column("Нагрузка, %"),
    "throttle": Column("Дроссель, %"), "burn": Column("Расход, л/ч", 2), "litres": Column("Расход, л/100 км", 1),
    "coolant": Column("Антифриз, °C"), "oil": Column("Масло, °C"), "intake": Column("Воздух на впуске, °C"),
    "outside": Column("За бортом, °C"), "volts": Column("Напряжение, В", 2), "fuel": Column("Топливо в баке, %", 1),
    "pedal": Column("Педаль газа, %"), "opens": Column("Заслонке велено, %"), "fill": Column("Наполнение цилиндров, %"),
    "short_trim": Column("Поправка топлива, %", 1), "long_trim": Column("Поправка топлива долгая, %", 1),
    "short_trim_2": Column("Поправка топлива, ряд 2, %", 1),
    "long_trim_2": Column("Поправка топлива долгая, ряд 2, %", 1), "air": Column("Расход воздуха, г/с", 1),
    "pressure": Column("Давление во впуске, кПа"), "around": Column("Давление снаружи, кПа"),
    "rail": Column("Давление топлива, кПа"), "timing": Column("Зажигание, °", 1), "lambda": Column("Смесь, λ", 3),
    "loop": Column("Смесь по датчику: 2 — да"), "before_cat": Column("Кислород до катализатора, В", 2),
    "after_cat": Column("Кислород после, В", 2), "cat_heat": Column("Катализатор, °C"),
    "purge": Column("Продувка паров бензина, %"), "egr": Column("Возврат выхлопа, %"),
    "mileage": Column("Пробег, км", 1),
    # а это отвечают немногие
    "torque": Column("Тяга двигателя, %"), "asked": Column("Тягу просит водитель, %"),
    "torque_top": Column("Наибольшая тяга, Н·м"), "gear": Column("Коробка понижает, раз", 2),
    "mix_1": Column("Смесь по датчику, λ", 3), "mix_volts": Column("Смесь по датчику кислорода, λ", 3),
    "cat_heat_2": Column("Катализатор, ряд 2, °C"), "cat_out": Column("Выхлоп после катализатора, °C"),
    "fuel_press": Column("Давление бензина, кПа"), "rail_vacuum": Column("Давление топлива от впуска, кПа"),
    "rail_abs": Column("Давление в рампе, кПа"), "egr_error": Column("Ошибка возврата выхлопа, %", 1),
    "throttle_rel": Column("Дроссель от упора, %"), "throttle_b": Column("Дроссель, второй датчик, %"),
    "pedal_2": Column("Педаль, второй датчик, %"), "pedal_rel": Column("Педаль от упора, %"),
    "injects": Column("Впрыск, °", 1), "ethanol": Column("Спирт в бензине, %"),
    "hybrid": Column("Тяговая батарея, %"),
}
#: Служебное: в таблице ни к чему.
_ASIDE = frozenset(("fuel_kind", "runs", "lamp_km", "clear_km", "lamp_min", "clear_min", "warmups"))
WHEN = "Время"
_BLUE, _AMBER, _RED, _GREEN = (92, 200, 255), (255, 176, 72), (255, 107, 107), (126, 217, 87)
_YELLOW, _VIOLET, _PINK = (255, 221, 87), (196, 144, 255), (255, 143, 199)


def _column(name: str) -> Column:
    return COLUMNS.get(name) or Column(name, 1)


class Trace:
    """Записи поездок. :meth:`put` — показания, раз в секунду и чаще; :meth:`start`, :meth:`stop` и :meth:`send` —
    просьбы, их ответ — что сказать."""

    #: Отнести в Телеграм: слова и файлы (имя, байты) → кому понесла; пусто — некому. Сказать самой, не дожидаясь вопроса.
    deliver: Callable[[str, list], str] = staticmethod(lambda words, files: "")
    tell: Callable[[str], object] = staticmethod(lambda line: None)
    #: Что приписать к графикам: ошибки и самопроверки двигателя.
    more: Callable[[], str] = staticmethod(lambda: "")

    def __init__(self, base: Path, log: Callable[[str], None], *, clock: Callable[[], float] = time.time,
                 free: Optional[Callable[[], int]] = None, draw: Optional[Callable] = None) -> None:
        self._base, self._folder, self._log, self._clock = base, base / FOLDER, log, clock
        self._free = free or (lambda: shutil.disk_usage(self._folder).free)
        self._draw = draw or drawn
        self._lock = threading.RLock()
        self._path: Optional[Path] = None
        self._names: list = []
        self._rows: list = []
        self._at = float("-inf")
        self._full = False
        #: Запись по просьбе: с какого времени и до какого.
        self._since = self._until = 0.0

    # ---------------------------------------------------------------- показания

    def put(self, seen: dict) -> None:
        """Показания сейчас: имя → число или ``None``."""
        now = self._clock()
        known = {name: float(value) for name, value in seen.items()
                 if isinstance(value, (int, float)) and not isinstance(value, bool) and name not in _ASIDE}
        with self._lock:
            if known and not 0 <= now - self._at < EVERY_S:
                if not 0 <= now - self._at <= GAP_S or set(known) - set(self._names):
                    self._turn_over(now, known)
                self._at = now
                self._rows.append([datetime.fromtimestamp(now).strftime("%d.%m.%Y %H:%M:%S"), *(
                    f"{known[name]:.{_column(name).places}f}".replace(".", ",") if name in known else ""
                    for name in self._names)])
                if len(self._rows) >= BATCH:
                    self._write()
            over = self._since and now >= self._until
        if over:  # время записи вышло
            self.tell(self.stop())

    def files(self) -> list:
        """Поездки, новые — первыми."""
        return sorted(self._folder.glob("*.csv.gz"), reverse=True)

    def past(self) -> Iterator[Iterator[tuple]]:
        """Прошлые поездки, старые — первыми; у каждой — (секунда, показания). Той, что пишется сейчас, здесь нет."""
        with self._lock:
            now = self._path if 0 <= self._clock() - self._at <= GAP_S else None
        return (looks(path) for path in reversed(self.files()) if path != now)

    def _turn_over(self, now: float, known: dict) -> None:
        """Новая поездка — или машина заговорила о том, о чём молчала: столбцов прибавилось."""
        self._write()
        same = self._path if 0 <= now - self._at <= GAP_S else None
        self._names = [name for name in (*COLUMNS, *sorted(set(known) - set(COLUMNS)))
                       if name in known or same and name in self._names]
        self._path = same or self._folder / datetime.fromtimestamp(now).strftime("%Y-%m-%d_%H-%M-%S.csv.gz")
        self._full = self._full and bool(same)
        if same and same.exists():  # поездка-то одна: дописать прежним строкам пустые столбцы
            titles, rows = read(same)
            fresh = [_column(name).title for name in self._names]
            at = [titles.index(title) if title in titles else None for title in fresh]
            self._store(same, [[WHEN, *fresh], *([row[0], *("" if place is None else row[1 + place] for place in at)]
                                                 for row in rows)], "wb")

    def _write(self) -> None:
        rows, self._rows = self._rows, []
        if not rows or self._path is None or self._full:
            return
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            fresh = not self._path.exists()
            if fresh:
                self._tidy()
            self._full = self._free() < SPARE
            if self._full:
                self._log("🚗 запись поездки: на флешке тесно, дальше не пишу")
                return
            head = [[WHEN, *(_column(name).title for name in self._names)]] if fresh else []
            self._store(self._path, [*head, *rows], "ab")
        except OSError as exc:
            self._full = True
            self._log(f"🚗 запись поездки: {exc}")

    @staticmethod
    def _store(path: Path, rows: list, mode: str) -> None:
        with open(path, mode) as out:
            out.write(gzip.compress(table(rows), 6))

    def _tidy(self) -> None:
        """Забыть самые давние поездки: их помнится не больше :data:`KEEP` и :data:`MOST`."""
        taken = 0
        for place, path in enumerate(self.files(), 1):
            taken += path.stat().st_size
            if place >= KEEP or taken > MOST:
                path.unlink()

    # ---------------------------------------------------------------- просьбы

    def start(self, minutes: float = 0) -> str:
        """Записать отдельно: столько минут или пока не скажут «хватит»."""
        with self._lock:
            if self._clock() - self._at > GAP_S:
                return EMPTY
            self._since = self._clock()
            self._until = self._since + 60 * min(minutes or LONGEST, LONGEST)
        return STARTED

    def stop(self) -> str:
        """Хватит: прислать записанное. Отдельно не просили, а машина на связи — эту поездку: она пишется и так."""
        with self._lock:
            since, self._since = self._since, 0.0
            writes = since or self._clock() - self._at <= GAP_S
        return self.send(since) if writes else IDLE

    def send(self, since: float = 0.0) -> str:
        """Прислать графики и таблицу последней поездки, а ``since`` — только с этого времени."""
        with self._lock:
            self._write()
        if not self.files():
            return EMPTY
        if not self.deliver("", []):
            return NO_CHAT
        threading.Thread(target=self._send, args=(since,), daemon=True).start()
        return SENDING

    def _send(self, since: float) -> None:
        with tempfile.TemporaryDirectory(prefix="way-") as folder:
            path = self.files()[0] if since else joined(self.way(), Path(folder))
            shots = self._draw(path, self._base, since, self._log)
            words, (head, rows) = caption(path, since), read(path)
        name = path.name.removesuffix(".csv.gz")
        body = table([[WHEN, *head], *(row for row in rows if moment(row) >= since)])
        self._log(f"🚗 запись {name}: картинок {len(shots)}, таблица {len(body) >> 10} КБ")
        words = "\n\n".join(filter(None, (words, self.more())))
        self.deliver(words, [*((f"{name}_{place}.png", shot) for place, shot in enumerate(shots, 1)),
                             (f"{name}.csv", body)])

    def way(self) -> list:
        """Последняя дорога — записи подряд, старые первыми: путь, столбцы, строки. Из тех, что ложатся одна поверх
        другой, верна длинная: короткую колонка писала, включившись без интернета, со вчерашними часами."""
        told = [(path, *read(path)) for path in self.files()]
        spans: list = []
        for piece in sorted((piece for piece in told if piece[2]), key=lambda piece: -len(piece[2])):
            begin, end = moment(piece[2][0]), moment(piece[2][-1])
            if all(end < other or begin > until for other, until, _piece in spans):
                spans.append((begin, end, piece))
        way: list = []
        for begin, end, piece in sorted(spans, key=lambda span: -span[0]):
            if not way or way[0][0] - end <= WAY_S:
                way.insert(0, (begin, piece))
        return [piece for _begin, piece in way]


# ------------------------------------------------------------------ запись → числа


def table(rows: list) -> bytes:
    """Строки → CSV, который русский Excel открывает двойным щелчком: между столбцами точка с запятой, в числах
    запятая."""
    text = io.StringIO()
    csv.writer(text, delimiter=";", lineterminator="\r\n").writerows(rows)
    return (b"\xef\xbb\xbf" if rows and rows[0][0] == WHEN else b"") + text.getvalue().encode("utf-8")


def read(path: Path) -> tuple:
    """Запись → названия столбцов и строки. Последний кусочек оборвался — питание пропало, пока он писался, — хватит и
    остальных."""
    rows: list = []
    try:
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as told:
            for row in csv.reader(told, delimiter=";"):
                rows.append(row)
    except (EOFError, OSError, zlib.error, ValueError):
        pass
    head = rows[0][1:] if rows and rows[0][:1] == [WHEN] else []
    return head, [row for row in rows[1:] if len(row) == len(head) + 1]


def looks(path: Path) -> Iterator[tuple]:
    """Запись → (секунда, показания) по строкам: чего не спрашивали, того нет."""
    names = {column.title: name for name, column in COLUMNS.items()}
    head, rows = read(path)
    named = [names.get(title, title) for title in head]
    for row in rows:
        hours, minutes, seconds = map(int, row[0][-8:].split(":"))
        yield 3600.0 * hours + 60 * minutes + seconds, {
            name: float(said.replace(",", ".")) for name, said in zip(named, row[1:]) if said}


def joined(pieces: list, folder: Path) -> Path:
    """Куски одной дороги (:meth:`Trace.way`) — одной записью с именем первого. Столбцы сходятся по названиям."""
    if len(pieces) == 1:
        return pieces[0][0]
    known = [column.title for column in COLUMNS.values()]
    titles = sorted({title for _path, head, _rows in pieces for title in head},
                    key=lambda title: (known.index(title) if title in known else len(known), title))
    rows = [[WHEN, *titles]]
    for _path, head, told in pieces:
        at = [head.index(title) if title in head else None for title in titles]
        rows += [[row[0], *("" if place is None else row[1 + place] for place in at)] for row in told]
    path = folder / pieces[0][0].name
    path.write_bytes(gzip.compress(table(rows), 6))
    return path


def moment(row: list) -> float:
    try:
        return datetime.strptime(row[0], "%d.%m.%Y %H:%M:%S").timestamp()
    except ValueError:
        return 0.0


def series(path: Path, since: float = 0.0) -> tuple:
    """Когда началось, сколько длилось и показания: имя → [(секунда от начала, число)]."""
    names = {column.title: name for name, column in COLUMNS.items()}
    head, rows = read(path)
    found: dict = {names.get(title, title): [] for title in head}
    times = [(moment(row), row) for row in rows]
    times = [(when, row) for when, row in times if when and when >= since]
    began = times[0][0] if times else 0.0
    for when, row in times:
        for name, said in zip(found, row[1:]):
            if said:
                found[name].append((when - began, float(said.replace(",", "."))))
    return began, times[-1][0] - began if times else 0.0, found


def summed(rates: list) -> float:
    """Сколько набежало при такой скорости в час: километров, литров. Где показаний не было, не считаем."""
    return sum((later - sooner) * (one + other) / 7200 for (sooner, one), (later, other) in zip(rates, rates[1:])
               if later - sooner < 30)


def _told(began: float, seconds: float, found: dict) -> tuple:
    """Название и что в него не вошло: когда, сколько проехали и сожгли."""
    months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
    start, end = time.localtime(began), time.localtime(began + seconds)
    note = [f"{time.strftime('%H:%M', start)} – {time.strftime('%H:%M', end)}"]
    way, litres = summed(found.get("speed", [])), summed(found.get("burn", []))
    if way >= 0.5:
        note.append(f"{number(way, 0 if way >= 20 else 1)} км")
    if litres >= 0.05:
        note.append(f"{number(litres, 1)} л")
        if way >= 5:
            note.append(f"{number(100 * litres / way, 1)} л на сотню")
    return f"Поездка {start.tm_mday} {months[start.tm_mon - 1]}", ", ".join(note)


def caption(path: Path, since: float = 0.0) -> str:
    """Подпись к картинкам."""
    return ": ".join(_told(*series(path, since))) + "."


# ------------------------------------------------------------------ графики


def panels(found: dict) -> list:
    """Какие графики рисовать. Чего машина не говорит, того на картинке не будет."""
    drawn_already: set = set()

    def line(name: str, paint: tuple, called: str = "") -> Line:
        drawn_already.add(name)
        return Line(called, paint, found.get(name, []))

    known = [
        Panel("Скорость, км/ч", [line("speed", _BLUE)], low=0, filled=True),
        Panel("Обороты в минуту", [line("rpm", _AMBER)], low=0),
        Panel("Расход, литров в час", [line("burn", _GREEN)], low=0, places=1, filled=True),
        Panel("Нагрузка, %", [line("load", _PINK, "двигатель"), line("throttle", _VIOLET, "дроссель"),
                              line("pedal", _GREEN, "педаль")], low=0, high=100),
        Panel("Двигатель, °C", [line("coolant", _RED, "антифриз"), line("oil", _AMBER, "масло")]),
        Panel("Воздух, °C", [line("outside", _BLUE, "за бортом"), line("intake", _GREEN, "на впуске")]),
        Panel("Напряжение, В", [line("volts", _YELLOW)], low=12, high=15, places=1),
        Panel("Топливо в баке, %", [line("fuel", _VIOLET)], low=0, high=100),
        Panel("Поправка топлива, %", [line("short_trim", _AMBER, "сейчас"), line("long_trim", _RED, "привычная")],
              low=-10, high=10, places=1),
        Panel("То же, второй ряд, %", [line("short_trim_2", _AMBER, "сейчас"), line("long_trim_2", _RED, "привычная")],
              low=-10, high=10, places=1),
        Panel("Кислород, В", [line("before_cat", _BLUE, "до катализатора"), line("after_cat", _PINK, "после")],
              low=0, high=1, places=2),
        Panel("Клапаны, %", [line("purge", _BLUE, "пары бензина"), line("egr", _AMBER, "возврат выхлопа")], low=0,
              high=100),
    ]
    drawn_already |= {"mileage", "litres", "opens", "fill", "loop", "around"}  # это — таблице
    return known + [Panel(_column(name).title, [line(name, _BLUE)], places=_column(name).places)
                    for name in found if name not in drawn_already]


def pictures(path: Path, base: Path, since: float = 0.0) -> list:
    """Графики записи, PNG по четыре на картинке."""
    began, seconds, found = series(path, since)
    return station_chart.charts(base, *_told(began, seconds, found), panels(found), began, seconds) if seconds else []


def drawn(path: Path, base: Path, since: float, log: Callable[[str], None]) -> list:
    """То же отдельной программой и вполсилы: колонка в это время слушает и говорит. Не вышло — пусто."""
    with tempfile.TemporaryDirectory(prefix="trace-") as folder:
        command = [sys.executable, str(Path(__file__).resolve()), str(path), str(base), str(since), folder]
        try:
            done = subprocess.run((["nice", "-n", "15"] if shutil.which("nice") else []) + command, capture_output=True,
                                  timeout=DRAW_S)
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"🚗 графики: {type(exc).__name__}: {str(exc)[-200:]}")
            return []
        if done.returncode:
            log(f"🚗 графики: {done.stderr.decode('utf-8', 'replace').strip()[-200:]}")
        return [shot.read_bytes() for shot in sorted(Path(folder).glob("*.png"))]


if __name__ == "__main__":
    for place, shot in enumerate(pictures(Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])), 1):
        (Path(sys.argv[4]) / f"{place}.png").write_bytes(shot)
