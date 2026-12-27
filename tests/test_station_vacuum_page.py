"""Страница «Пылесос»: войти в Xiaomi по ссылке или вписать ключ — и он подключён. Облако и пылесос здесь понарошку."""

import asyncio
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_setup as ss  # noqa: E402
from station_miio import Device, find  # noqa: E402
from station_vacuum import Vacuum  # noqa: E402
from station_vacuum_page import VacuumPage  # noqa: E402
from station_xiaomi import Found, Ticket, XiaomiError  # noqa: E402
from vacuum_kit import MODEL, TOKEN, Robot  # noqa: E402

TICKET = Ticket("https://account.xiaomi.com/login?ticket=1&dc=eu", "https://account.xiaomi.com/qr?ticket=1",
                "https://lp", 300)


class _Account:
    """Аккаунт Xiaomi: войдут, когда тест разрешит. ``found`` — что в нём найдётся."""

    found: list = []
    trouble: "Exception | None" = None

    def __init__(self) -> None:
        self.inside = threading.Event()
        _Account.last = self

    def invite(self) -> Ticket:
        if isinstance(self.trouble, OSError):
            raise self.trouble
        return TICKET

    def wait(self, ticket: Ticket, wanted) -> None:
        self.wanted = wanted
        assert ticket == TICKET and self.inside.wait(10)
        if self.trouble:
            raise self.trouble

    def vacuums(self) -> tuple:
        return self.found, 5


@pytest.fixture
def site(tmp_path, monkeypatch):
    """Страница настроек колонки, в одной сети с которой живёт пылесос."""
    robot, lines, joined = Robot(), [], []
    vacuum = Vacuum(tmp_path, lines.append, lambda: "127.0.0.1", search=lambda ip: find(ip, 0.3, robot.port),
                    device=lambda host, token, device=0: Device(host, token, device, port=robot.port, wait=0.2))
    monkeypatch.setattr(_Account, "found", [Found("Дрим <1C>", MODEL, TOKEN, robot.device, "127.0.0.1")])
    monkeypatch.setattr(_Account, "trouble", None)
    monkeypatch.setattr(ss, "wpa", lambda *_args: asyncio.sleep(0, ""))
    page = VacuumPage(vacuum, lines.append, lambda: joined.append(vacuum.known()), account=_Account)
    server = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, lines.append,
                               vacuum=page)
    server.robot, server.lines, server.joined, server.known = robot, lines, joined, vacuum
    yield server
    robot.close()


def _open(site, **form) -> str:
    """Открыть страницу или нажать на ней кнопку."""
    method, body = ("POST", urllib.parse.urlencode(form).encode()) if form else ("GET", b"")
    status, page = asyncio.run(site._handle(method, "/vacuum", body, {}))
    assert status == "200 OK"
    return page


def _signed_in(site) -> str:
    """Человек вошёл; страница, на которой это видно."""
    _Account.last.inside.set()
    for _ in range(100):
        page = _open(site)
        if "Жду, пока войдёшь" not in page:
            return page
        time.sleep(0.05)
    raise AssertionError("страница всё ещё ждёт")


def test_the_way_to_it_is_on_the_main_page(site):
    page = asyncio.run(site._handle("GET", "/", b""))[1]
    assert '<a href="/vacuum">Пылесос</a>' in page
    without = ss.SettingsServer(site.settings_path, site.env_path, ss.Auth(), lambda *a: None, print)
    assert "/vacuum" not in asyncio.run(without._handle("GET", "/", b""))[1]
    assert asyncio.run(without._handle("GET", "/vacuum", b""))[0].startswith("404")


def test_signing_in_is_enough(site):
    """Нажал кнопку, вошёл по ссылке — ключ колонка забрала сама и сразу проверила связь."""
    site.auth.grant()
    page = _open(site, do="join")
    assert 'href="https://account.xiaomi.com/login?ticket=1&amp;dc=eu"' in page and "qr?ticket=1" in page
    assert f'content="{ss.AGAIN_S};url=/vacuum"' in page and not site.known.known()  # страница сама заглянет снова

    page = _signed_in(site)
    assert "Готово, «Дрим &lt;1C&gt;» подключён. Пылесос на базе, заряжен полностью." in page and "refresh" not in page
    assert site.known.known() and site.joined == [True]
    assert TOKEN not in page + _open(site) + " ".join(site.lines)


