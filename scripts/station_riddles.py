"""Загадки из книжки: колонка загадывает, слушает ответ без своего имени, подсказывает и считает отгаданное.

До 29.12 загадывала модель и путала сами загадки («стоит в саду среди пруда столбом, в нём вода…»), а верный ответ
могла не узнать. Теперь загадка, ответ и подсказка — у кода (ADR-0148), а отгадка появляется на лампе."""
from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Optional

from station_book import Book
from station_words import alike, numeral, words_of

if TYPE_CHECKING:
    from station_games import Said

_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|можешь|мне|нам|детям|пожалуйста|лучше|теперь|тогда|еще|хочу|хотим|одну"
         r"|новую|другую|следующую|какую нибудь|любую|детскую|простую|легкую|сложную|трудную|интересную|короткую"
         r"|народную|русскую|загадай(?:те)?|загадывай|загадаешь|загадать|расскажи|скажи|отгадывать|отгадаем"
         r"|(?:по)?играем|(?:по)?играть|сыграем|в) )*")
#: «Загадай новогоднюю загадку», «загадки про зиму».
_ASKS = re.compile(rf"{_FILL}(?:(?P<kind>новогодн|зимн|летн|осенн|весенн|школьн|хитр)\w+ )?загадк(?:[уиа]|ами|ок)"
                   r"(?: (?:про|о|об|обо|на тему) (?P<about>.+)| (?:для детей|пожалуйста|мне|нам|еще))?")
_KINDS = {"новогодн": "новогодняя", "зимн": "зима", "летн": "лето", "осенн": "осень", "весенн": "весна",
          "школьн": "школа", "хитр": "хитрые"}
_YES = frozenset("да ага угу давай еще конечно хочу хотим загадывай загадай следующую следующая другую новую одну "
                 "загадку дальше ладно можно ну а и".split())
