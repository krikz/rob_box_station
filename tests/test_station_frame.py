"""Рамка «Игортрет» со стороны колонки: что ей шлём, когда считаем показанным и кому из домашних экранов это адресовано.

Рамка здесь — по её HTTP-API (GOODWORKRINKZ/igortret, README 96e8372): ``POST /api/display`` отвечает номером команды,
а дошла ли она до панелей, говорит только следующий ``GET /api/display``."""

import base64
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_frame as sf  # noqa: E402
from station_lamp import LampError  # noqa: E402
from station_lamp_ask import Order  # noqa: E402

HOME, OWN = "10.1.1.77", "10.1.1.13"


class _Wall:
    """Рамка в сети: ``late`` — сколько опросов команда ещё не дошла до экрана; ``never`` — так и не дойдёт."""

    def __init__(self, host: str = HOME, product: str = "igortret") -> None:
        self.host, self.product = host, product
        self.revision, self.presented, self.showing, self.on_screen = 7, 7, "face", True
        self.late, self.never, self.taken_by, self.refuse, self.lost_answer = 0, False, None, None, False
        self.posted: list = []
        self.polls = 0

    def status(self) -> dict:
        about = {"product": self.product, "canvasWidth": 64, "canvasHeight": 64, "hardwareType": "esp32-hub75-64x64"}
        return {**about, "guest": self.screen()} if self.product == "igortret" else {**about, "activeEffect": "fire"}

    def screen(self) -> dict:
        return {"revision": self.revision, "presented": self.presented, "showing": self.showing,
                "onScreen": self.on_screen}

    def __call__(self, method, url, body, headers, timeout) -> tuple:
        if not url.startswith(f"http://{self.host}/"):
            raise OSError("no route to host")
        path = url[len(f"http://{self.host}"):]
        if path == "/api/status":
            return 200, json.dumps(self.status()).encode()
        if path == "/api/display" and method == "GET":
            self.polls += 1
            if self.taken_by and self.polls == 1:
                self.revision, self.presented, self.showing = self.revision + 1, self.revision + 1, self.taken_by
            elif not self.never and self.polls > self.late:
                self.presented = self.revision
            return 200, json.dumps(self.screen()).encode()
        if path == "/api/display" and method == "POST":
            assert headers["Content-Type"] == "application/json" and len(body) <= sf.BODY_MAX
            request = json.loads(body)
            self.posted.append(request)
            if self.refuse:
                return self.refuse, json.dumps({"error": "picture: up to 32x32 here"}).encode()
            self.revision += 1
            self.showing = "picture" if "picture" in request else "text" if "text" in request else "face"
            if self.lost_answer:
                raise TimeoutError("timed out")
            return 200, json.dumps(self.screen()).encode()
        raise AssertionError(f"рамке не шлют {method} {path}")


def _frame(tmp_path, wall=None, named="", host=HOME, figures=True) -> tuple:
    wall = wall or _Wall()
    if host:
        (tmp_path / "frame.json").write_text(json.dumps({"host": host}), encoding="utf-8")
    if figures:
        (tmp_path / "assets" / "lamp").mkdir(parents=True)
        (tmp_path / "assets" / "lamp" / "figures.txt").write_bytes(
            (ROOT / "assets" / "lamp" / "figures.txt").read_bytes())
    asked_names: list = []

    def resolve(own_ip, name):
        asked_names.append((own_ip, name))
        return named

    log: list = []
    frame = sf.Frame(tmp_path, log.append, lambda: OWN, transport=wall, resolve=resolve, pause=lambda _s: None)
    return frame, wall, asked_names, log


# ------------------------------------------------------------------ кому это


@pytest.mark.parametrize("text, order", [
    ("нарисуй на рамке кота", Order("draw", "кота")),
    ("нарисуй на нашей рамке дракона", Order("draw", "дракона")),
    ("напиши на Игортрете Привет", Order("text", "Привет")),
    ("напиши на экране рамки «Ужин готов!»", Order("text", "Ужин готов!")),
    ("напиши на рамке «Разбуди меня в 7»", Order("text", "Разбуди меня в 7")),
    ("выведи на рамку слова \"моё имя Гром\"", Order("text", "моё имя Гром")),
    ("верни лицо на рамку", Order("face")),
    ("покажи лицо на рамке", Order("face")),
])
def test_a_request_that_names_the_frame_is_for_the_frame(text, order):
    assert sf.addressed(text) and sf.asked(text) == order


@pytest.mark.parametrize("text", [
    "нарисуй на лампе кота", "нарисуй кота", "напиши на рамке и на лампе привет", "включи на телевизоре мультики",
    "напиши «на рамке» на лампе", "купи рамку для фотографии", "рамка, покажи лицо"])
def test_other_screens_and_words_about_a_frame_are_not_for_it(text):
    assert not sf.addressed(text) and sf.asked(text) is None


def test_named_frame_without_a_clear_request_is_for_the_model_not_for_the_lamp():
    """«Нарисуй на рамке» без героя — уточнит модель; лампа такую просьбу не берёт (это проверяет хост)."""
    assert sf.addressed("нарисуй на рамке") and sf.asked("нарисуй на рамке") is None


