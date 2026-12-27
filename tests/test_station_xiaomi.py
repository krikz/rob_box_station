"""Ключ из аккаунта Xiaomi: вход по ссылке и список устройств. Облако здесь — из слов, подпись — по чужому образцу."""

import base64
import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_xiaomi import SERVERS, Account, Found, Ticket, XiaomiError, rc4, sealed, signed_key  # noqa: E402

SECRET, NONCE = base64.b64encode(bytes(range(16))).decode(), base64.b64encode(bytes(range(12))).decode()
#: Тот же вопрос, спрятанный чужой программой: Xiaomi-cloud-tokens-extractor, 27.12.2026.
THEIRS = {"data": "Gjc/3IuLDyyLVPHC", "rc4_hash__": "DFwr1uD5G2qcS9z7hlSTB4AqOsYUoz+NWoxyQA==",
          "signature": "e1On+IK8ugAl5Pfk2CvAfZOOb+c=", "ssecurity": SECRET, "_nonce": NONCE}
VACUUM = {"name": "Пылесос", "model": "dreame.vacuum.mc1808", "token": "ab" * 16, "did": "439041101",
          "localip": "192.168.1.20"}
SENSOR = {"name": "Датчик", "model": "lumi.sensor", "token": "cd" * 16, "did": "blt.3.abc"}
BULB = {"name": "Лампочка", "model": "yeelink.light", "token": "ef" * 16, "did": "77"}


class _Cloud:
    """Xiaomi понарошку. ``homes`` — сервер → дом → устройства, ``polls`` — чем кончается каждое ожидание входа."""

    def __init__(self, homes: dict, polls=()) -> None:
        self.homes, self.polls, self.asked, self.down = homes, list(polls), [], set()
        self.maps: dict = {}  # имя файла → карта
        self.login = {"loginUrl": "https://account.example/login", "qr": "https://account.example/qr.png",
                      "lp": "https://lp.example/wait", "timeout": 300}

    def cookie(self, name: str) -> str:
        return {"serviceToken": "пропуск"}[name]

    def __call__(self, url: str, body=None, headers=None, wait: float = 20) -> str:
        where = urllib.parse.urlsplit(url)
        if where.path == "/longPolling/loginUrl":
            return "&&&START&&&" + json.dumps(self.login)
        if url == self.login["lp"]:
            step = self.polls.pop(0)
            if isinstance(step, Exception):
                raise step
            return "&&&START&&&" + json.dumps(step)
        if url == "https://sts.example/ok":
            return "ok"
        if where.netloc == "files.example":
            return self.maps[where.path[1:]]
        return self._api(where, headers)

    def _api(self, where, headers: dict) -> str:
        server = "cn" if where.netloc == "api.io.mi.com" else where.netloc.split(".")[0]
        fields = dict(urllib.parse.parse_qsl(where.query))
        key = base64.b64decode(signed_key(SECRET, fields["_nonce"]))
        question = json.loads(rc4(key, base64.b64decode(fields["data"])))
        self.asked.append((server, where.path, question))
        assert "serviceToken=пропуск" in headers["Cookie"] and "userId=42" in headers["Cookie"]
        if server in self.down:
            raise urllib.error.URLError("не отвечает")
        return base64.b64encode(rc4(key, json.dumps({"code": 0, "result": self._said(server, where.path, question)}
                                                    ).encode())).decode()

    def _said(self, server: str, path: str, question: dict) -> dict:
        homes = self.homes.get(server, {})
        if path.endswith("/gethome"):
            return {"homelist": [{"id": home} for home in homes if not home.startswith("9")]}
        if path.endswith("/get_device_cnt"):  # дом, которым делятся: чужой хозяин
            return {"share": {"share_family": [{"home_id": home, "home_owner": 7} for home in homes if home[0] == "9"]}}
        if path.endswith("/get_interim_file_url"):
            name = question["obj_name"]
            return {"url": f"https://files.example/{name}"} if name in self.maps else {}
        assert question["home_owner"] == (7 if str(question["home_id"])[0] == "9" else 42)
        return {"device_info": homes[str(question["home_id"])] or None}


INSIDE = {"userId": 42, "ssecurity": SECRET, "location": "https://sts.example/ok", "cUserId": "c", "passToken": "p"}


