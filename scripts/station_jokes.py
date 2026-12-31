"""Анекдоты из книжки: «расскажи анекдот», «пошути», «анекдот про Вовочку», «ещё один».

Модель помнит их с десяток и рассказывает одни и те же, а новые выдумывает — и они не смешны (Шифу 09.11; 29.12 на
пробе — дважды тот же «палец сломан» и «трубка в стиральном порошке»). Поэтому рассказывает код: сотня с лишним
народных (``assets/jokes.txt``), каждый — один раз, пока не кончатся. О чём в книжке нет — как прежде, модель."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from station_book import Book
from station_words import words_of

#: Столько после анекдота «ещё один» — о нём.
NEAR_S = 600.0
#: Сколько анекдотов озвучено впрок — их просят и в дороге, где голос взять неоткуда — и как зовут такие офлайн-фразы.
STOCK, AHEAD = 6, "joke-"
_FILL = (r"(?:(?:а|и|ну|ка|же|давай|может|можешь|мне|нам|скучно|пожалуйста|лучше|теперь|тогда|еще|хочу|хотим|знаешь"
         r"|раз|разок"
         r"|расскажи(?:те)?|рассказывай|рассказать|скажи|послушать|услышать|(?:какой|какую|что) нибудь|хороший|смешной"
         r"|смешную|веселый|новый|свежий|короткий|коротенький|детский|приличный|другой|другую|следующий|один|одну|самый"
         r"|любой|любую) )*")
_ASKS = re.compile(rf"{_FILL}(?:анекдот(?:ик|ы)?|шутк[ауи]|шуточку|пошути(?:ть)?|шути|(?:рас|по)смеши(?: меня| нас)?)"
                   r"(?: (?:про|о|об|обо|на тему|из жизни) (?P<about>.+)| (?:для детей|пожалуйста|еще|какой нибудь))?")
_FUNNY = re.compile(r"(?:(?:а|ну|ка|давай) )*(?:расскажи|скажи)(?: мне| нам)? что нибудь (?:смешное|веселое|забавное)")
#: Только что рассказала — и просят дальше. «Этот я знаю» — тоже.
_MORE = re.compile(r"(?:(?:а|и|ну|ка|да|давай|теперь|не смешно|не смешной|этот|его|я|мы|старый|бородатый|знаю|знаем"
                   r"|слышал[аи]?|уже|был) )*(?:еще|другой|следующий|новый|посмешнее|смешнее)"
                   r"(?: (?:один|одну|разок|пожалуйста|давай|анекдот|какой нибудь))*")

_ANOTHER = {"еще", "другой", "другую", "следующий"}


class Jokes:
    """Что просят рассказать и о чём был прошлый."""

    def __init__(self, base: Path, log: Callable[[str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self.book = clock, Book(base, "jokes", log)
        self._near, self._topic = float("-inf"), ""

    def stock(self) -> dict:
        """Что озвучить впрок, ключ → текст. Рассказали один — в запас встаёт следующий."""
        return {f"{AHEAD}{joke.key}": joke.text for joke in self.book.coming(STOCK)}

    def asked(self, text: str, ready: Callable[[str], bool] = lambda _text: True) -> str:
        """Анекдот на эту просьбу — или пусто: просят не его, или такого в книжке нет. ``ready`` — прозвучит ли он:
        без интернета годятся только озвученные."""
        said, near = " ".join(words_of(text)), self._clock() - self._near < NEAR_S
        self._near = float("-inf")  # расскажет — отметит снова
        match = _ASKS.fullmatch(said) or _FUNNY.fullmatch(said)
        if not match and not (near and _MORE.fullmatch(said)):
            return ""
        topic = (match.groupdict().get("about") or "") if match else ""
        if near and not topic and (not match or _ANOTHER & set(said.split())):
            topic = self._topic  # «ещё один» — о том же, «расскажи анекдот» — о чём угодно
        joke = self.book.pick(topic, ready)
        if joke is None:
            return ""
        self._near, self._topic = self._clock(), topic
        return joke.text
