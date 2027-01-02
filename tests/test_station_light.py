"""Лампа целиком: просьба → что загорелось → что услышал человек. Лампа здесь — та же, что и дома, только из списков."""

import json
import re
import shutil
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_fields  # noqa: E402
import station_film  # noqa: E402
import station_light  # noqa: E402
import station_lux as lux  # noqa: E402
from station_lamp import DARK  # noqa: E402
from station_lamp_ask import after_picture  # noqa: E402
from station_light import Light, install_tool, open_light, tool_row  # noqa: E402
from station_moves import Staged  # noqa: E402
from station_offline import PHRASES  # noqa: E402
from station_sight import Seen, Sitter  # noqa: E402

#: Лист режиссёра. А это — «пусть рисует художник», и его программа.
GIRAFFE = '{"name": "Жираф ест листья", "who": "жираф", "does": "eat", "second": "клевер", "place": "field"}'
JOY = '{"name": "Щенок с медалью", "who": "собака", "does": "jump", "weather": "fireworks"}'
PATTERN = '{"name": "Круги на воде", "lux": true}'
RINGS = 'effect "Круги на воде"\nlayer ring {\n  use fig_ring\n}'
FAULT = {"line": 3, "column": 7, "message": "unknown function: tan"}


class _Clock:
    """Время, которое идёт, только когда его просят."""

    now = 1000.0

    def __call__(self) -> float:
        return self.now

    def go(self, seconds: float) -> None:
        self.now += seconds


class _Lamp:
    """mylamp по её HTTP-API. О новой картинке её статус узнаёт через секунду, как у настоящей."""

    def __init__(self, clock: _Clock) -> None:
        self.clock, self.url, self.there = clock, "http://10.1.1.50", True
        self.effects = [["comet", "Комета"], ["noise-fire", "Огонь"], ["rain", "Дождь"]]
        self.lists, self.brightness, self.zone, self.weather, self.broken = [], 32, "UTC0", {}, False
        self.faults = {}  # кусок программы → на что лампа пожалуется
        self.power = None  # выключатель: {"on": …, "offInSeconds": …}; прошивка постарше его не знает
        self.streaming = False  # картинку рисует кто-то в сети
        self.inside = None  # сколько градусов у датчика; прошивка постарше поправлять их не умеет
        self.unmended = ""  # чем лампа откажется их поправить
        self.source, self._past = None, [(0.0, {})]
        self.shows(preset="noise-fire")

    def shows(self, source=None, preset=None, playlist=None) -> None:
        self.streaming = False  # картинку выбрали здесь: чужие кадры ей больше не нужны
        self.source, name = source, dict(self.effects).get(preset)
        self._past.append((self.clock(), {
            "activePresetId": preset, "activePresetName": name, "activePlaylistId": playlist}))
        if self.power:
            self.power["on"] = source != DARK

    @property
    def now(self) -> dict:
        return self._past[-1][1]

    def _status(self) -> dict:
        known = [seen for since, seen in self._past if since <= self.clock() - 1 or since == self._past[1][0]]
        about = {"hardwareType": "cylinder", "activeEffect": "live", "version": "1.4", "streaming": self.streaming,
                 **known[-1], **self.weather}
        return {**about, "power": dict(self.power)} if self.power else about

    def _frame(self) -> bytes:
        if self.source is None:
            return bytes([40]) * 1536
        lit = "layer" in self.source and "НЕ ВИДНО" not in self.source
        blinding = "СЛЕПИТ" in self.source and "igor_limit" not in self.source
        return bytes([255 if blinding else 40 if lit else 0]) * 1536

    def __call__(self, method, url, body, _headers, _timeout) -> tuple:
        if not self.there or not url.startswith(self.url + "/"):
            raise OSError("no route to host")
        path = url[len(self.url):]
        if path == "/api/frame":
            return 200, self._frame()
        broken = self.broken and path != "/api/status"
        status, data = (500, {"error": "oops"}) if broken else self._do(method, path, body)
        return status, json.dumps(data).encode()

    def _do(self, method: str, path: str, body) -> tuple:
        form = dict(urllib.parse.parse_qsl((body or b"").decode())) if "/settings/" in path or "/power" in path else {}
        if path == "/api/status":
            return 200, self._status()
        if path == "/api/power":
            if not self.power:
                return 404, {"error": "not found"}
            minutes = int(form.get("offInMinutes", 0))
            self.power = {"on": form.get("on") == "1" or minutes > 0 or "on" not in form and self.power["on"],
                          "offInSeconds": 60 * minutes}
            return 200, self.power
        if path == "/api/settings/display":
            self.brightness = int(form.get("brightness", self.brightness))
            return 200, {"brightness": self.brightness}
        if path == "/api/settings/sensor":
            if self.inside is None:
                return 404, {"error": "not found"}
            if self.unmended:
                return 400, {"error": self.unmended}
            offset = float(form.get("actualC", self.inside - 14)) - self.inside  # с завода вычитает сама
            self.weather = {"temperatureC": self.inside + offset, "humidityPercent": 48, "temperatureOffsetC": offset}
            return 200, {"temperatureC": self.inside + offset, "humidityPercent": 48, "rawC": self.inside,
                         "rawHumidityPercent": 21, "offsetC": offset}
        if path == "/api/settings/time":
            self.zone = form.get("timezone", self.zone)
            return 200, {"timezone": self.zone}
        if path == "/api/live/run":
            source = json.loads(body)["source"]
            faults = [fault for piece, fault in self.faults.items() if piece in source]
            if not faults:
                self.shows(source=source)
            return (400, {"ok": False, "errors": faults}) if faults else (200, {"ok": True})
        if path in ("/api/presets", "/api/playlists"):
            items = self.effects if path == "/api/presets" else self.lists
            return 200, {"items": [{"id": key, "name": name} for key, name in items]}
        if path == "/api/playlists/stop":
            return 200, {"ok": True}
        _, _, kind, key = path.split("/")[:4]
        if method == "PUT":
            self.lists.append([key, json.loads(body)])
            return 200, {"ok": True}
        if key not in dict(self.effects if kind == "presets" else self.lists):
            return 404, {"error": "not found"}
        self.shows(**{kind[:-1]: key})
        return 200, {"activePresetId" if kind == "presets" else "activePlaylistId": key}


class _AtOnce:
    """Вместо потока: рисунок готов, пока тест ждёт."""

    def __init__(self, target, args=(), daemon=False) -> None:
        self.start = lambda: target(*args)


class _Home:
    """Колонка и лампа в одной сети."""

    def __init__(self, base: Path) -> None:
        self.base, self.clock = base, _Clock()
        self.lamp = _Lamp(self.clock)
        self.answers, self.questions, self.told, self.log, self.searches = [], [], [], [], 0
        self.light = self.restarted()

    def restarted(self, **other) -> Light:
        how = {"model": self._model, "painter": self._model, "transport": self.lamp, "find": self._find,
               "clock": self.clock, "pause": self.clock.go, **other}
        self.light = Light(self.base, self.log.append, lambda: "10.1.1.13", **how)
        self.light.tell = self.told.append
        return self.light

    def _find(self, own_ip: str) -> str:
        assert own_ip == "10.1.1.13"
        self.searches += 1
        return self.lamp.url if self.lamp.there else ""

    def _model(self, question: str) -> str:
        self.questions.append(question)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer

    def do(self, deed: str, what: str = "") -> str:
        return self.light.do(station_light.Order(deed, what))

    def say(self, phrase: str) -> tuple:
        """Фраза человека: что колонка сочла просьбой к лампе и что ответила."""
        order = self.light.asked(phrase)
        return order and order[:2], order and self.light.do(order)


@pytest.fixture(scope="module")
def speaker(tmp_path_factory) -> Path:
    """Папка колонки с картинками лампы. Одна на всех: копировать её каждому тесту на Windows — по секунде."""
    base = tmp_path_factory.mktemp("speaker")
    shutil.copytree(ROOT / "assets" / "lamp", base / "assets" / "lamp")
    return base


@pytest.fixture
def home(speaker, monkeypatch) -> _Home:
    for left in set(speaker.iterdir()) - {speaker / "assets"}:  # книга и рисунки прошлого теста
        shutil.rmtree(left) if left.is_dir() else left.unlink()
    monkeypatch.setattr(station_light, "threading", SimpleNamespace(Thread=_AtOnce, RLock=threading.RLock))
    monkeypatch.delenv("TZ", raising=False)
    return _Home(speaker)


# ------------------------------------------------------------------ включить и выключить


def test_after_off_the_same_picture_comes_back(home):
    assert home.do("on") == "Лампа уже горит."
    assert home.do("off") in PHRASES["lamp_off"] and home.lamp.source == DARK
    assert home.do("off") == home.do("dimmer") == "Лампа и так не горит."
    home.clock.go(60)
    assert home.do("on") in PHRASES["lamp_on"] and home.lamp.now["activePresetId"] == "noise-fire"


def test_picture_the_speaker_sent_comes_back_too(home):
    home.do("color", "зелёный")
    green = home.lamp.source
    home.do("off")
    home.restarted()  # колонку выдернули из розетки
    home.clock.go(3600)
    assert home.do("on") in PHRASES["lamp_on"] and home.lamp.source == green


def test_lamp_somebody_else_put_out_lights_warm_white(home):
    home.lamp.shows(source=DARK)
    home.clock.go(5)
    assert home.do("brighter") in PHRASES["lamp_on"]
    assert home.lamp.source == lux.fill((255, 150, 60)).strip()


def test_picture_deleted_from_the_lamp_is_not_a_dead_end(home):
    home.do("off")
    home.lamp.effects.remove(["noise-fire", "Огонь"])
    assert home.do("on") in PHRASES["lamp_on"] and "layer all" in home.lamp.source


# ------------------------------------------------------------------ выключатель и таймер новой прошивки


@pytest.fixture
def modern(home) -> _Home:
    """Лампа с прошивкой, в которой есть /api/power."""
    home.lamp.power = {"on": True, "offInSeconds": 0}
    return home


def test_the_switch_leaves_the_picture_alone(modern):
    """Картинку выбрали на странице лампы: колонка о ней не знает и подменять её при «включи» не должна."""
    modern.lamp.shows(preset="rain")
    modern.clock.go(5)
    pictures = len(modern.lamp._past)
    assert modern.do("off") in PHRASES["lamp_off"] and modern.lamp.power["on"] is False
    assert modern.do("off") == "Лампа и так не горит." and modern.do("now") == "Лампа не горит."
    assert modern.do("on") in PHRASES["lamp_on"] and modern.lamp.power["on"] is True
    assert modern.do("on") == "Лампа уже горит." and modern.do("now") == "На лампе — Дождь."
    assert len(modern.lamp._past) == pictures, "картинку заново не слали"


def test_lamp_put_out_on_its_page_is_seen(modern):
    modern.do("now")
    modern.lamp.power["on"] = False
    assert modern.do("brightness", "50") == "Яркость лампы 50 из ста." and modern.lamp.power["on"] is True


@pytest.mark.parametrize("minutes, said", [
    ("30", "через полчаса"), ("60", "через час"), ("90", "через полтора часа"), ("1", "через минуту"),
    ("22", "через двадцать две минуты"), ("130", "через два часа десять минут"), ("720", "через двенадцать часов")])
def test_sleep_timer_in_words(modern, minutes, said):
    assert modern.do("sleep", minutes) == f"Лампа погаснет {said}."
    assert modern.do("now") == f"На лампе — Огонь. Погаснет {said}."


def test_sleep_timer_lights_a_dark_lamp_and_is_called_off(modern):
    modern.do("off")
    modern.do("sleep", "15")
    assert modern.lamp.power == {"on": True, "offInSeconds": 900}
    assert modern.do("sleep", "0") == "Хорошо, сама лампа не погаснет." and modern.lamp.power["offInSeconds"] == 0
    for nonsense in ("", "721", "-5", "полчаса"):
        assert modern.do("sleep", nonsense).startswith("Могу погасить лампу через сколько-то минут")


def test_sunrise_for_the_alarm(modern):
    """Погашенная лампа светает десять минут во всю силу и сама гаснет через час после будильника."""
    modern.lamp.brightness = 20
    modern.do("off")
    modern.do("dawn", "600")
    assert "clamp(t / 600, 0, 1)" in modern.lamp.source and station_light._PACE not in modern.lamp.source
    assert modern.lamp.brightness == 96 and modern.lamp.power == {"on": True, "offInSeconds": 70 * 60}
    assert modern.do("now") == "На лампе — Рассвет. Погаснет через час десять минут."
    modern.restarted()
    assert modern.do("off") in PHRASES["lamp_off"] and modern.lamp.brightness == 20
    assert modern.do("on") in PHRASES["lamp_on"]
    assert modern.lamp.now["activePresetId"] == "noise-fire", "вечером — прежняя картинка, а не темнота до рассвета"
    assert modern.do("now") == "На лампе — Огонь."


def test_picture_asked_for_after_the_sunrise_stays_lit(modern):
    """Час после будильника светит только рассвет: попросили другое — лампа сама не гаснет."""
    modern.do("dawn", "600")
    modern.do("dimmer")
    assert modern.lamp.power["offInSeconds"] == 70 * 60
    modern.do("dawn", "600")
    modern.do("next")
    assert modern.lamp.power == {"on": True, "offInSeconds": 0}


def test_sunrise_on_an_older_lamp(home):
    home.lamp.brightness = 20
    home.do("off")
    home.do("dawn", "300")
    assert "clamp(t / 300, 0, 1)" in home.lamp.source and home.lamp.brightness == 96
    assert home.do("now") == "На лампе — Рассвет."
    assert home.do("color", "зелёный") == "Лампа горит зелёным." and home.lamp.brightness == 20
    home.do("off")
    assert home.do("on") in PHRASES["lamp_on"] and "rgb(0, 204, 0)" in home.lamp.source


def test_brightness_asked_for_at_sunrise_stays(home):
    home.lamp.brightness = 20
    home.do("dawn", "300")
    assert home.do("brighter") == "Ярче некуда." and home.do("dimmer") in PHRASES["lamp_dimmer"]
    assert home.lamp.brightness == 64
    home.do("color", "зелёный")
    assert home.lamp.brightness == 64


def test_second_sunrise_remembers_the_evening(home):
    """Лампу после рассвета не трогали, и настал следующий: вернуть надо вечернюю яркость, а не полную."""
    home.lamp.brightness = 20
    home.do("dawn", "600")
    home.clock.go(86400)
    home.do("dawn", "600")
    home.do("off")
    assert home.lamp.brightness == 20


def test_picture_chosen_on_the_page_during_the_sunrise(home):
    home.do("dawn", "600")
    home.lamp.shows(preset="rain")
    home.clock.go(5)
    assert home.do("now") == "На лампе — Дождь."


def test_older_lamp_has_no_timer(home):
    assert home.do("sleep", "30") == "Таймера у лампы пока нет, ей нужна новая прошивка."


# ------------------------------------------------------------------ связь


