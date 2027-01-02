"""«Верю — не верю»: колонка говорит удивительное, а человек без её имени отвечает, верит ли.

Что правда, а что выдумка, знает код (ADR-0148): утверждения со справкой лежат в ``assets/facts.txt``, и каждое проверено
по источнику. Без интернета — тоже: следующие сорок озвучены впрок (:func:`stock`), а «верю» и «неправда» узнаёт своё ухо
(:meth:`Belief.expects`)."""
from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Callable, Optional

from station_book import Book
from station_offline import ahead
from station_phrases import QUITS, ways
from station_words import numeral, words_of

if TYPE_CHECKING:
    from station_games import Said

_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|пожалуйста|мне|нам|с тобой"
         r"|со мной|с нами|включи|начни|сыгра\w+|(?:по)?игра(?:ем|й|йте|ть)|в|во|игр[ауы]) )*")
_ASKS = re.compile(rf"{_FILL}(?:(?:верю|верим|веришь|верите|верить) не (?:верю|верим|веришь|верите|верить)"
                   r"|правд[ауы] (?:или|и|а может) (?:не ?правд[ауы]|лож\w*|выдумк\w+|вранье|обман)"
                   r"|(?:лож\w*|выдумк\w+) (?:или|и) правд[ауы])(?: еще| пожалуйста| с нами| со мной)*")
#: «Неправда» сильнее «нет», а «нет, это правда» — всё-таки «верю».
_DENIES = frozenset("не неправда неправду ложь вранье врешь обман обманываешь выдумка выдумываешь неверно".split())
_BELIEVES = frozenset("верю верим правда правду верно бывает".split())
_NO, _YES = frozenset("нет неа".split()), frozenset("да ага угу конечно точно".split())
_BESIDE = frozenset("а и ну или же это эта все так я мы ты тебе в думаю кажется наверное наверно по моему совсем такого такое "
                    "может быть ой ура очень даже что он она они оно там тут было".split())
_STOP = frozenset("хватит стоп надоело достаточно конец закончим закончили довольно".split())
_BESIDE_STOP = frozenset("а и ну все больше не буду хочу спасибо играть".split())
_PASS = frozenset("дальше следующее следующий пропусти ответ сдаюсь сдаемся".split())
_AGAIN = frozenset("повтори прослушал прослушала расслышал расслышала".split())

#: С чего начинаются ключи слов, озвученных впрок, и сколько утверждений среди них.
AHEAD, STOCK = "belief-", 40
#: Слова подобраны ухом колонки: в «Я говорю, а ты решай» её голосом оно слышало имя (0,76).
_BEGIN = "Я рассказываю, а ты думай: правда или выдумка."
_ASK = ("Веришь?", "Верить или нет?")
_RIGHT = ("Верно!", "Точно!", "Правильно!")
_WRONG = {True: "А это правда!", False: "А вот и нет!"}
_TOLD = {True: "Это правда.", False: "Это выдумка."}
_NEXT = ("Слушай дальше.", "А такое?")
_BYE, _DRY = "Хорошо, в другой раз.", "Больше удивить нечем!"
#: «Бывает» и «не бывает» в гуле не различить: их понимает только облако.
_ON_CLAIM = ways(yes="верю|да|(/это/да/да это) правда|(/да/я/мы/да я) (верю/верим)|конечно",
                 no="не верю|нет|(/это/нет/нет это) неправда|(/нет/я/мы/нет я) (не верю/не верим)|выдумка|(/это) (ложь/обман)",
                 give="не знаю|сдаюсь|дальше", again="повтори", stop=QUITS)


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def _split(entry: str) -> tuple:
    """Утверждение, правда ли это и справка."""
    claim, _, answer = entry.partition("\n= ")
    truth, _, why = answer.partition(". ")
    return claim.strip(), truth.strip().lower() == "правда", why.strip()


