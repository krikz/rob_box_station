"""Рамка «Игортрет» со стороны колонки: что ей шлём, когда считаем показанным и кому из домашних экранов это адресовано.

Рамка здесь — по её HTTP-API (GOODWORKRINKZ/igortret, README 96e8372): ``POST /api/display`` отвечает номером команды,
а дошла ли она до панелей, говорит только следующий ``GET /api/display``. Лицо — docs/face-tool.md там же."""

import base64
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_face  # noqa: E402
import station_face_ask  # noqa: E402
import station_frame as sf  # noqa: E402
from station_lamp import LampError  # noqa: E402
from station_lamp_ask import Order  # noqa: E402
from station_moves import Staged  # noqa: E402

HOME, OWN = "10.1.1.77", "10.1.1.13"


class _Wall:
    """Рамка в сети: ``late`` — сколько опросов команда ещё не дошла до экрана; ``never`` — так и не дойдёт."""

    def __init__(self, host: str = HOME, product: str = "igortret") -> None:
        self.host, self.product = host, product
        self.revision, self.presented, self.showing, self.on_screen = 7, 7, "face", True
        self.late, self.never, self.taken_by, self.refuse, self.lost_answer = 0, False, None, None, False
        self.lit, self.here, self.playing, self.wear, self.morph, self.mood = True, True, False, [], "mask", "calm"
        self.deaf, self.old = False, False  # ``old`` — прошивка, которая картин 64×64 не берёт
        self.streaming = False
        self.posted: list = []
        self.hung: list = []
        self.played: list = []
        self.polls = 0

    def status(self) -> dict:
        about = {"product": self.product, "canvasWidth": 64, "canvasHeight": 64, "hardwareType": "esp32-hub75-64x64",
                 "power": {"on": self.lit, "offInSeconds": 0}, "streaming": self.streaming}
        return {**about, "guest": self.screen()} if self.product == "igortret" else {**about, "activeEffect": "fire"}

    def screen(self) -> dict:
        return {"revision": self.revision, "presented": self.presented, "showing": self.showing,
                "onScreen": self.on_screen, "here": self.here, "playing": self.playing, "checking": False,
                "wear": self.wear, "morph": self.morph, "mood": self.mood}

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
            self.showing = next((kind for kind in ("picture", "text", "scene") if kind in request), "face")
            if self.lost_answer:
                raise TimeoutError("timed out")
            return 200, json.dumps(self.screen()).encode()
        if path == "/api/display/picture?width=64&height=64&seconds=600" and method == "POST":
            if self.old:
                return 404, b"Not found"
            edge = headers["Content-Type"].removeprefix("multipart/form-data; boundary=").encode()
            head, rgb = body.removesuffix(b"\r\n--" + edge + b"--\r\n").split(b"\r\n\r\n", 1)
            assert head.startswith(b"--" + edge + b"\r\n") and b'name="picture"' in head and len(rgb) == 64 * 64 * 3
            self.hung.append(rgb)
            self.revision, self.showing = self.revision + 1, "picture"
            return 200, json.dumps(self.screen()).encode()
        if path == "/api/face" and method == "POST":
            assert headers["Content-Type"] == "application/json" and len(body) <= 3072
            if self.refuse:
                return self.refuse, json.dumps({"error": "busy"}).encode()
            self.played.append(json.loads(body))
            for name in ("wear", "morph", "mood"):
                if not self.deaf and name in self.played[-1]:
                    setattr(self, name, self.played[-1][name])
            if "acts" in self.played[-1]:
                self.showing, self.playing = "face", True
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


# ------------------------------------------------------------------ картина


class _Artist:
    """Художник без облака. ``meanwhile`` — что случится, пока он пишет; ``able`` — выйдет ли."""

    def __init__(self) -> None:
        self.orders, self.able, self.meanwhile = [], True, lambda: None
        self.heroes = {"утюг": sf.lux.figure_of("hero|утюг|0050ff|AA/AA")}

    def known(self, name: str):
        return self.heroes.get(name)

    def paint(self, what: str):
        self.orders.append(what)
        self.meanwhile()
        rgb = b"".join(bytes([4 * x, 4 * y, 100]) for y in range(64) for x in range(64))
        return sf.Painting("Кот на крыше", rgb) if self.able else None