def test_lamp_that_is_found_says_what_is_on_it(home):
    """2.01: лампа молчала, её попросили найти — и колонка продиктовала адрес."""
    assert home.do("look") == "Лампа на связи. На лампе — Огонь."
    home.do("off")
    assert home.do("look") == "Лампа на связи, но не горит."


@pytest.mark.parametrize("deed", list(station_light._DEEDS))
def test_no_lamp_no_promises(home, deed):
    home.lamp.there = False
    assert home.do(deed, "красный") in PHRASES["lamp_lost"]


def test_lamp_is_searched_for_once(home):
    for _ in range(3):
        home.do("now")
    assert home.searches == 1
    home.restarted().do(station_light.Order("now", ""))
    assert home.searches == 1


def test_router_gave_the_lamp_another_address(home):
    home.do("now")
    home.lamp.url = "http://10.1.1.77"
    assert home.do("now") == "На лампе — Огонь." and home.searches == 2
    home.do("now")
    assert home.searches == 2


def test_stranger_at_the_old_address_is_not_the_lamp(home):
    home.do("now")
    lamp = home.lamp
    lamp.url = "http://10.1.1.77"
    home.restarted(transport=lambda method, url, *rest: (200, b'{"model": "printer"}') if "10.1.1.50" in url
                   else lamp(method, url, *rest))
    assert home.do("now") == "На лампе — Огонь." and home.searches == 2


@pytest.mark.parametrize("ours, was, now", [
    ("MSK-3", "UTC0", "MSK-3"), ("MSK-3", "EET-2EEST,M3.5.0/3,M10.5.0/4", "EET-2EEST,M3.5.0/3,M10.5.0/4"),
    ("", "UTC0", "UTC0"),
])
def test_found_lamp_gets_our_timezone_unless_the_owner_chose_one(home, monkeypatch, ours, was, now):
    monkeypatch.setenv("TZ", ours)
    home.lamp.zone = was
    home.do("now")
    assert home.lamp.zone == now


def test_clock_of_the_lamp_moves_with_the_speaker(home, monkeypatch):
    """Приехали в другой пояс: на лампе он уже стоял, и часы показывали бы домашнее время. Спит — переведёт потом,
    один раз: дальше пояс на странице лампы выбирают сами."""
    home.lamp.zone = "MSK-3"
    monkeypatch.setenv("TZ", "KRAT-7")
    home.light.new_timezone()
    assert home.lamp.zone == "MSK-3", "лампы в этом доме ещё не видели"
    home.do("now")
    home.lamp.there = False
    home.light.new_timezone()
    assert home.lamp.zone == "MSK-3" and "потом" in home.log[-1]
    home.lamp.there = True
    home.restarted().do(station_light.Order("now", ""))
    assert home.lamp.zone == "KRAT-7"
    home.lamp.zone = "SAMT-4"
    home.do("now")
    assert home.lamp.zone == "SAMT-4"
    home.light.new_timezone()
    assert home.lamp.zone == "KRAT-7"


def test_lamp_that_fails_is_not_reported_as_done(home):
    home.do("now")
    home.lamp.broken = True
    assert home.do("color", "красный") == "Лампа не послушалась. Попробуй ещё раз."
    assert home.do("brighter") == "Лампа не послушалась. Попробуй ещё раз."


def test_spoiled_book_is_a_new_book(home):
    (home.base / "lamp.json").write_text("[1, 2", encoding="utf-8")
    assert home.restarted().do(station_light.Order("now", "")) == "На лампе — Огонь."
    (home.base / "lamp.json").write_text("[1, 2]", encoding="utf-8")
    assert home.restarted().do(station_light.Order("now", "")) == "На лампе — Огонь."


def test_inscription_does_not_leave_with_a_complaint(home):
    """Журнал уходит с жалобой в открытый GitHub, и слова человека вырезаются из него по кавычкам."""
    from station_setup import mask_speech

    assert home.do("text", "С днём рождения, Катя") == "На лампе надпись: С днём рождения, Катя."
    assert home.log[-1].endswith("«На лампе надпись: С днём рождения, Катя.»")
    assert mask_speech(home.log[-1]) == "💡 text: «…»"


def test_no_room_for_the_book_is_not_a_reason_to_refuse(home):
    (home.base / "lamp.json.new").mkdir()
    assert home.do("color", "красный") == "Лампа горит красным."
    assert home.do("now") == "Лампа горит красным."
    assert any("lamp.json не записан" in line for line in home.log)


# ------------------------------------------------------------------ что горит


def test_answer_does_not_lag_behind_the_picture(home):
    """Сразу после «сделай красной» лампа ещё говорит о прежнем эффекте."""
    home.do("now")
    home.do("color", "красный")
    assert home.do("now") == "Лампа горит красным."
    home.do("effect", "дождь")
    assert home.do("now") == "На лампе — Дождь."
    home.do("off")
    assert home.do("now") == "Лампа не горит."
    home.clock.go(10)
    home.lamp.shows(preset="comet")  # включили с телефона
    home.clock.go(10)
    assert home.do("now") == "На лампе — Комета."


def test_picture_nobody_told_us_about(home):
    home.lamp.shows(source='effect "?"\nlayer a {\n}')
    home.clock.go(5)
    assert home.do("now") == "Лампа горит, а что на ней, я не знаю."


# ------------------------------------------------------------------ яркость


@pytest.mark.parametrize("was, deed, now, said", [
    (32, "brighter", 48, PHRASES["lamp_brighter"]), (33, "brighter", 48, PHRASES["lamp_brighter"]),
    (96, "brighter", 96, ["Ярче некуда."]), (32, "dimmer", 16, PHRASES["lamp_dimmer"]),
    (1, "dimmer", 1, ["Темнее некуда, могу только выключить."]),
])
def test_steps_of_brightness(home, was, deed, now, said):
    home.lamp.brightness = was
    assert home.do(deed) in said and home.lamp.brightness == now


@pytest.mark.parametrize("what, now, percent", [
    ("", 32, 33), ("50", 48, 50), ("50%", 48, 50), ("+20", 51, 53), ("-20", 12, 13), ("- 20", 12, 13), ("100", 96, 100),
    ("500", 96, 100), ("1", 1, 1),
])
def test_brightness_in_percent(home, what, now, percent):
    assert home.do("brightness", what) == f"Яркость лампы {percent} из ста."
    assert home.lamp.brightness == now


def test_brightness_zero_means_off_and_any_other_means_on(home):
    assert home.do("brightness", "0") in PHRASES["lamp_off"] and home.lamp.source == DARK
    assert home.lamp.brightness == 32
    assert home.do("brightness", "80") == "Яркость лампы 80 из ста."
    assert home.lamp.brightness == 77 and home.lamp.now["activePresetId"] == "noise-fire"


# ------------------------------------------------------------------ цвет, надпись, готовые картинки


def test_colour_and_words(home):
    assert home.do("color", "тёмно-синий") == "Лампа горит тёмно-синим." and "rgb(0, 0, 89)" in home.lamp.source
    assert home.do("text", "С новым годом!") == "На лампе надпись: С новым годом!"
    assert home.lamp.source.startswith('effect "text"')
    assert home.do("text", "ура") == "На лампе надпись: ура."
    assert home.do("text", "🎄") == "Такими буквами лампа писать не умеет."
    assert "УРА" in home.lamp.source


@pytest.mark.parametrize("what, preset", [("огонь", "noise-fire"), ("огня", "noise-fire"), ("камин", "noise-fire"),
                                          ("дождик", None), ("ливень", "rain"), ("комету", "comet")])
def test_effect_of_the_lamp_by_name(home, what, preset):
    home.lamp.shows(source=DARK)
    home.answers = [GIRAFFE]
    home.do("effect", what)
    assert home.lamp.now["activePresetId"] == preset


def test_ready_picture_of_the_speaker(home):
    assert home.do("effect", "снеговика") == "На лампе — Снеговик."
    assert 'effect "' in home.lamp.source and not home.questions


def test_effect_that_appeared_in_the_lamp_yesterday(home):
    home.do("now")
    home.lamp.effects.append(["my-sea", "Закат над заливом"])
    assert home.do("effect", "закат над заливом") == "На лампе — Закат над заливом."
    assert home.lamp.now["activePresetId"] == "my-sea"


def test_next_goes_round_all_pictures(home):
    assert home.light.names()[0] == "Часы"  # лампу ещё не видели
    home.do("now")
    names, shown = home.light.names(), []
    assert names[:4] == ["Комета", "Огонь", "Дождь", "Часы"]
    for _ in range(len(names) + 2):
        shown.append(home.do("next"))
        home.clock.go(5)
    assert shown[0] == "На лампе — Дождь."  # горел огонь
    assert shown[:2] == shown[len(names):] and len(set(shown)) == len(names)


def test_draw_anything_is_something_else(home):
    for _ in range(30):
        assert home.do("draw") != "На лампе — Огонь."
        home.lamp.shows(preset="noise-fire")
        home.clock.go(5)


def test_list_tells_how_many(home):
    told = home.do("list")
    assert re.fullmatch(r"Есть ([^,]+, ){5}[^,]+ и другие, всего 42\. А могу нарисовать, что попросишь\.", told)


@pytest.mark.parametrize("phrase, said", [
    ("выведи на лампу эквалайзер", "На лампе — Эквалайзер."), ("выведи на лампу снеговика", "На лампе — Снеговик."),
    ("включи лава-лампу", "На лампе — Лава-лампа."), ("выведи на лапу тетрис", "На лампе — Тетрис."),
    ("выведи на лампу единорога", "На лампе — Единорог."), ("выведи на лампу привет", "На лампе надпись: привет."),
    ("выведи на лампу слово снеговик", "На лампе надпись: снеговик."),
])
def test_what_is_put_on_the_lamp_is_a_picture_or_words(home, phrase, said):
    """27.12: «выведи на лампу эквалайзер» — и на лампе поехало слово «эквалайзер»."""
    home.do("now")
    assert home.say(phrase)[1] == said and home.questions == []


def test_hieroglyphs_are_drawn_and_not_spelled(home):
    home.answers = [PATTERN, RINGS]
    home.say("выводи иероглифы на лампу")
    assert home.questions[0] == "Нарисуй: иероглифы."


def test_pictures_in_turn(home):
    assert home.do("cycle") == "Картинки на лампе теперь сменяют друг друга."
    key, sent = home.lamp.lists[0]
    assert key == home.lamp.now["activePlaylistId"] == "igor-cycle"
    assert [entry["presetId"] for entry in sent["entries"]] == ["comet", "noise-fire", "rain"]
    home.lamp.now["activePresetName"] = "Комета"
    home.clock.go(5)
    assert home.do("now") == "Картинки на лампе сменяют друг друга, сейчас — Комета."


def test_pictures_in_turn_from_the_owners_own_list(home):
    home.lamp.lists = [["evening", "Вечер"]]
    home.do("cycle")
    assert home.lamp.now["activePlaylistId"] == "evening" and len(home.lamp.lists) == 1


@pytest.mark.parametrize("weather, said", [
    ({}, "У лампы нет датчика температуры."),
    ({"temperatureC": 36.4, "humidityPercent": 20.8},
     "Внутри лампы 36 градусов: её греют свои же огоньки, в комнате прохладнее."),
    ({"temperatureC": 22.6, "humidityPercent": 42.0, "temperatureOffsetC": -13.8},
     "В комнате 23 градуса, влажность 42 процента."),
    ({"temperatureC": 21.0, "temperatureOffsetC": -0.4}, "В комнате 21 градус."),
])
def test_climate(home, weather, said):
    home.lamp.weather = weather
    assert home.do("climate") == said


def test_thermometer_is_mended_by_a_word(home):
    """30.12: «она показывает 36 градусов, это бред» — датчик греют огоньки, а настоящее число знает только человек."""
    home.lamp.inside = 36.0
    assert home.say("На градуснике 22, поправь лампу") == (
        ("thermometer", "22"), "Поправил. В комнате 22 градуса, влажность 48 процентов.")
    assert home.do("climate") == "В комнате 22 градуса, влажность 48 процентов."
    home.lamp.inside = 37.0
    assert home.say("убери у лампы поправку")[1] == "Поправку убрал. В комнате 23 градуса, влажность 48 процентов."


def test_thermometer_asks_for_the_true_number(home):
    home.lamp.inside = 36.0
    assert home.say("лампа врёт, показывает 36 градусов")[1] == "Сколько на настоящем градуснике? Скажи — поправлю."
    assert home.say("двадцать два")[1] == "Поправил. В комнате 22 градуса, влажность 48 процентов."
    assert home.say("двадцать два")[0] != ("thermometer", "22")  # второй раз это уже не о градусах


def test_thermometer_of_an_older_lamp_and_a_slip_of_the_tongue(home):
    assert home.do("thermometer", "22") == "Поправлять градусы лампа научится с новой прошивкой."
    home.lamp.inside = 36.0
    assert home.do("thermometer", "82") == "В комнате столько не бывает: жду от 5 до 40 градусов."


@pytest.mark.parametrize("why, said", [
    ("not-warm-yet", "Лампа ещё не прогрелась: её включили недавно. Скажи то же самое минут через двадцать."),
    ("too-far", "Так сильно лампа сама себя не греет. Проверь: нужны градусы в комнате, рядом с лампой."),
    ("no-sensor", "Датчик в лампе молчит, поправлять нечего."),
])
def test_lamp_says_why_the_thermometer_is_not_mended(home, why, said):
    home.lamp.inside, home.lamp.unmended = 36.0, why
    assert home.do("thermometer", "22") == said


# ------------------------------------------------------------------ рисует модель


def _shown(line: str, name: str) -> bool:
    """Колонка сказала, что нарисовано."""
    return line in [done.format(name) for done in station_light._DONE]


def test_model_draws_what_is_not_ready(home):
    home.answers = ["Вот:\n```\n" + GIRAFFE + "\n```"]
    assert home.do("draw", "как жираф ест листья") in PHRASES["lamp_draw"]
    assert home.questions == ["Нарисуй: как жираф ест листья."]
    assert len(home.told) == 1 and _shown(home.told[0], "Жираф ест листья")
    assert "sprite hero " in home.lamp.source and "sprite second " in home.lamp.source
    assert home.do("now") == "На лампе — Жираф ест листья."


@pytest.mark.parametrize("what, name", [
    ("колобка", "Колобок катится по лесу"),  # 28.12: «включи колобка» — а на лампе смайлик
    ("улыбку", "Смайлик"), ("смайлика", "Смайлик")])
def test_ready_picture_by_any_of_its_names(home, what, name):
    assert home.light._ready(what)["name"] == name


def test_colour_that_is_not_a_colour_is_a_drawing(home):
    home.answers = [GIRAFFE]
    assert home.do("color", "красный с синим") in PHRASES["lamp_draw"]


def test_bad_sheet_goes_back_to_the_model(home):
    unknown = GIRAFFE.replace("клевер", "бармаглот")
    home.answers = ["Извини, не знаю.", unknown, GIRAFFE]
    home.do("draw", "как жираф ест листья")
    assert "нет листа JSON" in home.questions[1]
    assert "«бармаглот» нет" in home.questions[2] and unknown in home.questions[2]
    assert all("Нарисуй: как жираф ест листья." in question for question in home.questions)
    assert len(home.told) == 1 and _shown(home.told[0], "Жираф ест листья")


