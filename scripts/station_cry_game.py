"""«Угадай, кто кричит»: колонка подаёт голос зверя, а человек без её имени говорит, кто это.

Правила и судья — те же, что в «угадай картинку» (:mod:`station_picture_game`), только вместо рисунка — крик Химеры
(:mod:`station_chimera`). Кто кричит и каким криком — в ``assets/cries.txt``: там те, кого по голосу узнаёт и чужая модель,
которая различает 527 звуков. Крики лежат на колонке, слова озвучены впрок: ни лампа, ни интернет не нужны, хотя отгаданный
на лампе и прыгнет."""
from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Callable

import station_chimera
import station_picture_game as base
from station_words import words_of

_CALLS = r"(?:кричит|говорит|рычит|поет|воет|мычит|подает голос)"
_BEASTS = r"(?:животн\w+|звер\w+|птиц\w*)"
#: «Угадай, кто кричит», «угадай зверя по голосу», «поиграем в голоса».
_ASKS = re.compile(
    rf"{base._FILL}(?:(?:{base._GUESS}|{base._PLAY}|игр[ауы])(?: в| во)?(?: игру)?(?: (?:угадай|угадывать|отгадай))?"  # noqa: SLF001
    rf" (?:кто (?:это |там )?{_CALLS}|чей (?:это |там )?(?:голос|крик)|{_BEASTS} по (?:голосу|звуку|крику)"
    rf"|(?:голос|крик|звук)(?:а|и|у)?(?: {_BEASTS})?))(?: (?:еще|пожалуйста|раз))*")

#: С чего начинаются ключи слов, озвученных впрок.
AHEAD = "cry-"
WORDS = base.Words(
    begin=("Закрой глаза и слушай.", "Слушай внимательно."), next=("Слушай дальше.", "Теперь другой зверь."),
    miss=("Нет. Послушай ещё.", "Не он. Слушай снова.", "Мимо. Вот он опять."), quick="Вот это слух!", again="Слушай снова.",
    bye="Хорошо, в другой раз.", dry="Больше никого изобразить не умею.", score="Голосов было {}, угадано — {}.")
_WHO = "Кто это?"


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def lines(book: Path) -> dict:
    """Всё, что в этой игре говорят, — озвучить впрок."""
    return base.lines(book, WORDS, AHEAD, (_WHO,))


class Cries(base.Pictures):
    """Голос за голосом, пока не скажут «хватит»."""

    called, patience, words, quick_s, she = "в голоса зверей", 30.0, WORDS, 9.0, False

    def __init__(self, book: Path, cries: tuple, reply, choose=random.choice,
                 ready: Callable[[str], bool] = lambda _text: True, **more) -> None:
        """``cries`` — крики комплекта (:func:`station_chimera.load_cries`)."""
        super().__init__(book, reply, choose, ready, **more)
        self._calls = {one.name: [cry for cry in cries if cry.creature == one.name and cry.name in one.cries] for one in self._all}
        self._all = [one for one in self._all if self._calls[one.name]]
        self._last = ""

    def _ask(self, said: str, past: list = ()):
        """Сказать, подать голос и спросить. Прошлый, отгаданный, — на лампе, если она есть."""
        cry = station_chimera.pick(tuple(self._calls[self._shown[-1].name]), self._shown[-1].name, "", self._last, self._choose)
        self._last = cry.name
        return self._reply(said, f"figure {past[0].name}" if past else "", asks=True, plays=cry.pcm, then=_WHO)

    def _wrong(self, said: str):
        return self._ask(said)