@pytest.fixture
def gallery(tmp_path, monkeypatch):
    """Рамка, у которой есть художник: картина готова, пока тест ждёт."""
    class AtOnce:
        def __init__(self, target, args=(), daemon=False) -> None:
            self.start = lambda: target(*args)

    frame, wall, _, log = _frame(tmp_path)
    monkeypatch.setattr(sf, "threading", types.SimpleNamespace(Thread=AtOnce, Lock=threading.Lock))
    artist, told = _Artist(), []
    frame._artist, frame.tell = artist, told.append
    return types.SimpleNamespace(frame=frame, wall=wall, artist=artist, told=told, log=log)


def test_anything_can_be_painted(gallery):
    answer = gallery.frame.do(Order("draw", "кота на крыше под луной"))
    assert answer.status == "pending" and answer.say in sf._PAINTING and "минуты" in answer.say
    assert gallery.artist.orders == ["кота на крыше под луной"] and gallery.wall.posted == []
    assert len(gallery.wall.hung) == 1 and gallery.told[0] in [line.format("Кот на крыше") for line in sf._DONE["draw"]]


@pytest.mark.parametrize("what", ["кота", "утюг"])  # из набора лампы и тот, кого художник уже рисовал
def test_figure_keeps_the_place_until_the_picture_is_ready(gallery, what):
    gallery.artist.meanwhile = lambda: gallery.told.append(gallery.wall.showing)
    gallery.frame.do(Order("draw", what))
    assert len(gallery.wall.posted) == 1 and "picture" in gallery.wall.posted[0]
    assert gallery.told[0] == "picture" and len(gallery.wall.hung) == 1


def test_old_firmware_gets_a_smaller_picture(gallery):
    gallery.wall.old = True
    gallery.frame.do(Order("draw", "что-нибудь необычное"))
    sent = gallery.wall.posted[0]["picture"]
    dots = base64.b64decode(sent["rgb"])
    assert (sent["width"], sent["height"], len(dots)) == (32, 32, 3 * 32 * 32)
    assert list(dots[:3]) == [2, 2, 100] and list(dots[-3:]) == [250, 250, 100], "четыре точки — в одну"
    assert len(gallery.told) == 1 and "Кот на крыше" in gallery.told[0]


@pytest.mark.parametrize("later", [Order("text", "Привет"), Order("face"), Order("draw", "собаку")])
def test_later_wish_is_stronger_than_the_picture(gallery, later):
    def changed_mind() -> None:
        gallery.artist.meanwhile = lambda: None
        gallery.frame.do(later)
        gallery.told.append(len(gallery.wall.hung))

    gallery.artist.meanwhile = changed_mind
    gallery.frame.do(Order("draw", "кота на крыше"))
    assert len(gallery.wall.hung) == gallery.told[-1], "первую картину уже не вешаем и о ней не говорим"


def test_picture_does_not_replace_what_was_chosen_by_hand(gallery):
    def by_hand() -> None:
        gallery.wall.revision, gallery.wall.showing = gallery.wall.revision + 1, "text"

    gallery.artist.meanwhile = by_hand
    gallery.frame.do(Order("draw", "кота на крыше"))
    assert gallery.wall.hung == [] and gallery.told == ["На рамке уже выбрали другое. Картину не вешаю."]


def test_picture_that_did_not_come_out(gallery):
    gallery.artist.able = False
    gallery.frame.do(Order("draw", "квазиморфус"))
    assert gallery.wall.hung == [] and gallery.told[0] in sf._FAILED


def test_frame_switched_off_while_it_was_painted(gallery):
    gallery.artist.meanwhile = lambda: setattr(gallery.wall, "host", "10.1.1.99")
    gallery.frame.do(Order("draw", "кота на крыше"))
    assert gallery.wall.hung == [] and gallery.told[0] in sf._LOST