def test_pattern_is_drawn_by_the_painter(home):
    home.answers = [PATTERN, "Вот:\n```\n" + RINGS + "\n```"]
    home.do("draw", "круги на воде")
    assert home.questions == ["Нарисуй: круги на воде."] * 2
    assert "sprite fig_ring " in home.lamp.source  # фигурку из набора в программу положила колонка
    assert _shown(home.told[0], "Круги на воде") and home.do("now") == "На лампе — Круги на воде."


def test_lamp_faults_go_back_to_the_painter(home):
    home.lamp.faults = {"tan(": FAULT}
    wrong = RINGS.replace("use", "x = tan(1)\n  use")
    home.answers = [PATTERN, wrong, "Извини, не знаю.", RINGS]
    home.do("draw", "круги на воде")
    assert "строка 3, столбец 7: unknown function: tan" in home.questions[2] and wrong in home.questions[2]
    assert "нет программы" in home.questions[3]
    assert len(home.told) == 1 and _shown(home.told[0], "Круги на воде")


def test_black_screen_is_not_a_drawing(home):
    home.do("color", "красный")
    red = home.lamp.source
    dark = GIRAFFE.replace("Жираф ест листья", "НЕ ВИДНО")
    home.answers = [dark, dark, lambda: (home.told.append(home.lamp.source), GIRAFFE)[1]]
    home.do("draw", "как жираф ест листья")
    assert "ничего не видно" in home.questions[1]
    assert home.told[0] == red  # пока переделывает, горит прежнее
    assert _shown(home.told[1], "Жираф ест листья")


def test_blinding_drawing_is_dimmed(home):
    home.answers = [GIRAFFE.replace("Жираф ест листья", "СЛЕПИТ")]
    home.do("draw", "как жираф ест листья")
    assert "layer igor_limit0" in home.lamp.source and _shown(home.told[0], "СЛЕПИТ")
    home.do("off")
    home.do("on")
    assert home.lamp.source.count("layer igor_limit") == 1


def test_three_bad_drawings_are_enough(home):
    home.answers = ["Не умею."] * 5
    home.do("draw", "как жираф ест листья")
    assert len(home.questions) == station_light.TRIES
    assert home.told == ["Нарисовать это не получилось. Попроси другими словами."]
    assert home.lamp.now["activePresetId"] == "noise-fire"


@pytest.mark.parametrize("what, said", [
    ("как жираф ест листья", "Нарисовать это не получилось. Попроси другими словами."),
    ("единорога", "На лампе — Единорог."), ("снеговика", "На лампе — Снеговик.")])
def test_model_is_out_of_reach(home, what, said):
    """Рисовать некому — но похожее показать колонка может и сама."""
    home.answers = [ConnectionError("no route"), GIRAFFE]
    home.do("draw", what)
    assert len(home.questions) == 1 and home.told == [said]


def test_lamp_was_unplugged_while_the_model_was_drawing(home):
    def unplug() -> str:
        home.lamp.there = False
        return GIRAFFE

    home.answers = [unplug]
    home.do("draw", "как жираф ест листья")
    assert len(home.told) == 1 and home.told[0] in PHRASES["lamp_lost"]


def test_ready_drawing_survives_a_moment_without_the_network(home):
    """27.12, живая колонка: связь с лампой пропала ровно тогда, когда дерево было готово."""
    def blink() -> str:
        home.lamp.there = False
        return GIRAFFE

    def back(seconds: float) -> None:
        home.clock.go(seconds)
        home.lamp.there = home.lamp.there or seconds == station_light.SHOW_AGAIN_S[0]

    home.restarted(pause=back)
    home.answers = [blink]
    home.do("draw", "как жираф ест листья")
    assert "sprite hero " in home.lamp.source and _shown(home.told[0], "Жираф ест листья") and len(home.told) == 1


def test_no_model_no_new_drawings(home):
    home.restarted(model=None, painter=None)
    assert "нужен ключ MiniMax или DeepSeek" in home.do("draw", "как жираф ест листья")
    assert home.do("draw", "единорога") == "На лампе — Единорог." and "sprite big_unicorn " in home.lamp.source
    assert home.do("draw", "снеговика") == "На лампе — Снеговик."
    home.light.asked("нарисуй на лампе снеговика")
    assert home.say("добавь луну") == (None, None)  # поправить тоже некому


@pytest.mark.parametrize("deed, what", [("color", "синий"), ("off", ""), ("effect", "дождь"), ("next", "")])
@pytest.mark.parametrize("answer", [GIRAFFE, "Не умею."])
def test_drawing_does_not_replace_what_was_asked_for_later(home, deed, what, answer):
    def changed_mind() -> str:
        home.do(deed, what)
        home.told.append(dict(home.lamp.now, source=home.lamp.source))
        home.answers = [answer] * station_light.TRIES
        return answer

    home.answers = [changed_mind]
    home.do("draw", "единорога")
    assert home.told == [dict(home.lamp.now, source=home.lamp.source)]


def test_lamp_obeys_while_the_model_is_drawing(home, monkeypatch):
    threads, may_finish = [], threading.Event()

    def thread(**how) -> threading.Thread:
        threads.append(threading.Thread(**how))
        return threads[-1]

    monkeypatch.setattr(station_light, "threading", SimpleNamespace(Thread=thread, RLock=threading.RLock))
    home.answers = [lambda: may_finish.wait(10) and GIRAFFE]
    assert home.do("draw", "как жираф ест листья") in PHRASES["lamp_draw"]
    assert home.do("brighter") in PHRASES["lamp_brighter"] and home.do("now") == "На лампе — Огонь."
    may_finish.set()
    threads[0].join(10)
    assert _shown(home.told[0], "Жираф ест листья") and home.do("now") == "На лампе — Жираф ест листья."


# ------------------------------------------------------------------ поправить рисунок


def test_drawing_is_corrected(home):
    """26.12: «нарисуй сноубордиста», «так, чтобы он прыгал с трамплина» — и вместо сноубордиста вышел кто-то другой."""
    jumps = '{"name": "Жираф прыгает", "who": "жираф", "does": "jump"}'
    home.answers = [GIRAFFE, jumps, GIRAFFE]
    home.say("нарисуй на лампе жирафа")
    assert home.say("Так, чтобы он прыгал.")[0] == ("draw", "Так, чтобы он прыгал.")
    assert '"does": "eat"' in home.questions[1] and "по просьбе «жирафа»" in home.questions[1]
    assert home.questions[1].endswith("Нарисуй: Так, чтобы он прыгал.") and _shown(home.told[1], "Жираф прыгает")
    home.say("добавь луну")
    assert '"does": "jump"' in home.questions[2] and "по просьбе «жирафа»" in home.questions[2]


@pytest.mark.parametrize("before, phrase, order", [
    ("нарисуй на лампе жирафа", "сделай его синим", ("draw", "сделай его синим")),
    ("нарисуй на лампе жирафа", "синий", ("draw", "синий")),
    ("нарисуй на лампе жирафа", "сделай зелёную", ("draw", "сделай зелёную")),
    ("нарисуй на лампе жирафа", "сделай лампу синей", ("color", "синей")),
    ("нарисуй на лампе жирафа", "ярче", ("brighter", "")),
    ("покажи на лампе снеговика", "добавь снег", ("draw", "добавь снег")),
    ("покажи на лампе снеговика", "сделай его синим", ("draw", "сделай его синим")),
    ("сделай лампу красной", "синий", ("color", "синий")),
    ("сделай лампу красной", "добавь снег", None),
    ("что на лампе", "добавь снег", None),
])
def test_what_a_correction_is_about(home, before, phrase, order):
    home.answers = [GIRAFFE] * 2
    home.say(before)
    assert home.say(phrase)[0] == order


def test_after_the_lamp_was_lit_colour_is_about_the_lamp(home):
    home.answers = [GIRAFFE] * 2
    for phrase in ("нарисуй на лампе жирафа", "выключи лампу", "включи лампу"):
        home.say(phrase)
    assert home.say("сделай её синей")[0] == ("color", "синей")


def test_ready_picture_is_corrected_by_its_name(home):
    home.answers = [GIRAFFE]
    home.say("покажи на лампе снеговика")
    home.say("добавь снег")
    assert "готовая картинка «Снеговик»" in home.questions[0] and home.questions[0].endswith("Нарисуй: добавь снег.")


def test_program_of_the_painter_is_corrected_too(home):
    home.answers = [PATTERN, RINGS, PATTERN, RINGS]
    home.say("нарисуй на лампе круги на воде")
    home.say("сделай их поменьше")
    assert RINGS in home.questions[3] and "поправь её" in home.questions[3]


# ------------------------------------------------------------------ «ерунда получилась, перерисуй»

WALKS = '{"name": "Жираф идёт", "who": "жираф", "does": "walk"}'
FLIES = '{"name": "Жираф летит", "who": "жираф", "does": "fly"}'


def test_disliked_drawing_is_drawn_anew(home):
    """27.12: «перерисуй» пять раз подряд — и пять раз почти та же картинка, а однажды и не о том."""
    home.answers = [GIRAFFE, GIRAFFE, WALKS, FLIES]
    home.say("нарисуй на лампе жирафа")
    order, said = home.say("ерунда получилась, перерисуй")
    assert order == ("draw", "ерунда получилась, перерисуй") and said in PHRASES["lamp_again"]
    asked, again = home.questions[1:]
    assert asked.startswith("Нарисуй: жирафа.") and "не понравилось" in asked and '"does": "eat"' in asked
    assert again.startswith(asked) and "уже был" in again  # тем же листом не отделаться
    assert _shown(home.told[1], "Жираф идёт")
    home.say("не то, нарисуй ещё раз")
    assert '"does": "eat"' in home.questions[3] and '"does": "walk"' in home.questions[3]
    assert "скажи, что поправить" in home.told[2]


def test_redraw_is_about_the_drawing_even_later(home):
    """27.12, живая колонка: «перерисуй, не то получилось» прозвучало через две с половиной минуты — и ушло к модели."""
    home.answers = [GIRAFFE, WALKS]
    home.say("нарисуй на лампе жирафа")
    home.clock.go(station_light.NEAR_S + 30)
    assert home.light.asked("ерунда получилась") is None  # а это уже может быть о чём угодно
    assert home.say("перерисуй, не то получилось")[0][0] == "draw" and "не понравилось" in home.questions[1]


@pytest.mark.parametrize("heard", ["не то получилось", "пусть он идёт"])
def test_model_does_not_retell_a_correction(home, heard):
    """Тот же случай дальше: модель позвала лампу словами «жираф ест листья на поле» — и вышла та же картинка."""
    home.answers = [GIRAFFE, WALKS]
    home.say("нарисуй на лампе жирафа")
    home.clock.go(station_light.NEAR_S + 30)
    assert home.light.asked(heard) is None
    home.light.answer(station_light.Order("effect", "жираф ест листья на поле"))
    assert "жираф ест листья на поле" not in home.questions[1] and '"does": "eat"' in home.questions[1]


def test_corrections_are_remembered_when_drawn_anew(home):
    home.answers = [GIRAFFE, WALKS, FLIES]
    for phrase in ("нарисуй на лампе жирафа", "пусть он идёт", "не похоже"):
        home.say(phrase)
    assert home.questions[2].startswith("Нарисуй: жирафа. Человек уточнил: пусть он идёт.")
    assert home.light._book["shown"]["asked"] == "жирафа"


def test_new_wish_forgets_old_failures(home):
    home.answers = [GIRAFFE, WALKS, FLIES, GIRAFFE]
    for phrase in ("нарисуй на лампе жирафа", "плохо", "нарисуй единорога", "перерисуй"):
        home.say(phrase)
    assert home.questions[3].startswith("Нарисуй: единорога.") and '"does": "eat"' not in home.questions[3]


def test_ready_picture_is_drawn_anew_by_its_name(home):
    home.answers = [GIRAFFE]
    home.say("покажи на лампе снеговика")
    home.say("некрасиво, переделай")
    assert home.questions[0].startswith("Нарисуй: Снеговик.") and "на лампе было «Снеговик»" in home.questions[0]


def test_after_the_picture_appears_the_talk_is_about_it(home):
    """Рисует колонка дольше, чем ждут: пока она думала, прошло две минуты, а «перерисуй» — всё ещё о картинке."""
    def slowly() -> str:
        home.clock.go(station_light.NEAR_S + 60)
        return GIRAFFE

    home.answers = [slowly, WALKS]
    home.say("нарисуй на лампе жирафа")
    home.clock.go(station_light.NEAR_S - 10)
    assert home.say("ерунда")[0] == ("draw", "ерунда")


# ------------------------------------------------------------------ героя нет в наборе: его рисует художник

IRON = '{"name": "Утюг", "who": "утюг", "draw": {"утюг": "steam iron, side view, blue body"}}'
IRON_ALONE = '{"name": "Утюг", "who": "утюг"}'
LETTERS = ('{"name": "Утюг", "who": "утюг", "art": {"paints": {"R": "ff2000"}, "rows": [".RRR.", "RoRoR", "RRRRR", '
           '".R.R."]}}')
FIGURES = [f"hero|утюг|{colour}|.AA./AAAA|{colour}|.AAA./AAAAA" for colour in ("0050ff", "ff0000", "00c814")]


class _Portraitist:
    """Художник без облака: первый его утюг синий, второй — красный, третий — зелёный. ``flat`` — кого он рисовал раньше,
    плоскими, ``articles`` — о ком смотрел снимок, ``sitters`` — с чего рисовал."""

    def __init__(self) -> None:
        self.orders, self.drawn, self.able, self.flat, self.articles, self.sitters = [], {}, True, {}, [], []
        self.hat = "red"  # шапка у папы на снимке, где вся семья
        self.heads = []  # кого просили нарисовать одной головой

    def names(self) -> list:
        return list(self.drawn)

    def known(self, name: str, flat: bool = False):
        return self.drawn.get(name.lower()) or flat and self.flat.get(name.lower()) or None

    def see(self, picture: bytes, words: str) -> Seen:
        if picture.startswith(b"pixels"):  # взял с неё точки: герои уже дома
            for name, paint in ("розовый медведь", "ff3c78"), ("рыжая кошка", "ff5a00"):
                self.drawn[name] = lux.figure_of(f"shaded|{name}|{paint}|AAAA/AAAA|{paint}|AAAAAAAA/AAAAAAAA")
            return Seen("медведь и кошка", "a bear and a cat", Sitter(picture.decode(), False, tuple(self.drawn)))
        if picture.startswith(b"family"):  # кто на нём, скажет и второй раз
            return Seen("семья в шапках", "a family in hats", Sitter(picture.decode(), False, tuple(self.people())))
        return Seen("кот на заборе", "gray cat on a fence", Sitter(picture.decode(), face=False)) if picture else Seen("")

    def people(self, sitter=None) -> list:
        return [{"who": "man", "hat": "santa", "hat_color": self.hat}, {"who": "woman", "hair": "long"}, {"who": "boy"}]

    def draw(self, name: str, look: str, article: str = "", sitter=None, close: bool = False):
        self.orders.append(look)
        self.heads += [name] * close
        self.articles.append(article)
        self.sitters.append(sitter and sitter.picture)
        if self.able:
            self.drawn[name] = lux.figure_of(FIGURES[len(self.orders) - 1])
        return self.drawn.get(name) if self.able else None


