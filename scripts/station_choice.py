"""Подкаст или радио на выбор: колонка называет несколько и спрашивает, что включить.

Шифу 30.12: «я не знаю, какие именно станции искать… хочу по смыслу, чтобы он мне подбирал и предлагал варианты».
«Включи подкаст про космос» по-прежнему включает сразу; а «найди», «посоветуй», «какие есть», «что послушать» — три
варианта, по паре слов о каждом. Отвечают «второй», «ещё», «расскажи про первый», именем или «любой» — и без имени
колонки: после вопроса она слушает.

Подкасты — с полки (:mod:`station_shelf`), станции — из комплекта (``radio.txt``, ``world.txt``): интернет для выбора
не нужен. Чего там нет, ищет Apple."""
from __future__ import annotations

import collections
import random
import re
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_media as media
import station_shelf
from station_media import PODCAST, RADIO, TALE, Offline, Show
from station_words import roots, words_of

#: Столько вариантов за раз: больше на слух не удержать. Столько на вопрос отвечают, с. Столько помнить на «другой».
MOST, NEAR_S, SPARE = 3, 180.0, 12


class Wish(NamedTuple):
    """``offer`` — предложить, ``take`` — включить этот вариант, ``more`` — ещё, ``tell`` — рассказать о нём,
    ``leave`` — раздумали."""

    do: str
    kind: str = ""
    what: str = ""
    number: int = 0


class Option(NamedTuple):
    show: Show
    about: str


_SEEK = (
    r"(?:(?:найди|подбери|посоветуй|порекомендуй|предложи|подскажи|поищи|выбери|назови|перечисли|покажи)(?:те)?"
    r"|(?:можешь |можно |давай )?(?:найти|подобрать|посоветовать|порекомендовать|предложить|подыскать)"
    r"|(?:а )?(?:какие|какая|какой|что за)(?: (?:у тебя|у нас|еще|там|бывают|есть|ты знаешь|можешь включить|можно))*"
    r"|(?:а )?(?:у тебя )?есть(?: ли)?(?: у тебя)?(?: (?:какой|какие|какое|что) ?нибудь)?|что есть|что у тебя есть)")
_ANY = (r"(?:(?:мне|нам|пожалуйста|еще|другие?|(?:какой|какую|какое|какие|что) нибудь|интересн\w+|хорош\w+|нов\w+"
        r"|разн\w+|классн\w+|пар[ау]|несколько|варианты?|есть) )*")
_KINDS = ((PODCAST, r"(?:подкаст\w*|передач\w*|выпуск\w*)"), (TALE, r"(?:аудио ?)?сказ(?:к\w+|ок)"),
          (RADIO, r"(?:радио(?: ?станци\w+)?|станци\w+|волн\w+)"))
_HERE = "(?:есть|бывают|у тебя(?: есть)?)"
#: О чём: «для детей» — вместе с «для».
_ABOUT = rf"(?: {_HERE})?(?: (?:(?:про|о|об|обо|на тему|по теме|по|из) )?(?P<what>.+?))?"
_OFFERS = [(kind, re.compile(rf"{_SEEK} {_ANY}(?:(?P<how>\S+) )??{thing}{_ABOUT}(?: {_HERE})?"))
           for kind, thing in _KINDS]
#: «Что послушать?», «посоветуй что-нибудь послушать в дороге». Без «послушать» речь может быть и об ужине.
_ANYTHING = re.compile(
    rf"(?:{_SEEK} )?{_ANY}(?:что|чего)?(?: ?(?:бы|мне|нам|нибудь|можно|у тебя|есть|еще|ты|посоветуешь|предложишь"
    r"|порекомендуешь))* ?послушать(?: (?P<what>.+))?")
#: Вопрос без темы: «какие у тебя есть подкасты?» — перечислять их незачем, спросить надо о теме.
_LIST = re.compile(r"(?:какие|перечисли|что за|назови)\b")

_ORDINALS = tuple(re.compile(rule) for rule in (
    r"перв\w+|1|один|раз|начальн\w+", r"втор\w+|2|два|средн\w+|серединн\w+", r"трет\w+|3|три|последн\w+"))
_BESIDE = frozenset("а и ну да вот ка же то тогда пожалуйста давай давайте включи включай поставь запусти хочу будем "
                    "пусть будет лучше пожалуй наверное номер вариант варианту его ее этот эту это который которая "
                    "подкаст передачу радио станцию сказку слушаем послушаем послушать мне нам там".split())
_ANYONE = re.compile(
    r"(?:ну |давай |включи |включай )*(?:люб(?:ой|ую|ое)|какой нибудь|какую нибудь|на твой (?:вкус|выбор)"
    r"|на твое усмотрение|все ?равно|без разницы|не ?важно|сама? (?:выбери|реши)|выбери сам\w*"
    r"|включай|включи|давай|да|ага|угу|хочу|конечно|можно|хорошо|ладно)(?: давай| включай| пожалуйста)?")
