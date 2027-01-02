"""«Давай играть в города»: колонка называет город, слушает ответ без своего имени и следит за правилами.

До 29.12 судила модель: «Абакан на А, а Архангельск тоже на А — так не пойдёт», а Казань на «Н» приняла. Теперь правила
держит код (ADR-0148): список городов, последняя буква, что уже было и счёт. Нужная буква — крупно на лампе.

Идёт и без интернета: город узнаёт своё ухо (:meth:`Cities.expects`), а то, что скажет колонка, озвучено впрок
(:func:`lines`): известные города и слова с каждой буквой. Проба 2.01, 560 городов тремя голосами в гуле машины: на нужную
букву с первого раза поняты 96 из ста, другим городом сочтены полтора; ошибся буквой — так и услышит, 95 из ста."""
from __future__ import annotations

import itertools
import random
import re
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from station_name import distance
from station_offline import ahead
from station_phrases import QUITS, Likely, ways
from station_words import ORDERS, numeral, plural, words_of

if TYPE_CHECKING:
    from station_games import Said

_ASKS = re.compile(
    r"(?:(?:а|и|ну|ка|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|раз|снова|пожалуйста|со мной"
    r"|с нами) )*"
    r"(?:(?:сыграем|сыграй|поиграем|поиграй|играем|играть|сыграть|поиграть|игра)(?: со мной| с нами| еще| раз)* )?"
    r"в города(?: россии| мира)?(?: со мной| с нами| пожалуйста)*")
#: Буквы, на которые города не начинаются: берём ту, что перед ними.
_SILENT = "ьъы"
#: Своим ходом колонка таких последних букв избегает: на них человеку отвечать нечем.
_HARD = frozenset("йцщжфэюшз")
#: Слова вокруг города: «наверное, это Анапа».
_BESIDE = frozenset("а и ну или это этот наверное может быть тогда пусть будет мой город города называю говорю скажу "
                    "есть такой я да ладно так хорошо вот о ой вспомнил вспомнила знаю".split())