@pytest.fixture
def studio(home) -> _Home:
    """Дом, где есть художник."""
    home.artist = _Portraitist()
    home.restarted(artist=home.artist)
    return home


def _iron(home, paint: str) -> bool:
    """На лампе утюг этого цвета."""
    return f"A = rgb({paint})" in home.lamp.source and "sprite hero " in home.lamp.source


def test_unknown_hero_is_drawn_by_the_artist(studio):
    """28.12: «Игорёк туповатый, с каждой просьбой всё хуже» — неизвестного героя модель выкладывала буквами."""
    def pencil() -> str:
        studio.told.append(studio.lamp.source)
        return lux.figure_of(FIGURES[0])

    studio.artist.draw = lambda name, look, *_, **__: (studio.artist.orders.append(look), pencil())[1]
    studio.answers = [IRON]
    assert studio.do("draw", "утюг") in PHRASES["lamp_draw"]
    assert studio.artist.orders == ["steam iron, side view, blue body"] and len(studio.questions) == 1
    waiting, drawing, done = studio.told
    assert waiting in station_light._NEW and "полминуты" in waiting
    assert "sprite hero " in drawing and not _iron(studio, "255, 0, 0") and drawing != studio.lamp.source, "карандаш"
    assert _shown(done, "Утюг") and _iron(studio, "0, 80, 255")


PONY = '{"name": "Пони", "who": "пони", "close": true, "draw": {"пони": "white pony, side view, red mane"}}'


def test_head_alone_when_the_whole_of_him_is_a_blot(studio):
    """01.01 дети просили пони с радужной гривой и четыре раза сказали «переделай»: целиком он в четырнадцати точках —
    пятно. Одна голова — во всю лампу, и дома она лежит отдельно от него самого."""
    studio.answers = [PONY, PONY, '{"name": "Пони", "who": "пони", "does": "jump", "draw": {"пони": "white pony"}}']
    studio.do("draw", "пони")
    assert studio.artist.heads == ["пони крупно"] and studio.artist.orders == ["white pony, side view, red mane"]
    assert "sprite hero_right" in studio.lamp.source and studio.light._book["shown"]["sheet"]["close"] is True
    studio.clock.go(station_light.FRESH_S + 1)
    studio.do("draw", "пони")
    assert len(studio.artist.orders) == 1, "второй раз она готова"
    assert "у этой лампы есть" not in studio.questions[1], "а режиссёру о голове без тела не говорим"
    studio.say("пусть он прыгает")
    assert '"who": "пони", "close": true' in studio.questions[2] and "крупно" not in studio.questions[2]
    assert studio.artist.heads == ["пони крупно"] and studio.artist.orders[1:] == ["white pony"], "прыгает — целиком"


def test_second_time_the_hero_is_ready(studio):
    studio.answers = [IRON, IRON_ALONE, GIRAFFE]
    studio.do("draw", "утюг")
    studio.told.clear()
    studio.clock.go(station_light.FRESH_S + 1)
    studio.do("draw", "утюг")
    assert len(studio.artist.orders) == 1 and len(studio.told) == 1 and _shown(studio.told[0], "Утюг")
    assert "у этой лампы есть: утюг." in studio.questions[1], "и модель о нём знает"


def test_hero_stays_while_the_scene_is_corrected(studio):
    moon = IRON.replace('"who"', '"sky": "moon", "who"')
    fixed = moon.replace("blue body", "blue body, red handle")
    studio.answers = [IRON, moon, fixed]
    studio.say("нарисуй на лампе утюг")
    studio.say("добавь луну")
    assert len(studio.artist.orders) == 1 and _iron(studio, "0, 80, 255") and "prop_crescent_moon" in studio.lamp.source
    studio.told.clear()
    studio.say("пусть ручка будет красной")
    assert studio.artist.orders[1:] == ["steam iron, side view, blue body, red handle"] and _iron(studio, "255, 0, 0")
    assert studio.told[0] in station_light._ANEW


def test_disliked_hero_is_drawn_anew(studio):
    """«Не похож» — это и о нём: он будет другим, даже если лист тот же, и в третий раз тоже."""
    studio.restarted(artist=studio.artist, thinker=lambda question: pytest.fail("рисует художник, а не программа"))
    studio.answers = [IRON] * 3
    studio.say("нарисуй на лампе утюг")
    studio.say("не похоже, перерисуй")
    assert len(studio.artist.orders) == 2 and _iron(studio, "255, 0, 0")
    studio.say("опять не то")
    assert len(studio.artist.orders) == 3 and _iron(studio, "0, 200, 20")


def test_artist_could_not(studio):
    """Облака нет — модель рисует буквами, как умеет, и художника больше не зовут."""
    studio.artist.able = False
    studio.answers = [IRON, IRON, LETTERS]
    studio.do("draw", "утюг")
    assert "«утюг» нет" in studio.questions[1] and '"rows"' in studio.questions[1]
    assert len(studio.artist.orders) == 1 and _iron(studio, "255, 32, 0") and _shown(studio.told[-1], "Утюг")


def test_nobody_could(studio):
    studio.do("color", "красный")
    red = studio.lamp.source
    studio.artist.able, studio.answers = False, [IRON] * 3
    studio.do("draw", "утюг")
    assert studio.told[-1].startswith("Нарисовать это не получилось") and studio.lamp.source == red, "карандаш убран"


def test_home_without_an_artist(home):
    """Ключ только от DeepSeek: рисовать картинки там некому."""
    home.answers = [IRON, LETTERS]
    home.do("draw", "утюг")
    assert '"rows"' in home.questions[1] and len(home.told) == 1 and _iron(home, "255, 32, 0")


def test_model_forgot_to_describe_the_hero(studio):
    studio.answers = [IRON_ALONE, IRON]
    studio.do("draw", "утюг")
    assert "Опиши её в draw" in studio.questions[1] and '"rows"' not in studio.questions[1]
    assert _iron(studio, "0, 80, 255")


def test_by_itself_the_speaker_orders_few_new_heroes(studio, monkeypatch):
    """Картинки под музыку колонка меняет каждые пять минут: на всех новых запаса подписки не хватило бы."""
    monkeypatch.setattr(station_light, "_BY_ITSELF", 1)
    studio.answers = [IRON, IRON.replace("утюг", "самовар"), GIRAFFE]
    assert studio.light.paint("что-нибудь к песне", wake=True) == "" and _iron(studio, "0, 80, 255")
    assert studio.told == [] and studio.artist.orders == ["steam iron, side view, blue body"], "молча"
    assert studio.light.paint("что-нибудь к песне", wake=True) == "" and "Жираф" in studio.lamp.source
    assert len(studio.artist.orders) == 1 and "«самовар» нет" in studio.questions[2]
    studio.clock.go(station_light._DAY_S + 1)
    studio.answers = [IRON.replace("утюг", "самовар")]
    assert studio.light.paint("что-нибудь к песне", wake=True) == ""
    assert len(studio.artist.orders) == 2, "назавтра — снова"


def test_joy_does_not_wait_for_the_artist(studio):
    """«Я получила пятёрку» — картинка к случаю нужна сейчас, а не через полминуты."""
    studio.answers = [IRON, JOY]
    studio.light.moment("щенок радуется", wake=True)
    assert studio.artist.orders == [] and len(studio.questions) == 2


def test_drawn_hero_is_shown_without_the_model(studio):
    studio.artist.draw("утюг", "steam iron")
    studio.answers = [ConnectionError("no route")]
    studio.do("draw", "утюг")
    assert studio.told == ["На лампе — Утюг."] and "sprite big_hero " in studio.lamp.source


def test_artist_is_told_where_the_photo_is(studio):
    """31.12: памятник по памяти вышел неузнаваемым — сначала художник смотрит на снимок в статье."""
    studio.answers = ['{"name": "Маяк", "who": "старый маяк", "draw": {"старый маяк": "lighthouse"}, '
                      '"photo": {"Старый маяк": "Маяк (Архангельск)"}}']
    studio.do("draw", "старый маяк")
    assert studio.artist.orders == ["lighthouse"] and studio.artist.articles == ["Маяк (Архангельск)"]


def test_flat_hero_is_better_than_none(studio):
    """Нарисованный до 31.12 плоским рисуется заново, а не вышло — сойдёт и он."""
    studio.artist.flat["утюг"], studio.artist.able = lux.figure_of(FIGURES[2]), False
    studio.answers = [IRON]
    studio.do("draw", "утюг")
    assert studio.artist.orders == ["steam iron, side view, blue body"] and _iron(studio, "0, 200, 20")


def test_two_new_heroes_at_once(studio):
    both = ('{"name": "Утюг и рубашка", "who": "утюг", "second": "сорочка", '
            '"draw": {"утюг": "iron", "сорочка": "shirt"}}')
    studio.answers = [both]
    studio.do("draw", "как утюг гладит рубашку")
    assert sorted(studio.artist.orders) == ["iron", "shirt"] and "sprite second " in studio.lamp.source
    assert len(studio.told) == 2, "о том, что ждать, — один раз"


# ------------------------------------------------------------------ в чат прислали картинку


def _cat(look: str = "gray cat on a fence", **more: object) -> str:
    """Лист, где кошка с картинки зовётся как готовая: описал её режиссёр, а приметы в имя вписать забыл."""
    return json.dumps({"name": "Кошка на заборе", "who": "кошка", "draw": {"кошка": look}, **more}, ensure_ascii=False)


def _sends(home, picture: bytes, words: str = "") -> str:
    """Картинка из чата и подпись к ней: что ответит лампа."""
    seen = home.light.see(picture, words)
    return home.say(after_picture(seen.line, seen.look, words))[1]


def test_cat_in_the_picture_is_not_any_cat(studio):
    """31.12 хозяин кинул боту картинку: «он должен был по ней нарисовать на лампе». Кошка в наборе есть, а нужна — эта."""
    studio.artist.drawn["кошка"] = lux.figure_of(FIGURES[2])  # и другую когда-то уже рисовали
    studio.answers = [_cat()]
    assert _sends(studio, b"cat.jpg") in PHRASES["lamp_draw"]
    assert studio.artist.orders == ["gray cat on a fence"] and studio.artist.sitters == ["cat.jpg"], "с самой картинки"
    assert _iron(studio, "0, 80, 255") and _shown(studio.told[-1], "Кошка на заборе")
    assert studio.told[0] in station_light._NEW, "новая, а не «рисую заново»"
    assert "Сейчас на лампе" not in studio.questions[0] and "у этой лампы есть" not in studio.questions[0]


def test_picture_without_a_wish_fills_the_lamp(studio):
    """Мужчина с телефоном «кричал» звуковыми волнами, а сам от них стал втрое мельче: без просьбы на лампе один он."""
    extras = {"gives": "sound", "place": "forest", "weather": "snow", "second": "дом", "act": {"does": "говорит"}}
    studio.answers = [_cat(**extras), _cat(does="dance", place="disco")]
    _sends(studio, b"man.jpg")
    assert "prop_" not in studio.lamp.source and "sprite second" not in studio.lamp.source
    alone = studio.lamp.source
    studio.clock.go(station_light.FRESH_S + 1)
    _sends(studio, b"man.jpg", "пусть танцует на дискотеке")
    assert "Просьба к ней: «пусть танцует на дискотеке»" in studio.questions[1] and studio.lamp.source != alone
    assert studio.light._book["shown"]["sheet"]["place"] == "disco", "а попросили — исполнит"


def test_scene_from_a_picture_is_corrected(studio):
    """«Добавь луну» — и та же кошка под луной, а «не похоже» — снова с картинки."""
    studio.answers = [_cat(), _cat(sky="moon"), _cat()]
    _sends(studio, b"cat.jpg")
    studio.say("добавь луну")
    assert len(studio.artist.orders) == 1 and "prop_crescent_moon" in studio.lamp.source and _iron(studio, "0, 80, 255")
    studio.say("не похоже, перерисуй")
    assert studio.artist.sitters == ["cat.jpg"] * 2 and _iron(studio, "255, 0, 0")


def test_sheet_is_mended_and_the_drawing_stays(studio):
    """Лист не сыграть, а кошка уже нарисована: рисовать её второй раз — ещё полминуты."""
    studio.answers = [_cat(place="underwater", show="fire"), _cat(place="underwater")]
    _sends(studio, b"cat.jpg", "под водой, и чтобы горело")
    assert "не видно" in studio.questions[1] and len(studio.artist.orders) == 1 and _iron(studio, "0, 80, 255")


def test_another_picture_is_another_cat(studio):
    """Две картинки подряд: вторая — не поправка к первой."""
    studio.answers = [_cat(), _cat()]
    _sends(studio, b"cat.jpg")
    _sends(studio, b"other cat.jpg")
    assert studio.artist.sitters == ["cat.jpg", "other cat.jpg"] and _iron(studio, "255, 0, 0")
    assert "Сейчас на лампе" not in studio.questions[1]


def test_who_is_added_is_not_drawn_from_the_picture(studio):
    """«И мышку рядом»: с картинки — кошка, а мышь — по словам."""
    studio.answers = [_cat(second="мышь в сапогах", draw={"кошка": "gray cat", "мышь в сапогах": "mouse in boots"})]
    _sends(studio, b"cat.jpg", "и мышку в сапогах рядом")
    assert dict(zip(studio.artist.orders, studio.artist.sitters)) == {"gray cat": "cat.jpg", "mouse in boots": None}


def test_words_after_a_picture_are_about_words(studio):
    studio.answers = [_cat(), IRON]
    _sends(studio, b"cat.jpg")
    studio.clock.go(station_light.FRESH_S + 1)
    studio.do("draw", "утюг")
    assert studio.artist.sitters == ["cat.jpg", None]


def _hat(home) -> str:
    """Какого цвета шапка у папы на лампе."""
    return re.search(r"H = rgb\((.*)\)", home.lamp.source)[1]


def test_everybody_in_the_picture_is_on_the_lamp(studio):
    """01.01: «он не сообразил, что можно на всю поверхность лампы разместить всех четверых». Режиссёр и художник тут ни
    при чём: приметы назвала зрячая модель, а рисует код."""
    assert _sends(studio, b"family.jpg") in PHRASES["lamp_draw"]
    assert studio.questions == [] and studio.artist.orders == []
    assert studio.lamp.source.count("sprite person") == 3 and _hat(studio) == "255, 0, 0"
    assert len(studio.told) == 1 and _shown(studio.told[0], "Семья в шапках")
    assert "сейчас — Семья в шапках" in studio.do("now") or "Семья в шапках" in studio.do("now")


