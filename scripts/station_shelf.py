"""Полка подкастов прямо в колонке: подобрать по смыслу, не зная названий и без интернета.

Шифу 30.12, в машине: «я должен заранее знать то, чего не знаю… хочу по смыслу, чтобы он мне подбирал и предлагал
варианты». Каталог Apple ищет по словам названия, а связь в дороге рвётся: «подкаст про китайский язык» колонка искала
полминуты и сдавалась. На полке — больше тысячи живых русских передач: что в каждой, для кого она и какими словами о ней
спросят. Собирает и размечает её ``tools/shelf``; интернет нужен только самому звуку.

Строка полки (``assets/player/shelf.txt``): имя | номер у Apple | лента | о чём | слова через запятую, главные — первыми
| для кого | вид | насколько хороша, до пяти."""
from __future__ import annotations

import math
import random
import re
import sys
import threading
from array import array
from pathlib import Path
from typing import Iterable, NamedTuple, Optional

from station_media import PODCAST, Show
from station_words import roots, words_of

SHELF = "shelf.txt"
CHILDREN, TALES = "дети", "сказки"


class Row(NamedTuple):
    """Передача на полке. ``tag`` — главное слово о ней; ``style`` — уроки, лекция, беседа, рассказ, сказки, юмор…"""

    name: str
    apple: int
    link: str
    about: str
    tag: str
    who: str
    style: str
    stars: int

    @property
    def show(self) -> Show:
        return Show(PODCAST, self.name, self.link, "", self.apple)


#: Слова просьбы, которые ничего не говорят о том, что в передаче.
_EMPTY = frozenset(
    "и а в во на о об обо с со к по из от до за для про это этот эту мне нам нас меня что чтобы чего какой какую "
    "какое какие какая нибудь то как бы же ли уж ну да нет есть еще всякое разное любой любую самый самую хороший "
    "хорошую хорошее хорошие интересный интересную интересное интересные нормальный классный крутой подкаст подкаста "
    "подкасты подкастов подкастик передача передачу передачи программа программу программы тема тему теме послушать "
    "слушать включить включи найди найти изучение изучением изучения изучать выбери вариант варианты новый новое новую "
    "русском пожалуйста надо нужно хочу хотим можно могу связанное тематика тематику посоветуй порекомендуй предложи "
    "подбери подскажи поищи расскажи".split())
#: Настроение и час — тоже смысл, хотя среди слов о передаче их нет: просьба → какой у передачи вид.
_MOODS = tuple((re.compile(rf"\b(?:{rule})\b"), frozenset(styles.split())) for rule, styles in (
    (r"(?:на|перед|для)? ?(?:сон|сна|сном)|(?:чтобы |чтоб )?(?:уснуть|заснуть)|на ночь|засыпа\w+",
     "сказки рассказ медитация звуки"),
    (r"смешн\w+|весел\w+|юмор\w*|поржать|посмеяться|забавн\w+|развесел\w+", "юмор"),
    (r"успокои\w+|расслаб\w+|спокойн\w+|тих\w+", "медитация звуки рассказ лекция"),
    (r"познавательн\w+|умн\w+|полезн\w+|научиться|поучиться|учиться|обучающ\w+", "уроки лекция"),
    (r"(?:в|для) дорог[уи]|в дороге|в поездк\w+|в машин[уе]|в пути|за рулем", "беседа рассказ лекция спектакль юмор"),
))
#: Кому, а не о ком: «воспитание детей» — для взрослых.
_FOR_CHILDREN = re.compile(
    r"\b(?:для (?:дет(?:ей|ишек|ок)|реб[ея]\w+|малыш\w*|сын\w*|доч\w+|внук\w*|внуч\w+|(?:до)?школьник\w*)"
    r"|с (?:дет(?:ьми|ворой|ишками)|ребенком|ребятами|малыш\w+|сыном|доч\w+|внук\w+|внучк\w+)"
    r"|(?:дет|дет[кв]|ребят|ребятишк|детишк|малыш|внук|внучк)[ая]м|ребенку|малышу|сын(?:у|очку|ишке)"
    r"|доч(?:ке|ери|еньке)|внук[уе]|внучке|детск\w+)\b")
#: Хотят учиться, а не послушать о предмете.
_LESSONS = re.compile(r"\b(?:уро(?:к|чк)\w*|изуч\w+|уч(?:ить|у|им)\w*|выучить|научиться|с нуля|нуля|начинающ\w+"
                      r"|разговорн\w+|язык\w{0,2}|курс\w*|самоучител\w+)\b")
#: Просьбу поняли, если передача отвечает хотя бы на такую её долю: у редкого слова доля больше.
ENOUGH = 0.6
#: Сколько весит слово: в имени и среди первых трёх — целиком, дальше — меньше.
_MAIN, _BESIDE, _FIRST = 1.0, 0.8, 3