def test_no_frame_no_picture(tmp_path):
    frame, wall, _, _ = _frame(tmp_path, host="", named="")
    frame._artist = _Artist()
    assert frame.do(Order("draw", "кота")).status == "offline" and frame._artist.orders == []


# ------------------------------------------------------------------ танец: просят о движении

BARYNYA = ('{"name": "Барыня", "who": "Дед Мороз", "place": "holiday", "weather": "snow", "act": {"who": "Дед Мороз", '
           '"does": "пляшет барыню", "find": "barynya dance"}}')
STILL = '{"name": "Утюг", "who": "утюг", "does": "stand"}'


class _Show:
    """Отдельная программа с танцем (``station_wall``): рамка видит её кадры, пока программу не остановили."""

    def __init__(self, wall, command, **_) -> None:
        assert command[:3] == ["nice", "-n", "10"] and command[-1].endswith("station_wall.py")
        self.wall, self.sent, self.over = wall, b"", None
        self.stdin = types.SimpleNamespace(write=self._take, close=lambda: None)
        self.stdout = types.SimpleNamespace(readline=lambda: b"ready\n" if "poses" in self.order["act"] else b"")

    def _take(self, order: bytes) -> None:
        self.sent += order
        self.wall.streaming = not self.wall.old

    @property
    def order(self) -> dict:
        return json.loads(self.sent)

    def poll(self):
        return self.over and 0

    def _ended(self, how: str) -> None:
        self.over, self.wall.streaming = how, False

    def terminate(self) -> None:
        self._ended("попрощалась")

    def kill(self) -> None:
        self.over = "молча"


class _Choreographer:
    """Хореограф без облака: набросок, потом чистовик. ``meanwhile`` — что случится между ними."""

    def __init__(self) -> None:
        self.orders, self.able, self.ready, self.fixed, self.meanwhile = [], True, None, True, lambda: None

    def known(self, order: dict, screen: dict):
        assert set(screen) <= {"tall", "rim", "shade"}
        return self.ready

    def stage(self, order: dict, asked: str, screen: dict, draft=None):
        self.orders.append((order["does"], asked))
        if not self.able:
            return None
        first = Staged({**order, "poses": ["набросок"]}, None)
        draft(first)
        self.meanwhile()
        return Staged({**order, "poses": ["чистовик"]}, None) if self.fixed else first


@pytest.fixture
def ballet(gallery):
    """Рамка, у которой есть и художник, и хореограф."""
    gallery.sheets, gallery.shows, gallery.dances = [BARYNYA], [], _Choreographer()
    frame, wall = gallery.frame, gallery.wall
    frame._director, frame._choreographer = lambda question: gallery.sheets.pop(0), gallery.dances
    frame._run = lambda command, **how: (gallery.shows.append(_Show(wall, command, **how)), gallery.shows[-1])[1]
    return gallery


def _acts(ballet) -> list:
    return [show.order["act"]["poses"][0] for show in ballet.shows]


def test_movement_is_danced_and_not_painted(ballet):
    """29.12: на рамке уже можно кино — и «как Дед Мороз пляшет» больше не картина с поднятой ногой."""
    answer = ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert answer.status == "pending" and ballet.artist.orders == [] and ballet.wall.hung == []
    assert ballet.dances.orders == [("пляшет барыню", "как дед мороз пляшет барыню")]
    assert _acts(ballet) == ["набросок", "чистовик"] and [show.over for show in ballet.shows] == ["молча", None]
    order = ballet.shows[-1].order
    assert (order["host"], order["place"], order["weather"]) == (HOME, "holiday", "snow") and order["seconds"] >= 60
    assert len(ballet.told) == 1 and ballet.told[0] in [line.format("Барыня") for line in sf._DONE["draw"]]