def test_wish_under_the_picture_of_a_family(studio):
    """«Пусть танцуют у ёлки»: о просьбе спросим режиссёра, а людей он не заменит, что бы ни ответил."""
    studio.answers = ['{"name": "С Новым годом!", "does": "dance", "place": "holiday"}']
    _sends(studio, b"family.jpg", "с Новым годом, пусть танцуют у ёлки")
    assert "Нарисуй: с Новым годом, пусть танцуют у ёлки." in studio.questions[0] and '"people"' in studio.questions[0]
    assert "sprite person2" in studio.lamp.source and studio.light._book["shown"]["sheet"]["place"] == "holiday"
    assert _shown(studio.told[-1], "С Новым годом")


def test_director_is_silent_and_the_family_is_on_the_lamp(studio):
    """Просьбу исполнить некому, а снимок-то вот он."""
    studio.answers = ["Не знаю."] * station_light.TRIES
    _sends(studio, b"family.jpg", "в космосе")
    assert "sprite person2" in studio.lamp.source and _shown(studio.told[-1], "Семья в шапках")
    studio.light.director = None
    studio.light.director = lambda question: (_ for _ in ()).throw(RuntimeError("нет денег"))
    studio.lamp.shows(source=DARK)
    _sends(studio, b"family.jpg", "в лесу")
    assert "sprite person2" in studio.lamp.source


def test_family_is_corrected_by_words(studio):
    """«У папы шапка синяя» — и у папы синяя, а остальные те же."""
    studio.answers = [json.dumps({"name": "Семья в шапках", "who": "люди со снимка", "people": [
        {"who": "man", "hat": "santa", "hat_color": "blue"}, {"who": "woman", "hair": "long"}, {"who": "boy"}]},
        ensure_ascii=False)]
    _sends(studio, b"family.jpg")
    studio.say("у папы шапка синяя, поправь")
    assert len(studio.questions) == 1 and _hat(studio) == "0, 70, 255" and studio.lamp.source.count("sprite person") == 3


def test_family_does_not_look_alike(studio):
    """«Не похоже»: посмотреть на снимок ещё раз. Увидел то же — пусть скажут, что не так."""
    _sends(studio, b"family.jpg")
    studio.say("не похоже, перерисуй")
    assert studio.told[-1] == station_light._SAME and _hat(studio) == "255, 0, 0" and studio.questions == []
    studio.artist.hat = "green"
    studio.say("не похоже, перерисуй")
    assert _hat(studio) == "0, 200, 20" and "Семья в шапках" in studio.told[-1] and studio.artist.orders == []


def _pair(home) -> list:
    """Кто с пиксельной картинки на лампе: краска каждого."""
    return [rgb for _, rgb in re.findall(r"palette (drawn\d) \{\n  A = rgb\((.*)\)", home.lamp.source)]


def test_pixel_picture_is_on_the_lamp_as_it_is(studio):
    """01.01: «чот он плохо нарисовал пиксельную картинку». Режиссёр и художник тут ни при чём: точки взяты с неё самой."""
    assert _sends(studio, b"pixels.jpg") in PHRASES["lamp_draw"]
    assert studio.questions == [] and studio.artist.orders == [] and _pair(studio) == ["255, 60, 120", "255, 90, 0"]
    assert len(studio.told) == 1 and _shown(studio.told[0], "Медведь и кошка")


def test_wish_under_a_pixel_picture(studio):
    """«Пусть танцуют под снегом»: лист поправит режиссёр, а герои — те же точки. И «убери медведя» — тоже о них."""
    names = ["розовый медведь", "рыжая кошка"]
    studio.answers = ['{"name": "Танцы", "who": "медведь", "does": "dance", "weather": "snow"}',
                      '{"name": "Кошка", "who": "рисунки с картинки", "people": ["рыжая кошка"]}']
    _sends(studio, b"pixels.jpg", "пусть танцуют под снегом")
    assert "розовый медведь" in studio.questions[0] and len(_pair(studio)) == 2 and "1.4 * abs(sin" in studio.lamp.source
    assert studio.light._book["shown"]["sheet"]["people"] == names and studio.light._book["shown"]["sheet"]["weather"] == "snow"
    studio.say("убери медведя")
    assert _pair(studio) == ["255, 90, 0"] and studio.artist.orders == [], "кошка — та же самая"


def test_hero_of_a_pixel_picture_plays_in_another_scene(studio):
    """Взяли его отдельно — рисунок тот же: описания режиссёра художнику не понадобились."""
    studio.answers = [json.dumps({"name": "На санках", "who": "рыжая кошка", "does": "ride", "draw": {"рыжая кошка": "cat"}},
                                 ensure_ascii=False)]
    _sends(studio, b"pixels.jpg")
    studio.say("пусть кошка едет на санках, а медведя убери")
    assert studio.artist.orders == [] and "A = rgb(255, 90, 0)" in studio.lamp.source and "sprite hero" in studio.lamp.source


def test_pixel_picture_does_not_look_alike(studio):
    """Точки и так те же: «не похоже» — и за него берётся художник, с той же картинки."""
    bear = {"name": "Медведь", "who": "розовый медведь", "draw": {"розовый медведь": "pink bear in a hood"}}
    studio.answers = [json.dumps(bear, ensure_ascii=False)]
    _sends(studio, b"pixels.jpg")
    studio.say("не похоже, перерисуй")
    assert studio.artist.orders == ["pink bear in a hood"] and studio.artist.sitters == ["pixels.jpg"]
    assert _iron(studio, "0, 80, 255") and _pair(studio) == []


def test_nobody_to_look_at_a_picture(home):
    """Ключа MiniMax нет: смотреть и рисовать некому."""
    assert "ключ" in home.light.see(b"cat.jpg", "").line and not home.light.see(b"cat.jpg", "").look


# ------------------------------------------------------------------ движения нет в наборе: его ставит хореограф

DANCE = ('{"name": "Мурка танцует", "who": "кошка", "does": "dance", "act": {"who": "кошка Мурка", "does": "танцует '
         'гангнам-стайл", "find": "gangnam style dance steps"}}')
STEPS = {"poses": [{"face": "front", "leg1": [4, 7], "leg2": [8, 5]}, {"arm1": [3, 3], "leg1": [4, 6]}]}


class _Choreographer:
    """Хореограф без облака: первый его танец в красном, второй — в зелёном, третий — в синем. А набросок — в сером."""

    def __init__(self) -> None:
        self.asked, self.films, self.forgotten, self.kept, self.able = [], [], [], {}, True
        self.rough = station_film.shoot(station_film.read({**STEPS, "look": {"top": "gray"}}))

    def known(self, order: dict, _screen: dict, now=None):
        return self.kept.get(order["does"]) or (Staged(now, self.films[-1]) if now else None)

    def stage(self, order: dict, asked: str, screen: dict, before=None, said: str = "", draft=None):
        self.asked.append(SimpleNamespace(order=order, asked=asked, screen=screen, before=before, said=said))
        if not self.able:
            return None
        draft(Staged({**order, **STEPS}, self.rough))
        act = {**order, **STEPS, "look": {"top": ("red", "green", "blue")[len(self.films)]}}
        self.films.append(station_film.shoot(station_film.read(act), **screen))
        self.kept[order["does"]] = Staged(act, self.films[-1])
        return self.kept[order["does"]]

    def forget(self, order: dict) -> None:
        self.forgotten.append(self.kept.pop(order["does"], None))


@pytest.fixture
def ballet(home) -> _Home:
    """Дом, где есть хореограф."""
    home.dances = _Choreographer()
    home.restarted(choreographer=home.dances)
    return home


def _dances(home, number: int) -> bool:
    """На лампе танец, поставленный этим по счёту."""
    return home.dances.films[number].sprite("puppet") in home.lamp.source and "sprite hero " not in home.lamp.source


def test_dance_with_a_name_is_staged_by_the_choreographer(ballet):
    """29.12: «мурка танцует гангнам стайл» — и на лампе кошка, которая подпрыгивает."""
    real, seen = ballet.dances.stage, []
    ballet.dances.stage = lambda *asked: (seen.append(ballet.lamp.source), real(*asked))[1]
    ballet.answers = [DANCE]
    assert ballet.do("draw", "как мурка танцует гангнам стайл") in PHRASES["lamp_draw"]
    [call] = ballet.dances.asked
    assert call.order == json.loads(DANCE)["act"] and not call.before
    assert call.asked == "как мурка танцует гангнам стайл"
    waiting, done = ballet.told
    assert waiting in station_light._MOVES and "полминуты" in waiting and "sprite hero " in seen[0], "карандаш"
    assert _dances(ballet, 0) and _shown(done, "Мурка танцует") and len(ballet.questions) == 1


def test_second_time_the_dance_is_ready(ballet):
    ballet.answers = [DANCE, GIRAFFE, DANCE]
    ballet.do("draw", "как мурка танцует гангнам стайл")
    ballet.do("draw", "как жираф ест листья")
    ballet.told.clear()
    ballet.do("draw", "как мурка танцует гангнам стайл")
    assert len(ballet.dances.asked) == 1 and len(ballet.told) == 1 and _dances(ballet, 0)


@pytest.mark.parametrize("sheet", [DANCE, DANCE.partition(', "act"')[0] + "}"])
def test_dance_stays_while_the_scene_is_corrected(ballet, sheet):
    """И если модель вернула его, и если забыла."""
    ballet.answers = [DANCE, sheet.replace('"who"', '"sky": "moon", "who"', 1)]
    ballet.say("нарисуй на лампе как мурка танцует гангнам стайл")
    ballet.dances.kept.clear()  # забыл — а на лампе он есть
    ballet.say("добавь луну")
    assert '"does": "танцует гангнам-стайл"' in ballet.questions[1] and "poses" not in ballet.questions[1]
    assert len(ballet.dances.asked) == 1 and _dances(ballet, 0) and "prop_crescent_moon" in ballet.lamp.source


def test_dance_itself_is_corrected_by_the_choreographer(ballet):
    ballet.answers = [DANCE, DANCE.replace('"find"', '"fix": "руки выше", "find"')]
    ballet.say("нарисуй на лампе как мурка танцует гангнам стайл")
    ballet.say("пусть она поднимет руки повыше")
    fixed = ballet.dances.asked[1]
    assert fixed.order["fix"] == "руки выше" and fixed.before["poses"] == STEPS["poses"] and _dances(ballet, 1)
    assert ballet.told[2] in station_light._MOVES_ANEW
    assert ballet.dances.forgotten == [], "прежний был хорош"


def test_disliked_dance_is_staged_anew(ballet):
    """И во второй раз тоже: программу вместо танца не пишем."""
    ballet.restarted(choreographer=ballet.dances, thinker=lambda question: pytest.fail("ставит хореограф"))
    ballet.answers = [DANCE] * 3
    ballet.say("нарисуй на лампе как мурка танцует гангнам стайл")
    ballet.say("ерунда получилась")
    again = ballet.dances.asked[1]
    assert again.before["look"] == {"top": "red"} and again.said == "ерунда получилась" and _dances(ballet, 1)
    ballet.say("опять не то")
    assert ballet.dances.asked[2].before["look"] == {"top": "green"} and _dances(ballet, 2)
    assert len(ballet.dances.forgotten) == 2


def test_choreographer_could_not(ballet):
    """Поза не вышла — на лампе хотя бы кошка, и ждут его один раз."""
    ballet.dances.able = False
    ballet.answers = [DANCE.replace("Мурка танцует", "НЕ ВИДНО"), DANCE]
    ballet.do("draw", "как мурка танцует гангнам стайл")
    assert len(ballet.dances.asked) == 1 and "sprite hero " in ballet.lamp.source and "puppet" not in ballet.lamp.source
    assert len(ballet.told) == 2 and _shown(ballet.told[1], "Мурка танцует")
    assert "poses" not in json.dumps(ballet.light._book["shown"]["sheet"])


@pytest.mark.parametrize("phrases", [["нарисуй на лампе танец"], ["нарисуй на лампе танец", "ерунда, перерисуй"]])
def test_sheet_corrected_for_another_reason_does_not_stage_the_dance_twice(ballet, phrases):
    ballet.answers = [DANCE.replace("Мурка танцует", "НЕ ВИДНО"), DANCE] * len(phrases)
    for number, phrase in enumerate(phrases, 1):
        ballet.say(phrase)
        assert len(ballet.dances.asked) == number and _dances(ballet, number - 1)


def test_by_itself_the_speaker_stages_nothing_new(ballet):
    """Картинка к песне ждать не может: годится только то, что уже ставили."""
    ballet.answers = [DANCE] * 3
    assert ballet.light.paint("что-нибудь к песне", wake=True) == "" and not ballet.dances.asked
    assert "sprite hero " in ballet.lamp.source and ballet.told == []
    ballet.do("draw", "как мурка танцует гангнам стайл")
    ballet.do("color", "красный")
    assert ballet.light.paint("что-нибудь к песне", wake=True) == "" and _dances(ballet, 0)


def test_first_draft_is_seen_while_the_dance_is_being_corrected(ballet):
    """Взгляд со стороны и поправка — половина ожидания: не смотреть же всё это время на карандаш."""
    seen, shown = [], ballet.lamp.shows
    ballet.lamp.shows = lambda source: (seen.append(source), shown(source))[1]
    ballet.answers = [DANCE]
    ballet.do("draw", "как мурка танцует гангнам стайл")
    pencil, rough, final = seen
    assert "sprite hero " in pencil and ballet.dances.rough.sprite("puppet") in rough and final == ballet.lamp.source
    assert "Мурка танцует" in rough and len(ballet.told) == 2, "о наброске молчим"


def test_draft_does_not_replace_what_was_asked_for_later(ballet):
    real = ballet.dances.stage
    ballet.dances.stage = lambda *asked: (ballet.do("color", "красный"), real(*asked))[1]
    ballet.answers = [DANCE]
    ballet.do("draw", "как мурка танцует гангнам стайл")
    assert "puppet" not in ballet.lamp.source and len(ballet.told) == 1


def test_nobody_waits_for_a_dance_that_is_no_longer_needed(ballet):
    """Пока режиссёр думал, попросили погасить лампу."""
    ballet.answers = [lambda: (ballet.do("off"), DANCE)[1]]
    ballet.do("draw", "как мурка танцует гангнам стайл")
    assert ballet.dances.asked == [] and ballet.told == [] and ballet.lamp.source == DARK


def test_home_without_a_choreographer(home):
    home.answers = [DANCE]
    home.do("draw", "как мурка танцует гангнам стайл")
    assert "sprite hero " in home.lamp.source and len(home.told) == 1 and _shown(home.told[0], "Мурка танцует")


# ------------------------------------------------------------------ узор и прибор: понравился — быстро, нет — подумав

BETTER = RINGS.replace("на воде", "по воде")


