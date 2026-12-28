"""YouTube: что нашлось по словам. Ищет сама колонка — ответ приходит за секунду, — а открывает видео приставка, по
ссылке (:mod:`station_tv`). Спрашиваем так же, как страница YouTube: ни ключа, ни входа он не просит."""

from __future__ import annotations

import json
import re
import zlib
from typing import Iterator, NamedTuple

from station_media import SQUEEZED, Offline, fetch, unpacked

#: Адрес приложений, а не ``www.youtube.com``: про тот провайдер через раз отвечает, что такого имени нет.
_URL = "https://youtubei.googleapis.com/youtubei/v1/search?prettyPrint=false"
#: Кем представиться: старые версии своей страницы YouTube понимает годами. ``params`` — «только видео», без каналов и
#: подборок.
_ABOUT = {"context": {"client": {"clientName": "WEB", "clientVersion": "2.20261201.00.00", "hl": "ru", "gl": "RU"}},
          "params": "EgIQAQ=="}
#: Короче минуты — заставка или шутка, а просят обычно не её; фильм короче сорока минут — трейлер или обзор.
_SHORT_S, _FILM_S = 60, 40 * 60
_FILM = re.compile(r"\b(?:фильм\w*|кино)\b", re.IGNORECASE)


class Video(NamedTuple):
    """Одно найденное. ``seconds`` — длина, у прямого эфира ноль."""

    key: str
    title: str
    seconds: int

    @property
    def link(self) -> str:
        return f"https://www.youtube.com/watch?v={self.key}"


def search(wish: str) -> list:
    """Видео по запросу, как их расставил YouTube, — только слишком короткие в конце. Не ответил —
    :class:`station_media.Offline`."""
    body = json.dumps({**_ABOUT, "query": wish}).encode("utf-8")
    try:
        with fetch(_URL, headers={"Content-Type": "application/json", **SQUEEZED}, data=body) as answer:
            found = list(_videos(json.load(unpacked(answer))))
    except (OSError, EOFError, ValueError, zlib.error) as exc:
        raise Offline(f"youtube: {exc}") from exc
    least = _FILM_S if _FILM.search(wish) else _SHORT_S
    return sorted(found, key=lambda video: 0 < video.seconds < least)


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