def test_dance_we_already_know_or_nothing_to_correct_is_started_once(ballet):
    ballet.dances.ready = Staged({"poses": ["знакомый"]}, None)
    ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert _acts(ballet) == ["знакомый"] and ballet.dances.orders == []
    ballet.dances.ready, ballet.dances.fixed, ballet.sheets = None, False, [BARYNYA]
    ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert _acts(ballet) == ["знакомый", "набросок"] and ballet.shows[1].over is None


@pytest.mark.parametrize("sheets, able", [([STILL], True), (["Не знаю."], True), ([], True), ([BARYNYA], False)])
def test_what_is_not_a_movement_or_did_not_come_out_is_painted(ballet, sheets, able):
    ballet.sheets, ballet.dances.able = sheets, able
    ballet.frame.do(Order("draw", "утюг на луне"))
    assert ballet.shows == [] and ballet.artist.orders == ["утюг на луне"] and len(ballet.wall.hung) == 1
    assert len(ballet.told) == 1 and "Кот на крыше" in ballet.told[0]


def test_frame_that_takes_no_frames_from_the_network_gets_a_picture(ballet):
    ballet.wall.old = True
    ballet.dances.ready = Staged({"poses": ["знакомый"]}, None)
    ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert ballet.shows[0].over == "попрощалась" and ballet.artist.orders and "Кот на крыше" in ballet.told[0]


@pytest.mark.parametrize("later", [Order("face"), Order("text", "Привет"), Order("mood", "happy")])
def test_anything_asked_of_the_frame_ends_the_dance(ballet, later):
    ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    ballet.frame.do(later)
    assert ballet.shows[-1].over == "попрощалась"


@pytest.mark.parametrize("wall, its_own", [
    ((2026, 12, 31, 23, 53, 59), False), ((2026, 12, 31, 23, 54, 0), True), ((2027, 1, 1, 0, 4, 59), True),
    ((2027, 1, 1, 0, 5, 0), False), ((2026, 12, 30, 23, 57, 0), False)])
def test_frame_meets_the_new_year_by_itself(ballet, wall, its_own):
    """Поток кадров сильнее её отсчёта: попросят танец в 23:57 — и полночь на рамке пропадёт."""
    ballet.frame._clock = lambda: time.mktime((*wall, 0, 0, -1))
    answer = ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert (answer.say in sf._ITS_NIGHT) == its_own and bool(ballet.shows) != its_own
    assert ballet.frame.do(Order("text", "С Новым годом")).status == "done", "слова — можно: о них просили сейчас"


@pytest.mark.parametrize("later", [Order("face"), Order("draw", "собаку")])
def test_wish_that_came_during_the_rehearsal_is_stronger(ballet, later):
    def changed_mind() -> None:
        ballet.dances.meanwhile, ballet.sheets = lambda: None, [STILL]
        ballet.frame.do(later)
        ballet.told.append("—")

    ballet.dances.meanwhile = changed_mind
    ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert _acts(ballet) == ["набросок"] and ballet.shows[0].over == "попрощалась" and ballet.told[-1] == "—"


def test_what_was_chosen_on_the_frame_during_the_draft_stays(ballet):
    ballet.dances.meanwhile = lambda: ballet.shows[0]._ended("сама: на рамке выбрали другое")
    ballet.frame.do(Order("draw", "как дед мороз пляшет барыню"))
    assert _acts(ballet) == ["набросок"] and ballet.told == ["На рамке уже выбрали другое. Танцевать не буду."]


def test_figure_is_shown_when_there_is_nobody_to_paint(ballet):
    ballet.frame._artist, ballet.sheets = None, [STILL]
    ballet.frame.do(Order("draw", "кота"))
    assert "picture" in ballet.wall.posted[-1] and "кошка" in ballet.told[0]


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
    done, result = stand.tools._t_frame({"do": "wear", "what": "crown"})
    assert done and result["say"] in [line.format("корону") for line in station_face_ask._ON]
    assert stand.tools._t_frame({"do": "sing", "what": "hat"})[0] is False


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
    assert parameters["properties"]["do"]["enum"] == ["text", "draw", "face", "wear", "morph", "mood", "gesture"]


