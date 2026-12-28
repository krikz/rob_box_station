"""Страница «Пылесос»: войти в Xiaomi по ссылке или вписать ключ — и он подключён. Облако и пылесос здесь понарошку."""

import asyncio
import os
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_setup as ss  # noqa: E402
import station_vacuum_page  # noqa: E402
from station_miio import Device, find  # noqa: E402
from station_vacuum import Vacuum  # noqa: E402
from station_vacuum_page import VacuumPage  # noqa: E402
from station_xiaomi import Found, Ticket, XiaomiError  # noqa: E402
from vacuum_kit import CHARGE, MODEL, STATE, TOKEN, Robot, map_file  # noqa: E402

TICKET = Ticket("https://account.xiaomi.com/login?ticket=1&dc=eu", "https://account.xiaomi.com/qr?ticket=1",
                "https://lp", 300)
#: Кухня (1) и коридор (2); клетка — полметра, левый нижний угол — (-1000, -500).
HOME = """
    #########
    #1111#22#
    #1111022#
    #########"""


class _Account:
    """Аккаунт Xiaomi: войдут, когда тест разрешит. ``found`` — что в нём найдётся, ``plans`` — карты по очереди:
    последняя так и лежит."""

    found: list = []
    trouble: "Exception | None" = None
    plans: list = []
    models = ["yeelink.light", MODEL]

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

    def plan(self, device: int) -> bytes:
        assert device == self.found[-1].device
        plan = self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]
        if isinstance(plan, Exception):
            raise plan
        return plan


@pytest.fixture
def site(tmp_path, monkeypatch):
    """Страница настроек колонки, в одной сети с которой живёт пылесос."""
    robot, lines, joined = Robot(), [], []
    vacuum = Vacuum(tmp_path, lines.append, lambda: "127.0.0.1", search=lambda ip: find(ip, 0.3, robot.port),
                    device=lambda host, token, device=0: Device(host, token, device, port=robot.port, wait=0.2))
    monkeypatch.setattr(_Account, "found", [Found("Дрим <1C>", MODEL, TOKEN, robot.device, "127.0.0.1")])
    monkeypatch.setattr(_Account, "trouble", None)
    monkeypatch.setattr(_Account, "plans", [map_file(HOME, names={2: "Коридор"})])
    monkeypatch.setattr(ss, "wpa", lambda *_args: asyncio.sleep(0, ""))
    page = VacuumPage(vacuum, lines.append, lambda: joined.append(vacuum.known()), account=_Account,
                      pause=lambda _seconds: None, kept=tmp_path / "map.raw")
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
    return _over(site)


def _over(site) -> str:
    """Страница, которая ничего уже не ждёт."""
    for _ in range(100):
        page = _open(site)
        if "Жду, пока войдёшь" not in page and "Беру план" not in page:
            return page
        time.sleep(0.05)
    raise AssertionError("страница всё ещё ждёт")


def test_the_way_to_it_is_on_the_main_page(site):
    assert ["/vacuum", "Пылесос"] in site._links()
    without = ss.SettingsServer(site.settings_path, site.env_path, ss.Auth(), lambda *a: None, print)
    assert "/vacuum" not in str(without._links())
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
    assert f"🧹 в аккаунте Xiaomi: yeelink.light, {MODEL}" in site.lines  # одни модели: журнал уходит с жалобой наружу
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
    assert "Забыл его вместе с ключом и планом." in page and "Подключить" in page and not site.known.known()
    assert not site.known.places.floor


def test_foreign_page_cannot_press_the_buttons(site):
    site.auth.grant()
    status, _page = asyncio.run(
        site._handle("POST", "/vacuum", b"do=join", {"origin": "http://evil", "host": "10.1.1.13"}))
    assert status.startswith("403")


# ------------------------------------------------------------------ план и места на нём


@pytest.fixture
def home(site):
    """Пылесос подключён, план на месте, пылесос стоит на базе."""
    site.auth.grant()
    _open(site, do="join")
    assert "Готово" in _signed_in(site)
    site.robot.done.clear()
    site.robot.given.clear()
    site.auth.pressed = 0.0
    return site


def _point(site, x: int, y: int) -> str:
    """Ткнуть в точку плана, мм: страница шлёт доли его ширины и высоты."""
    floor = site.known.places.floor
    across = (x - floor.left) / (floor.width * floor.cell)
    return _open(site, do="point", across=across, down=1 - (y - floor.bottom) / (floor.height * floor.cell))


def test_joining_brings_the_plan_too(home):
    page = _open(home)
    assert "data:image/png;base64," in page and ">база</span>" in page
    assert ">комната 1</span>" in page and ">Коридор</span>" in page  # второй имя дали в приложении
    assert home.known.places.told() == "Коридор"


