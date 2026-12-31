"""Недосказанное: колонку прервали на полуслове, а досказать бывает нужно.

27.12 страшная сказка дважды обрывалась сама: на полной громкости колонка слышала своё имя в собственном голосе.
Никто не звал — она говорит дальше, с начала той же фразы. Звали — недосказанное ждёт «продолжай»."""
from __future__ import annotations

import re
import time
from typing import Callable, Iterable, Optional

import station_name
from station_stand import SPEECH_CPS
from station_words import words_of

#: Сколько помнить недосказанное, с. Фраза такой длины, договорённая до конца, — уже другой рассказ: прежний забыт.
KEEP_S, LONG = 600.0, 120
#: На этих словах имя и послышалось: столько знаков колонка договаривает, себя не слушая, иначе остановится там же.
MISTAKEN = 120
_GO_ON = re.compile(
    r"(?:(?:ну|а|и|да|давай|пожалуйста|теперь)\W+)*"
    r"(?:(?P<sure>(?:продолж(?:ай|и|ить)|досказ(?:ывай|ать)|доскажи|рассказывай\W+дальше|говори\W+дальше)(?:те)?)"
    r"|(?:и\W+)?(?:что\W+)?(?:там\W+|было\W+)?дальше)"
    r"(?:\W+(?:сказку|историю|рассказ|рассказывать|говорить|дальше|пожалуйста))*\W*", re.I)
_END = re.compile(r"[.!?…]+[»\"”]?\s+")


def told_to_go_on(text: str, clear: bool) -> bool:
    """«Продолжай», «рассказывай дальше». ``clear`` — просто «дальше» здесь ни о чём другом сказать не могли."""
    said = _GO_ON.fullmatch(text.strip())
    return bool(said) and (clear or bool(said["sure"]))


def left_of(line: str, seconds: float) -> str:
    """Что осталось от фразы, которая звучала столько секунд, — с начала предложения, на котором прервали."""
    begin, said = 0, seconds * SPEECH_CPS
    for end in _END.finditer(line):
        if end.end() > said:
            break
        begin = end.end()
    return line[begin:]


def split(line: str, least: int) -> tuple:
    """Первые предложения, не короче стольких знаков, и остальное."""
    end = next((end.end() for end in _END.finditer(line) if end.end() >= least), len(line))
    return line[:end].strip(), line[end:].strip()


def really_called(text: str, ear: bool, wake_words: Iterable[str], own: str) -> bool:
    """Звали или послышалось. ``ear`` — имя во фразе слышит своё ухо: одному ему здесь веры нет, оно же и ошиблось.
    ``own`` — что в это время говорила сама колонка: эхо её слов — не просьба."""
    named = station_name.called(text, list(wake_words), 0.9 * ear, lambda line: None)  # «Ігорьок», «Кошелёк»
    if station_name.in_text(named, wake_words) in ("start", "inside"):
        return True
    words = [word for word in words_of(text) if re.fullmatch("[а-я]{2,}", word)]
    echo = sum(word in words_of(own) for word in words)
    return ear and len(words) > 1 and 2 * echo < len(words)


class Unsaid:
    """Фразы, которым не дали прозвучать, — как в очереди динамика: текст, голос, ключ готовой фразы."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._items, self._hushed = clock, [], False
        #: Когда прервали и на каких словах.
        self.at, self.line = -KEEP_S, ""

    def keep(self, items: list, seconds: float, hushed: bool) -> None:
        """Прервали. ``seconds`` — сколько звучала первая из фраз, ``hushed`` — рассказывали шёпотом. Служебное («Сейчас
        нарисую»), звуки и песни досказывать незачем."""
        self.line = items[0][0] if items else ""
        told = [(line, voice, key) for line, voice, key in items if key == ""]
        if not told:
            return
        if told[0] == items[0]:
            told[0] = (left_of(told[0][0], seconds), *told[0][1:])
        self._items, self._hushed, self.at = told, hushed, self._clock()

    def more(self, line: str, voice: Optional[str]) -> None:
        """Прервали рассказ, который модель ещё дописывала: вот его продолжение."""
        if not self.fresh():
            self._items, self._hushed, self.at = [], False, self._clock()
        self._items.append((line, voice, ""))

    def fresh(self, within: float = KEEP_S) -> bool:
        return bool(self._items) and self._clock() - self.at < within

    def take(self) -> tuple:
        """Забрать, чтобы досказать: фразы и шёпотом ли."""
        items = self._items if self.fresh() else []
        self._items = []
        return items, self._hushed

    def forget(self) -> None:
        self._items = []