def _account(cloud: _Cloud) -> Account:
    """Вошедший аккаунт."""
    cloud.polls = [INSIDE]
    account = Account(cloud, pause=lambda _seconds: None)
    account.wait(account.invite())
    return account


def test_question_is_sealed_as_the_other_program_does():
    assert sealed("/v2/homeroom/gethome", '{"fg": true}', SECRET, NONCE) == THEIRS


def test_invitation_leads_to_the_page_of_xiaomi():
    assert Account(_Cloud({})).invite() == Ticket(
        "https://account.example/login", "https://account.example/qr.png", "https://lp.example/wait", 300.0)


def test_it_waits_until_the_person_signs_in():
    """Пока не вошли, облако молчит до обрыва; моргнула сеть — тоже не повод сдаваться. Но и не стучимся без пауз."""
    pauses = []
    cloud = _Cloud({"ru": {"1": [VACUUM]}}, [TimeoutError(), urllib.error.URLError("сеть"), INSIDE])
    account = Account(cloud, pause=pauses.append)
    account.wait(account.invite())
    assert pauses == [1.0, 1.0] and account.vacuums()[0][0].token == "ab" * 16


@pytest.mark.parametrize("polls", [
    [{"code": 1, "desc": "нет"}], [urllib.error.HTTPError("u", 403, "нет", {}, None)], [TimeoutError()] * 40])
def test_refused_or_forgotten_sign_in_ends(polls):
    clock = iter(range(0, 40000, 10))
    account = Account(_Cloud({}, polls), clock=lambda: next(clock), pause=lambda _seconds: None)
    with pytest.raises(XiaomiError):
        account.wait(account.invite())


def test_nobody_waits_for_an_abandoned_sign_in():
    cloud = _Cloud({}, [INSIDE])
    account = Account(cloud, pause=lambda _seconds: None)
    with pytest.raises(XiaomiError):
        account.wait(account.invite(), wanted=lambda: False)
    assert cloud.polls == [INSIDE]


def test_vacuum_is_found_among_the_devices_of_all_homes():
    """Дома бывают свои и те, которыми поделились; у датчиков по Bluetooth номер не тот, и они не нужны."""
    cloud = _Cloud({"ru": {"1": [SENSOR, BULB], "9": [VACUUM]}})
    found, seen = _account(cloud).vacuums()
    assert found == [Found("Пылесос", "dreame.vacuum.mc1808", "ab" * 16, 439041101, "192.168.1.20")] and seen == 2
    assert {server for server, *_ in cloud.asked} == {"ru"}  # нашёлся — остальные серверы не спрашиваем


def test_other_servers_are_asked_until_it_is_found():
    cloud = _Cloud({"de": {"1": []}, "cn": {"1": [VACUUM]}, "ru": {"1": [BULB]}})
    cloud.down = {"de"}
    account = _account(cloud)
    found, seen = account.vacuums()
    assert len(found) == 1 and seen == 2 and account.models == ["yeelink.light", "dreame.vacuum.mc1808"]
    assert _account(_Cloud({"ru": {"1": [BULB]}})).vacuums() == ([], 1)


def test_silent_cloud_is_not_an_empty_home():
    """«Пылесоса в аккаунте нет» — неправда, если облако просто не ответило."""
    cloud = _Cloud({"ru": {"1": [VACUUM]}})
    account, cloud.down = _account(cloud), set(SERVERS)
    with pytest.raises(XiaomiError):
        account.vacuums()


@pytest.mark.parametrize("home, owner", [("1", 42), ("9", 7)])
def test_the_plan_lies_with_the_owner_of_the_home(home, owner):
    """Пылесосом поделились — карта всё равно у хозяина дома."""
    cloud = _Cloud({"ru": {home: [VACUUM]}})
    cloud.maps[f"{owner}/439041101/0"] = " eJzT0yMAAGTvBe8= \n"
    account = _account(cloud)
    with pytest.raises(XiaomiError):
        account.plan(439041101)  # устройств ещё не спрашивали
    account.vacuums()
    assert account.plan(439041101) == b"eJzT0yMAAGTvBe8="
    cloud.maps.clear()
    with pytest.raises(XiaomiError):
        account.plan(439041101)
