"""«Угадай картинку»: лампа открывает рисунок по кусочкам, а человек без имени колонки говорит, что это.

Судит код (ADR-0148): что на картинке и как ещё её могут назвать — в ``assets/pictures.txt``, а сами рисунки — фигурки
лампы (:func:`station_lux.veiled`). «Птица» вместо попугая — почти: просим точнее. Без лампы играть не на чем — это
проверяет хост, а без интернета можно: ответы узнаёт своё ухо (:meth:`Pictures.expects`), слова озвучены впрок
(:func:`lines`)."""
from __future__ import annotations

import random
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable, NamedTuple, Optional

from station_offline import ahead
from station_phrases import QUITS, RIGHT, Likely, ways
from station_words import ORDERS, alike, numeral, words_of

if TYPE_CHECKING:
    from station_games import Said

_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|пожалуйста|мне|нам|с тобой"
         r"|со мной|с нами|я буду|мы будем) )*")
_PLAY = r"(?:сыгра\w+|(?:по)?игра(?:ем|й|йте|ть))(?: (?:со мной|с нами|с тобой|еще))*"
_GUESS = r"(?:(?:у|от)гад(?:ай|айте|ывай|ывать|аем|ываем|аю|айку)|загад(?:ай|айте|ывай))(?: мне| нам)?"
_PUT = r"(?:(?:включи(?:те)?|поставь(?:те)?|запусти|покажи|открой|начни|сделай) )?(?:мне |нам )?"
_ON_LAMP = r"(?:на лампе|с лампой|на ней|с ней)"
#: «Угадай картинку», «поиграем в картинки» — и «поставь на лампе игру»: 2.01.2027 на «включи лампу про игры» и «поставь на
#: лампе игры» она нарисовала геймпад.
_ASKS = re.compile(
    rf"{_FILL}(?:(?:{_PLAY}|{_PUT}игр[ауы]|{_GUESS})(?: в| во)?(?: игру)?(?: (?:угадай|угадывать|отгадай))?"
    r"(?: (?:что|кто) (?:на|за))? картин(?:к[уаие]|ками?|ок|ке)"
    rf"|{_PLAY} {_ON_LAMP}"
    rf"|{_PUT}(?:на лампе|(?:на )?ламп[уы] (?:про|с|со|в))(?: (?:какую нибудь|любую|новую|свои|свою))? игр(?:[уыа]|ой|ами)"
    rf"|{_PUT}(?:(?:какую нибудь|любую|новую) )?игр[уыа] (?:на лампе|с лампой|для лампы))"
    r"(?: (?:на лампе|по кусочкам|по частям|еще|пожалуйста|раз))*")
#: Слова вокруг ответа: «наверное, это большой слон».
_BESIDE = frozenset("а и ну или же это этот эта там тут может быть наверное наверно думаю кажется похоже по моему мой ответ "
                    "я мы знаю вижу вроде точно конечно на картинке картинка тогда пусть будет скорее всего нет не да ой ура "
                    "такой такая большой большая маленький маленькая давай картинку".split())