_NO = frozenset("нет не хватит стоп надоело потом достаточно конец закончим закончили довольно".split())
_GIVE_UP = frozenset("сдаюсь сдаемся сдаешься ответ отгадку отгадка".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни намек".split())
_SKIP = frozenset("другую следующую пропусти пропустить дальше".split())
_AGAIN = frozenset("повтори повторить прослушал прослушала расслышал расслышала".split())
#: Слова вокруг отгадки: «наверное, это снег».
_BESIDE = frozenset("а и ну или же это этот эта может быть наверное наверно думаю кажется по моему мой ответ я мы знаю "
                    "отгадка вроде точно конечно там такой такая такое".split())
#: С этого отгадка не начинается: просят о другом.
_ORDERS = frozenset(
    "включи включить выключи поставь сделай расскажи найди позвони спой нарисуй покажи останови добавь убери напомни "
    "разбуди скажи прочитай погаси зажги открой закрой передай запомни забудь пропылесось громче тише погромче потише "
    "какая какой какое какие сколько кто что где когда почему зачем как куда откуда чей кого кому объясни спасибо "
    "замолчи помолчи подожди игорек привет выбери брось угадай отгадай сыграй давай пока который которая которое "
    "которые чего чему чем можешь можно умеешь проверь верни продолжай пауза следующий".split())

_BEGIN = ("Слушай загадку. {}", "Загадываю. {}", "Угадай-ка. {}")
_RIGHT = ("Верно, это {}!", "Точно, {}!", "Правильно, {}!")
_WRONG = ("Нет. Подумай ещё!", "Не то. Ещё попытка!", "Мимо! А ещё версия есть?")
_TOLD = ("Это {}.", "Ответ — {}.")
_MORE = ("Ещё одну?", "Загадать ещё?")
#: Про что угодно ещё: «давай про зверей».
_ABOUT = re.compile(rf"{_FILL}(?:загадк\w+ )?(?:да )?(?:про|о|об) (?P<about>.+)")
_NONE = ("Про это загадок у меня нет. Есть про зверей, про зиму, про еду. Загадать?",
         "Таких в моей книжке нет. Могу про зверей, про зиму или про дом. Загадать?")


def topic_of(text: str) -> Optional[str]:
    """О чём просят загадку: пусто — о чём угодно, ``None`` — просят не загадку."""
    asked = _ASKS.fullmatch(" ".join(words_of(text)))
    return (_KINDS.get(asked["kind"] or "") or asked["about"] or "") if asked else None


class Riddles:
    """Загадка за загадкой, пока не скажут «хватит»."""

    over = False

    def __init__(self, book: Book, topic: str, reply) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа."""
        self._book, self._topic, self._reply = book, topic, reply
        self._text, self._answers = "", ()
        self._offered = False  # спросили «ещё одну?»
        self._misses = self._hints = self.given = self.solved = 0

    def begin(self):
        return self._next("")

    def _next(self, before: str):
        entry = self._book.pick(self._topic)
        if entry is None:
            self._topic, self._offered = "", True
            return self._reply(random.choice(_NONE), asks=True)
        self._text, _, answers = entry.text.partition("\n= ")
        self._answers = tuple(answer.strip() for answer in answers.split(","))
        self._offered, self._misses, self._hints, self.given = False, 0, 0, self.given + 1
        return self._reply(before + random.choice(_BEGIN).format(self._text), asks=True)

    def take(self, said: "Said"):
        """Отгадка, «подскажи», «сдаюсь», «ещё одну» — или ``None``: сказали о другом."""
        words, line = said.words, words_of(said.text)
        clear = not self._offered and (self._fits(line) or words & (_HINT | _GIVE_UP | _AGAIN))
        anew = topic_of(said.text) is not None and not words & _SKIP  # «загадай загадку» — начать сначала
        if anew or said.aside and not clear:  # после анекдота «ещё один» — не о загадке
            return None
        if self._offered:
            about = _ABOUT.fullmatch(" ".join(line))
            if about:
                self._topic = about["about"]
            elif words & _NO:
                return self._end()
            return self._next("") if about or words & _YES and words <= _YES else None
        if self._fits(line):
            self.solved += 1
            return self._more(random.choice(_RIGHT).format(self._answers[0]), f"figure {self._answers[0]}")
        if words & _GIVE_UP or words >= {"не", "знаю"} or words >= {"не", "знаем"}:
            return self._more(random.choice(_TOLD).format(self._answers[0]))
        if words & _SKIP and words <= _SKIP | _YES:
            return self._next(f"Это {self._answers[0]}. ")
        if words & _NO and words <= _NO | _YES:
            return self._end()
        if words & _HINT:
            return self._reply(self._hint(), asks=True)
        if words & _AGAIN or words <= {"еще", "раз", "что", "а", "ну"}:
            return self._reply(self._text, asks=True)
        bare = [word for word in line if word not in _BESIDE]
        if not bare or len(bare) > 3 or bare[0] in _ORDERS:
            return None
        self._misses += 1
        if self._misses % 3:
            return self._reply(random.choice(_WRONG), asks=True)
        return self._reply(f"Нет. {self._hint()}", asks=True)

    def _fits(self, line: list) -> bool:
        """Есть ли в сказанном хоть один из ответов — целиком, в любом падеже."""
        return any(all(any(alike([one], [word]) for word in line) for one in words_of(answer))
                   for answer in self._answers)

    def _hint(self) -> str:
        """Сначала первая буква, потом половина слова, а дальше — предложить сдаться."""
        self._hints, answer = self._hints + 1, self._answers[0]
        if self._hints == 1:
            return f"Начинается на букву «{answer[0].upper()}»."
        if self._hints == 2 and len(answer) > 3:
            return f"Начало такое: «{answer[:(len(answer) + 1) // 2]}…»"
        return "Могу сказать ответ: скажи «сдаюсь»."

    def _more(self, told: str, show: str = ""):
        self._offered = True
        return self._reply(f"{told} {random.choice(_MORE)}", show, asks=True)

    def _end(self):
        self.over = True
        if self.given < 2 or not self.solved:
            return self._reply(random.choice(("Хорошо, больше не загадываю.", "Ладно, загадок на сегодня хватит.")))
        return self._reply(f"Отгадано загадок — {numeral(self.solved, she=True)} из {_OF.get(self.given, self.given)}.",
                           "won" if self.solved * 2 > self.given else "")


#: «Три из пяти»: из скольких.
_OF = dict(enumerate("нуля одной двух трёх четырёх пяти шести семи восьми девяти десяти одиннадцати двенадцати "
                     "тринадцати четырнадцати пятнадцати".split()))
