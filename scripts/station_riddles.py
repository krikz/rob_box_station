"""Загадки из книжки: колонка загадывает, слушает ответ без своего имени, подсказывает и считает отгаданное.

До 29.12 загадывала модель и путала сами загадки («стоит в саду среди пруда столбом, в нём вода…»), а верный ответ
могла не узнать. Теперь загадка, ответ и подсказка — у кода (ADR-0148), а отгадка появляется на лампе.

Без интернета — тоже: следующие десять загадок озвучены впрок (:func:`stock`), а ответ узнаёт своё ухо
(:meth:`Riddles.expects`)."""
from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Callable, Optional

from station_book import Book
from station_offline import ahead
from station_phrases import QUITS, ways
from station_words import ORDERS, alike, numeral, words_of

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

#: Сколько загадок озвучено впрок и на что начинаются ключи их слов.
STOCK, AHEAD = 10, "riddle-"
#: Ответ, который ждут; прочие в книжке — ответы мимо.
RIGHT = "right"
#: Чего ещё ждут от отгадчика и что скажут на «ещё одну?».
_ON_RIDDLE = ways(hint="подскажи|подсказку", give="не знаю|сдаюсь|сдаемся", again="повтори", next="пропусти|другую|следующую",
                  stop=f"{QUITS}|закончим")
_ON_MORE = ways(yes="да|ага|давай|(/давай) еще|еще одну|хочу|конечно|загадывай", no=f"нет|не хочу|потом|{QUITS}")

_BEGIN = ("Слушай загадку. {}", "Загадываю. {}", "Угадай-ка. {}")
_RIGHT = ("Верно, это {}!", "Точно, {}!", "Правильно, {}!")
_WRONG = ("Нет. Подумай ещё!", "Не то. Ещё попытка!", "Мимо! А ещё версия есть?")
_TOLD = ("Это {}.", "Ответ — {}.")
_MORE = ("Ещё одну?", "Загадать ещё?")
_TIP, _GIVE, _BYE = "Начинается на букву «{}».", "Могу сказать ответ: скажи «сдаюсь».", "Хорошо, больше не загадываю."
_DRY = "Загадки, что я помню наизусть, кончились. Вернётся интернет — запомню новые."
#: Про что угодно ещё: «давай про зверей».
_ABOUT = re.compile(rf"{_FILL}(?:загадк\w+ )?(?:да )?(?:про|о|об) (?P<about>.+)")
_NONE = ("Про это загадок у меня нет. Есть про зверей, про зиму, про еду. Загадать?",
         "Таких в моей книжке нет. Могу про зверей, про зиму или про дом. Загадать?")


def topic_of(text: str) -> Optional[str]:
    """О чём просят загадку: пусто — о чём угодно, ``None`` — просят не загадку."""
    asked = _ASKS.fullmatch(" ".join(words_of(text)))
    return (_KINDS.get(asked["kind"] or "") or asked["about"] or "") if asked else None


def _split(entry: str) -> tuple:
    """Загадка и ответы на неё, первый — тот, что колонка скажет сама."""
    text, _, answers = entry.partition("\n= ")
    return text, tuple(answer.strip() for answer in answers.split(","))


def _bare(answer: str) -> str:
    """Ответ, как его пишет своё ухо: «Дед Мороз» — «дед мороз»."""
    return " ".join(words_of(answer))


def _counts(line: list) -> bool:
    """Похоже ли это на ответ, пусть и мимо."""
    bare = [word for word in line if word not in _BESIDE]
    return 0 < len(bare) < 4 and bare[0] not in ORDERS


def spoken(book: Book) -> dict:
    """Всё, что колонка говорит за загадками, кроме самих загадок, — озвучить впрок: ключ → предложение."""
    letters = sorted({_split(entry.text)[1][0][0].upper() for entry in book.entries})
    return ahead(AHEAD, [*(form.format("") for form in _BEGIN), *_WRONG, *_MORE, "Верно!", "Нет.", *map(_TIP.format, letters),
                         _GIVE, _BYE, _DRY, *_NONE])


def stock(book: Book) -> dict:
    """И сами загадки: следующие, та, что загадана, и прошлая — вопрос и ответ. Загадали одну — в запас встаёт новая."""
    told = [_split(entry.text) for entry in (*book.coming(STOCK), *book.lately(2))]
    return {**spoken(book), **ahead(AHEAD, [line for text, answers in told for line in (text, f"Это {answers[0]}.")])}