#: «Какая-то птица» — птица, а «что на лампе?» — не о лампочке с картинки.
_LOOSE = re.compile(r"\b(?:как(?:ой|ая|ое|ие) то|на лампе)\b")
_STOP = frozenset("хватит стоп надоело достаточно конец закончим закончили довольно".split())
_BESIDE_STOP = _BESIDE | frozenset("все больше буду хочу спасибо играть".split())
_GIVE_UP = frozenset("сдаюсь сдаемся ответ дальше следующий следующая следующую другую пропусти".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни помоги намек".split())
_AGAIN = frozenset("повтори покажи еще раз снова сначала".split())

#: С чего начинаются ключи слов, озвученных впрок, и сколько картинок из них довольно, чтобы начать.
AHEAD, ENOUGH = "picture-", 12
#: После скольких промахов отгадку скажет сама.
MISSES = 5


class Words(NamedTuple):
    """Слова игры — свои у картинок и у голосов (:mod:`station_cry_game`): начало, следующая, промах, похвала за быстрый
    ответ, «ещё раз», «хватит», всё отгадано и чего сколько было. Подобраны ухом колонки: в «Мимо! Ещё попытка!» её
    голосом оно слышало имя (0,74)."""

    begin: tuple
    next: tuple
    miss: tuple
    quick: str
    again: str
    bye: str
    dry: str
    score: str


WORDS = Words(
    begin=("Смотри на лампу: картинка откроется по кусочкам. Что это?", "На лампе картинка за занавесом. Угадывай, что там!"),
    next=("Смотри, ещё картинка!", "А что теперь?", "Дальше. Что там?"),
    miss=("Нет. Смотри ещё!", "Не то. Подожди, откроется побольше.", "Мимо. Угадывай дальше!"),
    quick="Вот это глаз!", again="Показываю сначала.", bye="Хорошо, хватит картинок.", dry="Больше картинок у меня нет.",
    score="Картинок было {}, угадано — {}.")
_RIGHT, _NEARLY = ("Верно!", "Точно!", "Правильно!"), ("Почти! А точнее?", "Близко! А как точнее?")
_GIVE, _TIP = "Могу сказать ответ: скажи «сдаюсь».", "Начинается на букву «{}»."
#: Лампа не отвечает — и игры нет.
NO_LAMP = ("Картинки я показываю на лампе, а она сейчас не отвечает.", "В картинки играем с лампой, а её в сети не видно.")
#: «Птица» на попугая: почти верно, и говорят такое чаще прочего.
NEAR = Likely("near")
_ON_PICTURE = ways(hint="подскажи|подсказку", give="не знаю|сдаюсь|сдаемся|дальше|(/давай) следующую", again="покажи еще раз",
                   stop=f"{QUITS}|закончим")


class Picture(NamedTuple):
    """Строка ``assets/pictures.txt``: как картинку называет колонка, как ещё могут назвать, что почти верно, чем
    подсказать и, в ``assets/cries.txt``, каким криком показать."""

    name: str
    others: tuple
    near: tuple
    tip: str
    cries: tuple = ()

    @property
    def told(self) -> str:
        return f"Это {self.name}!"


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def pictures(book: Path) -> list:
    found, tip = [], ""
    for line in book.read_text(encoding="utf-8").splitlines():
        if line.startswith("="):
            tip = line[1:].strip()
        elif line and line[0] != "#":
            named, _, cries = line.partition("|")
            exact, _, near = named.partition("~")
            (name, *others), close, calls = (tuple(filter(None, map(str.strip, part.split(",")))) for part in (exact, near, cries))
            found.append(Picture(name, tuple(others), close, tip, calls))
    return found


def lines(book: Path, words: Words = WORDS, start: str = AHEAD, more: tuple = NO_LAMP) -> dict:
    """Всё, что в этой игре говорят, — озвучить впрок: ключ → предложение. Сначала слова, за ними — сами картинки."""
    shown = pictures(book)
    return ahead(start, [*words.begin, *_RIGHT, words.quick, *words.next, *words.miss, *_NEARLY, words.again, _GIVE, words.bye,
                         words.dry, *more, *dict.fromkeys(one.tip for one in shown), *(one.told for one in shown)])


def voiced(book: Path, ready: Callable[[str], bool]) -> bool:
    """Можно ли начать без интернета: слова ложатся по порядку, и хватает первой дюжины картинок."""
    return ready(pictures(book)[ENOUGH - 1].told)


class Pictures:
    """Картинка за картинкой, пока не скажут «хватит»."""

    over, called, patience, late, words = False, "в картинки", 45.0, frozenset((RIGHT,)), WORDS
    #: Сколько после вопроса ответ ещё быстрый, с: открыты две-три клетки. И «картинок две» — не «два».
    quick_s, she = 14.0, True

    def __init__(self, book: Path, reply, choose=random.choice, ready: Callable[[str], bool] = lambda _text: True,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа. ``ready`` — прозвучит ли это
        сейчас: без интернета — только озвученное."""
        self._reply, self._choose, self._ready, self._clock = reply, choose, ready, clock
        self._all = pictures(book)
        self._shown: list = []
        self._began = 0.0
        self._misses = self._hints = self.solved = 0

    def begin(self):
        return self._next()

    def expects(self) -> tuple:
        """Что на картинке, что почти то, что нарисовано на прочих — чтобы «волк» не сошёл за «вол» — и просьбы к игре."""
        shown, meant = self._shown[-1], {}
        for meaning, names in ((RIGHT, (shown.name, *shown.others)), (NEAR, shown.near),
                               *((one.name, (one.name, *one.others)) for one in self._all)):
            for name in names:
                meant.setdefault(" ".join(words_of(name)), meaning)
        return (*((meaning, name) for name, meaning in meant.items()), *_ON_PICTURE)

    def unknown(self, meant: str):
        """Сказали ясно, а такого среди картинок нет — мимо. Похоже больше всего на верный ответ — лучше переспросить."""
        return None if meant in (RIGHT, NEAR) else self._missed()

    def take(self, said: "Said"):
        """Что на картинке, «подскажи», «сдаюсь», «дальше», «хватит» — или ``None``: сказали о другом."""
        words, shown = said.words, self._shown[-1]
        line = _LOOSE.sub("", " ".join(words_of(said.text))).split()
        bare = [word for word in line if word not in _BESIDE]
        if self._named(line, bare, (shown.name, *shown.others)):
            return self._right()
        if said.aside and not words & (_HINT | _GIVE_UP | {"повтори", "покажи"}):
            return None
        if self._named(line, bare, shown.near):
            return self._reply(random.choice(_NEARLY), asks=True)
        if words & _STOP and words <= _STOP | _BESIDE_STOP:
            return self._end(f"{shown.told} ", len(self._shown) - (not self._misses), f"figure {shown.name}")
        passes = words & _GIVE_UP and words <= _GIVE_UP | _BESIDE | {"покажи"}
        gives_up = passes or self._misses and words and words <= {"нет", "не"}
        if gives_up or words >= {"не", "знаю"} or words >= {"не", "знаем"}:
            return self._next(f"{shown.told} ")
        if words & _HINT:
            return self._hint()
        if words & _AGAIN and words <= _AGAIN | _BESIDE:
            return self._ask(self.words.again)
        return self._missed() if 0 < len(bare) < 4 and bare[0] not in ORDERS else None

    @staticmethod
    def _named(line: list, bare: list, names: tuple) -> bool:
        """Назвали ли картинку: «там слоник сидит». А «нарисуй слона» — просьба, даже если на лампе слон."""
        if bare and bare[0] in ORDERS:
            return False
        return any(all(any(alike([one], [word]) for word in line) for one in words_of(name)) for name in names)

    def _next(self, said: str = ""):
        """Следующая картинка; прежняя сначала покажется целиком, а ``said`` — слова о ней."""
        fresh, past = [one for one in self._all if one not in self._shown], self._shown[-1:]
        while fresh:
            picture = self._choose(fresh)
            if self._ready(picture.told):
                break
            fresh.remove(picture)
        else:
            return self._end(f"{said}{self.words.dry} ", len(self._shown))
        self._shown.append(picture)
        self._misses, self._hints, self._began = 0, 0, self._clock()
        return self._ask(said + random.choice(self.words.next if past else self.words.begin), past)

    def _ask(self, said: str, past: list = ()):
        """Сказать и показать ту, что загадана. ``past`` — прошлая: сначала её видно целиком."""
        return self._reply(said, "picture " + "|".join(one.name for one in (self._shown[-1], *past)), asks=True)

    def _right(self):
        self.solved += 1
        quick = f"{self.words.quick} " if self._clock() - self._began < self.quick_s else ""
        return self._next(f"{random.choice(_RIGHT)} {self._shown[-1].told} {quick}")

    def _missed(self):
        self._misses += 1
        if self._misses >= MISSES:
            return self._next(f"{self._shown[-1].told} ")
        return self._wrong(random.choice(self.words.miss))

    def _wrong(self, said: str):
        return self._reply(said, asks=True)

    def _hint(self):
        """Сначала — что это вообще, потом первая буква, а дальше — предложить сдаться."""
        self._hints, shown = self._hints + 1, self._shown[-1]
        if self._hints == 2:
            return self._reply(_TIP.format(shown.name[0].upper()), asks=True, brief=_GIVE)
        return self._reply(shown.tip if self._hints == 1 else _GIVE, asks=True)

    def _end(self, before: str, was: int, show: str = ""):
        self.over = True
        if not self.solved:
            return self._reply(f"{before}{self.words.bye}", show)
        told = self.words.score.format(*(numeral(one, she=self.she) for one in (was, self.solved)))
        return self._reply(f"{before}{told}", "won" if self.solved * 2 > was else show, brief=f"{before}{self.words.bye}")
