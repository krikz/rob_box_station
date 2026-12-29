"""«Что ты тут делал без меня?» — колонка рассказывает, чем занималась: что рисовала, пела и включала, во что играла.

28.12 дома об этом спросили, а модель ответила, что ничего не записывала. Дела записывает код (ADR-0148): что показано
на лампе, что спето и включено, какие были игры и гости и сколько раз звали. Кто и о чём говорил, дневник не знает: ни
вопросов, ни имён, ни писем в нём нет. «Сотри всё, что ты помнишь» стирает и его."""
from __future__ import annotations

import json
import random
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from station_when import day_words
from station_words import numeral, plural, words_of

#: Сколько дел помнить и за сколько дней — сколько раз звали.
KEPT, DAYS = 400, 400
#: Сутки кончаются под утро: в половине первого ночи «сегодня» — это ещё весь вечер.
_DAWN_H = 5
#: Сколько дел одного вида назвать, а о прочих — только сколько их.
_NAMED = 3

_FILL = r"(?:(?:а|и|ну|ка|же|расскажи|расскажите|скажи|интересно|мне|нам|давай|слушай) )*"
_WHEN = (r"(?: (?:тут|здесь|там|дома|вообще|весь|все|день|вечер|утром|днем|вечером|ночью|сегодня|вчера|интересного"
         r"|хорошего|время|это|эту|на этой|за|неделю|неделе|год|без (?:меня|нас|всех)"
         r"|пока (?:меня|нас|никого)(?: дома)? не было(?: дома)?))*")
_ASKS = re.compile(
    rf"{_FILL}(?:(?:что|чем)(?: ты| тут| здесь| там| дома| вообще| сегодня| вчера| без (?:меня|нас))* "
    rf"(?:делал|занимался|поделывал|наделал|натворил|успел|успел сделать)(?: ты)?{_WHEN}"
    r"|что(?: тут| здесь| дома| у вас)* (?:было|происходило|творилось|делалось)(?: тут| здесь| дома| сегодня)* "
    r"(?:без (?:меня|нас|всех)|пока (?:меня|нас|никого)(?: дома)? не было)(?: дома)?"
    r"|как (?:ты провел(?: этот| свой)?|прошел(?: у тебя| твой)) (?:день|вечер)"
    r"|(?:подведи|какие)(?: у тебя| свои| твои)* итоги(?: за)?(?: этого)? ?(?:дня|день|недели|неделю|года|год)?)")
_YESTERDAY, _WEEK, _EVER = re.compile(r"\bвчера\b"), re.compile(r"\bнедел"), re.compile(r"\bгод|\bвсе время\b")
#: Вид дела → как о нём рассказать. Имена — в именительном: склонять чужие названия код не умеет.
_KINDS = {"lamp": "На лампе: {}.", "sang": "Пел: {}.", "played": "Включал: {}.", "game": "Играли {}.",
          "guest": "Гости по телефону: {}."}
_NOBODY = ("{when} меня почти не звали. Скучал и смотрел в потолок.", "{when} тихо: никто ни о чём не просил.")
_TALKED = " Всё больше разговаривали, а разговоров я не записываю."


def asked(text: str) -> bool:
    said = " ".join({"че": "что", "чо": "что", "он": "ты"}.get(word, word) for word in words_of(text))
    return bool(_ASKS.fullmatch(said))


class Diary:
    """Дела дня в ``diary.json``: ``[когда, вид, имя]`` — и сколько раз звали в каждые сутки."""

    def __init__(self, base: Path, log: Callable[[str], None], clock: Callable[[], float] = time.time) -> None:
        self._path, self._log, self._clock = base / "diary.json", log, clock
        try:
            kept = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kept = {}
        kept = kept if isinstance(kept, dict) else {}
        self._deeds, self._calls = list(kept.get("deeds") or []), dict(kept.get("calls") or {})

    def _day(self, moment: float) -> date:
        return (datetime.fromtimestamp(moment) - timedelta(hours=_DAWN_H)).date()

    def called(self) -> None:
        """Колонку позвали. На диск — вместе со следующим делом: разговор не ждёт флешки."""
        today = str(self._day(self._clock()))
        self._calls[today] = self._calls.get(today, 0) + 1

    def note(self, kind: str, name: str) -> None:
        """Сделано: вид из :data:`_KINDS` и имя. То же самое подряд — одно дело."""
        name = " ".join(name.split())[:60]
        if not name or self._deeds and self._deeds[-1][1:] == [kind, name]:
            return
        self._deeds = [*self._deeds, [int(self._clock()), kind, name]][-KEPT:]
        self._keep()

    def forget(self) -> None:
        self._deeds, self._calls = [], {}
        self._keep()

    def _keep(self) -> None:
        spare = self._path.with_suffix(".tmp")
        calls = dict(sorted(self._calls.items())[-DAYS:])
        try:
            spare.write_text(json.dumps({"calls": calls, "deeds": self._deeds}, ensure_ascii=False), encoding="utf-8")
            spare.replace(self._path)
        except OSError as exc:  # места нет — расскажем хоть то, что в памяти
            self._log(f"📔 дневник не записан: {exc}")

    def answer(self, text: str) -> str:
        """Рассказ о делах, если спросили о них; нет — пусто."""
        if not asked(text):
            return ""
        said, today = " ".join(words_of(text)), self._day(self._clock())
        if _YESTERDAY.search(said):
            when, first, last = "Вчера", today - timedelta(days=1), today - timedelta(days=1)
        elif _WEEK.search(said):
            when, first, last = "За неделю", today - timedelta(days=6), today
        elif _EVER.search(said):
            first, last = min([date.fromisoformat(day) for day in self._calls] or [today]), today
            when = f"С {day_words(first, today)}" if first < today else "Сегодня"
        else:
            when, first, last = "Сегодня", today, today
        calls = sum(times for day, times in self._calls.items() if first <= date.fromisoformat(day) <= last)
        calls -= last == today  # этот вопрос — не дело
        deeds = [(kind, name) for moment, kind, name in self._deeds if first <= self._day(moment) <= last]
        if calls < 1 and not deeds:
            return random.choice(_NOBODY).format(when=when)
        parts = [f"{when} меня звали {numeral(calls)} {plural(calls, 'раз', 'раза', 'раз')}."] if calls > 0 else [
            f"{when}, по порядку."]
        for kind, line in _KINDS.items():
            names = list(dict.fromkeys(name for one, name in deeds if one == kind))
            if names:
                parts.append(line.format(_listed(names)))
        jokes = sum(kind == "joke" for kind, _ in deeds)
        if jokes:
            parts.append(f"Рассказал {numeral(jokes)} {plural(jokes, 'анекдот', 'анекдота', 'анекдотов')}.")
        return " ".join(parts) + _TALKED * (not deeds)


def _listed(names: list) -> str:
    """«Ёлочка, флаг Польши и ещё пять»: последние — первыми, о них ещё помнят."""
    last = names[::-1][:_NAMED]
    more = len(names) - len(last)
    if more:
        return f"{', '.join(last)} и ещё {numeral(more)}"
    return " и ".join(filter(None, (", ".join(last[:-1]), last[-1])))