class Shelf:
    """Полка целиком. Читается один раз — на колонке это секунда-другая — и остаётся в памяти: два мегабайта."""

    def __init__(self, folder: Path) -> None:
        self._path, self._door = folder / SHELF, threading.Lock()
        self._rows: Optional[list] = None
        #: Корень слова → в каких передачах оно есть: где среди главных — номер, где среди прочих — ``~номер``.
        self._places: dict = {}

    @property
    def rows(self) -> list:
        with self._door:
            if self._rows is None:
                try:
                    lines = self._path.read_text(encoding="utf-8").splitlines()
                except OSError:  # установка постарше
                    lines = []
                self._rows = [self._row(number, line) for number, line in enumerate(
                    line for line in lines if line and not line.startswith("#"))]
        return self._rows

    def load(self) -> int:
        """Прочесть заранее, пока никто не просит. Сколько передач."""
        return len(self.rows)

    def _row(self, number: int, line: str) -> Row:
        """Строка полки; её слова — в указатель."""
        name, apple, link, about, told, who, style, stars = line.split("|")
        tags = told.split(",")
        main = set(words_of(" ".join([name, *tags[:_FIRST]])))
        for word in main.union(words_of(" ".join(tags[_FIRST:]))) - _EMPTY:
            for root in roots(word):
                self._places.setdefault(root, array("h")).append(number if word in main else ~number)
        return Row(name, int(apple), link, about, tags[0], sys.intern(who), sys.intern(style), int(stars))

    def _where(self, word: str) -> dict:
        """В каких передачах есть это слово, в любой форме, и сколько оно там весит."""
        places = {place for root in roots(word) for place in self._places.get(root, ())}
        beside = {~place: _BESIDE for place in places if place < 0}
        return {**beside, **{place: _MAIN for place in places if place >= 0}}

    def pick(self, asked: str, without: Iterable = ()) -> list:
        """Передачи по смыслу просьбы, лучшая — первой. Темы в ней нет («посоветуй что-нибудь») — известные, каждый раз
        другие. ``without`` — номера у Apple тех, что уже предлагали. Не нашлось — пусто: есть ещё поиск Apple."""
        rows, line, passed = self.rows, " ".join(words_of(asked)), set(without)
        children, tales = bool(_FOR_CHILDREN.search(line)), "сказк" in line or "сказок" in line
        styles = frozenset().union(*(styles for rule, styles in _MOODS if rule.search(line)))
        for rule in (_FOR_CHILDREN, *(rule for rule, _ in _MOODS)):
            line = rule.sub(" ", line)
        words = [word for word in dict.fromkeys(line.split())
                 if word not in _EMPTY and not (tales and word.startswith(("сказк", "сказок")))]
        words = [word for word in words if not _LESSONS.search(word)] or words  # «для начинающих» — не о предмете
        styles = frozenset({TALES}) if tales else styles
        suits = {number for number, row in enumerate(rows)
                 if row.apple not in passed and (not styles or row.style in styles)
                 and (row.who == CHILDREN) == (children or tales)}
        if not words:
            least = 4 if children or styles else 5
            best = [number for number in suits if rows[number].stars >= least] or list(suits)
            random.shuffle(best)
            return self._varied(best)
        where = {word: self._where(word) for word in words}
        worth = {word: math.log((len(rows) + 1) / (len(places) + 1)) + 0.1 for word, places in where.items()}
        whole, score = sum(worth.values()), {}
        for word, places in where.items():
            for number, weight in places.items():
                score[number] = score.get(number, 0.0) + weight * worth[word] / whole
        lessons = bool(_LESSONS.search(" ".join(words_of(asked))))
        found = [number for number, sure in score.items() if sure >= ENOUGH and rows[number].apple not in passed
                 and (number in suits or not children and not styles)]  # «динозавры» — почти всё для детей
        return _once(rows[number] for number in sorted(found, key=lambda number: (
            number not in suits, -round(score[number] + 0.3 * (lessons and rows[number].style == "уроки"), 1),
            -rows[number].stars, number)))

    def shows(self, asked: str, topic: bool) -> list:
        """На «включи подкаст…»: спросили «про что-то» — по смыслу, назвали — только с таким именем."""
        words = words_of(asked)
        rows = self.pick(asked) if topic else [row for row in self.rows if words and _alike(words, words_of(row.name))]
        return [row.show for row in rows]

    def _varied(self, numbers: list) -> list:
        """О разном: у соседей главное слово не повторяется."""
        first, rest, seen = [], [], set()
        for row in map(self.rows.__getitem__, numbers):
            (rest if row.tag in seen else first).append(row)
            seen.add(row.tag)
        return first + rest


def _once(rows: Iterable) -> list:
    """Одно и то же имя — один раз: передачу, бывает, выкладывают дважды."""
    return list({" ".join(words_of(row.name)): row for row in reversed(list(rows))}.values())[::-1]


def _alike(one: list, other: list) -> bool:
    return len(one) == len(other) and all(roots(a) & roots(b) for a, b in zip(one, other))