def test_status_of_the_frame_never_raises_out_of_do(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)

    def broken(*_args):
        raise LampError("offline", "сеть")

    frame._transport = broken
    assert frame.do(Order("face")).status == "offline" and wall.posted == []


# ------------------------------------------------------------------ к радости и к беде


@pytest.mark.parametrize("feeling, theme", [("joy", "victory"), ("trouble", "support")])
def test_card_and_then_the_face_plays(tmp_path, feeling, theme):
    frame, wall, _, log = _frame(tmp_path)
    frame.moment(feeling, True)
    assert [sorted(sent) for sent in wall.posted] == [["scene", "seconds"]]
    assert wall.posted[0]["scene"]["theme"] == theme and type(wall.posted[0]["scene"]["seed"]) is int
    assert wall.played[0]["show"] is True and wall.played[0]["acts"] and "сценка" in log[-1]


@pytest.mark.parametrize("busy", [
    {"showing": "text"}, {"showing": "picture"}, {"playing": True}, {"lit": False}, {"on_screen": False}])
def test_screen_chosen_by_someone_or_switched_off_is_not_taken(tmp_path, busy):
    frame, wall, _, log = _frame(tmp_path)
    vars(wall).update(busy)
    frame.moment("joy", True)
    assert not wall.posted and not wall.played and "занята или погашена" in log[-1]


@pytest.mark.parametrize("here, awake, shown", [(True, False, True), (False, False, False), (False, True, True)])
def test_dark_room_is_not_lit_at_night(tmp_path, here, awake, shown):
    frame, wall, _, _ = _frame(tmp_path)
    wall.here = here
    frame.moment("joy", awake)
    assert bool(wall.posted) is shown


def test_a_picture_chosen_during_the_card_stays(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)

    def somebody_draws(_seconds):
        wall.revision, wall.showing = wall.revision + 1, "picture"

    frame._pause = somebody_draws
    frame.moment("joy", True)
    assert len(wall.posted) == 1 and not wall.played


@pytest.mark.parametrize("feeling", ["joy", "trouble"])
def test_automatic_card_leaves_a_pixel_stream_alone_and_resumes_after_it(tmp_path, feeling):
    frame, wall, _, _ = _frame(tmp_path)
    # Firmware renders DDP first, even though the guest still reports its face as selected.
    wall.streaming = True
    frame.moment(feeling, True)
    assert not wall.posted and not wall.played
    wall.streaming = False
    frame.moment(feeling, True)
    assert [card["scene"]["theme"] for card in wall.posted] == [sf.CARDS[feeling]]
    assert len(wall.played) == 1 and wall.played[0]["acts"]


def test_stream_starting_during_an_automatic_card_keeps_the_screen(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)

    def start_stream(_seconds):
        # Starting a pixel stream does not increment the last display-command revision.
        wall.streaming = True

    frame._pause = start_stream
    frame.moment("joy", True)
    assert len(wall.posted) == 1 and wall.showing == "scene"
    assert not wall.played  # A show=True face command would refuse the sender's stream.


def test_explicit_request_to_replace_a_stream_is_still_allowed(tmp_path):
    frame, wall, _, _ = _frame(tmp_path)
    wall.streaming = True
    answer = frame.do(Order("text", "Привет!"))
    assert wall.posted == [{"text": "Привет!", "seconds": sf.SHOW_S}]
    assert answer.status == "done" and wall.polls > 0


def test_frame_that_is_away_does_not_break_the_talk(tmp_path):
    frame, wall, _, log = _frame(tmp_path, wall=_Wall(host="10.1.1.90"))
    frame.moment("joy", True)
    assert not wall.posted and "рамки нет" in log[-1]


