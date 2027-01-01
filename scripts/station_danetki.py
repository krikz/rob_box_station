"""Данетки: колонка рассказывает странную историю, а игроки выясняют, что случилось, — вопросами на «да» и «нет».

Игра голосом и для любого числа людей: в машине, за столом. Историю, разгадку, подсказки и счёт держит код (ADR-0148):
загадав сама, модель путалась бы в собственной разгадке. Ей достаётся одно — по готовой разгадке ответить на вопрос."""
from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Callable, NamedTuple, Optional

import station_deepseek
from station_book import Book
from station_offline import PHRASES
from station_words import ORDERS, numeral, plural, words_of

if TYPE_CHECKING:
    from station_games import Said

#: Над вопросом думают: столько после каждой фразы слушать без имени.
PATIENCE_S = 60.0
#: Что говорит судья.
YES, NO, OFF, SOLVED, PAST = "да", "нет", "неважно", "верно", "мимо"

RULES = f"""Игра «данетка». Ведущий рассказал странную историю, а игроки вопросами выясняют, что случилось на самом
деле. Ты судья: тебе дают историю, разгадку, её суть, последние вопросы с ответами и слова игрока, как их услышало
распознавание речи.
Ответь одним словом:
{SOLVED} — игрок назвал суть, пусть вопросом, коротко и своими словами;
{YES} — сути он ещё не назвал, но по истории и разгадке верно ответить «да»;
{NO} — верно ответить «нет»;
{OFF} — ни история, ни разгадка об этом не говорят, и к делу это не относится;
{PAST} — не вопрос об истории и не догадка: игроки говорят между собой или о другом."""

_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|можешь|мне|нам|детям|пожалуйста|лучше|теперь|тогда|еще|раз|снова|хочу|хотим"
         r"|одну|новую|другую|следующую|какую нибудь|любую|сложную|простую|легкую|интересную|загадай(?:те)?|загадывай"
         r"|загадаешь|загадать|расскажи|скажи|(?:по)?играем|(?:по)?играть|поиграй|сыграем|сыграй|сыграть|игра|в|во"
         r"|со мной|с нами) )*")
_ASKS = re.compile(rf"{_FILL}(?:да|до)? ?нетк(?:а|и|у|ой|ами|ок)(?: пожалуйста| еще| мне| нам)*")
_YES = frozenset("да ага угу давай еще конечно хочу хотим загадывай загадай следующую другую новую одну данетку дальше "
                 "ладно можно ну а и".split())