def test_nothing_happens_without_the_button_on_the_speaker(site):
    for form in ({"do": "join"}, {"token": TOKEN}):
        assert "Нажми любую кнопку на колонке" in _open(site, **form)
    assert not site.known.known()
    site.auth.grant()
    _open(site, token=TOKEN)
    site.auth.pressed = 0.0
    assert "Нажми любую кнопку на колонке" in _open(site, do="forget") and site.known.known()


def test_key_finds_its_vacuum(site):
    """Ключ часто копируют с пробелами и большими буквами."""
    site.auth.grant()
    assert "Готово, «Пылесос» подключён." in _open(site, token=f" {TOKEN.upper()} ") and site.joined == [True]
    assert f"{MODEL}, 127.0.0.1" in _open(site)


@pytest.mark.parametrize("token, deaf, said", [
    ("abc", 0, "Ключ — это 32 знака"), ("ff" * 16, 0, "такой ключ не приняло"),
    (TOKEN, 99, "Устройств Xiaomi в этой сети не слышно")])
def test_bad_key_is_explained(site, token, deaf, said):
    site.auth.grant()
    site.robot.deaf = deaf
    assert said in _open(site, token=token) and not site.known.known() and site.joined == []


@pytest.mark.parametrize("found, said", [
    ([], "пылесоса в аккаунте нет, всего устройств: 5"),
    ([Found("Робот", "roborock.vacuum.s5", TOKEN, 1, "")],
     "Нашёлся «Робот», но модель roborock.vacuum.s5 я ещё не умею")])
def test_unfit_vacuum_is_explained(site, monkeypatch, found, said):
    monkeypatch.setattr(_Account, "found", found)
    site.auth.grant()
    _open(site, do="join")
    assert said in _signed_in(site) and not site.known.known() and site.joined == []
    assert not found or "🧹 нашёлся «Робот», но модель roborock.vacuum.s5 я ещё не умею" in site.lines


@pytest.mark.parametrize("model", ["dreame.vacuum.mb1808", "dreame.vacuum.ma1808", "dreame.vacuum.md1808"])
def test_the_same_vacuum_sold_abroad_is_known_too(site, monkeypatch, model):
    """28.12: у Шифу STYTJ01ZHM с наклейкой SKV4093GL — в аккаунте он ``mb1808``, и колонка его не признала.
    Свойства и действия, которыми она пользуется, у этих моделей одни (miot-spec.org)."""
    monkeypatch.setattr(_Account, "found", [_Account.found[0]._replace(model=model)])
    site.auth.grant()
    _open(site, do="join")
    assert "Готово" in _signed_in(site) and site.known.known() and site.joined == [True]


def test_known_model_is_chosen_among_several(site, monkeypatch):
    monkeypatch.setattr(_Account, "found", [Found("Старый", "roborock.vacuum.s5", TOKEN, 1, ""), *_Account.found])
    site.auth.grant()
    _open(site, do="join")
    assert "Готово, «Дрим" in _signed_in(site)


@pytest.mark.parametrize("trouble, said", [
    (XiaomiError("вход не подтвердили"), "Войти не вышло"), (OSError("нет сети"), "Xiaomi не отвечает")])
def test_failed_sign_in_is_explained(site, monkeypatch, trouble, said):
    monkeypatch.setattr(_Account, "trouble", trouble)
    site.auth.grant()
    _open(site, do="join")
    assert said in _signed_in(site) and not site.known.known()


def test_second_press_starts_over(site):
    """Нажали «Подключить» ещё раз: прежнего входа больше не ждём, и его итог новому не мешает."""
    site.auth.grant()
    _open(site, do="join")
    first = _Account.last
    _open(site, do="join")
    assert first is not _Account.last and not first.wanted() and _Account.last.wanted()
    first.trouble = XiaomiError("старый")
    first.inside.set()
    assert "Готово" in _signed_in(site)


def test_forgotten_vacuum_can_be_joined_again(site):
    site.auth.grant()
    _open(site, token=TOKEN)
    page = _open(site, do="forget")
    assert "Забыл его вместе с ключом." in page and "Подключить" in page and not site.known.known()


def test_foreign_page_cannot_press_the_buttons(site):
    site.auth.grant()
    status, _page = asyncio.run(
        site._handle("POST", "/vacuum", b"do=join", {"origin": "http://evil", "host": "10.1.1.13"}))
    assert status.startswith("403")