def _follows_the_contract(acts):
    """docs/face-tool.md: шаги, их поля и пределы."""
    moods = {"calm", "happy", "laughing", "listening", "thinking", "surprised", "sad", "grumpy", "winking", "tender",
             "sleepy", "asleep"}
    ranges = {"size": (0.5, 1.6), "over": (0.15, 8), "hold": (0, 10)}
    sets = {"mood": moods, "gesture": {"nod", "shake", "wink", "jump", "peek", "wander"}, "morph": {"mask", "boy"}}
    assert 0 < len(acts) <= 12
    for act in acts:
        assert set(act) <= {"at", "look", "wear", *ranges, *sets} and set(act) - {"over", "hold"}
        assert all(low <= act[name] <= high for name, (low, high) in ranges.items() if name in act)
        assert all(act[name] in known for name, known in sets.items() if name in act)
        assert all(len(act[name]) == 2 and -1 <= min(act[name]) and max(act[name]) <= 1
                   for name in ("at", "look") if name in act)
        worn = act.get("wear", [])
        assert len(set(worn)) == len(worn) <= 3 and set(worn) <= set(station_face.WARDROBE)
        assert not {"hat", "crown"} <= set(worn)


@pytest.mark.parametrize("wear, morph", [([], "mask"), (["hat", "glasses"], "boy"), (["crown", "bowtie"], "mask")])
@pytest.mark.parametrize("feeling", list(station_face.SCENES))
def test_every_scene_is_one_valid_request_and_leaves_the_face_as_it_was(monkeypatch, feeling, wear, morph):
    for number in range(len(station_face.SCENES[feeling])):
        monkeypatch.setattr(station_face.random, "choice", lambda _options, chosen=number: chosen)
        played, acts = station_face.scene(feeling, wear, morph)
        _follows_the_contract(acts)
        assert played == number and len(json.dumps({"show": True, "acts": acts}, ensure_ascii=False).encode()) <= 3072
        for name, was in (("wear", wear), ("morph", morph)):
            changed = [act[name] for act in acts if name in act]
            assert not changed or changed[-1] == was


@pytest.mark.parametrize("feeling", list(station_face.SCENES))
def test_the_same_scene_is_not_played_twice_running(feeling):
    last = -1
    for _ in range(40):
        number, _ = station_face.scene(feeling, [], "mask", last)
        assert number != last
        last = number


@pytest.mark.parametrize("now, on, then", [
    ([], ("crown",), ["crown"]), (["hat", "glasses"], ("crown",), ["crown", "glasses"]),
    (["glasses"], ("hat", "bowtie"), ["hat", "glasses", "bowtie"])])
def test_hat_and_crown_share_one_place(now, on, then):
    assert station_face.dressed(now, on) == then


# ------------------------------------------------------------------ вместе с колонкой


class _Lips:
    def __init__(self) -> None:
        self.sent: list = []

    def sendto(self, words, where) -> None:
        self.sent.append((words.decode(), where))


def _together(tmp_path, awake=True, frame=None, **about) -> tuple:
    frame, wall = frame or _frame(tmp_path, **about)[:2]
    now = [1000.0]
    face = station_face.Together(frame, lambda: awake, clock=lambda: now[0], lips=_Lips())

    def notice(*states) -> None:
        for state in states:
            face.notice(state)
        face._hand.submit(lambda: None).result(5)  # рамке отвечает свой поток — дождаться

    return face, wall, notice, now


@pytest.mark.parametrize("state, mood", [("listen", "listening"), ("think", "thinking"), ("off", "calm"),
                                         ("speak", "calm"), ("muted", "asleep"), ("error", "sad")])
def test_face_feels_what_the_station_does(tmp_path, state, mood):
    face, wall, notice, _ = _together(tmp_path)
    notice(state)
    assert wall.played == [{"mood": mood, "for": station_face.MIEN[state][1]}]  # без show: чужого не перебьёт
    assert face.speaks is (state == "speak")


def test_every_state_of_the_ring_has_its_mien():
    import station_host as sh

    assert set(station_face.MIEN) == set(sh.Ring.PALETTES)


