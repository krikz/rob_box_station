"""Сколько ушло на Яндекс Облако. Оно берёт за каждый запрос, даже пустой, а счёт показывает только хозяину и только в
своём кабинете. Колонка считает сама, по дням: строкой на странице и вслух, на «сколько ты потратил?».

Счёт — свой, по ценнику ниже: он не знает о скидках и о том, что ушло на робота с тем же ключом."""

from __future__ import annotations

import json
import math
import re
import threading
from datetime import date
from pathlib import Path
from typing import Callable

from station_when import day_words
from station_words import plural, words_of

#: Цены для России с НДС на 03.12.2026, рублей: распознавание — за каждые начатые 15 с, озвучка (API v1) — за знак.
HEAR_RUB, HEAR_S, SAY_RUB = 0.1626, 15.0, 1342e-6
#: Столько дней помним. На диск — раз в столько запросов: память колонки изнашивается от записей.
KEEP_DAYS, KEEP_EVERY = 62, 5

_MONEY = re.compile(r"(?:по|ис|рас)?трат(?:ил|ила|или|ите|ишь|им|ы|ит)|израсходовал\w*|расход\w*|ушло|уходит"
                    r"|улетело|улетает|набежало|стоишь|обходишься")
_CLOUD = re.compile(r"яндекс\w*|облак\w*|распознавани\w*|озвучк\w*")
_BESIDE = set("сколько какие каковы во на за по с у а и ну же ка мне нам мы ты тебя мной уже всего там сейчас "
              "сегодня день месяц неделю этот эту начала денег деньги рублей копеек покажи скажи расскажи назови "
              "пожалуйста".split())


def asked(text: str) -> bool:
    """«Сколько ты потратил?», «сколько уходит на Яндекс?», «во сколько ты нам обходишься?». Незнакомое слово — вопрос
    не о колонке: «сколько времени ты потратил», «сколько я потратил на такси»."""
    about = [word for word in words_of(text) if word not in _BESIDE]
    money, clouds = ([word for word in about if kind.fullmatch(word)] for kind in (_MONEY, _CLOUD))
    return bool(money) and len(money) + len(clouds) == len(about) and bool(clouds or {"ты", "тебя"} & {*words_of(text)})


def _rubles(rub: float) -> str:
    return f"{round(rub)} {plural(round(rub), 'рубль', 'рубля', 'рублей')}" if rub >= 1 else "меньше рубля"


class Spent:
    """Счёт по дням: сколько раз распознавали, сколько раз говорили и во что это встало. Лежит рядом с настройками."""

    def __init__(self, base: Path, log: Callable[[str], None], today: Callable[[], date] = date.today) -> None:
        self._path, self._log, self._today = base / "spent.json", log, today
        self._lock, self._unkept = threading.Lock(), 0  # распознают в одних потоках, говорят в других
        self._days: dict = {}  # «2026-12-28» → [распознано, сказано, рублей]
        try:
            self._days = {str(day): [int(heard), int(said), float(rub)]
                          for day, (heard, said, rub) in json.loads(self._path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def heard(self, seconds: float) -> None:
        self._add(1, 0, HEAR_RUB * max(1, math.ceil(seconds / HEAR_S)))

    def said(self, text: str) -> None:
        self._add(0, 1, SAY_RUB * len(text))

    def _add(self, heard: int, said: int, rub: float) -> None:
        with self._lock:
            day = self._today().isoformat()
            before = self._days.get(day, (0, 0, 0.0))
            self._days[day] = [before[0] + heard, before[1] + said, round(before[2] + rub, 4)]
            for old in sorted(self._days)[:-KEEP_DAYS]:
                del self._days[old]
            self._unkept += 1
            if self._unkept >= KEEP_EVERY:
                self._keep()

    def _keep(self) -> None:
        fresh = self._path.with_suffix(".new")
        try:
            fresh.write_text(json.dumps(self._days), encoding="utf-8")
            fresh.replace(self._path)
        except OSError as exc:
            self._log(f"💰 счёт не записан: {exc}")
        self._unkept = 0

    def _sum(self) -> tuple:
        """Сегодня — [распознано, сказано, рублей], за месяц — рублей и с какого дня его считаем."""
        with self._lock:
            today = self._today()
            month = {day: rub for day, (_, _, rub) in self._days.items() if day[:7] == today.isoformat()[:7]}
            since = date.fromisoformat(min(month, default=today.isoformat()))
            return self._days.get(today.isoformat(), [0, 0, 0.0]), sum(month.values()), since

    def told(self) -> str:
        """Ответ вслух."""
        (heard, said, rub), month, since = self._sum()
        line = "Сегодня на Яндекс я не потратил ничего."
        if heard + said:
            voice = f", {said} {plural(said, 'раз', 'раза', 'раз')} говорил запасным голосом" if said else ""
            line = (f"Сегодня на Яндекс ушло {_rubles(rub)}: "
                    f"{heard} {plural(heard, 'раз', 'раза', 'раз')} распознавал речь{voice}.")
        if month > rub:
            line += f" А с {day_words(since, date.max)} — {_rubles(month)}."  # числом: «со вчера» о месяце не скажут
        return line + " Остальные облака я не считаю."

    def line(self) -> str:
        """Строка для страницы; ещё ничего не ушло — пусто."""
        (_, _, rub), month, since = self._sum()
        if not month:
            return ""
        return f"На Яндекс ушло: сегодня {rub:.0f} ₽" + (f", с {since:%d.%m} — {month:.0f} ₽" if month > rub else "")