@pytest.fixture
def thoughtful(home) -> _Home:
    """Дом, где есть и думающий художник: его вопросы и ответы — отдельно."""
    home.thoughts, home.ideas = [], []

    def think(question: str) -> str:
        home.thoughts.append(question)
        idea = home.ideas.pop(0)
        if isinstance(idea, Exception):
            raise idea
        return idea

    home.restarted(thinker=think)
    return home


def test_pattern_is_redrawn_after_some_thought(thoughtful):
    """Первый узор — через пару секунд. Не понравился — над вторым художник думает, и о том, что ждать, сказано."""
    home = thoughtful
    home.answers, home.ideas = [PATTERN, RINGS, PATTERN], [BETTER]
    home.say("нарисуй на лампе круги на воде")
    assert home.thoughts == []
    home.say("ерунда какая-то")
    assert home.told[1] in station_light._LONG and _shown(home.told[2], "Круги по воде")
    assert RINGS in home.thoughts[0] and "не понравилась" in home.thoughts[0]


@pytest.mark.parametrize("idea", [TimeoutError("150 с"), "Не успел.", BETTER + "// tan("])
def test_quick_painter_finishes_for_the_thoughtful_one(thoughtful, idea):
    """Не додумал или ошибся строкой — ещё минуту думать незачем."""
    home = thoughtful
    home.lamp.faults = {"tan(": FAULT}
    home.answers, home.ideas = [PATTERN, RINGS, PATTERN, BETTER], [idea]
    home.say("нарисуй на лампе круги на воде")
    home.say("перерисуй")
    assert len(home.thoughts) == 1 and _shown(home.told[2], "Круги по воде")


def test_second_failure_goes_to_the_other_artist(thoughtful):
    """Дважды не то — значит, дело не в листе: пусть попробует тот, кто рисует всю картину сам."""
    home = thoughtful
    home.answers, home.ideas = [GIRAFFE, WALKS, FLIES], [BETTER]
    for phrase in ("нарисуй на лампе жирафа", "перерисуй", "опять не то"):
        home.say(phrase)
    assert home.thoughts == ["Нарисуй: жирафа."] and len(home.questions) == 2
    home.say("ерунда")
    assert len(home.questions) == 3 and len(home.thoughts) == 1  # и снова первый


# ------------------------------------------------------------------ с обеих сторон лампы


def _half_lit(home) -> None:
    """Лампа, на которой нарисованное видно с одной стороны, пока его не поставят и на другую."""
    def frame() -> bytes:
        both = "_too {" in (home.lamp.source or "")
        return bytes([40 if x < 16 or both else 0 for _y in range(16) for x in range(32) for _rgb in range(3)])

    home.lamp._frame = frame


def test_picture_is_seen_from_both_sides(home):
    """Прибор нарисован один раз — с другой стороны комнаты лампа тёмная: у художника так вышло пять раз из сорока."""
    _half_lit(home)
    home.answers = [PATTERN, RINGS]
    home.do("draw", "круги на воде")
    assert "layer ring_too {" in home.lamp.source and _shown(home.told[0], "Круги на воде")
    assert "_too" in home.light._book["shown"]["source"]  # такой она и вернётся после «включи»


def test_one_side_is_better_than_nothing(home):
    _half_lit(home)
    home.lamp.faults = {"_too {": FAULT}
    home.answers = [PATTERN, RINGS]
    home.do("draw", "круги на воде")
    assert "layer ring {" in home.lamp.source and "_too" not in home.lamp.source and len(home.told) == 1