@pytest.mark.parametrize("busy", [{"showing": "text"}, {"playing": True}, {"lit": False}, {"on_screen": False}])
def test_face_does_not_interrupt_what_is_shown(tmp_path, busy):
    _, wall, notice, _ = _together(tmp_path)
    vars(wall).update(busy)
    notice("listen")
    assert not wall.played


@pytest.mark.parametrize("here, played", [(True, 1), (False, 0)])
def test_dark_room_stays_dark_at_night(tmp_path, here, played):
    face, wall, notice, _ = _together(tmp_path, awake=False)
    wall.here = here
    notice("speak")
    assert len(wall.played) == played and face.speaks is here


@pytest.mark.parametrize("state", ["listen", "think", "speak", "muted"])
def test_automatic_ring_state_leaves_the_stream_alone(tmp_path, state):
    face, wall, notice, _ = _together(tmp_path)
    wall.streaming = True
    notice(state)
    assert not wall.played and not face.speaks
    wall.streaming = False
    notice("speak")
    assert wall.played == [{"mood": "calm", "for": 0}] and face.speaks


def test_automatic_face_needs_a_known_idle_stream_state():
    status = _Wall().status()
    del status["streaming"]
    assert not station_face.lit(status, True)
    for unknown in (None, 0, "false"):
        status["streaming"] = unknown
        assert not station_face.lit(status, True)


def test_only_the_last_of_quick_changes_matters(tmp_path):
    face, wall, notice, _ = _together(tmp_path)
    held = threading.Event()
    face._hand.submit(held.wait)
    for state in ("listen", "think", "speak"):
        face.notice(state)
    held.set()
    notice()
    assert [sent["mood"] for sent in wall.played] == ["calm"] and face.speaks


def test_frame_that_does_not_answer_is_left_alone_for_a_while(tmp_path):
    face, wall, notice, now = _together(tmp_path, wall=_Wall(host="10.1.1.90"))
    notice("speak")
    wall.host = HOME
    notice("listen")
    assert not wall.played and not face.speaks
    now[0] += station_face.AWAY_S
    notice("think")
    assert [sent["mood"] for sent in wall.played] == ["thinking"]


def test_refusal_does_not_silence_the_face_for_good(tmp_path):
    _, wall, notice, now = _together(tmp_path)
    wall.refuse = 503
    notice("listen")
    wall.refuse, now[0] = None, now[0] + station_face.AWAY_S
    notice("think")
    assert [sent["mood"] for sent in wall.played] == ["thinking"]


def test_lips_follow_the_loudness_of_the_voice(tmp_path):
    face, _, notice, _ = _together(tmp_path)
    notice("speak")
    for loud in (40, 100, 600, 300, 50):  # комната, начало слова, само громкое, тише, пауза
        face.voice(loud)
    assert [words for words, _ in face._lips.sent] == ["say 0.00", "say 0.50", "say 1.00", "say 0.50", "say 0.00"]
    assert {where for _, where in face._lips.sent} == {(HOME, station_face.VOICE_PORT)}
    notice("off")
    assert not face.speaks


def test_without_a_frame_nothing_starts(tmp_path):
    face, wall, notice, _ = _together(tmp_path, host="")
    notice("listen", "speak", "неизвестное")
    assert not wall.played and not face.speaks


# ------------------------------------------------------------------ «надень корону», «подмигни»


@pytest.mark.parametrize("text, order", [
    ("надень корону", ("wear", "+crown")), ("Надень, пожалуйста, шляпу и очки!", ("wear", "+hat glasses")),
    ("одень бабочку", ("wear", "+bowtie")), ("а теперь сними очки", ("wear", "-glasses")),
    ("сними с себя всё", ("wear", "")), ("превратись в мальчика", ("morph", "boy")),
    ("стань мальчишкой", ("morph", "boy")),
    ("превратись обратно в маску", ("morph", "mask")), ("верни маску", ("morph", "mask")),
    ("улыбнись", ("mood", "happy")), ("ну-ка, засмейся", ("mood", "laughing")),
    ("удивись ещё раз", ("mood", "surprised")),
    ("подмигни мне", ("gesture", "wink")), ("кивни головой", ("gesture", "nod")),
    ("покачай головой", ("gesture", "shake")), ("попрыгай", ("gesture", "jump"))])
