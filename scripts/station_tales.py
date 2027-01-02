"""Сказки впрок: в дороге без интернета колонка рассказывает их сама, по ролям и с голосами зверей (``assets/tales.txt``).

С интернетом сказку придумывает модель, каждый раз новую. А в машине рассказ рвался в каждом туннеле, и на «расскажи сказку»
без сети колонка отвечала, что связи нет. Теперь пять следующих сказок книжки всегда озвучены заранее; на медленной связи
звучат они же."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_book import Book, Entry
from station_words import words_of

#: Сколько сказок озвучено впрок — и кроме них та, что рассказана последней: её просят ещё раз. С чего начинаются имена таких
#: офлайн-фраз.
STOCK, AHEAD = 8, "tale-"
#: Столько после сказки «ещё одну» — о ней.
NEAR_S = 900.0
#: Кто каким голосом говорит. Рассказчик — сама колонка.
VOICES = {
    "Мышка": {"voice": "Russian_PessimisticGirl", "speed": 1.1, "pitch": 5},
    "Лягушка": {"voice": "Russian_AmbitiousWoman", "speed": 1.0, "pitch": 1},
    "Заяц": {"voice": "Russian_HandsomeChildhoodFriend", "speed": 1.1, "pitch": 4},
    "Волк": {"voice": "Russian_Bad-temperedBoy", "speed": 1.0, "pitch": -2},
    "Медведь": {"voice": "Russian_AttractiveGuy", "speed": 0.9, "pitch": -5},
    "Лиса": {"voice": "Russian_CrazyQueen", "speed": 1.0, "pitch": 2},
    "Колобок": {"voice": "Russian_BrightHeroine", "speed": 1.1, "pitch": 4},
    "Дед": {"voice": "Russian_AttractiveGuy", "speed": 0.9, "pitch": -3},
    "Бабка": {"voice": "Russian_AmbitiousWoman", "speed": 0.9, "pitch": -2},
    "Внучка": {"voice": "Russian_BrightHeroine", "speed": 1.1, "pitch": 3},
    "Маша": {"voice": "Russian_BrightHeroine", "speed": 1.0, "pitch": 3},
    "Журавль": {"voice": "Russian_HandsomeChildhoodFriend", "speed": 0.9, "pitch": -3},
    "Петух": {"voice": "Russian_Bad-temperedBoy", "speed": 1.0, "pitch": 4},
    "Курочка": {"voice": "Russian_AmbitiousWoman", "speed": 1.1, "pitch": 4},
    "Солдат": {"voice": "Russian_HandsomeChildhoodFriend", "speed": 1.0, "pitch": 0},
    "Мужик": {"voice": "Russian_HandsomeChildhoodFriend", "speed": 1.0, "pitch": -1},
    "Кот": {"voice": "Russian_HandsomeChildhoodFriend", "speed": 0.95, "pitch": 1},
    "Бык": {"voice": "Russian_AttractiveGuy", "speed": 1.0, "pitch": -3},
    "Баран": {"voice": "Russian_Bad-temperedBoy", "speed": 1.05, "pitch": 1},
}
_FILL = (r"(?:(?:а|и|ну|ка|же|давай|может|можешь|мне|нам|пожалуйста|теперь|тогда|еще|хочу|хотим|расскажи(?:те)?|расскажешь"
         r"|рассказывай|рассказать|почитай|прочитай|послушать|какую нибудь|интересную|хорошую|добрую|новую|другую|следующую"
         r"|одну|любую|детскую|народную|короткую|скучно) )*")
_ASKS = re.compile(rf"{_FILL}сказк[ауи]"
                   r"(?: (?:про|о|об) (?P<about>.+)| (?:на ночь|для детей|пожалуйста|расскажи|нам|мне))?")
#: Только что рассказала — и просят дальше. Или ту же самую.
_MORE = re.compile(r"(?:(?:а|и|ну|ка|да|давай|теперь|расскажи|нам|мне) )*(?:еще|другую|следующую|новую)"
                   r"(?: (?:одну|пожалуйста|давай))*")
_SAME = re.compile(r"(?=.*(?:еще раз|повтор|сначала|заново|эту же|ту же))(?:(?:а|и|ну|ка|же|давай|можешь|расскажи|повтори"
                   r"|повторить|нам|мне|сначала|заново|пожалуйста|эту|ту|ее|самую|сказку|еще|раз)(?: |$))+")


class Line(NamedTuple):
    """Абзац: имя офлайн-фразы, слова и кто говорит (пусто — рассказчик)."""

    key: str
    text: str
    who: str


def lines(tale: Entry) -> list:
    """Сказка по абзацам."""
    told = []
    for number, row in enumerate(tale.text.splitlines()):
        who, colon, words = row.partition(": ")
        speaks = bool(colon) and who in VOICES
        told.append(Line(f"{AHEAD}{tale.key}-{number}", words if speaks else row, who if speaks else ""))
    return told


def manner(who: Optional[str]) -> Optional[dict]:
    """Голос, темп и тон героя сказки; говорит не он — ``None``."""
    return dict(VOICES[who]) if who in VOICES else None


class Tales:
    """Что просят рассказать и что было последним."""

    def __init__(self, base: Path, log: Callable[[str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self.book, self._near = clock, Book(base, "tales", log), float("-inf")

    def stock(self) -> list:
        """Абзацы, которые озвучить впрок: следующие сказки и та, что рассказана последней."""
        tales = [*self.book.coming(STOCK), *filter(None, [self.book.last()])]
        return [line for tale in dict.fromkeys(tales) for line in lines(tale)]

    def asked(self, text: str, ready: Callable[[str], bool]) -> list:
        """Абзацы сказки на эту просьбу — или пусто: просят не её, или такой в запасе нет. ``ready`` — озвучен ли абзац."""
        said, near = " ".join(words_of(text)), self._clock() - self._near < NEAR_S
        self._near = float("-inf")  # расскажет — отметит снова
        match = _ASKS.fullmatch(said)
        if near and _SAME.fullmatch(said):
            tale = self.book.last()
        elif match or near and _MORE.fullmatch(said):
            whole = {tale.text for tale in self.book.entries if all(ready(line.key) for line in lines(tale))}
            tale = self.book.pick(match["about"] or "" if match else "", whole.__contains__)
        else:
            tale = None
        if not tale:
            return []
        self._near = self._clock()
        return lines(tale)


def title(told: list) -> str:
    """«Сказка «Теремок».» — «Теремок»."""
    return told[0].text.partition("«")[2].partition("»")[0]