_NO = frozenset("нет не хватит стоп надоело потом достаточно конец закончим закончили довольно".split())
_GIVE_UP = frozenset("сдаюсь сдаемся сдаешься разгадку разгадка".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни намек помоги".split())
_AGAIN = frozenset("повтори повторить напомни прослушал прослушала".split())
#: На такое не ответишь «да» или «нет»: «кто он?», «а почему?». «Кто-то их выбросил?» — ответишь.
_OPEN = re.compile(r"(?:(?:а|и|ну|так|но|это) )*(?:кто|что|чем|чего|где|куда|откуда|когда|почему|зачем|как|сколько"
                   r"|чей|чья|какой|какая|какое|какие)(?! (?:то|нибудь|либо|бы|будто|раз)\b)")
#: С этого начинают просьбу, а не вопрос: «включи музыку». А спрашивают и так: «когда это было, зимой?».
_ORDERS = ORDERS - frozenset(
    "кто что где когда какая какой какое какие как куда откуда чей кого кому чего чему чем которая которое который "
    "которые почему зачем сколько можно давай".split())

_BEGIN = ("Слушайте. {}", "Вот история. {}")
_HOW = " Спрашивайте, а я отвечу: да, нет или неважно."
_MORE = ("Ещё одну?", "Рассказать ещё?")
_NOT_SO = ("Спросите так, чтобы я мог ответить «да» или «нет».",
           "На такое не отвечаю. Спросите, чтобы вышло «да» или «нет».")
_LOST = ("Связь подвела. Повторите вопрос.", "Не расслышал сам себя, связь плохая. Ещё раз?")


class Case(NamedTuple):
    """История, разгадка, её суть — что должны назвать — и подсказки."""

    story: str
    truth: str
    point: str
    hints: tuple


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def case_of(text: str) -> Case:
    """Запись книжки: история, «=» — разгадка, «!» — её суть, «?» — подсказки; длинное — в несколько строк."""
    parts: list = [["", ""]]
    for line in text.splitlines():
        if line[:2] in ("= ", "! ", "? "):
            parts.append([line[0], line[2:]])
        else:
            parts[-1][1] = f"{parts[-1][1]} {line}".strip()
    told = {mark: words for mark, words in parts if mark != "?"}
    return Case(told[""], told["="], told["!"], tuple(words for mark, words in parts if mark == "?"))


def judge() -> Callable[[Case, list, str], str]:
    """Что ответить на вопрос; связи нет — пусто. Звать из своего потока."""
    think = station_deepseek.asker(RULES, timeout=8, temperature=0.0, max_tokens=8)

    def answer(case: Case, before: list, question: str) -> str:
        past = "".join(f"\n— {asks} — {told}" for asks, told in before[-6:])
        try:
            line = words_of(think(f"История: {case.story}\nРазгадка: {case.truth}\nСуть: {case.point}.\n"
                                  f"Уже спросили:{past or ' ничего'}\nИгрок говорит: «{question}»"))
        except Exception:  # noqa: BLE001 — сеть, модель: попросим повторить
            return ""
        return line[0] if line and line[0] in (YES, NO, OFF, SOLVED, PAST) else ""

    return answer if think else lambda case, before, question: ""


class Danetki:
    """История за историей, пока не скажут «хватит»."""

    over, called, patience = False, "в данетки", PATIENCE_S

    def __init__(self, book: Book, reply, judged: Callable[[Case, list, str], str], luck=random) -> None:
        """``reply`` — :class:`station_games.Reply`; ``judged`` — :func:`judge`."""
        self._book, self._reply, self._judged, self._luck = book, reply, judged, luck
        self._case = Case("", "", "", ())
        self._before: list = []  # вопросы к этой истории и ответы
        self._hints = self.given = self.solved = 0
        self._offered = False  # спросили «ещё одну?»

    def begin(self):
        return self._next(_HOW)

    def _next(self, after: str = ""):
        self._case = case_of(self._book.pick().text)
        self._before, self._hints, self._offered, self.given = [], 0, False, self.given + 1
        return self._say(self._luck.choice(_BEGIN).format(self._case.story) + after)

    def take(self, said: "Said"):
        """Вопрос, догадка, «подскажи», «сдаёмся» — или ``None``: сказали о другом."""
        words, line = said.words, words_of(said.text)
        helps = words & (_HINT | _GIVE_UP | _AGAIN)
        if not line or said.aside and not helps or line[0] in (ORDERS if said.called else _ORDERS) and not helps:
            return None
        if self._offered:
            if words & _NO:
                return self._end()
            return self._next() if words & _YES and words <= _YES or asked(said.text) else None
        if words & _GIVE_UP:
            return self._more(f"Рассказываю. {self._case.truth}")
        if words & _NO and words <= _NO | _YES and words & (_NO - {"нет", "не"}):
            return self._end()
        if words & _HINT:
            return self._say(self._hint())
        if words & _AGAIN and len(line) < 6:
            return self._say(self._case.story)
        if _OPEN.match(" ".join(line)) and len(line) < 7:
            return self._say(self._luck.choice(_NOT_SO))
        question = said.text
        return self._reply("", asks=True, later=lambda: self._answer(question))

    def _answer(self, question: str):
        """Что ответил судья — словами. Игроки переговариваются — молчим."""
        told = self._judged(self._case, self._before, question)
        if told == SOLVED:
            self.solved += 1
            asks = len(self._before) + 1
            count = f"Вопросов — {numeral(asks)}. " if asks > 2 else ""
            return self._more(f"Верно! {self._case.truth} {count}", "won")
        if told in (YES, NO, OFF):
            self._before.append((question, told))
            return self._say(self._luck.choice(PHRASES[{YES: "game_yes", NO: "game_no", OFF: "game_off"}[told]]))
        if told == PAST:
            return self._reply("", asks=True)
        return self._say(self._luck.choice(_LOST))

    def _hint(self) -> str:
        self._hints += 1
        if self._hints > len(self._case.hints):
            return "Подсказки кончились. Скажите «сдаёмся» — и расскажу."
        return self._case.hints[self._hints - 1]

    def _more(self, told: str, show: str = ""):
        self._offered = True
        return self._reply(f"{told.strip()} {self._luck.choice(_MORE)}", show, asks=True)

    def _end(self):
        self.over = True
        truth = "" if self._offered else f"А было так. {self._case.truth} "
        solved = f"{numeral(self.solved, she=True)} {plural(self.solved, 'данетка', 'данетки', 'данеток')}"
        score = f"{'Разгадана' if self.solved == 1 else 'Разгадано'} {solved}." if self.solved else ""
        return self._reply((truth + score).strip() or "Хорошо, в другой раз.", "won" * (self.solved > 1))

    def _say(self, words: str):
        return self._reply(words, asks=True)