def test_old_drawing_is_not_corrected(home):
    home.answers = [GIRAFFE] * 2
    home.say("нарисуй на лампе жирафа")
    for _ in range(int(station_light.FRESH_S // 100) + 1):
        home.clock.go(100)
        home.say("ярче")
    assert home.say("добавь луну")[0] is None
    home.do("draw", "добавь луну")
    assert home.questions[1] == "Нарисуй: добавь луну."


# ------------------------------------------------------------------ запомнить


def test_drawing_is_kept_and_found_by_the_beginning_of_its_name(home):
    home.answers = [GIRAFFE]
    home.do("draw", "как жираф ест листья")
    assert home.do("save") == "Запомнил: Жираф ест листья."
    assert home.do("save") == "Такая картинка у меня уже есть."
    home.do("color", "красный")
    home.restarted()
    assert home.do("draw", "жирафа") == "На лампе — Жираф ест листья." and len(home.questions) == 1
    assert "sprite hero " in home.lamp.source
    assert home.light.names()[0] == "Жираф ест листья"


def test_picture_from_a_phone_is_kept_by_its_name(home):
    """С именем её потом попросят вслух, без имени — просто горит."""
    dots = lux.photo("Барсик", 16, [b"\xff\0\0" * 256])
    assert home.light.hang("", dots) == "На лампе — Картинка с телефона." and "sprite photo " in home.lamp.source
    assert home.light.hang("Барсик", dots).startswith("На лампе — Барсик. Запомнил")
    home.do("color", "синий")
    home.restarted()
    assert home.do("draw", "барсика") == "На лампе — Барсик." and "sprite photo " in home.lamp.source
    assert home.questions == []


def test_how_to_send_a_picture(home):
    home.do("now")  # лампа в доме есть
    order, said = home.say("как тебе передать картинку")
    assert order == ("photo", "") and "«Картинка с телефона»" in said and home.lamp.source is None
    assert "Телеграм" not in said
    home.light.chatty = lambda: True
    assert "в Телеграм, — нарисую по ней" in home.say("как тебе передать картинку")[1]


@pytest.mark.parametrize("asked, name", [
    ("лунную походку", "Лунная походка"), ("Майкла Джексона", "Лунная походка"),
    ("анимацию лунной походки", "Лунная походка"), ("Coffin Dance", "Танец с гробом"),
    ("кофе дэнс", "Танец с гробом"), ("танец с гробом", "Танец с гробом"), ("сикс севен", "Шесть-семь"),
    ("67", "Шесть-семь")])
@pytest.mark.parametrize("deed", ["draw", "effect"])
def test_number_is_shown_without_the_artist(home, deed, asked, name):
    """29.12 «нарисуй лунную походку» просили пять раз подряд: художник такого не нарисует, она нарисована от руки."""
    assert home.do(deed, asked) == f"На лампе — {name}." and home.questions == []


def test_drawing_that_was_kept_is_corrected_too(home):
    home.answers = [GIRAFFE] * 2
    home.say("нарисуй на лампе жирафа")
    home.do("save", "Мой любимец")
    home.say("добавь луну")
    assert '"does": "eat"' in home.questions[1]
    home.do("save", "Любимец под луной")
    home.do("color", "красный")
    assert home.do("effect", "жирафа") in ("На лампе — Мой любимец.", "На лампе — Любимец под луной.")


def test_picture_is_kept_under_the_name_the_person_gave(home):
    assert home.do("save") == "Такая картинка у меня уже есть."  # горит эффект самой лампы
    home.do("color", "красный")
    assert home.do("save") == "Скажи, как её назвать."
    assert home.do("save", "вечерний закат") == "Запомнил: Вечерний закат."
    home.do("off")
    assert home.do("effect", "вечерний закат") == "На лампе — Вечерний закат." and "rgb(204, 0, 0)" in home.lamp.source


def test_drawing_the_model_did_not_name_in_russian(home):
    home.answers = [GIRAFFE.replace("Жираф ест листья", "Giraffe")]
    home.do("draw", "как жираф ест листья")
    assert home.told[0] in PHRASES["lamp_drawn"]
    assert home.do("now") == "На лампе то, что попросили нарисовать: как жираф ест листья."
    assert home.do("save") == "Запомнил: Как жираф ест листья."


# ------------------------------------------------------------------ чья это просьба


def test_after_a_word_about_the_lamp_the_next_is_about_it_too(home):
    light = home.light
    assert light.asked("выключи") is None
    assert light.asked("включи лампу").do == "on"
    home.clock.go(100)
    assert light.asked("выключи").do == "off"
    home.clock.go(121)
    assert light.asked("выключи") is None
    assert light.asked("включи лампу") and light.asked("сколько времени") is None
    assert light.asked("выключи") is None  # уже говорили о другом


def test_picture_without_the_word_lamp_needs_a_lamp_and_a_picture(home):
    assert home.light.asked("включи огонь") is None
    home.do("now")
    assert home.light.asked("включи огонь") == station_light.Order("effect", "огонь", True)
    home.clock.go(200)
    assert home.light.asked("включи жирафа") is None  # такой картинки нет: пусть решает модель
    assert home.light.asked("включи огонь").what == "огонь"


# ------------------------------------------------------------------ тул модели


def _tool(light: Light):
    stand = SimpleNamespace(tools=SimpleNamespace())
    install_tool(stand, light)
    return stand.tools._t_lamp


def test_tool_does_and_says_itself(home):
    lamp = _tool(home.light)
    assert lamp({"do": "color", "what": "тёплый белый"}) == (
        True, {"status": "done", "say": "Лампа горит тёплым белым."})
    assert lamp({"do": "now"}) == (True, {"status": "done", "say": "Лампа горит тёплым белым."})
    assert home.light.asked("выключи").do == "off"  # модель только что говорила с лампой
    assert lamp({"do": "draw", "what": "Снеговик"})[1]["say"] == "На лампе — Снеговик." and not home.questions
    done, answer = lamp({"do": "explode"})
    assert not done and answer["status"] == "rejected"
    assert not lamp({})[0]


def test_model_does_not_wait_for_a_long_search(home, monkeypatch):
    monkeypatch.setattr(station_light, "PATIENCE_S", 0.05)
    found, told = threading.Event(), threading.Event()
    home.restarted(find=lambda _ip: found.wait(10) and home.lamp.url)
    home.light.tell = lambda line: (home.told.append(line), told.set())
    assert _tool(home.light)({"do": "color", "what": "синий"})[1]["say"] == "Ищу лампу, сейчас скажу."
    assert not home.told
    found.set()
    assert told.wait(10) and home.told == ["Лампа горит синим."]


def test_model_is_offered_only_what_the_lamp_can(home):
    home.do("now")
    name, text, schema, _, _ = tool_row(home.light)
    deeds = schema["properties"]["do"]["enum"]
    assert name == "lamp" and all(callable(getattr(home.light, f"_{deed}")) for deed in deeds)
    assert "Комета, Огонь, Дождь, Часы, Дракон дышит огнём, Ёлочка" in text


# ------------------------------------------------------------------ нарисованное руками


def test_drawings_made_by_hand_go_in_turn(home):
    home.lamp.effects += [["drawing-1", "Рыбка Маши"], ["drawing-2", "Ракета"]]
    assert home.say("Покажи наши рисунки") == (None, None)  # лампы в этом доме ещё не видели
    home.do("now")
    order, said = home.say("Покажи наши рисунки")
    assert order == ("exhibit", "") and said == "Показываю ваши рисунки по очереди. Всего их 2."
    (key, shown), = home.lamp.lists
    assert key == home.lamp.now["activePlaylistId"] == "drawings" and shown["name"] == "Наши рисунки"
    assert [entry["presetId"] for entry in shown["entries"]] == ["drawing-2", "drawing-1"]
    assert home.do("effect", "Наши рисунки") == said  # так их просит кнопка на странице


def test_one_drawing_is_shown_by_itself_and_without_any_we_tell_how_to_draw(home):
    assert "Рисовать самим" in home.do("exhibit")
    home.lamp.effects.append(["drawing-1", "Рыбка Маши"])
    assert home.do("exhibit") == "На лампе — Рыбка Маши."
    assert home.lamp.now["activePresetId"] == "drawing-1"


def test_drawing_made_a_minute_ago_goes_before_our_picture_of_that_name(home):
    ours = home.do("effect", "ночник")
    assert home.lamp.source and "Ночник" in ours
    home.clock.go(60)
    home.lamp.effects.append(["drawing-1", "Ночник"])
    home.do("effect", "ночник")
    assert home.lamp.now["activePresetId"] == "drawing-1"


def test_name_of_a_new_drawing_is_known_before_anybody_asks_for_it(home):
    home.do("now")
    assert home.light.asked("покажи рыбку Маши") is None
    home.lamp.effects.append(["drawing-1", "Рыбка Маши"])
    home.light.watch(iter((True, False)).__next__)
    order, said = home.say("Покажи рыбку Маши")
    assert order == ("effect", "рыбку Маши") and said == "На лампе — Рыбка Маши."
    home.lamp.there = False
    home.light.watch(iter((True, False)).__next__)  # лампу выключили из розетки
    assert not any("не отдала" in line for line in home.log)


def test_pictures_in_turn_are_not_only_what_was_drawn_by_hand(home):
    home.lamp.effects += [["drawing-1", "Рыбка"], ["drawing-2", "Ракета"]]
    home.do("exhibit")
    home.do("cycle")
    assert home.lamp.now["activePlaylistId"] == "igor-cycle"


def test_page_knows_where_to_draw_and_what_was_drawn(home):
    home.lamp.effects += [["drawing-1", "Рыбка"], ["drawing-2", "Ракета"]]
    home.do("now")
    home.light.about()  # первый раз спрашивает лампу
    about = home.light.about()
    assert about["studio"] == "http://10.1.1.50/draw"
    assert about["pictures"][:3] == ["Наши рисунки", "Ракета", "Рыбка"]
    home.lamp.weather = {"version": "v0.2.1"}
    home.clock.go(60)
    home.light.about()
    assert home.light.about()["studio"] == ""
    assert home.do("studio") == "Чтобы рисовать руками, лампе нужна новая прошивка."


def test_the_address_is_told_by_its_numbers(home):
    assert home.do("address") == ("Адрес лампы: 10, 1, 1, 50 — четыре числа через точку. А проще — с моей страницы: "
                                  "под лампой там кнопка «Рисовать самим».")
    home.lamp.weather = {"version": "v0.2.1"}
    assert home.do("address") == "Адрес лампы: 10, 1, 1, 50 — четыре числа через точку."


def test_release_without_pictures_has_no_lamp(tmp_path):
    log = []
    assert open_light(tmp_path, log.append, lambda: "") is None and len(log) == 1
    shutil.copytree(ROOT / "assets" / "lamp", tmp_path / "assets" / "lamp")
    assert open_light(tmp_path, log.append, lambda: "").names()[:3] == ["Часы", "Дракон дышит огнём", "Ёлочка"]
    assert lux.load_pictures(tmp_path / "lamp_pictures") == []


# ------------------------------------------------------------------ сама, под то, что вокруг


class _Follower:
    """Тот, кто меняет картинки: запоминает, как часто просили."""

    on, asked, theme = False, None, ""

    def every(self, minutes=None, theme="") -> str:
        self.on, self.asked, self.theme = minutes != 0, minutes, theme
        return "Хорошо."


def test_paints_by_itself_without_a_word(home):
    home.answers = [GIRAFFE]
    assert home.light.paint("жираф ест листья", wake=False) == ""
    assert "Жираф" in home.lamp.source and not home.told
    assert home.say("что на лампе") == (("now", ""), "На лампе — Жираф ест листья.")


def test_does_not_light_what_was_put_out(home):
    home.do("off")
    assert home.light.paint("жираф", wake=False) == "off" and home.lamp.source == DARK
    home.answers = [GIRAFFE]
    assert home.light.paint("жираф", wake=True) == "" and "Жираф" in home.lamp.source  # только что попросили


def test_waits_until_the_asked_picture_is_drawn(home):
    def meanwhile():
        assert home.light.paint("море", wake=True) == "busy"
        return GIRAFFE

    home.answers = [meanwhile]
    assert home.do("draw", "жираф ест листья") in PHRASES["lamp_draw"]
    assert "Жираф" in home.lamp.source and "Жираф" in home.told[-1]


def test_word_of_a_person_is_heard_over_its_own_drawing(home):
    def meanwhile():
        home.do("color", "зелёный")
        return GIRAFFE

    home.answers = [meanwhile]
    assert home.light.paint("жираф", wake=False) == "" and "Жираф" not in home.lamp.source


def test_what_does_not_come_out_is_not_told(home):
    home.answers = ["не лист"] * station_light.TRIES
    assert home.light.paint("жираф", wake=False) == "failed" and not home.told
    for trouble, there in ((OSError("нет сети"), True), (None, False)):
        home.answers, home.lamp.there = [trouble], there
        with pytest.raises(OSError if trouble else station_light.LampError):  # решит тот, кто просил
            home.light.paint("жираф", wake=False)
    assert not home.told


@pytest.mark.parametrize("phrase, minutes", [
    ("обновляй лампу раз в десять минут", 10), ("рисуй под музыку", None), ("больше не меняй картинку", 0)])
def test_how_often_to_change(home, phrase, minutes):
    home.do("on")
    assert home.light.doing() == ""
    home.light.follower = follower = _Follower()
    assert home.say(phrase)[1] == "Хорошо." and follower.asked == minutes
    follower.told = "every 5 min"  # и модель разговора об этом знает
    assert home.light.doing() == "every 5 min"


@pytest.mark.parametrize("what, minutes, theme", [
    ("новогодние картинки", None, "новогодние картинки"), ("5 новогодние картинки", 5, "новогодние картинки"),
    ("10, море и корабли", 10, "море и корабли"), ("3", 3, ""), ("", None, ""), ("0", 0, "")])
def test_what_to_draw_about_comes_after_how_often(home, what, minutes, theme):
    """Так просьбу разбирает код — и так же, на свой лад, её пишет модель."""
    home.light.follower = follower = _Follower()
    assert home.do("follow", what) == "Хорошо." and (follower.asked, follower.theme) == (minutes, theme)


def test_enough_is_for_the_lamp_only_while_it_draws(home):
    home.do("on")
    home.light.follower = _Follower()
    assert home.light.asked("хватит рисовать") is None
    home.light.follower.on = True
    assert home.light.asked("хватит рисовать") == ("follow", "0", True)


@pytest.mark.parametrize("deed, what", [
    ("effect", "огонь"), ("draw", "жираф ест листья"), ("color", "зелёный"), ("text", "привет"), ("put", "привет"),
    ("next", ""), ("cycle", "")])
def test_what_a_person_has_chosen_stays(home, deed, what):
    """28.12: светомузыку, включённую рукой, через пять минут сменила картинка под то, что играет."""
    home.light.follower, home.answers = _Follower(), [GIRAFFE]
    home.do("follow")
    assert home.do(deed, what).endswith("Сам картинки больше не меняю.") and not home.light.follower.on
    assert "больше не меняю" not in home.do(deed, what or "")  # сказано один раз


@pytest.mark.parametrize("deed, what", [("brightness", "50"), ("now", ""), ("draw", "носорог на луне")])
def test_what_is_not_a_choice_does_not_end_the_drawing(home, deed, what):
    home.restarted(model=None).follower = _Follower()  # рисовать новое некому — и выбора не было
    home.light.follower.on = True
    home.do(deed, what)
    assert home.light.follower.on


def test_nobody_to_think_pictures_up(home):
    assert "DeepSeek" in home.do("follow", "5")


# ------------------------------------------------------------------ страница колонки


@pytest.mark.parametrize("asleep", [False, True])
def test_picture_for_the_moment_comes_and_goes_silently(home, asleep):
    """Радость: картинка погостит и уйдёт, а погашенная лампа погаснет снова и включится прежней."""
    home.do("effect", "дождь")
    if asleep:
        home.do("off")
    home.answers = [JOY]
    seen = []
    home.light._pause = lambda seconds: (seen.append((seconds, home.lamp.source)), home.clock.go(seconds))
    home.light.moment("щенок с медалью", wake=True)
    assert (station_light.MOMENT_S, True) in [(seconds, "Щенок" in str(source)) for seconds, source in seen]
    assert not home.told
    if asleep:
        assert home.lamp.source == DARK and home.do("on") in PHRASES["lamp_on"]
    assert home.lamp.now["activePresetId"] == "rain"


@pytest.mark.parametrize("show, title", [
    ("dice 5", "Кубик"), ("coin 1", "Монетка"), ("won", "Победа"), ("figure заяц", "Заяц"), ("figure эхо", "Победа"),
    ("letter Щ", "Буква")])
@pytest.mark.parametrize("asleep", [False, True])
def test_throw_visits_the_lamp_without_the_model(home, asleep, show, title):
    """Кубик покатился, полежал — и на лампе опять то, что было."""
    home.do("effect", "дождь")
    if asleep:
        home.do("off")
    home.answers, seen = [], []
    home.light._pause = lambda seconds: (seen.append((seconds, str(home.lamp.source))), home.clock.go(seconds))
    home.light.glimpse(show, wake=True)
    stays = station_light.GLIMPSE_S * (4 if show.startswith("letter") else 1)
    assert [f'effect "{title}"' in source for seconds, source in seen if seconds == stays] == [True]
    assert not home.told
    if asleep:
        assert home.lamp.source == DARK and home.do("on") in PHRASES["lamp_on"]
    assert home.lamp.now["activePresetId"] == "rain"


@pytest.mark.parametrize("asleep", [False, True])
def test_a_guest_stays_while_he_is_on_the_line(home, asleep):
    """«Позвони Деду Морозу»: он на лампе, пока не положит трубку, а потом — то, что было."""
    home.do("effect", "дождь")
    if asleep:
        home.do("off")
    seen, talk = [], [True] * 3
    home.light._pause = lambda seconds: (seen.append((seconds, str(home.lamp.source))), home.clock.go(seconds))
    home.light.guest({"name": "Дед Мороз", "who": "Дед Мороз", "weather": "snow"}, True,
                     lambda: bool(talk and talk.pop()))
    assert ['effect "Дед Мороз"' in source for seconds, source in seen if seconds == 1.0] == [True] * 3
    if asleep:
        assert home.lamp.source == DARK and home.do("on") in PHRASES["lamp_on"]
    assert home.lamp.now["activePresetId"] == "rain" and not home.told


def test_picture_for_the_moment_gives_way(home):
    home.answers = [JOY]
    home.light._pause = lambda seconds: seconds == station_light.MOMENT_S and home.do("color", "зелёный")
    home.light.moment("щенок с медалью", wake=True)
    assert home.lamp.source == lux.fill((0, 255, 0)).strip()  # попросили другое: возвращать нечего


@pytest.mark.parametrize("trouble", ["ночь", "нет лампы", "модель молчит"])
def test_picture_for_the_moment_may_not_come(home, trouble):
    home.do("off")
    before, home.answers = home.lamp.source, [OSError("нет сети")] if trouble == "модель молчит" else [JOY]
    home.lamp.there = trouble != "нет лампы"
    home.light.moment("щенок с медалью", wake=trouble != "ночь")
    assert home.lamp.source == before and not home.told and "к случаю не" in home.log[-1]


@pytest.mark.parametrize("changed", ["адрес", "просьба", "пропала"])
def test_return_from_a_moment_reaches_the_lamp_again(home, changed):
    """Связь ушла ровно на возврате. Пока её нет, очередь не запираем, старую просьбу не навязываем."""
    home.do("effect", "дождь")
    home.answers = [JOY]
    waits = []

    def pause(seconds):
        home.clock.go(seconds)
        if seconds == station_light.MOMENT_S:
            home.lamp.there = False
        if seconds in station_light.SHOW_AGAIN_S:
            waits.append(seconds)
            if changed == "пропала":
                return
            home.lamp.url, home.lamp.there = "http://10.1.1.52", True
            if changed == "просьба":
                home.do("effect", "комета")

    home.light._pause = pause
    home.light.moment("щенок", wake=True)
    if changed == "пропала":
        assert waits == list(station_light.SHOW_AGAIN_S) and not home.told
    else:
        assert waits == [station_light.SHOW_AGAIN_S[0]]
        assert home.lamp.now["activePresetId"] == ("comet" if changed == "просьба" else "rain")


def test_return_retries_the_command_not_only_the_status(home):
    home.answers = [JOY]
    calls = []

    def drop_once(method, url, *more):
        if "/presets/noise-fire/" in url:
            calls.append(url)
            if len(calls) == 1:
                raise TimeoutError
        return home.lamp(method, url, *more)

    home.light._transport = drop_once
    home.light.moment("щенок", wake=True)
    assert len(calls) == 2 and home.lamp.now["activePresetId"] == "noise-fire"


@pytest.mark.parametrize("manual", ["off", "preset", "stream"])
def test_return_respects_the_switch_on_the_lamp_itself(home, manual):
    home.lamp.power = {"on": True}
    home.answers = [JOY]

    def pause(seconds):
        if seconds == station_light.MOMENT_S:
            if manual == "preset":
                home.lamp.shows(preset="rain")
            elif manual == "off":
                home.lamp.power["on"] = False
            else:
                home.lamp.streaming = True
        home.clock.go(seconds)

    home.light._pause = pause
    home.light.moment("щенок", wake=True)
    assert home.lamp.now["activePresetId"] == ("rain" if manual == "preset" else None)
    assert home.lamp.power["on"] == (manual != "off")
    assert home.lamp.streaming == (manual == "stream")


def test_moment_does_not_replace_the_remembered_picture_on_a_lamp_with_power(home):
    home.lamp.power = {"on": True}
    home.do("effect", "дождь")
    home.do("off")
    home.answers = [JOY]
    home.light.moment("щенок", wake=True)
    assert not home.lamp.power["on"]
    home.restarted()
    assert home.do("on") in PHRASES["lamp_on"] and home.lamp.now["activePresetId"] == "rain"


@pytest.mark.parametrize("second", [GIRAFFE, OSError("модель не ответила")])
def test_two_moments_remember_the_picture_before_both(home, second):
    home.answers = [JOY, second]
    visits = []

    def pause(seconds):
        home.clock.go(seconds)
        if seconds == station_light.MOMENT_S:
            visits.append(home.lamp.source)
            if len(visits) == 1:
                home.light.moment("жираф", wake=True)

    home.light._pause = pause
    home.light.moment("щенок", wake=True)
    assert "Щенок" in visits[0]
    if second == GIRAFFE:
        assert "Жираф" in visits[1]
    assert home.lamp.now["activePresetId"] == "noise-fire" and not home.told


def _seen(home) -> dict:
    """Страница спросила, лампа ответила — и страница спросила снова."""
    home.clock.go(station_light.GLANCE_S + 1)
    home.light.about()
    return home.light.about()


def test_page_sees_the_lamp(home):
    assert home.light.about() is None and home.light.frame() == b""  # лампы в доме ещё не было
    home.do("effect", "огонь")
    seen = _seen(home)
    assert seen["there"] and seen["on"] and seen["name"] == "Огонь" and seen["brightness"] == 33 and not seen["follow"]
    assert "Ёлочка" in seen["pictures"] and "Огонь" in seen["pictures"] and len(home.light.frame()) == 1536
    home.do("brightness", "50")
    assert home.light.about()["brightness"] == 50  # сразу, а не когда лампа ответит
    home.do("off")
    assert not home.light.about()["on"] and not _seen(home)["on"]


def test_page_does_not_wait_for_a_lamp_without_power(home):
    home.do("on")
    home.lamp.there = False
    seen, searches = _seen(home), home.searches
    assert not seen["there"] and not seen["on"] and home.light.frame() == b"" and home.searches == searches


def test_page_sees_what_is_being_drawn(home):
    home.do("on")
    home.answers = [lambda: (home.told.append(home.light.about()["painting"]), GIRAFFE)[1]]
    home.do("draw", "жираф ест листья")
    assert home.told[0] == "жираф ест листья" and home.light.about()["painting"] == ""
    home.do("save", "")
    assert home.light.about()["pictures"][0] == "Жираф ест листья"  # запомненные — первыми


@pytest.mark.parametrize("deed, whole, can", [
    ("включи лампу", "через час включи лампу", True), ("выключи свет", "в десять выключи свет", True),
    ("включи огонь", "в девять вечера включи огонь", True),
    ("нарисуй на лампе кота", "через час нарисуй на лампе кота", True),
    ("погаси свет", "погаси свет через полчаса", False), ("что горит на лампе", "что горит на лампе через час", False),
    ("включи бубен", "через час включи бубен", False)])
def test_it_knows_what_can_be_put_off(home, deed, whole, can):
    """Таймер сна у лампы свой, а на вопрос она отвечает сразу."""
    assert not home.light.can(deed, whole)  # лампу ещё не видели
    home.say("включи лампу")
    searches = home.searches
    assert home.light.can(deed, whole) is can and home.searches == searches


# ------------------------------------------------------------------ живые картинки


class _Artist:
    """Программа ``fields``: рисует, пока открыт её ввод. Лампа её кадры берёт, если на ней не выбрали другую."""

    def __init__(self, home: "_Home", deaf: bool = False) -> None:
        self.home, self.deaf, self.words, self.asked, self.steps = home, deaf, [], [], []
        self.working, self.stdin, self.until = False, self, []

    def __call__(self, words, **_pipes):
        self.words, self.working = words, True
        return self

    def write(self, line: bytes) -> None:
        name, _seed, *until = line.decode().split()
        self.asked.append(name)
        if name == station_fields.DANCE:  # сначала слушает, есть ли ритм: чужих кадров на лампе ещё нет
            self.home.lamp.streaming, self.until = False, Path(until[0]).read_text(encoding="utf-8")
            return
        self.until = [float(number) for number in until]
        self.home.lamp.streaming = not self.deaf

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.steps.append(self.home.lamp.now["activePresetId"])  # что горит, когда она уходит
        self.home.lamp.streaming = self.working = False

    def poll(self):
        return None if self.working else 0

    def wait(self, _seconds) -> int:
        return 0


@pytest.fixture
def living(home, monkeypatch):
    """Дом, где программа есть, а лампа берёт кадры из сети и умеет выключаться."""
    monkeypatch.setattr(station_fields.Fields, "ready", lambda _self: True)
    monkeypatch.setattr(station_fields.os, "access", lambda *_: True)
    monkeypatch.setattr(station_fields, "threading", SimpleNamespace(Thread=lambda **_: SimpleNamespace(
        start=lambda: None), Event=threading.Event))
    home.artist = _Artist(home)
    home.lamp.power, home.lamp.weather = {"on": True, "offInSeconds": 0}, {"version": "v0.4.0"}

    def restarted(**other) -> Light:
        light = _Home.restarted(home, **other)
        light.fields = station_fields.Fields(home.base, home.log.append, start=home.artist, clock=home.clock,
                                             pause=home.clock.go)
        return light

    home.start_anew = restarted
    restarted()
    home.do("now")  # познакомились: прошивку колонка узнаёт с первой просьбой
    return home


def _look_after(home) -> None:
    """Один круг присмотра."""
    rounds = iter([True, False])
    home.light.watch(lambda: next(rounds))


def test_living_picture_is_drawn_by_the_speaker(living):
    said = "На лампе — Аттрактор Лоренца."
    assert living.say("покажи на лампе аттрактор Лоренца") == (("effect", "аттрактор Лоренца"), said)
    assert living.artist.words[-1] == "10.1.1.50" and living.artist.asked == ["lorenz"]
    assert living.do("now") == "На лампе — Аттрактор Лоренца."
    assert living.say("включи на лампе фрактал")[1] == "На лампе фракталы: сменяются раз в минуту."
    assert living.artist.asked == ["lorenz", "mandelbrot"] and living.artist.steps == []  # программа та же


def test_other_picture_comes_before_the_artist_leaves(living):
    """Уйди она раньше, между двумя картинками мелькнула бы та, что под ними."""
    living.do("effect", "живые кораллы")
    assert living.do("effect", "дождь") == "На лампе — Дождь." and living.artist.steps == ["rain"]
    assert not living.lamp.streaming and living.do("now") == "На лампе — Дождь."


def test_living_picture_comes_back_after_off_and_after_a_restart(living):
    living.do("effect", "светлячки")
    assert living.do("off") in PHRASES["lamp_off"] and not living.lamp.streaming
    living.clock.go(60)
    assert living.do("on") in PHRASES["lamp_on"] and living.lamp.power["on"]
    assert living.artist.asked == ["fireflies"] * 2

    living.lamp.streaming = False  # колонку обновили: программа ушла вместе с ней
    living.start_anew()
    _look_after(living)
    assert living.artist.asked == ["fireflies"] * 3 and living.lamp.streaming


def test_picture_chosen_on_the_lamp_sends_the_artist_away(living):
    living.do("effect", "живые картинки")
    living.clock.go(100)
    living.lamp.shows(preset="rain")
    living.clock.go(100)
    _look_after(living)
    assert len(living.artist.steps) == 1 and living.do("now") == "На лампе — Дождь."
    _look_after(living)
    assert living.artist.asked == ["mandelbrot"]  # и сама обратно не приходит


def test_nobody_draws_for_a_dark_lamp(living):
    """Таймер погасил лампу без колонки."""
    living.do("effect", "живые картинки")
    living.lamp.power["on"] = False
    _look_after(living)
    assert living.artist.steps and not living.artist.working
    living.clock.go(100)
    living.do("on")
    assert living.artist.working


def test_drawn_picture_dances(living):
    """Лампа показывает рисунок сама, а танцор ждёт музыку — с той же самой программой."""
    living.answers = [GIRAFFE]
    living.do("draw", "жираф ест листья")
    assert living.artist.asked == ["dance"] and "Жираф" in living.lamp.source
    assert living.artist.until.strip() == living.lamp.source.strip()
    living.clock.go(100)
    _look_after(living)
    assert living.artist.working and living.do("now") == "На лампе — Жираф ест листья."
    living.lamp.streaming = True  # заиграла музыка
    _look_after(living)
    assert living.artist.asked == ["dance"] and living.do("now") == "На лампе — Жираф ест листья."


@pytest.mark.parametrize("deed, what", [
    ("effect", "дождь"), ("effect", "рассвет"), ("color", "синий"), ("text", "привет")])
def test_ready_pictures_colours_and_words_do_not_dance(living, deed, what):
    living.answers = [GIRAFFE]
    living.do("draw", "жираф ест листья")
    living.do(deed, what)
    assert not living.artist.working and living.artist.asked == ["dance"]


def test_dancer_comes_back_after_off_and_after_a_restart(living):
    living.answers = [GIRAFFE]
    living.do("draw", "жираф ест листья")
    living.do("off")
    assert not living.artist.working
    living.clock.go(60)
    living.do("on")
    assert living.artist.working
    living.artist.working = False  # колонку обновили
    living.start_anew()
    _look_after(living)
    assert living.artist.asked == ["dance"] * 3


def test_picture_chosen_on_the_lamp_sends_the_dancer_away(living):
    living.answers = [GIRAFFE]
    living.do("draw", "жираф ест листья")
    living.lamp.shows(preset="rain")
    living.clock.go(100)
    _look_after(living)
    assert not living.artist.working and living.do("now") == "На лампе — Дождь."
    living.start_anew()
    _look_after(living)
    assert living.artist.asked == ["dance"]


def test_dancing_is_turned_off_and_on(living):
    assert living.say("не танцуй")[0] is None  # на лампе не рисунок: просят не её
    living.answers = [GIRAFFE]
    living.do("draw", "жираф ест листья")
    assert _seen(living)["dance"] is True
    assert living.say("не танцуй") == (("dance", "0"), "Хорошо, рисунки под музыку больше не пляшут.")
    assert not living.artist.working and _seen(living)["dance"] is False and "Жираф" in living.lamp.source
    _look_after(living)
    living.start_anew()
    _look_after(living)
    assert not living.artist.working
    living.say("пусть картинка танцует под музыку")
    assert living.artist.working


def test_dancer_yields_to_the_timer(timed):
    timed.answers = [GIRAFFE]
    timed.do("draw", "жираф ест листья")
    paint = [one for one in timed.later if one[0].__name__ == "_paint"]
    paint[0][0](*paint[0][1])
    timed.later = []
    timed.do("effect", "песочные часы")
    assert timed.artist.asked[-1] == "hourglass"
    _wait_for_the_timer(timed)
    assert timed.artist.asked[-1] == "dance" and timed.do("now") == "На лампе — Жираф ест листья."


def test_countdown_is_told_as_of_now(living, monkeypatch):
    """Картинка зажглась вчера, а спросили о ней сегодня. Кнопка на странице — пока Новый год впереди."""
    now = [time.mktime((2026, 12, 28, 12, 20, 0, 0, 0, -1))]
    monkeypatch.setattr(station_fields.time, "time", lambda: now[0])
    assert living.say("покажи на лампе, сколько осталось до Нового года")[1] == (
        "До Нового года три дня одиннадцать часов. Отсчёт — на лампе.")
    assert living.artist.asked == ["newyear"] and "Новогодний отсчёт" in _seen(living)["pictures"]
    now[0] += 86400
    assert living.do("now") == "До Нового года два дня одиннадцать часов. Отсчёт — на лампе."
    now[0] += 30 * 86400
    assert "Новогодний отсчёт" not in _seen(living)["pictures"]


def _today(clock: _Clock) -> float:
    """Время колонки — секундами от 1970 года, как их считает ``time.time``."""
    return 1798000000.0 + clock.now


class _Timer:
    """Таймер колонки: идёт, а потом звонит, пока его не остановят."""

    def __init__(self, clock: _Clock, span: int, rings: int = 5) -> None:
        self.clock, self.span, self.rings, self.due = clock, span, rings, _today(clock) + span

    def __call__(self):
        return (self.due, self.span) if _today(self.clock) < self.due + self.rings else None


@pytest.fixture
def timed(living, monkeypatch):
    """Таймер на пять минут поставлен. ``later`` — тот, кто ждёт, когда он кончится."""
    living.later = []
    monkeypatch.setattr(station_light, "threading", SimpleNamespace(RLock=threading.RLock, Thread=(
        lambda target, args=(), daemon=False: SimpleNamespace(start=lambda: living.later.append((target, args))))))
    monkeypatch.setattr(station_light.time, "time", lambda: _today(living.clock))
    living.timer = living.light.fields.timer = _Timer(living.clock, 300)
    return living


def _wait_for_the_timer(home) -> None:
    (target, args), = (one for one in home.later if one[0].__name__ == "_give_back")
    home.later = []
    target(*args)


def test_lamp_is_lent_to_the_timer_and_comes_back(timed):
    """Песочные часы — гость: отзвонил таймер, и на лампе снова то, что было."""
    timed.do("effect", "дождь")
    assert timed.say("покажи таймер на лампе")[1] == "На лампе песочные часы: пять минут."
    assert timed.artist.asked == ["hourglass"] and timed.artist.until == [timed.timer.due, 300]
    timed.clock.go(100)
    assert timed.do("now") == "На лампе песочные часы: четыре минуты." and timed.light.paint("зима", False) == "busy"
    assert timed.light.about()["name"] == "Песочные часы"
    timed.clock.go(201)
    assert timed.do("now") == "На лампе колокольчик: таймер звонит."
    _wait_for_the_timer(timed)
    assert not timed.artist.working and timed.do("now") == "На лампе — Дождь."
    assert _today(timed.clock) < timed.timer.due + 12


def test_living_picture_and_the_dark_come_back_after_the_timer(timed):
    timed.do("effect", "живые кораллы")
    timed.light.show_timer()
    target, args = timed.later.pop()
    target(*args)  # своим потоком: колонка уже ответила
    assert timed.artist.asked == ["coral", "hourglass"]
    _wait_for_the_timer(timed)
    assert timed.artist.asked == ["coral", "hourglass", "coral"] and timed.artist.working

    timed.do("off")
    timed.light.fields.timer = _Timer(timed.clock, 60)
    timed.do("effect", "песочные часы")
    assert timed.lamp.power["on"]
    _wait_for_the_timer(timed)
    assert not timed.lamp.power["on"] and timed.do("now") == "Лампа не горит."


def test_another_picture_is_not_taken_away_by_the_timer(timed):
    timed.do("effect", "песочные часы")
    timed.do("effect", "огонь")
    began = timed.clock.now
    _wait_for_the_timer(timed)
    assert timed.do("now") == "На лампе — Огонь." and timed.clock.now - began < 5


def test_sand_starts_anew_when_the_timer_is_put_off(timed):
    timed.do("effect", "песочные часы")

    def pause(seconds: float) -> None:
        timed.clock.go(seconds)
        if _today(timed.clock) > timed.timer.due + 2 and timed.light.fields.timer is timed.timer:
            timed.light.fields.timer = _Timer(timed.clock, 60)  # «ещё минуту»

    timed.light._pause = pause  # noqa: SLF001
    _wait_for_the_timer(timed)
    assert timed.artist.asked == ["hourglass"] * 2 and timed.artist.until[1] == 60 and not timed.artist.working


def test_hourglass_without_a_timer_is_a_picture(living):
    assert living.say("включи песочные часы")[1] == (
        "На лампе песочные часы. Поставь таймер — покажут, сколько ему осталось.")
    assert living.artist.until == [] and living.do("now").startswith("На лампе песочные часы.")


@pytest.mark.parametrize("ask", [_look_after, lambda home: home.light.about()])
def test_firmware_is_known_before_the_first_request(living, ask):
    """Колонку обновили, лампу ещё не просили, а кнопки живых картинок на странице уже нужны."""
    living.do("off")
    living.light._keep(version=None)  # noqa: SLF001 — книга выпуска, который прошивку не записывал
    assert "Живые картинки" not in living.light.names()
    living.clock.go(100)
    ask(living)
    assert "Живые картинки" in living.light.names()


@pytest.mark.parametrize("phrase, order", [
    ("включи медитацию", None), ("включи песок", None), ("включи на лампе медитацию", "живые картинки"),
    ("покажи на лампе дым", "цветной дым"), ("включи аттрактор", "странные аттракторы"),
    ("нарисуй на лампе фрактал Мандельброта", "множество мандельброта")])
def test_loose_words_are_about_the_lamp_only_when_it_is_named(living, phrase, order):
    asked, said = living.say(phrase)
    assert (asked is None) == (order is None) and (order is None or order in said.lower()), said


@pytest.mark.parametrize("version", ["v0.3.0", None])
def test_old_lamp_is_not_promised_what_it_cannot_show(living, version):
    living.lamp.weather = {"version": version}
    living.do("now")
    assert "Аттрактор Лоренца" not in living.light.names()
    assert living.say("включи аттрактор Лоренца")[0] is None


def test_lamp_that_does_not_take_frames_is_not_a_success(living):
    living.artist.deaf = True
    assert living.do("effect", "круги на воде") == "Лампа не послушалась. Попробуй ещё раз."
    assert not living.artist.working and living.do("now") == "На лампе — Огонь."


def test_sunrise_sends_the_artist_away(living):
    living.do("effect", "туманность")
    assert living.do("dawn", "600") == "Светает." and not living.artist.working


# ------------------------------------------------------------------ флаги


def test_flag_is_real_and_needs_no_model(home):
    """28.12: модель рисовала флаг полосами, и флаг Японии выходил польским."""
    _, said = home.say("нарисуй на лампе флаг Японии")
    assert said == "На лампе — Флаг Японии." and not home.questions
    assert 'effect "Флаг Японии"' in home.lamp.source and "cloth0_14" in home.lamp.source


def test_flags_of_two_countries_wave_side_by_side(home):
    home.say("нарисуй на лампе флаги России и Китая")
    assert 'effect "Флаг России и флаг Китая"' in home.lamp.source and not home.questions


def test_flag_nobody_knows_is_drawn_by_the_model(home):
    home.answers = ['{"name": "Флаг Хогвартса", "show": "stripes", "paints": ["red", "gold"]}']
    home.say("нарисуй на лампе флаг Хогвартса")
    assert len(home.questions) == 1 and "cloth0_0" not in home.lamp.source


def test_flag_to_guess_does_not_tell_its_name(home):
    """«Угадай флаг»: на лампе флаг, а «что на лампе?» ответа не выдаёт. Потом возвращается прежняя картинка."""
    home.say("включи на лампе ёлочку")
    seen = []
    home.light._pause = lambda seconds: seen.append((home.lamp.source, home.light.do(station_light.Order("now"))))
    home.light.glimpse("flag jp", wake=False)
    source, told = next((source, told) for source, told in seen if "cloth0_0" in (source or ""))
    assert "Япон" not in told and "cloth0_0" not in home.lamp.source


def test_lamp_is_near_when_it_answers_and_is_free(home):
    assert not home.light.near()  # ни разу не отзывалась
    home.say("включи на лампе ёлочку")
    assert home.light.near()
    home.lamp.there = False
    assert not home.light.near()


@pytest.mark.parametrize("phrase", ["раз, два, три, ёлочка, гори!", "Раз 2 3 елочка гори", "ёлочка, зажгись"])
def test_tree_is_lit_up(home, phrase):
    """Ёлка стоит тёмной, и огни бегут по ней снизу вверх, до звезды."""
    home.do("on")
    asked, said = home.say(phrase)
    assert said in PHRASES["lamp_tree"] and 'effect "Огни на ёлке"' in home.lamp.source and not home.questions
    assert home.do("now") == "На лампе — Огни на ёлке."