def spoken() -> dict:
    """Всё, что колонка говорит в этой игре, кроме самих утверждений, — озвучить впрок: ключ → предложение."""
    return ahead(AHEAD, [_BEGIN, *_ASK, *_RIGHT, *_WRONG.values(), *_TOLD.values(), *_NEXT, _BYE, _DRY])


def stock(book: Book) -> dict:
    """И сами утверждения: следующие и только что сказанные. Сказали одно — в запас встаёт новое."""
    told = [_split(entry.text) for entry in (*book.coming(STOCK), *book.lately(2))]
    return {**spoken(), **ahead(AHEAD, [line for claim, _true, why in told for line in (claim, why)])}


class Belief:
    """Утверждение за утверждением, пока не скажут «хватит»."""

    over, called, patience = False, "в «верю — не верю»", 30.0

    def __init__(self, book: Book, reply, ready: Callable[[str], bool] = lambda _text: True,
                 taken: Callable[[], None] = lambda: None) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа. ``ready`` — прозвучит ли это
        сейчас: без интернета годится только озвученное. ``taken`` — сказано ещё одно, пора пополнить запас."""
        self._book, self._reply, self._ready, self._taken = book, reply, ready, taken
        self._claim, self._true, self._why = "", False, ""
        self.given = self.solved = 0

    def begin(self):
        return self._next(f"{_BEGIN} ")

    def expects(self) -> tuple:
        return _ON_CLAIM

    def _next(self, before: str):
        if self._ready(""):  # прозвучит что угодно: интернет есть
            entry = self._book.pick()
        else:
            past = {entry.text for entry in self._book.lately(2)}  # они ещё лежат озвученными
            entry = self._book.pick("", lambda text: text not in past and all(map(self._ready, _split(text)[::2])))
        if entry is None:
            return self._end(f"{before}{_DRY} ", self.given)
        self._claim, self._true, self._why = _split(entry.text)
        self.given += 1
        self._taken()
        more = f"{random.choice(_NEXT)} " if self.given > 1 else ""
        return self._say(f"{before}{more}")

    def _say(self, before: str = ""):
        return self._reply(f"{before}{self._claim} {random.choice(_ASK)}", f"about {self._claim}", asks=True)

    def take(self, said: "Said"):
        """«Верю», «не верю», «не знаю», «повтори», «хватит» — или ``None``: сказали о другом."""
        words = said.words
        if asked(said.text):  # «давай ещё в верю не верю» — начать заново
            return None
        if words & _STOP and words <= _STOP | _BESIDE_STOP:
            return None if said.aside else self._end(f"{_TOLD[self._true]} {self._why} ", self.given - 1)
        if words >= {"не", "знаю"} or words >= {"не", "знаем"} or words & _PASS and words <= _PASS | _BESIDE | {"давай"}:
            return self._next(f"{_TOLD[self._true]} {self._why} ")
        if words & _AGAIN or words and words <= {"еще", "раз", "что", "а"}:
            return self._say()
        believes = self._believes(words)
        if believes is None:
            return None
        self.solved += believes is self._true
        return self._next(f"{random.choice(_RIGHT) if believes is self._true else _WRONG[self._true]} {self._why} ")

    def _believes(self, words: set) -> Optional[bool]:
        """Верит ли. Слова самого утверждения не мешают: «не верю, что у него три сердца». Другие — значит, не об этом."""
        known = _DENIES | _BELIEVES | _NO | _YES
        if not words & known or not words <= known | _BESIDE | set(words_of(self._claim)):
            return None
        if words & _DENIES:
            return False
        return True if words & _BELIEVES else not words & _NO

    def _end(self, before: str, was: int):
        self.over = True
        if was < 1:
            return self._reply(f"{before}{_BYE}")
        told = f"{before}Вопросов было {numeral(was)}, угадано — {numeral(self.solved)}."
        return self._reply(told, "won" if self.solved * 2 > was else "", brief=f"{before}{_BYE}")
