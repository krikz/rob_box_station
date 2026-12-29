"""«Давай играть в города»: колонка называет город, слушает ответ без своего имени и следит за правилами.

До 29.12 судила модель: «Абакан на А, а Архангельск тоже на А — так не пойдёт», а Казань на «Н» приняла. Теперь правила
держит код (ADR-0148): список городов, последняя буква, что уже было и счёт. Нужная буква — крупно на лампе."""
from __future__ import annotations

import random
import re
from pathlib import Path
from typing import TYPE_CHECKING

from station_name import distance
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
_AGAIN = frozenset("повтори какая какую букву буква расслышал расслышала".split())
_BESIDE_AGAIN = _BESIDE | frozenset("на мне не еще раз ты твой какой назвал у меня там пожалуйста".split())
#: «Погода в Анапе» — не город.
_ABOUT = frozenset("в во про с к у об от до для по".split())
_TURN = ("{city}. Тебе на «{letter}».", "Мой город — {city}. Теперь ты, на «{letter}».",
         "Принято! {city}. Тебе на «{letter}».", "Есть такой. А я говорю: {city}. Тебе на «{letter}».")


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def _key(name: str) -> str:
    return " ".join(words_of(name))


def last_letter(name: str) -> str:
    """На какую букву следующий: у «Казани» — «Н», а «Й» — это «И»."""
    letters = [letter for letter in _key(name) if letter.isalpha() and letter not in _SILENT]
    return {"й": "и"}.get(letters[-1], letters[-1])


def _starts(name: str, letter: str) -> bool:
    return {"й": "и"}.get(_key(name)[0], _key(name)[0]) == letter


class Cities:
    """Партия. Города в памяти, только пока она идёт."""

    over, called = False, "в города"

    def __init__(self, path: Path, reply, choose=random.choice) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа."""
        self._reply, self._choose = reply, choose
        blocks = path.read_text(encoding="utf-8").strip().split("\n\n")
        known, others = ([line for line in block.split("\n") if not line.startswith("#")] for block in blocks)
        #: На слуху — их колонка и называет; остальные узнаёт, а сама берёт, когда эти на букву кончились.
        self._known, self._all = known, {_key(name): name for name in [*others, *known]}
        self._used: set = set()
        self._city, self._letter = "", ""
        self._mine = self._theirs = self._misses = 0

    def begin(self):
        easy = [name for name in self._known if last_letter(name) in "акмнорсвт"]
        self._say(self._choose(easy))
        return self._told(random.choice(("Я начинаю: {}.", "Давай! Мой город — {}.")).format(self._city)
                          + f" Тебе на «{self._letter.upper()}».")

    def _say(self, name: str) -> None:
        self._used.add(_key(name))
        self._city, self._letter, self._mine, self._misses = name, last_letter(name), self._mine + 1, 0

    def _told(self, said: str):
        return self._reply(said, f"letter {self._letter.upper()}", asks=True)

    def take(self, said: "Said"):
        """Город, «подскажи», «сдаюсь» — или ``None``: сказали о другом."""
        words, line = said.words, words_of(said.text)
        named = self._find(line)
        if said.aside and not named and not words & (_HINT | _GIVE_UP):
            return None
        if named:
            return self._judge(named)
        if words & _GIVE_UP or words >= {"не", "знаю"} or words >= {"не", "знаем"}:
            mine = self._mine_on(self._letter)
            return self._end(f"На «{self._letter.upper()}» есть {mine}. " if mine else "")
        if words & _NO and words <= _NO | _BESIDE:
            return self._end("")
        if words & _HINT:
            mine = self._mine_on(self._letter)
            return self._reply(f"Есть такой: «{mine[:max(3, len(mine) // 2)]}…»" if mine else "И я не знаю. Сдаёшься?",
                               asks=True)
        if words & _AGAIN and words <= _AGAIN | _BESIDE_AGAIN:
            return self._told(f"Мой город — {self._city}. Тебе на «{self._letter.upper()}».")
        bare = [word for word in line if word not in _BESIDE]
        if not bare or len(bare) > 3 or bare[0] in ORDERS or _ABOUT.intersection(bare):
            return None
        self._misses += 1
        more = " Скажи «подскажи» — помогу." if self._misses == 2 else ""
        return self._reply(f"Такого города я не знаю. Другой, на «{self._letter.upper()}»?{more}", asks=True)

    def _judge(self, name: str):
        letter = self._letter.upper()
        if _key(name) in self._used:
            return self._reply(f"{name} уже был. Другой, на «{letter}»?", asks=True)
        if not _starts(name, self._letter):
            return self._reply(f"{name} — на «{_key(name)[0].upper()}», а нужно на «{letter}».", asks=True)
        self._used.add(_key(name))
        self._theirs += 1
        mine = self._mine_on(last_letter(name))
        if not mine:
            self.over, letter = True, last_letter(name).upper()
            return self._reply(f"На «{letter}» я больше ничего не знаю. Победа твоя! {self._score()}", "won")
        self._say(mine)
        return self._told(random.choice(_TURN).format(city=mine, letter=self._letter.upper()))

    def _mine_on(self, letter: str) -> str:
        """Свой ход: известный город, на последнюю букву которого есть чем ответить; кончились такие — любой."""
        fresh = [name for name in self._known if _starts(name, letter) and _key(name) not in self._used]
        easy = [name for name in fresh if last_letter(name) not in _HARD]
        if fresh:
            return self._choose(easy or fresh)
        rest = [name for key, name in self._all.items() if _starts(name, letter) and key not in self._used]
        return self._choose(rest) if rest else ""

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

    def _end(self, before: str):
        self.over = True
        after = f"Хорошая игра! {self._score()}" if self._theirs else "Хорошо, в другой раз."
        return self._reply(before + after, "won" if self._theirs > 4 else "")
