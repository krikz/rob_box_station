"""«Угадай флаг»: лампа показывает флаг, человек называет страну без имени колонки, а она судит и ведёт счёт.

Судит код (ADR-0148): флаги и имена стран — из того же набора, что и «нарисуй флаг Японии» (:mod:`station_flags`).
Сперва самые известные, дальше труднее. Без лампы играть не во что — это проверяет хост."""
from __future__ import annotations

import itertools
import random
import re
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import station_flags
from station_words import ORDERS, alike, numeral, words_of

if TYPE_CHECKING:
    from station_games import Said

_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|пожалуйста|мне|нам|с тобой"
         r"|со мной|с нами|я буду|мы будем|включи|начни) )*")
_ASKS = re.compile(
    rf"{_FILL}(?:(?:сыгра\w+|(?:по)?игра\w+)(?: (?:со мной|с нами|еще))*(?: во?)?(?: игру)?|викторин\w+(?: про| по)?"
    r"|(?:у|от)гад(?:ай|айте|ывай|ывать|аем|ываем|аю|айку)(?: мне| нам)?|загад(?:ай|айте|ывай)(?: мне| нам)?)"
    r"(?: (?:угадай|угадывать|чей|какой|какой страны|страну по|страны по|страны и))*"
    r" флаг(?:|а|и|у|ов|ам|ами)(?: стран(?:|ы)| мира| на лампе| еще| пожалуйста)*")
#: Известных стран — столько первых строк набора; первые вопросы — из самых известных, дальше круг шире.
KNOWN, _EASY, _WIDER = 51, 16, {3: 12, 7: 12, 12: 11}
#: Слова вокруг ответа: «наверное, это флаг Японии».
_BESIDE = frozenset("а и ну или же это этот эта может быть наверное наверно думаю кажется по моему мой ответ я мы знаю "
                    "вроде точно конечно там флаг флага страна страны государство тогда пусть будет скорее всего нет "
                    "не да ой вспомнил вспомнила такой".split())
_STOP = frozenset("хватит стоп надоело достаточно конец закончим закончили довольно".split())
_BESIDE_STOP = _BESIDE | frozenset("все больше буду хочу спасибо играть".split())
_GIVE_UP = frozenset("сдаюсь сдаемся ответ дальше следующий следующая пропусти".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни помоги намек".split())
_AGAIN = frozenset("повтори покажи еще раз снова".split())

#: Слова подобраны ухом колонки: в «А этот чей?» и «Ещё версия?» её голосом оно слышало имя (0,4–0,55).
_BEGIN = ("На лампе флаг. Чья это страна?", "Флаг на лампе. Угадывай!")
_RIGHT = ("Верно, {}!", "Точно, {}!", "Правильно, {}!")
_NEXT = ("А теперь чей?", "Дальше. Чей?", "Следующий. Чей?")
_OTHER = ("Нет, {} не такой. Подумай ещё!", "Не он: {} другой. Попробуй ещё.")
_MISS = ("Нет. Подумай ещё!", "Не то. Ещё попытка!")


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


class Flags:
    """Флаг за флагом, пока не скажут «хватит»."""

    over, called = False, "во флаги"

    def __init__(self, book: Path, reply, choose=random.choice) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа."""
        self._reply, self._choose = reply, choose
        self._all = list(station_flags.flags(book))
        self._shown: list = []
        self._misses = self._hints = self.solved = 0

    @property
    def _flag(self) -> "station_flags.Flag":
        return self._shown[-1]

    def begin(self):
        return self._next(random.choice(_BEGIN))

    def _next(self, said: str):
        """Следующий флаг. Чем дальше, тем шире круг; кончились известные — игре конец."""
        circle = _EASY + sum(more for after, more in _WIDER.items() if len(self._shown) >= after)
        fresh = [flag for flag in self._all[:circle] if flag not in self._shown]
        if not fresh:
            return self._end(f"{said.partition('!')[0]}! Флаги кончились. ", len(self._shown))
        self._shown.append(self._choose(fresh))
        self._misses = self._hints = 0
        return self._reply(said, f"flag {self._flag.code}", asks=True)

    def take(self, said: "Said"):
        """Страна, «подскажи», «сдаюсь», «дальше», «хватит» — или ``None``: сказали о другом."""
        words, line = said.words, words_of(said.text)
        bare = [word for word in line if word not in _BESIDE]
        named = self._named(bare)
        if said.aside and not named and not words & (_HINT | _GIVE_UP | {"повтори", "покажи"}):
            return None
        if named:
            return self._judge(named)
        if words & _STOP and words <= _STOP | _BESIDE_STOP:
            return self._end(f"Это {self._flag.country}. ", len(self._shown) - (not self._misses))
        gives_up = words & _GIVE_UP and words <= _GIVE_UP | _BESIDE or self._misses and words and words <= {"нет", "не"}
        if gives_up or words >= {"не", "знаю"} or words >= {"не", "знаем"}:
            return self._told()
        if words & _HINT:
            return self._reply(self._hint(), asks=True)
        if words & _AGAIN and words <= _AGAIN | _BESIDE:
            return self._reply("Показываю снова. Чей он?", f"flag {self._flag.code}", asks=True)
        if not bare or len(bare) > 3 or bare[0] in ORDERS:
            return None
        return self._missed(random.choice(_MISS))

    def _named(self, bare: list) -> "Optional[station_flags.Flag]":
        """Страна, которую назвали, в любом падеже: «Япония», «японский», «Америка». Сначала — та, что на лампе."""
        if not bare or len(bare) > 5:
            return None
        return next((flag for flag in itertools.chain([self._flag], self._all)
                     if any(alike(bare, words_of(name)) for name in (flag.country, *flag.names))), None)

    def _judge(self, named: "station_flags.Flag"):
        if named is self._flag:
            self.solved += 1
            return self._next(f"{random.choice(_RIGHT).format(self._flag.country)} {random.choice(_NEXT)}")
        return self._missed(random.choice(_OTHER).format(named.title[:1].lower() + named.title[1:]))

    def _missed(self, said: str):
        self._misses += 1
        if self._misses > 2:
            return self._told("Нет. ")
        return self._reply(said if self._misses == 1 else f"Нет. {self._hint()}", asks=True)

    def _told(self, before: str = ""):
        return self._next(f"{before}Это {self._flag.country}! {random.choice(_NEXT)}")

    def _hint(self) -> str:
        """Сначала первая буква, потом половина слова, а дальше — предложить сдаться. «США» по буквам не подсказать."""
        self._hints, answer = self._hints + 1, self._flag.country
        if self._hints > 2 or answer.isupper():
            return "Могу сказать: скажи «сдаюсь»."
        return (f"Начинается на букву «{answer[0]}»." if self._hints == 1 else
                f"Начало такое: «{answer[:(len(answer) + 1) // 2]}…»")

    def _end(self, before: str, was: int):
        self.over = True
        if not self.solved:
            return self._reply(f"{before}Хорошо, хватит флагов.")
        return self._reply(f"{before}Флагов было {numeral(was)}, угадано — {numeral(self.solved)}.",
                           "won" if self.solved * 2 > was else "")
