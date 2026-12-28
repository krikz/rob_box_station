"""Страница «Телевизор»: найти приставку, разрешить с пульта — и она подключена. Приставка здесь понарошку."""

import asyncio
import sys
import time
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_setup as ss  # noqa: E402
from station_adb import Key  # noqa: E402
from station_tv import Tv  # noqa: E402
from station_tv_page import TvPage  # noqa: E402
from tv_kit import Box  # noqa: E402

KEY = Key.make()


@pytest.fixture
def site(tmp_path, monkeypatch):
    """Страница настроек колонки, в одной сети с которой стоит приставка."""
    box, lines, joined = Box(), [], []
    monkeypatch.setattr(Key, "make", classmethod(lambda _cls: KEY))
    monkeypatch.setattr(ss, "wpa", lambda *_args: asyncio.sleep(0, ""))
    tv = Tv(tmp_path, lines.append, port=box.port, waits=(2.0,))
    tv.near = lambda: site_near
    site_near = ["127.0.0.1"]
    server = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, lines.append,
                               tv=TvPage(tv, lines.append, lambda: joined.append(tv.known())))
    server.box, server.known, server.lines, server.joined, server.near = box, tv, lines, joined, site_near
    yield server
    box.close()


def _open(site, **form) -> str:
    """Открыть страницу или нажать на ней кнопку."""
    method, body = ("POST", urllib.parse.urlencode(form).encode()) if form else ("GET", b"")
    status, page = asyncio.run(site._handle(method, "/tv", body, {}))
    assert status == "200 OK"
    return page


def _over(site) -> str:
    """Страница, когда приставка ответила."""
    for _ in range(200):
        page = _open(site)
        if "Стучусь" not in page:
            return page
        assert f'content="{ss.AGAIN_S};url=/tv"' in page  # страница сама заглянет снова
        time.sleep(0.05)
    raise AssertionError("страница всё ещё ждёт")


def test_the_way_to_it_is_on_the_main_page(site):
    assert ["/tv", "Телевизор"] in site._links() and "/vacuum" not in str(site._links())
    assert "Номер сборки" in _open(site)


def test_it_is_joined_by_one_button_and_a_nod_from_the_remote(site):
    site.auth.grant()
    _open(site, do="join")
    page = _over(site)
    assert "Готово, «DQ08» подключена." in page and "127.0.0.1" in page and site.joined == [True]
    assert site.box.met == [KEY.n] and f"{KEY.d:x}" not in page + " ".join(site.lines)


def test_nothing_happens_without_the_button_on_the_speaker(site):
    assert "Нажми любую кнопку на колонке" in _open(site, do="join") and site.box.met == []


@pytest.mark.parametrize("near, allows, host, said", [
    ([], True, "", "с включённой отладкой в этой сети не слышно"), (["127.0.0.1"], False, "", "не впустила"),
    (["127.0.0.1"], True, "8.8.8.8", "Адрес — это четыре числа"), (["127.0.0.1"], True, "телек", "Адрес — это четыре")])
def test_a_failure_is_explained(site, near, allows, host, said):
    site.near[:], site.box.allows = near, allows
    site.auth.grant()
    _open(site, do="join", host=host)
    assert said in _over(site) and not site.known.known() and site.joined == []


def test_it_can_be_forgotten(site):
    site.auth.grant()
    _open(site, do="join", host="127.0.0.1")
    _over(site)
    page = _open(site, do="forget")
    assert "Забыл приставку." in page and "Подключить" in page and not site.known.known()