# ------------------------------------------------------------------ показано ли


def test_words_are_shown_only_when_the_screen_confirms_them(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    wall.late = 2
    answer = frame.do(Order("text", "Ужин готов!"))
    assert answer.status == "done" and answer.say in sf._DONE["text"]
    assert wall.posted == [{"text": "Ужин готов!", "seconds": sf.SHOW_S}] and wall.polls == 3


def test_accepted_but_never_presented_is_not_called_shown(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    wall.never = True
    answer = frame.do(Order("text", "Привет"))
    assert answer.status == "unconfirmed" and wall.polls == len(sf.POLL_S) and len(wall.posted) == 1


def test_a_picture_chosen_by_someone_meanwhile_stays(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    wall.taken_by = "picture"
    answer = frame.do(Order("text", "Привет"))
    assert answer.status == "replaced" and len(wall.posted) == 1 and wall.polls == 1


def test_a_lost_answer_is_not_sent_again(tmp_path):
    """Рамка могла команду и принять: второй раз её не шлём, а честно говорим, что не знаем."""
    frame, wall, _, _ = _frame(tmp_path)
    wall.lost_answer = True
    assert frame.do(Order("face")).status == "unconfirmed" and wall.posted == [{"face": True}]


def test_refused_is_said_as_refused(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    wall.refuse = 400
    assert frame.do(Order("text", "Привет")).status == "rejected" and wall.polls == 0


@pytest.mark.parametrize("words", ["", "😀 улыбка", "ы" * (sf.TEXT_MAX + 1)])
def test_words_the_frame_cannot_write_are_not_sent(tmp_path, words):
    frame, wall, _, _ = _frame(tmp_path)
    assert frame.do(Order("text", words)).status == "invalid" and wall.posted == []


def test_a_figure_goes_as_a_small_rgb_picture(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    answer = frame.do(Order("draw", "кота"))
    sent = wall.posted[0]["picture"]
    assert answer.status == "done" and answer.say in [line.format("кошка") for line in sf._DONE["draw"]]
    assert 0 < sent["width"] <= sf.SIDE and 0 < sent["height"] <= sf.SIDE
    assert len(base64.b64decode(sent["rgb"])) == 3 * sent["width"] * sent["height"]
    assert wall.posted[0]["seconds"] == sf.SHOW_S and wall.showing == "picture"


def test_unknown_hero_sends_nothing(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    assert frame.do(Order("draw", "квазиморфус")).status == "not_found" and wall.posted == []


# ------------------------------------------------------------------ где она


def test_old_address_that_now_answers_as_a_lamp_is_not_used(tmp_path):
    frame, wall, names, _ = _frame(tmp_path, wall=_Wall(product="mylamp"))
    assert frame.do(Order("face")).status == "offline" and wall.posted == []
    assert names == [(OWN, sf.NAME)]


def test_frame_found_by_name_is_remembered(tmp_path):
    frame, wall, names, _ = _frame(tmp_path, wall=_Wall(host="10.1.1.90"), named="10.1.1.90", host="")
    assert not frame.known()
    assert frame.do(Order("face")).status == "done" and frame.known()
    assert json.loads((tmp_path / "frame.json").read_text(encoding="utf-8")) == {"host": "10.1.1.90"}
    assert names == [(OWN, sf.NAME)]


def test_without_an_address_or_a_name_nothing_is_searched(tmp_path):
    frame, wall, names, _ = _frame(tmp_path, host="", named="")
    assert frame.do(Order("text", "Привет")).status == "offline" and wall.posted == []
    assert names == [(OWN, sf.NAME)]


# ------------------------------------------------------------------ тул модели


def test_tool_answers_with_what_really_happened(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    wall.never = True
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    sf.install_tool(stand, frame)
    done, result = stand.tools._t_frame({"do": "text", "what": "Привет"})
    assert not done and result["status"] == "unconfirmed" and result["say"] in sf._UNSEEN
    assert stand.tools._t_frame({"do": "wear", "what": "hat"})[0] is False


def test_slow_frame_does_not_hold_the_speaker(tmp_path, monkeypatch):
    frame, _, _, _ = _frame(tmp_path)
    monkeypatch.setattr(sf, "PATIENCE_S", 0.01)
    told: list = []
    frame.tell = told.append
    frame.do = lambda order: (__import__("time").sleep(0.2), sf.Answer("done", "Надпись на рамке."))[1]
    assert frame.answer(Order("text", "Привет")).status == "pending"
    frame._hand.shutdown(wait=True)
    assert told == ["Надпись на рамке."]


def test_tool_row_offers_only_what_the_frame_can():
    name, _, parameters, kind, say = sf.tool_row()
    assert (name, kind, say) == ("frame", "action.local", "say")
    assert parameters["properties"]["do"]["enum"] == ["text", "draw", "face"]


def test_status_of_the_frame_never_raises_out_of_do(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)

    def broken(*_args):
        raise LampError("offline", "сеть")

    frame._transport = broken
    assert frame.do(Order("face")).status == "offline" and wall.posted == []
