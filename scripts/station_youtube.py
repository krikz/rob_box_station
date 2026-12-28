"""YouTube: что нашлось по словам. Ищет сама колонка — ответ приходит за секунду, — а открывает видео приставка, по
ссылке (:mod:`station_tv`). Спрашиваем так же, как страница YouTube: ни ключа, ни входа он не просит."""

from __future__ import annotations

import json
import re
import zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Iterator, NamedTuple

from station_media import SQUEEZED, Offline, fetch, unpacked
from station_words import akin, same, words_of

#: Адрес приложений, а не ``www.youtube.com``: про тот провайдер через раз отвечает, что такого имени нет.
_URL = "https://youtubei.googleapis.com/youtubei/v1/search?prettyPrint=false"
#: Кем представиться: старые версии своей страницы YouTube понимает годами. ``params`` — «только видео», без каналов и
#: подборок.
_ABOUT = {"context": {"client": {"clientName": "WEB", "clientVersion": "2.20261201.00.00", "hl": "ru", "gl": "RU"}},
          "params": "EgIQAQ=="}
#: Рукопожатие с YouTube изредка повисает, а соседнее тут же проходит за 0,2 с. Молчит столько секунд — спросить рядом
#: ещё раз; всего раз — столько, и столько ждать последний.
HEDGE_S, HEDGES, LAST_S = 2.0, 4, 6.0
#: Короче минуты — заставка или шутка, а просят обычно не её; фильм короче сорока минут — трейлер или обзор.
_SHORT_S, _FILM_S = 60, 40 * 60
_FILM = re.compile(r"\b(?:фильм\w*|кино)\b", re.IGNORECASE)
#: Слова просьбы, которых в названии может и не быть. И сказанные между делом: 28.12 на «включи фильм это никто 2» ни в
#: одном названии не было «это», и включился чужой триллер, а «Никто 2» стоял первым.
_ASIDE = re.compile(r"фильм\w*|кино|видео|ролик\w*|мульт\w*|сериал\w*|сери[яию]|про|как|для|на|по|в|и|с|о|"
                    r"эт[аоу]|этот|ну|вот|полностью|целиком|онлайн|бесплатно")


class Video(NamedTuple):
    """Одно найденное. ``seconds`` — длина, у прямого эфира ноль."""

    key: str
    title: str
    seconds: int

    @property
    def link(self) -> str:
        return f"https://www.youtube.com/watch?v={self.key}"


def search(wish: str) -> list:
    """Видео по запросу, как их расставил YouTube, — только слишком короткие в конце, а те, где в названии есть всё, что
    просили, — впереди: 28.12 ребёнок просил «колобка», а первым стоял ролик о политике. Не ответил —
    :class:`station_media.Offline`."""
    found = list(_videos(_hedged(json.dumps({**_ABOUT, "query": wish}).encode("utf-8"))))
    least = _FILM_S if _FILM.search(wish) else _SHORT_S
    asked = [word for word in words_of(wish) if not _ASIDE.fullmatch(word)]
    return sorted(found, key=lambda video: (0 < video.seconds < least, not _named(asked, video.title)))


def _hedged(body: bytes):
    """Первый ответ из нескольких запросов, начатых один за другим."""
    crowd, jobs, trouble = ThreadPoolExecutor(HEDGES), set(), Offline("youtube: не ответил")
    try:
        for number in range(1, HEDGES + 1):
            jobs.add(crowd.submit(_ask, body))
            done, jobs = wait(jobs, HEDGE_S if number < HEDGES else LAST_S, FIRST_COMPLETED)
            for job in done:
                if not job.exception():
                    return job.result()
                trouble = job.exception()
        raise trouble
    finally:
        crowd.shutdown(wait=False)


def _ask(body: bytes):
    try:
        with fetch(_URL, headers={"Content-Type": "application/json", **SQUEEZED}, data=body) as answer:
            return json.load(unpacked(answer))
    except (OSError, EOFError, ValueError, zlib.error) as exc:
        raise Offline(f"youtube: {exc}") from exc


def _named(asked: list, title: str) -> bool:
    """Есть ли в названии каждое слово просьбы, в любом падеже."""
    words = words_of(title)
    return all(any(akin(one, word) or same(one, word) for word in words) for one in asked)


def _videos(tree) -> Iterator[Video]:
    """Карточки видео, где бы в ответе они ни лежали. Те, что ещё не вышли, — мимо."""
    if isinstance(tree, list):
        for part in tree:
            yield from _videos(part)
    elif isinstance(tree, dict):
        card = tree.get("videoRenderer")
        if card and "upcomingEventData" not in card:
            yield Video(card["videoId"], "".join(run["text"] for run in card.get("title", {}).get("runs", ())),
                        _seconds(card.get("lengthText", {}).get("simpleText", "")))
        for name, part in tree.items():
            if name != "videoRenderer":
                yield from _videos(part)


def _seconds(length: str) -> int:
    """«1:42:56» → секунды."""
    seconds = 0
    for part in re.findall(r"\d+", length):
        seconds = seconds * 60 + int(part)
    return seconds