_NO = frozenset("нет не хватит стоп надоело достаточно конец закончим закончили довольно все".split())
_GIVE_UP = frozenset("сдаюсь сдаемся проиграл проиграла проиграли".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни помоги".split())
_AGAIN = frozenset("повтори какая какую какой букву буква расслышал расслышала".split())
_BESIDE_AGAIN = _BESIDE | frozenset("на мне не еще раз ты твой какой назвал у меня там пожалуйста".split())
#: «Погода в Анапе» — не город.
_ABOUT = frozenset("в во про с к у об от до для по".split())
_TURN = ("{city}. Тебе на «{letter}».", "Мой город — {city}. Теперь ты, на «{letter}».",
         "Принято! {city}. Тебе на «{letter}».", "Есть такой. А я говорю: {city}. Тебе на «{letter}».")
#: То же без интернета — предложениями, озвученными впрок. Чего ещё, кроме города, ждут в ответ.
_BEGIN, _HINTED, _STRANGER, _TWICE = "Я начинаю.", "Подскажу.", "Такого города я не знаю.", "Этот город уже был."
_WON, _GOOD, _LATER, _STUCK = "Больше ничего не знаю. Победа твоя!", "Хорошая игра!", "Хорошо, в другой раз.", "И я не знаю. Сдаёшься?"
_YOURS, _OTHER, _NEEDED = "Тебе на «{}».", "Другой, на «{}»?", "Нужен город на «{}»."
_ON_CITY = tuple((Likely(do), phrase) for do, phrase in ways(
    hint="подскажи|подсказку|намекни|помоги|не знаю|не знаем", stop=f"сдаюсь|сдаемся|{QUITS}",
    again="(/а) на какую букву|какая буква|какой город|повтори"))
#: С этого начинаются ключи озвученного впрок; стольких городов довольно, чтобы сесть играть: чего ещё не озвучено, того колонка
#: не назовёт. Сколько ждать города без имени, с: над ним думают.
AHEAD, ENOUGH, PATIENCE_S = "city-", 120, 25.0


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def _read(path: Path) -> list:
    """Города: которые на слуху — и остальные."""
    blocks = path.read_text(encoding="utf-8").strip().split("\n\n")
    return [[line for line in block.split("\n") if not line.startswith("#")] for block in blocks]


def lines(path: Path) -> dict:
    """Озвучить впрок: ключ → предложение. Сперва слова, потом города — по кругу, по одному на букву: играть можно, не
    дожидаясь последнего."""
    turns: dict = {}
    for name in _read(path)[0]:
        turns.setdefault(_first(name), []).append(f"{name}.")
    words = ahead(AHEAD, [
        _BEGIN, _HINTED, _STRANGER, _TWICE, _WON, _GOOD, _LATER, _STUCK,
        *(form.format(letter.upper()) for letter in sorted(turns) for form in (_YOURS, _OTHER, _NEEDED))])
    return {**words, **ahead(AHEAD, filter(None, itertools.chain(*itertools.zip_longest(*turns.values()))))}


def starter(path: Path) -> str:
    """Фраза, с которой слов и городов довольно, чтобы сесть играть: озвучивают их по порядку."""
    told, city = [*lines(path).values()], f"{_read(path)[0][0]}."
    return told[min(told.index(city) + ENOUGH, len(told)) - 1]


def _key(name: str) -> str:
    return " ".join(words_of(name))


def _sounds(name: str) -> tuple:
    """Как название слышится: «Йошкар-Ола» своему уху — «ешкар ола»."""
    key = _key(name)
    return (key, f"е{key[2:]}") if key.startswith("йо") else (key,)


def last_letter(name: str) -> str:
    """На какую букву следующий: у «Казани» — «Н», а «Й» — это «И»."""
    letters = [letter for letter in _key(name) if letter.isalpha() and letter not in _SILENT]
    return {"й": "и"}.get(letters[-1], letters[-1])


def _first(name: str) -> str:
    """На какую букву сам: «Йошкар-Ола» — тоже на «И»."""
    return {"й": "и", "ё": "е"}.get(name[0].lower(), name[0].lower())


def _starts(name: str, letter: str) -> bool:
    return _first(name) == letter


class Cities:
    """Партия. Города в памяти, только пока она идёт."""

    over, called, patience = False, "в города", PATIENCE_S

    def __init__(self, path: Path, reply, choose=random.choice, ready: Callable[[str], bool] = lambda text: True) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа. ``ready`` — прозвучит ли это
        сейчас: без интернета — только озвученное."""
        self._reply, self._choose, self._ready = reply, choose, ready
        known, others = _read(path)
        #: На слуху — их колонка и называет; остальные узнаёт, а сама берёт, когда эти на букву кончились.
        self._known, self._all = known, {_key(name): name for name in [*others, *known]}
        #: Как их слышит своё ухо: известные — и редкие, по первой букве.
        self._famous = [(name, sound) for name in known for sound in _sounds(name)]
        self._all |= {sound: name for name, sound in self._famous}
        self._rare: dict = {}
        for key, name in self._all.items():
            self._rare.setdefault(_first(name), []).append((name, key))
        self._used: set = set()
        self._city, self._letter, self._helped = "", "", False
        self._mine = self._theirs = self._misses = 0

    def begin(self):
        easy = [name for name in self._known if last_letter(name) in "акмнорсвт"]
        self._say(self._voiced(easy) or self._choose(easy))
        return self._told(random.choice(("Я начинаю: {}.", "Давай! Мой город — {}.")).format(self._city)
                          + f" Тебе на «{self._letter.upper()}».", f"{_BEGIN} ")

    def expects(self) -> tuple:
        """Что могут ответить. Скорее всего — известный город на нужную букву; потом — редкий на неё же, известный на другую
        или названный уже: об этом так и сказать."""
        fresh = self._fresh()
        rows = [(Likely(name) if name in fresh else name, sound) for name, sound in self._famous]
        known = {*self._known}
        return (*rows, *(row for row in self._rare.get(self._letter, ()) if row[0] not in known), *_ON_CITY)

    @property
    def late(self) -> frozenset:
        """Что ждут и тогда, когда срок ответа вышел: известные города на нужную букву — кроме коротких. «Никита!» рядом с
        колонкой — это «Кито»."""
        return frozenset(name for name in self._fresh() if len(name) > 4)

    def unknown(self, meant: str):
        """Сказали ясно, но города такого среди ожидаемых нет. Похоже на нужный — лучше переспросить."""
        return None if isinstance(meant, Likely) else self._stranger()

    def _say(self, name: str) -> None:
        self._used.add(_key(name))
        self._city, self._letter, self._mine, self._misses, self._helped = name, last_letter(name), self._mine + 1, 0, False

    def _told(self, said: str, before: str = ""):
        letter = self._letter.upper()
        return self._reply(said, f"letter {letter}", asks=True, brief=f"{before}{self._city}. {_YOURS.format(letter)}")

    def _stranger(self):
        self._misses += 1
        asks = _OTHER.format(self._letter.upper())
        more = " Скажи «подскажи» — помогу." if self._misses == 2 else ""
        return self._reply(f"{_STRANGER} {asks}{more}", asks=True, brief=f"{_STRANGER} {asks}")

    def take(self, said: "Said"):
        """Город, «подскажи», «сдаюсь» — или ``None``: сказали о другом. «Не знаю» — сперва подсказать, а снова — сдаются."""
        words, line = said.words, words_of(said.text)
        named, stuck = self._find(line), words >= {"не", "знаю"} or words >= {"не", "знаем"}
        if said.aside and not named and not words & (_HINT | _GIVE_UP):
            return None
        if named:
            return self._judge(named)
        if words & _GIVE_UP or stuck and self._helped:
            mine = self._mine_on(self._letter)
            return self._end(f"На «{self._letter.upper()}» есть {mine}. " if mine else "", f"{mine}. " if mine else "")
        if words & _HINT or stuck:
            mine, self._helped = self._mine_on(self._letter), True
            return self._reply(f"Есть такой: «{mine[:max(3, len(mine) // 2)]}…»" if mine else _STUCK, asks=True,
                               brief=f"{_HINTED} {mine}." if mine else _STUCK)
        if words & _NO and words <= _NO | _BESIDE:
            return self._end("")
        if words & _AGAIN and words <= _AGAIN | _BESIDE_AGAIN:
            return self._told(f"Мой город — {self._city}. Тебе на «{self._letter.upper()}».")
        bare = [word for word in line if word not in _BESIDE]
        if not bare or len(bare) > 3 or bare[0] in ORDERS or _ABOUT.intersection(bare):
            return None
        return self._stranger()

    def _judge(self, name: str):
        letter = self._letter.upper()
        if _key(name) in self._used:
            return self._reply(f"{name} уже был. Другой, на «{letter}»?", asks=True, brief=f"{_TWICE} {_OTHER.format(letter)}")
        if not _starts(name, self._letter):
            itself = f"{name}. " if self._ready(f"{name}.") else ""  # ослышалась — пусть слышат, что именно
            return self._reply(f"{name} — на «{_key(name)[0].upper()}», а нужно на «{letter}».", asks=True,
                               brief=itself + _NEEDED.format(letter))
        self._used.add(_key(name))
        self._theirs += 1
        mine = self._mine_on(last_letter(name))
        if not mine:
            self.over, letter = True, last_letter(name).upper()
            return self._reply(f"На «{letter}» я больше ничего не знаю. Победа твоя! {self._score()}", "won", brief=_WON)
        self._say(mine)
        return self._told(random.choice(_TURN).format(city=mine, letter=self._letter.upper()))

    def _fresh(self, letter: str = "") -> dict:
        """Известные города на эту букву — или на ту, что сейчас нужна, — которых ещё не было; по порядку списка."""
        return dict.fromkeys(name for name in self._known if _starts(name, letter or self._letter) and _key(name) not in self._used)

    def _mine_on(self, letter: str) -> str:
        """Свой ход: известный город, на последнюю букву которого есть чем ответить; кончились такие — любой."""
        fresh = [*self._fresh(letter)]
        easy = [name for name in fresh if last_letter(name) not in _HARD]
        rest = [name for name, key in self._rare.get(letter, ()) if key not in self._used]
        return next(filter(None, map(self._voiced, (easy, fresh, rest if self._ready("") else ()))), "")  # редкие впрок не озвучены

    def _voiced(self, names: list) -> str:
        """Один из этих городов — такой, что сейчас прозвучит."""
        names = [*names]
        while names:
            one = self._choose(names)
            if self._ready(f"{one}."):
                return one
            names.remove(one)
        return ""

    def _find(self, line: list) -> str:
        """Город из сказанного: слово в слово, без лишних слов рядом, а длинный — и с одной ослышкой."""
        bare = [word for word in line if word not in _BESIDE]
        exact = self._all.get(" ".join(line)) or self._all.get(" ".join(bare))
        if exact:
            return exact
        said = " ".join(bare)
        if len(said) < 6 or len(bare) > 3:
            return ""
        near = [name for key, name in self._all.items()
                if key[0] == said[0] and abs(len(key) - len(said)) < 2 and distance(key, said) == 1]
        return near[0] if len(near) == 1 else ""

    def _score(self) -> str:
        """«У тебя семь городов, у меня восемь»."""
        return (f"У тебя {numeral(self._theirs)} {plural(self._theirs, 'город', 'города', 'городов')}, у меня "
                f"{numeral(self._mine)}.")

    def _end(self, before: str, brief: str = ""):
        self.over = True
        after, short = (f"{_GOOD} {self._score()}", _GOOD) if self._theirs else (_LATER, _LATER)
        return self._reply(before + after, "won" if self._theirs > 4 else "", brief=brief + short)