def test_a_room_is_named_and_cleaned(home):
    """Ни имя, ни уборка кнопки на колонке не требуют: то же просят и вслух."""
    page = _point(home, 250, 200)
    assert "вся комната: номер 1" in page and 'class="aim"' in page
    page = _open(home, do="name", whole="1", side="1500", name="кухня")
    assert "Запомнил: кухня." in page and ">кухня</span>" in page and 'class="aim"' not in page
    assert "Поехал убирать: кухня." in _open(home, do="clean", place="кухня")
    assert home.robot.given == [{1: 18, 21: '{"selects":[[1,1,1,1,1]]}'}]


def test_only_a_spot_of_the_room_is_cleaned(home):
    _point(home, 250, 200)
    page = _open(home, do="clean", whole="", side="1000", name="")
    assert "Поехал убирать: точка на плане." in page
    (given,) = home.robot.given
    x1, y1, x2, y2 = (int(number) for number in given[21].partition("[[")[2].split(",")[:4])
    assert given[1] == 19 and (x2 - x1, y2 - y1) == (1000, 1000) and x1 < 250 < x2 and y1 < 200 < y2


def test_it_is_sent_to_the_point(home):
    _point(home, 2700, 200)
    assert "Поехал: точка на плане." in _open(home, do="goto", whole="1", side="1500", name="")
    assert home.robot.given[0][1] == 19  # и в комнату подъезжают крошечным квадратом, а не уборкой всей комнаты


def test_the_page_says_why_it_did_not_go(home):
    assert "Сначала нажми место на плане." in _open(home, do="goto")
    assert "Не запомнил: имя" in (_point(home, 250, 200) and _open(home, do="name", name="на"))
    home.robot.props.update({CHARGE: 7})
    assert "зарядки 7 процентов" in _open(home, do="clean", place="Коридор") and home.robot.done == []
    home.robot.props.update({CHARGE: 90, STATE: 1})
    assert "сейчас убирает" in _open(home, do="goto", place="Коридор") and home.robot.done == []


def test_a_place_is_forgotten(home):
    assert "Забыть</button></form>" in _open(home)
    assert "<b>Коридор</b>" not in _open(home, do="drop", place="Коридор") and not home.known.places.rows


@pytest.mark.parametrize("across, down", [("", ""), ("x", "0.5"), ("2", "0.5"), ("nan", "0.1")])
def test_a_click_past_the_plan_is_nothing(home, across, down):
    assert 'class="aim"' not in _open(home, do="point", across=across, down=down)


def test_a_new_plan_needs_the_button_and_no_second_sign_in(home, monkeypatch):
    """Вошли один раз — план обновляется, пока колонка не перезапустилась. Карта в облаке появляется не сразу."""
    assert "Нажми любую кнопку на колонке" in _open(home, do="plan")
    monkeypatch.setattr(_Account, "plans", [XiaomiError("карты в облаке нет"), map_file(HOME.replace("2", "3"))])
    home.auth.grant()
    _open(home, do="plan")
    assert "План на месте." in _over(home) and sorted(home.known.places.floor.rooms()) == [1, 3]
    assert home.robot.done == ["chart"]


def test_a_strange_plan_waits_for_the_update(home, monkeypatch, tmp_path):
    """Карта незнакомого вида: колонка её хранит и после обновления разбирает сама — входить второй раз не нужно."""
    kept, known, plan = tmp_path / "map.raw", station_vacuum_page.read, map_file(HOME)
    home.known.places.forget()
    monkeypatch.setattr(_Account, "plans", [plan])
    monkeypatch.setattr(station_vacuum_page, "read", lambda _raw: (_ for _ in ()).throw(ValueError("карта вида 12")))
    home.auth.grant()
    _open(home, do="plan")
    assert "карту я сохранил" in _over(home) and kept.read_bytes() == plan
    assert os.name == "nt" or kept.stat().st_mode & 0o777 == 0o600

    def restarted() -> None:
        VacuumPage(home.known, home.lines.append, kept=kept)

    restarted()
    assert kept.exists() and not home.known.places.floor  # обновление о другом
    monkeypatch.setattr(station_vacuum_page, "read", known)
    restarted()
    assert sorted(home.known.places.floor.rooms()) == [1, 2] and not kept.exists()


def test_a_plan_after_the_restart_needs_a_sign_in(home, monkeypatch):
    home.devices["/vacuum"][1]._entered = None  # noqa: SLF001 — колонку перезапустили
    monkeypatch.setattr(_Account, "plans", [XiaomiError("карты в облаке нет")])
    home.auth.grant()
    assert "открыть вход в Xiaomi" in _open(home, do="plan")
    page = _signed_in(home)
    assert "План взять не вышло: карты в облаке нет." in page and "data:image/png" in page  # прежний план на месте