class Riddles:
    """Загадка за загадкой, пока не скажут «хватит»."""

    over, called, late = False, "в загадки", frozenset((RIGHT,))

    def __init__(self, book: Book, topic: str, reply, ready: Callable[[str], bool] = lambda _text: True,
                 taken: Callable[[], None] = lambda: None) -> None:
        """``reply`` — :class:`station_games.Reply`: что сказать, показать и ждать ли ответа. ``ready`` — прозвучит ли эта
        загадка: без интернета годятся только озвученные, а пустая строка — нет. ``taken`` — загадана ещё одна, пора
        пополнить запас."""
        self._book, self._topic, self._reply, self._ready, self._taken = book, topic, reply, ready, taken
        self._text, self._answers = "", ()
        self._offered = False  # спросили «ещё одну?»
        self._misses = self._hints = self.given = self.solved = 0

    def begin(self):
        return self._next("")

    def expects(self) -> tuple:
        """Ответ на эту загадку, ответы на все прочие — чтобы «трактор» не сошёл за «кран», — и просьбы о подсказке."""
        if self._offered:
            return _ON_MORE
        meant = {_bare(answer): RIGHT for answer in self._answers}
        for answers in (_split(entry.text)[1] for entry in self._book.entries):
            for answer in filter(_counts, map(words_of, answers)):
                meant.setdefault(" ".join(answer), _bare(answers[0]))
        return (*((whose, answer) for answer, whose in meant.items()), *_ON_RIDDLE)

    def _next(self, before: str):
        if not self._book.knows(self._topic):
            self._topic, self._offered = "", True
            return self._reply(random.choice(_NONE), asks=True)
        if self._ready(""):  # прозвучит что угодно: интернет есть
            entry = self._book.pick(self._topic)
        else:
            self._past = {entry.text for entry in self._book.lately(2)}  # они ещё лежат озвученными
            entry = self._book.pick(self._topic, self._voiced) or self._book.pick("", self._voiced)
        if entry is None:  # всё озвученное загадано
            self.over = True
            return self._reply(_DRY)
        self._text, self._answers = _split(entry.text)
        self._offered, self._misses, self._hints, self.given = False, 0, 0, self.given + 1
        self._taken()
        return self._reply(before + random.choice(_BEGIN).format(self._text), asks=True)

    def _voiced(self, text: str) -> bool:
        riddle, answers = _split(text)
        return text not in self._past and self._ready(riddle) and self._ready(f"Это {answers[0]}.")

    def unknown(self, meant: str):
        """Сказали ясно, а такого ответа в книжке нет — мимо. ``meant`` — на что это похоже больше всего: на верный — лучше
        переспросить."""
        return None if self._offered or meant == RIGHT else self._miss()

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
            return self._more(random.choice(_RIGHT).format(self._answers[0]), f"figure {self._answers[0]}", "Верно! ")
        if words & _GIVE_UP or words >= {"не", "знаю"} or words >= {"не", "знаем"}:
            return self._more(random.choice(_TOLD).format(self._answers[0]))
        if words & _SKIP and words <= _SKIP | _YES:
            return self._next(f"Это {self._answers[0]}. ")
        if words & _NO and words <= _NO | _YES:
            return self._end()
        if words & _HINT:
            return self._hint()
        if words & _AGAIN or words <= {"еще", "раз", "что", "а", "ну"}:
            return self._reply(self._text, asks=True)
        return self._miss() if _counts(line) else None

    def _miss(self):
        self._misses += 1
        return self._reply(random.choice(_WRONG), asks=True) if self._misses % 3 else self._hint("Нет. ")

    def _fits(self, line: list) -> bool:
        """Есть ли в сказанном хоть один из ответов — целиком, в любом падеже. «Расскажи сказку про лису и волка» —
        просьба, даже если отгадка — волк."""
        bare, answers = [word for word in line if word not in _BESIDE], list(map(words_of, self._answers))
        if bare and bare[0] in ORDERS:  # а отгадка «Игорёк» — всё-таки она
            return any(alike(bare, answer) for answer in answers)
        return any(all(any(alike([one], [word]) for word in line) for one in answer) for answer in answers)

    def _hint(self, before: str = ""):
        """Сначала первая буква, потом половина слова, а дальше — предложить сдаться."""
        self._hints, answer = self._hints + 1, self._answers[0]
        if self._hints == 2 and len(answer) > 3:
            return self._reply(f"{before}Начало такое: «{answer[:(len(answer) + 1) // 2]}…»", asks=True, brief=f"{before}{_GIVE}")
        return self._reply(before + (_TIP.format(answer[0].upper()) if self._hints == 1 else _GIVE), asks=True)

    def _more(self, told: str, show: str = "", praise: str = ""):
        self._offered, more = True, random.choice(_MORE)
        return self._reply(f"{told} {more}", show, asks=True, brief=f"{praise}Это {self._answers[0]}. {more}")

    def _end(self):
        self.over = True
        if self.given < 2 or not self.solved:
            return self._reply(random.choice((_BYE, "Ладно, загадок на сегодня хватит.")), brief=_BYE)
        return self._reply(f"Отгадано загадок — {numeral(self.solved, she=True)} из {_OF.get(self.given, self.given)}.",
                           "won" if self.solved * 2 > self.given else "", brief=_BYE)


#: «Три из пяти»: из скольких.
_OF = dict(enumerate("нуля одной двух трёх четырёх пяти шести семи восьми девяти десяти одиннадцати двенадцати "
                     "тринадцати четырнадцати пятнадцати".split()))
