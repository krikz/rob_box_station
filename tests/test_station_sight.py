"""Снимок из статьи: то самое имя — и снимок, а нет — пусто. Сети здесь нет."""

import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from station_sight import photo_of  # noqa: E402

JPEG, PNG, SOURCE = b"\xff\xd8\xff\xe0photo", b"\x89PNG\r\n\x1a\n", "https://upload.wikimedia.org/thumb/400px-lighthouse"


def _wiki(page: dict, picture: bytes = JPEG):
    """Википедия, в которой одна страница: что спросили — в ``asked``."""
    asked = []

    def fetch(url: str) -> bytes:
        asked.append(url)
        return picture if url == SOURCE else json.dumps({"query": {"pages": [page]}}).encode()

    fetch.asked = asked
    return fetch


@pytest.mark.parametrize("picture, kind", [(JPEG, "image/jpeg"), (PNG, "image/png")])
def test_photo_of_the_article(picture, kind):
    wiki = _wiki({"title": "Маяк", "thumbnail": {"source": SOURCE}}, picture)
    assert photo_of("Маяк", wiki) == (kind, picture)
    asked = parse_qs(urlsplit(wiki.asked[0]).query)
    assert asked["titles"] == ["Маяк"] and asked["redirects"] == ["1"], "«Александрийская башня» приведёт к нему же"


@pytest.mark.parametrize("page", [
    {"title": "Ёж в сапогах", "missing": True}, {"title": "Маяк"},
    {"title": "Мир", "pageprops": {"disambiguation": ""}, "thumbnail": {"source": SOURCE}}])
def test_no_article_no_photo(page):
    """Похожую статью не ищем: ёж в сапогах — это не кот в сапогах."""
    assert photo_of(page["title"], _wiki(page)) == ("", b"")


def test_drawing_of_an_unknown_kind_is_not_a_photo():
    assert photo_of("Маяк", _wiki({"title": "Маяк", "thumbnail": {"source": SOURCE}}, b"<svg/>")) == ("", b"")
