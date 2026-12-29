"""Анекдоты из книжки: «расскажи анекдот», «пошути», «анекдот про Вовочку», «ещё один».

Модель помнит их с десяток и рассказывает одни и те же, а новые выдумывает — и они не смешны (Шифу 09.11; 29.12 на
пробе — дважды тот же «палец сломан» и «трубка в стиральном порошке»). Поэтому рассказывает код: сотня с лишним
народных (``assets/jokes.txt``), каждый — один раз, пока не кончатся. О чём в книжке нет — как прежде, модель."""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_words import same, words_of

#: Столько после анекдота «ещё один» — о нём.
NEAR_S = 600.0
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


class Joke(NamedTuple):
    text: str
    about: tuple  # темы и слова из него самого
    key: str


def load(path: Path) -> list:
    """Книжка: анекдоты через пустую строку, первая строка каждого — «@ темы»."""
    jokes = []
    for block in path.read_text(encoding="utf-8").split("\n\n"):
        about, _, text = block.strip().partition("\n")
        if about.startswith("@") and text:
            words = dict.fromkeys(words_of(f"{about} {text}"))
            jokes.append(Joke(text, tuple(words), hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]))
    return jokes


class Jokes:
    """Книжка и память о рассказанном: ``jokes.json`` рядом с настройками."""

    def __init__(self, base: Path, log: Callable[[str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._log, self._clock, self._path = log, clock, base / "jokes.json"
        try:
            self.jokes = load(base / "assets" / "jokes.txt")
        except OSError as exc:  # выпуск постарше: шутит модель
            log(f"😄 книжки анекдотов нет: {exc}")
            self.jokes = []
        try:
            told = json.loads(self._path.read_text(encoding="utf-8"))
            self._told = [str(key) for key in told] if isinstance(told, list) else []
        except (OSError, ValueError):
            self._told = []
        self._near, self._topic = float("-inf"), ""

    def asked(self, text: str) -> str:
        """Анекдот на эту просьбу — или пусто: просят не его, или такого в книжке нет."""
        said, near = " ".join(words_of(text)), self._clock() - self._near < NEAR_S
        self._near = float("-inf")  # расскажет — отметит снова
        match = _ASKS.fullmatch(said) or _FUNNY.fullmatch(said)
        if not match and not (near and _MORE.fullmatch(said)):
            return ""
        topic = (match.groupdict().get("about") or "") if match else ""
        if near and not topic and (not match or _ANOTHER & set(said.split())):
            topic = self._topic  # «ещё один» — о том же, «расскажи анекдот» — о чём угодно
        joke = self._pick(topic)
        if joke is None:
            return ""
        self._near, self._topic = self._clock(), topic
        self._remember(joke)
        return joke.text

    def _pick(self, topic: str) -> Optional[Joke]:
        """Любой на эту тему, который ещё не рассказывали; рассказали все — самый давний."""
        words = words_of(topic)
        fits = [joke for joke in self.jokes if all(any(same(word, one) for one in joke.about) for word in words)]
        fresh = [joke for joke in fits if joke.key not in self._told]
        if fresh or not fits:
            return random.choice(fresh) if fresh else None
        return min(fits, key=lambda joke: self._told.index(joke.key))

    def _remember(self, joke: Joke) -> None:
        self._told = [key for key in self._told if key != joke.key] + [joke.key]
        spare = self._path.with_suffix(".tmp")
        try:
            spare.write_text(json.dumps(self._told[-len(self.jokes):]), encoding="utf-8")
            spare.replace(self._path)
        except OSError as exc:  # не записалось — повторится после перезапуска
            self._log(f"😄 jokes.json не записан: {exc}")