def test_what_the_face_is_asked_for(tmp_path, text, order):
    """Лицо у колонки одно — рамку можно и не называть. Но если рамки в доме нет, просьба уходит модели."""
    frame, _, _, _ = _frame(tmp_path)
    assert frame.asked(text) == Order(*order) == frame.asked(f"{text} на рамке")
    (tmp_path / "frame.json").unlink()
    assert _frame(tmp_path, host="", figures=False)[0].asked(text) is None


@pytest.mark.parametrize("text", [
    "надень на кота шляпу", "сними квартиру", "сними видео", "улыбнись и спой", "стань тише", "покачай", "голову",
    "надень корону и улыбнись", "кто надел корону", "спой про шляпу", "все", "маска", "надень", "включи лампу", ""])
def test_the_rest_is_not_for_the_face(tmp_path, text):
    assert _frame(tmp_path)[0].asked(text) is None


@pytest.mark.parametrize("before, order, sent, said", [
    ([], ("wear", "+crown"), ["crown"], "корону"),
    (["hat", "glasses"], ("wear", "+crown"), ["crown", "glasses"], "корону"),
    (["hat", "glasses"], ("wear", "-glasses"), ["hat"], "очки"), (["hat", "bowtie"], ("wear", ""), [], ""),
    # модель называет наряд целиком
    (["hat"], ("wear", "glasses, bowtie"), ["glasses", "bowtie"], "очки и бабочку"),
    ([], ("wear", "hat, crown, glasses"), ["crown", "glasses"], "и очки")])
def test_face_dresses_and_says_so(tmp_path, before, order, sent, said):
    frame, wall, _, log = _frame(tmp_path)
    wall.wear = before
    answer = frame.do(Order(*order))
    assert wall.played[0]["wear"] == sent and wall.played[0]["show"] is True
    assert answer.status == "done" and said in answer.say and log[-1] == "🖼 wear: done"


@pytest.mark.parametrize("order, key", [(("morph", "boy"), "morph"), (("mood", "sad"), "mood"),
                                        (("gesture", "wink"), "gesture")])
def test_face_changes_and_moves(tmp_path, order, key):
    frame, wall, _, _ = _frame(tmp_path)
    answer = frame.do(Order(*order))
    assert wall.played[0][key] == order[1] and answer.say in station_face_ask._SAID[order[1]]


@pytest.mark.parametrize("trouble, status", [({"deaf": True}, "unconfirmed"), ({"here": False}, "unconfirmed"),
                                             ({"refuse": 400}, "rejected"), ({"host": "10.1.1.90"}, "offline")])
def test_what_the_frame_has_not_done_is_not_called_done(tmp_path, trouble, status):
    frame, wall, _, _ = _frame(tmp_path)
    vars(wall).update(trouble)
    assert frame.do(Order("wear", "+crown")).status == status


@pytest.mark.parametrize("order", [("wear", "+плащ cloak"), ("mood", "hungry"), ("morph", ""), ("gesture", "nod jump")])
def test_what_the_face_cannot_do_is_said(tmp_path, order):
    frame, wall, _, _ = _frame(tmp_path)
    answer = frame.do(Order(*order))
    assert answer.status == "invalid" and answer.say in sf._CANNOT and not wall.played


def test_smile_that_was_asked_for_outlasts_the_talk(tmp_path):
    """На «улыбнись» колонка отвечает вслух — а говорит она со спокойным лицом. Микрофон выключили — спит всё равно."""
    frame, wall, _, _ = _frame(tmp_path)
    face, _, notice, _ = _together(tmp_path, frame=(frame, wall))
    frame.do(Order("mood", "happy"))
    notice("speak")
    assert wall.mood == "happy" and face.speaks
    notice("muted")
    assert wall.mood == "asleep"
    frame._posed_until = 0.0
    notice("listen")
    assert wall.mood == "listening"