_MORE = re.compile(
    r"(?:ну |а |давай |есть |найди |предложи |назови |покажи |что )*(?:еще(?: (?:что нибудь|вариант\w*|какие нибудь"
    r"|есть|давай|три|пару))?|друг(?:ие|ое|ой|ую)(?: (?:вариант\w*|есть|давай|подкаст\w*|станци\w+|радио))?|дальше"
    r"|следующ\w+|не то|не (?:нравится|нравятся|подходит|интересно|хочу эти))")
_TELL = re.compile(
    r"(?:ну |а |давай )*(?:(?:рас)?скажи(?:те)?|что (?:это )?(?:за|там)|о чем|(?:по)?подробнее|про что)"
    r"(?: (?:мне|(?:по)?подробнее|больше|побольше))*(?: (?:про|о|об|обо|за|в|на))?(?: (?P<who>.+))?")
_LEAVE = re.compile(
    r"(?:ну |а |да )*(?:ник(?:акой|акую|акое)|ничего|не (?:надо|нужно|хочу|буду)|нет(?: спасибо)?|отмена|отбой|забудь"
    r"|потом|стоп|хватит|передумал[аи]?|спасибо не надо)(?: пока| спасибо)?")


class Choice:
    """Один выбор за раз. ``play(передача, остальные)`` включает и говорит, что вышло; ``tune(слова)`` ищет станцию
    по всему свету и включает; ``search(слова)`` — передачи у Apple; ``latest(передача)`` — имена её свежих выпусков.
    Все они ждут сети: звать :meth:`do` не из цикла событий."""

    def __init__(self, folder: Path, log: Callable[[str], None], play: Callable[[Show, list], str],
                 tune: Callable[[str], str], search: Callable[[str], list], latest: Callable[[Show], list],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._folder, self._log, self._play, self._tune = folder, log, play, tune
        self._search, self._latest, self._clock = search, latest, clock
        self.shelf = station_shelf.Shelf(folder)
        self._options: list = []  # названные; ``_rest`` — следующие, ``_wish`` — на какую просьбу
        self._rest: list = []
        self._wish = Wish("offer")
        self._at = float("-inf")
        self._asks = self._last = self._topic = False
        self._offered: collections.deque = collections.deque(maxlen=60)  # чтобы «посоветуй» не повторялось

    def asking(self) -> bool:
        """Спросили ли только что. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str) -> Optional[Wish]:
        """Фраза без имени колонки → чего хотят, или ``None``: она не об этом."""
        line = re.sub(r"(?: пожалуйста| спасибо)+$", "", " ".join(words_of(text)))
        last, self._last = self._last, False
        fresh = self._clock() - self._at < NEAR_S
        wish = self._answer(line, last) if fresh and self._options else None
        wish = wish or self._new(line)
        if not wish and fresh and self._topic and last and 0 < len(line.split()) <= 5:  # «скажи тему» — «космос»
            radio = self._wish.kind == RADIO
            known = media.radios(self._folder, line) if radio else self.shelf.pick(line)
            wish = Wish("offer", self._wish.kind, line) if known else None
        return wish

    def _answer(self, line: str, last: bool) -> Optional[Wish]:
        """Ответ на «какой включить?». ``last`` — спросили только что: тогда и «ещё» — о вариантах."""
        words = [word for word in line.split() if word not in _BESIDE]
        number = self._which(words)
        told = _TELL.fullmatch(line)
        if told:
            who = self._which([word for word in (told["who"] or "").split() if word not in _BESIDE])
            return Wish("tell", number=who or 1) if who or last and not told["who"] else None
        if number:
            return Wish("take", number=number)
        if not last:
            return None
        if _LEAVE.fullmatch(line):
            return Wish("leave")
        if _MORE.fullmatch(line):
            return Wish("more")
        return Wish("take", number=1) if _ANYONE.fullmatch(line) else None

    def _which(self, words: list) -> int:
        """Номер варианта, который назвали: «второй», «последний» или слова из его имени. Не понять — 0."""
        if not words:
            return 0
        if len(words) == 1:
            number = next((at for at, rule in enumerate(_ORDINALS, 1) if rule.fullmatch(words[0])), 0)
            if number:
                return min(number, len(self._options))
        fits = []
        for at, option in enumerate(self._options, 1):
            its = [roots(word) for word in words_of(option.show.title)]
            if all(any(roots(word) & one for one in its) for word in words):
                fits.append(at)
        return fits[0] if len(fits) == 1 else 0

    def _new(self, line: str) -> Optional[Wish]:
        for kind, rule in _OFFERS:
            match = rule.fullmatch(line)
            if match:
                what = " ".join(filter(None, (match["how"], match["what"])))
                return Wish("offer", kind, what, int(not what and bool(_LIST.match(line))))
        match = _ANYTHING.fullmatch(line)
        return Wish("offer", "", match["what"] or "") if match else None

    # ---------------------------------------------------------------- ответ

    def do(self, wish: Wish) -> str:
        """Исполнить и сказать, что вышло."""
        said = getattr(self, f"_{wish.do}")(wish)
        self._at, self._last = self._clock(), True
        return said

    def suggest(self, kind: str, what: str) -> str:
        """То же для тула модели: его ответ — одна фраза."""
        return " ".join(self.do(Wish("offer", kind if kind in (PODCAST, RADIO, TALE) else "", what)).splitlines())

    def _offer(self, wish: Wish) -> str:
        self._topic = False
        if wish.number:  # «какие у тебя есть подкасты?»
            return self._overview(wish)
        found, self._wish = self._found(wish), wish
        self._options = self._rest = []
        if found and wish.what and _bare(wish.what) == _bare(found[0].show.title):  # «найди радио Рекорд» — его
            return self._play(found[0].show, [one.show for one in found[1:SPARE]])
        if found:
            return self._name(found)
        if wish.kind == RADIO and wish.what:
            return self._tune(wish.what)
        return "Такого я не нашёл. Скажи по-другому или назови тему пошире."

    def _found(self, wish: Wish) -> list:
        if wish.kind == RADIO:
            return self._stations(wish.what)
        what = f"сказки {wish.what}" if wish.kind == TALE else wish.what
        rows = self.shelf.pick(what, () if wish.what else self._offered)
        options = [Option(row.show, row.about) for row in rows]
        if len(options) < 2 and wish.what:  # на полке этого почти нет — есть ли у Apple
            known = {option.show.apple for option in options}
            try:
                options += [Option(show, "") for show in self._search(wish.what) if show.apple not in known]
            except Offline as exc:
                self._log(f"📻 варианты: {exc}")
        if not wish.kind and not wish.what:  # «что послушать?» — и подкаст, и радио
            options[2:2] = self._stations("")[:1]
        return options

    def _stations(self, what: str) -> list:
        rows = media.stations(self._folder, what)
        if not what:
            random.shuffle(rows)
        return [Option(show, about) for show, about in rows]

    def _name(self, found: list) -> str:
        """Назвать первые три и спросить."""
        self._options, self._rest, self._asks = found[:MOST], found[MOST:], True
        self._offered.extend(option.show.apple for option in self._options if option.show.apple)
        if len(self._options) == 1:
            return f"Есть один вариант. {_told(self._options[0])} Включить?"
        she = self._wish.kind in (RADIO, TALE)
        ways = ("Первая", "Вторая", "Третья") if she else ("Первый", "Второй", "Третий")
        asks = random.choice(("Какую включить?" if she else "Какой включить?", "Что включаем?"))
        mixed = len({option.show.kind for option in self._options}) > 1
        return "\n".join([*(f"{way} — {'радио ' * (mixed and option.show.kind == RADIO)}{_told(option)}"
                            for way, option in zip(ways, self._options)), asks])

    def _overview(self, wish: Wish) -> str:
        self._options, self._rest, self._wish = [], [], wish
        self._asks = self._topic = True
        if wish.kind == RADIO:
            return ("Станций у меня больше трёхсот: русские и со всего света. Назови страну, жанр или настроение — "
                    "Япония, джаз, спокойная, — и я предложу три.")
        return ("Подкастов у меня больше тысячи: история, наука, языки, космос, психология, кино, техника, сказки и "
                "много о чём ещё. Скажи тему, и я предложу три.")

    def _more(self, _wish: Wish) -> str:
        if not self._rest:
            self._asks = bool(self._options)
            return "Больше ничего похожего нет. Включить что-то из названного?"
        return self._name(self._rest)

    def _take(self, wish: Wish) -> str:
        option = self._options[wish.number - 1]
        others = [one.show for one in (*self._options, *self._rest) if one != option][:SPARE]
        self._options, self._rest = [], []
        return self._play(option.show, others)

    def _tell(self, wish: Wish) -> str:
        option = self._options[wish.number - 1]
        self._asks = True
        try:
            fresh = self._latest(option.show)[:2] if option.show.apple else []
        except Offline as exc:
            self._log(f"📻 выпуски: {exc}")
            fresh = []
        latest = f" Последние выпуски: {' и '.join(f'«{title}»' for title in fresh)}." if fresh else ""
        return f"{_told(option)}{latest} Включить?"

    def _leave(self, _wish: Wish) -> str:
        self._options, self._rest = [], []
        return random.choice(("Хорошо.", "Ладно, в другой раз."))


def _told(option: Option) -> str:
    title, about = option.show.title, option.about.rstrip(".")
    new = set(words_of(about)) - set(words_of(title))  # «Инструментальный джаз»: инструментальный джаз
    return f"«{title}»: {about}." if new else f"«{title}»."


def _bare(name: str) -> list:
    return [word for word in words_of(name) if word not in ("радио", "фм", "fm", "подкаст", "станция", "станцию")]
