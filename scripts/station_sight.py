"""Как это выглядит на самом деле: снимок из статьи Википедии — художнику (:mod:`station_artist`).

31.12 хозяин попросил нарисовать известный памятник, вышло неузнаваемо, и он сказал: «не знаешь, что это такое, — зайди
посмотри, как он выглядит». Статью берём только с тем самым именем: похожая — это уже о другом. Снимок никуда не идёт:
зрячая модель пересказывает его словами, а рисует художник своё."""

from __future__ import annotations

import json
import ssl
import urllib.request
from typing import Callable
from urllib.parse import urlencode

_API, _AGENT = "https://ru.wikipedia.org/w/api.php?", "igorek-speaker/1.0 (https://github.com/krikz/rob_box_station)"
#: Сколько ждём каждый ответ, с, какой ширины просим снимок и сколько байтов в нём, не больше.
_WITHIN_S, _WIDE, _MOST = 8, 400, 1_500_000
#: Начало файла → чем он назовётся зрячей модели. Чертежи и значки в статьях бывают и другими — их не берём.
_KINDS = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png"}


def fetched(url: str) -> bytes:
    """Ответ сервера, не больше :data:`_MOST` байтов."""
    import certifi  # noqa: PLC0415

    request = urllib.request.Request(url, headers={"User-Agent": _AGENT})
    with urllib.request.urlopen(request, timeout=_WITHIN_S,
                                context=ssl.create_default_context(cafile=certifi.where())) as answer:
        return answer.read(_MOST)


def photo_of(article: str, fetch: Callable[[str], bytes] = fetched) -> tuple:
    """Снимок из статьи с таким именем: чем он назовётся и сами байты. Нет статьи или снимка — пусто."""
    page = json.loads(fetch(_API + urlencode({
        "action": "query", "format": "json", "formatversion": 2, "titles": article, "redirects": 1,
        "prop": "pageimages|pageprops", "piprop": "thumbnail", "pithumbsize": _WIDE, "ppprop": "disambiguation",
    })))["query"]["pages"][0]
    source = (page.get("thumbnail") or {}).get("source")
    if not source or "disambiguation" in page.get("pageprops", {}):  # «Мир» — это десяток статей, и снимок не о том
        return "", b""
    picture = fetch(source)
    return next(((kind, picture) for start, kind in _KINDS.items() if picture.startswith(start)), ("", b""))
