"""Лист полной проверки машины: картинки в Телеграм, их удобно показать и в сервисе.

Шифу 31.12: «вывести все датчики, какие можно… и какую-то прям хорошую, капитальную диагностику». Вслух — три-четыре
фразы, их складывает :mod:`station_car_told`, а всё остальное — здесь: ошибки, самопроверки двигателя полосками, показания,
стоп-кадр и что изменилось с прошлого раза.

Рисует отдельная программа — этот же файл: колонке в это время слушать и говорить."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, NamedTuple

from station_chart import BOARD, BOLD, FAINT, GRID, INK, SMALL, TITLE, WIDE, Sheet, number
from station_trace import COLUMNS

#: Поля листа, высота строки, полоски самопроверки — и сколько секунд рисует программа, самое большее.
SIDE, ROW, BAR, DRAW_S = 40, 34, 18, 60.0
#: Картинку выше этого Телеграм сожмёт, и мелких подписей не прочесть.
HIGH = 1280
GOOD, NOTICE, BAD = (126, 217, 87), (255, 176, 72), (255, 107, 107)
#: Оценка → цвет знака: хорошо, есть замечание, плохо — и просто к сведению.
MARKS = {0: GOOD, 1: NOTICE, 2: BAD, -1: FAINT}
#: Доля порога, с которой самопроверка — уже на грани.
CLOSE = 0.8
#: Что сравнивать с прошлой проверкой: показание → на сколько ему измениться, чтобы об этом сказать.
SHIFTS = {"long_trim": 5.0, "long_trim_2": 5.0, "volts": 0.4, "coolant": 12.0}
#: Самопроверка сдала, если ушло ещё столько дозволенного.
WORSE = 0.15


class Exam(NamedTuple):
    """Что узнали за одну проверку. ``errors`` — оценка (:data:`MARKS`), код и что он значит, ``remarks`` — оценка и
    слова, ``tests`` — самопроверка → доля порога, ``misses`` — цилиндр → пропуски, ``frozen`` — показания в миг, когда
    загорелась лампа из-за ``blamed``, ``waits`` — чего машина ещё не проверила, ``blocks`` — кто отвечает, ``strange`` —
    ответы, которых колонка не понимает."""

    title: str
    note: str
    verdict: str
    grade: int
    errors: list
    remarks: list
    tests: dict
    misses: dict
    seen: dict
    blamed: str = ""
    frozen: dict = {}
    waits: list = []
    blocks: dict = {}
    strange: dict = {}
    changes: list = []


def summary(seen: dict, tests: dict, codes: list, now: float) -> dict:
    """Что запомнить до следующей проверки."""
    kept = {name: round(seen[name], 1) for name in (*SHIFTS, "mileage") if isinstance(seen.get(name), (int, float))}
    return {"at": round(now), "codes": list(codes), "tests": {name: round(spent, 2) for name, spent in tests.items()
                                                              if spent < 100}, **kept}


def changes(before: dict, now: dict) -> list:
    """Чем эта проверка отличается от прошлой (:func:`summary`): (стало ли хуже, слова)."""
    if not before:
        return []
    told = [(True, f"Новая ошибка {code}.") for code in now["codes"] if code not in before.get("codes", [])]
    told += [(False, f"Ошибки {code} больше нет.") for code in before.get("codes", []) if code not in now["codes"]]
    for name, spent in now["tests"].items():
        was = before.get("tests", {}).get(name)
        if was is not None and abs(spent - was) >= WORSE:
            told.append((spent > was, f"{name[:1].upper()}{name[1:]}: было {_share(was)} от порога, стало {_share(spent)}."))
    for name, step in SHIFTS.items():
        was, value = before.get(name), now.get(name)
        if was is not None and value is not None and abs(value - was) >= step:
            column = COLUMNS[name]
            worse = abs(value) > abs(was) if "trim" in name else value < was if name == "volts" else False
            told.append((worse, f"{column.title}: было {number(was, column.places)}, стало "
                                f"{number(value, column.places)}."))
    return sorted(told, key=lambda one: not one[0])


def _share(spent: float) -> str:
    return f"{100 * spent:.0f} %"


def _wrapped(sheet: Sheet, words: str, size: int, room: int) -> list:
    """Строки, каждая не шире ``room``."""
    lines, line = [], ""
    for word in words.split():
        longer = f"{line} {word}".strip()
        if line and sheet.width(longer, size) > room:
            lines.append(line)
            longer = word
        line = longer
    return [*lines, line] if line else lines


class _Page:
    """Лист, который растёт вниз: сперва считаем высоту, потом рисуем тем же порядком."""

    def __init__(self, base: Path, high: int) -> None:
        self.sheet, self.down = Sheet(base, WIDE, high), 4

    def words(self, words: str, size: int = SMALL, paint: tuple = INK, left: int = SIDE) -> None:
        for line in _wrapped(self.sheet, words, size, WIDE - SIDE - left):
            self.sheet.text(left, self.down, line, size, paint)
            self.down += size + 11

    def head(self, words: str) -> None:
        self.down += 22
        self.sheet.box(SIDE, self.down, WIDE - SIDE, self.down + 1, GRID)
        self.down += 16
        self.sheet.text(SIDE, self.down, words, BOLD)
        self.down += BOLD + 16

    def mark(self, grade: int, words: str) -> None:
        """Строка с цветным знаком."""
        self.sheet.box(SIDE, self.down + 7, SIDE + 14, self.down + 21, MARKS[grade])
        self.words(words, left=SIDE + 30)

    def bar(self, name: str, spent: float) -> None:
        """Самопроверка: полоска — сколько порога израсходовано."""
        left, right = SIDE + 470, WIDE - SIDE - 130
        paint = BAD if spent > 1 else NOTICE if spent >= CLOSE else GOOD
        self.sheet.text(SIDE, self.down, f"{name[:1].upper()}{name[1:]}", SMALL)
        self.sheet.box(left, self.down + 5, right, self.down + 5 + BAR, BOARD)
        self.sheet.box(left, self.down + 5, left + max(3, round((right - left) * min(1.0, spent))), self.down + 5 + BAR, paint)
        self.sheet.text(WIDE - SIDE, self.down, _share(spent) if spent < 10 else "мимо", SMALL, paint, "right")
        self.down += ROW

    def table(self, rows: list) -> None:
        """Показания в два столбца: слева название, справа число."""
        half = (WIDE - 2 * SIDE - 40) // 2
        for place, (name, value) in enumerate(rows):
            left = SIDE + (half + 40) * (place % 2)
            room = half - self.sheet.width(value, SMALL) - 12
            while name and self.sheet.width(name, SMALL) > room:
                name = name[:-1]
            self.sheet.text(left, self.down, name, SMALL, FAINT)
            self.sheet.text(left + half, self.down, value, SMALL, INK, "right")
            if place % 2 or place == len(rows) - 1:
                self.down += ROW


def readings(seen: dict) -> list:
    """Показания словами: название без единицы и число с ней, по порядку :data:`station_trace.COLUMNS`."""
    rows = []
    for name, column in COLUMNS.items():
        value = seen.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and name != "loop":
            title, _, unit = column.title.rpartition(", ")
            told = f"{value:,.0f}".replace(",", " ") if abs(value) >= 10000 else number(value, column.places)
            rows.append((title or unit, told if not title or unit == "λ" else f"{told} {unit}"))
    return rows


def _verdict(page: _Page, exam: Exam) -> None:
    """Что с машиной — одной строкой, крупно."""
    page.down += 22
    page.sheet.text(SIDE, page.down, exam.title, TITLE)
    page.down += TITLE + 12
    page.words(exam.note, paint=FAINT)
    page.down += 12
    lines = _wrapped(page.sheet, exam.verdict, BOLD, WIDE - 2 * SIDE - 60)
    page.sheet.box(SIDE, page.down, WIDE - SIDE, page.down + 34 + 38 * len(lines), BOARD)
    page.sheet.box(SIDE, page.down, SIDE + 10, page.down + 34 + 38 * len(lines), MARKS[exam.grade])
    for place, line in enumerate(lines):
        page.sheet.text(SIDE + 34, page.down + 17 + 38 * place, line, BOLD)
    page.down += 34 + 38 * len(lines)


def _errors(page: _Page, exam: Exam) -> None:
    page.head("Ошибки")
    for grade, code, what in exam.errors:
        page.mark(grade, f"{code} — {what}")
    if not exam.errors:
        page.mark(0, "В памяти машины ошибок нет.")
    for grade, words in exam.remarks:
        page.mark(grade, words)


def _changes(page: _Page, exam: Exam) -> None:
    if exam.changes:
        page.head("С прошлой проверки")
    for worse, words in exam.changes:
        page.mark(1 if worse else 0, words)


def _tests(page: _Page, exam: Exam) -> None:
    if exam.tests or exam.misses or exam.waits:
        page.head("Двигатель проверил себя сам: доля порога")
    for name, spent in exam.tests.items():
        page.bar(name, spent)
    if exam.misses:
        told = sorted(exam.misses.items(), key=lambda one: int(one[0]))
        page.words(f"Пропуски зажигания за поездку, по цилиндрам: {', '.join(f'{place}-й — {count}' for place, count in told)}.")
    if exam.waits:
        page.words(f"Ещё не проверено с тех пор, как ошибки стирали: {', '.join(exam.waits)}.", paint=FAINT)


def _seen(page: _Page, exam: Exam) -> None:
    page.head("Показания сейчас")
    page.table(readings(exam.seen))


def _frozen(page: _Page, exam: Exam) -> None:
    if exam.blamed:
        page.head(f"Когда загорелась лампа ({exam.blamed})")
        page.table(readings(exam.frozen))


def _blocks(page: _Page, exam: Exam) -> None:
    if exam.blocks:
        page.head("Кто отвечал")
        page.words("; ".join(f"{who} — {name}" if name else who for who, name in exam.blocks.items()) + ".", paint=FAINT)
    if exam.strange:
        page.words("Ответы, которых я ещё не понимаю: " + ", ".join(
            f"{pid} {raw}" for pid, raw in exam.strange.items()) + ".", paint=FAINT)


def _written(parts: list, exam: Exam, base: Path, high: int) -> _Page:
    page = _Page(base, high)
    for part in parts:
        part(page, exam)
    page.down += 24
    return page


def pictures(exam: Exam, base: Path) -> list:
    """Лист картинками, PNG: сколько частей влезет в :data:`HIGH`, столько и на одной. Высоту видно, только когда
    напишешь, — пишем дважды."""
    pages = [[]]
    for part in (_verdict, _errors, _changes, _tests, _seen, _frozen, _blocks):
        if pages[-1] and _written([*pages[-1], part], exam, base, 1).down > HIGH:
            pages.append([])
        pages[-1].append(part)
    return [_written(parts, exam, base, _written(parts, exam, base, 1).down).sheet.png() for parts in pages]


def drawn(exam: Exam, base: Path, log: Callable[[str], None]) -> list:
    """То же отдельной программой и вполсилы. Не вышло — пусто."""
    with tempfile.TemporaryDirectory(prefix="exam-") as folder:
        path = Path(folder) / "exam.json"
        path.write_text(json.dumps(exam._asdict(), ensure_ascii=False), encoding="utf-8")
        command = [sys.executable, str(Path(__file__).resolve()), str(path), str(base)]
        try:
            done = subprocess.run((["nice", "-n", "15"] if shutil.which("nice") else []) + command, capture_output=True,
                                  timeout=DRAW_S)
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"🚗 лист проверки: {type(exc).__name__}: {str(exc)[-200:]}")
            return []
        if done.returncode:
            log(f"🚗 лист проверки: {done.stderr.decode('utf-8', 'replace').strip()[-200:]}")
        return [shot.read_bytes() for shot in sorted(Path(folder).glob("*.png"))]


def day(moment: float) -> str:
    """«31 декабря, 18:40»."""
    months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
    then = time.localtime(moment)
    return f"{then.tm_mday} {months[then.tm_mon - 1]}, {time.strftime('%H:%M', then)}"


if __name__ == "__main__":
    asked = Path(sys.argv[1])
    for place, shot in enumerate(pictures(Exam(**json.loads(asked.read_text(encoding="utf-8"))), Path(sys.argv[2])), 1):
        (asked.parent / f"{place}.png").write_bytes(shot)
