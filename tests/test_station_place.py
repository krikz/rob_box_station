"""Где колонка: «мы приехали в Казань», «мы снова дома» — и что она понимает сама по вайфаю."""
import asyncio
import json
import os
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
import station_place as sp  # noqa: E402
from station_place import Order, Spot  # noqa: E402

HOME, KAZAN, URAL = ("", "MSK-3"), ("Казань", "MSK-3"), ("Екатеринбург", "YEKT-5")
MAP = {
    "Казань": Spot("Казань", minutes=180, outside="минус восемь, небольшой снег"),
    "Екатеринбург": Spot("Екатеринбург", minutes=300, outside="минус пятнадцать, ясно"),
    "Москва": Spot("Москва", minutes=180, outside="ноль, пасмурно"),
    "шерегеш": Spot("Шерегеш", "Кемеровская область", 420, "минус двенадцать, снег"),
    "Турция": Spot("Турция", minutes=180, land=True),
    "Дели": Spot("Дели", minutes=330),
}


class _Trip:
    """Колонка, карта и часы. Дом — в Москве: города не называли, он угадан по поясу."""

    def __init__(self, base: Path, monkeypatch) -> None:
        self.base, self.now, self.log, self.map = base, 1798631100.0, [], dict(MAP)  # 30.12.2026, 11:45 по Гринвичу
        self.bells, self._set = False, monkeypatch.setenv
        self.accept(*HOME)
        self.place = self.restarted()

    def accept(self, city: str, zone: str) -> None:
        self._set("RBX_PLACE", city)
        self._set("RBX_TZ", zone)

    def restarted(self) -> sp.Place:
        guess = {"MSK-3": "Москва", "YEKT-5": "Екатеринбург"}.get
        self.place = sp.Place(self.base, self.log.append, look=self._look, accept=self.accept, guess=guess,
                              bells=lambda: self.bells, clock=lambda: self.now, offset=self._offset)
        return self.place

    @staticmethod
    def _offset() -> int:
        hours, _, minutes = os.environ["RBX_TZ"].partition("-")[2].partition(":")
        return 60 * int(hours) + int(minutes or 0)

    def _look(self, said: str):
        if isinstance(self.map, Exception):
            raise self.map
        return self.map.get(said)

    def say(self, phrase: str, **how) -> str:
        order = self.place.asked(phrase, **how)
        return self.place.do(order) if order else ""

    @property
    def here(self) -> tuple:
        return os.environ["RBX_PLACE"], os.environ["RBX_TZ"]


@pytest.fixture
def trip(tmp_path, monkeypatch) -> _Trip:
    monkeypatch.setattr(sp.random, "choice", lambda options: options[0])
    made = _Trip(tmp_path, monkeypatch)
    assert made.place.seen("дом") == ""  # первый запуск: домашнюю сеть запомнила молча
    return made


# ------------------------------------------------------------------ слова


@pytest.mark.parametrize("phrase, order", [
    ("мы приехали в Казань", Order("go", "Казань")), ("Ура, мы наконец-то приехали в Казань!", Order("go", "Казань")),
    ("мы с папой приехали к бабушке в Казань на все праздники", Order("go", "Казань")),
    ("ну вот мы и добрались до Санкт-Петербурга", Order("go", "Санкт-Петербург")),
    ("мы приехали в Ростов-на-Дону в гости", Order("go", "Ростов-на-Дону")), ("мы в Казани", Order("go", "Казань")),
    ("мы сейчас в гостях у дедушки в Туле", Order("go", "Тула")), ("мы у бабушки в Туле", Order("go", "Тула")),
    ("ты теперь в Казани", Order("go", "Казань")),
    ("мы привезли тебя в Казань", Order("go", "Казань")), ("мы приехали под Тулу", Order("go", "Тула")),
    ("мы приехали в Шерегеш кататься на лыжах", Order("go", "шерегеш")),
    ("мы доехали до Шерегеша", Order("go", "шерегеш")), ("мы в городе Плёсе", Order("go", "плесе")),
    ("мы приехали в Красную Поляну", Order("go", "красную поляну")),
    ("мы приехали в Казань, какая тут завтра погода?", Order("go", "Казань", "какая тут завтра погода")),
    ("мы приехали в Казань на неделю, включи музыку", Order("go", "Казань", "включи музыку")),
    ("мы живём в Самаре", Order("live", "Самара")), ("мы переехали в Самару", Order("live", "Самара")),
    ("поменяй город на Самару", Order("live", "Самара")), ("смени город на Шерегеш", Order("live", "шерегеш")),
    ("наш город — Самара", Order("live", "Самара")), ("поменяй город", Order("ask")),
    ("мы приехали к бабушке", Order("ask")), ("мы приехали на дачу", Order("ask")),
    ("мы приехали в Крым", Order("ask")), ("мы приехали на Байкал отдыхать", Order("ask"))])
def test_where_we_are(trip, phrase, order):
    assert trip.place.asked(phrase) == order


@pytest.mark.parametrize("phrase", [
    "мы уже в Казани?", "мы вернулись в Москву", "мы не приехали в Казань", "мы едем в Казань", "мы были в Казани", "когда мы приехали в Казань",
    "папа приехал в Казань", "к нам приехала бабушка из Тулы", "приехала бабушка в гости", "ты живёшь в Москве",
    "ты в Москве", "мы на кухне", "мы в шоке", "мы приехали из магазина", "мы приехали в магазин", "мы приехали",
    "мы переехали в новую квартиру", "мы живём в своём доме", "расскажи про город Казань", "поставь город золотой",
    "какая погода в Казани", "мы дома", "мы вернулись домой", "в каком мы городе", "спокойной ночи", ""])
def test_the_rest_is_not_about_it(trip, phrase):
    assert trip.place.asked(phrase) is None


def test_who_writes_from_afar_did_not_take_the_speaker_along(trip):
    """«Мы приехали в Казань» в чате пишет папа, а колонка дома. Город он сменит, только если прямо попросит."""
    assert trip.place.asked("мы приехали в Казань", writer="Папа") is None
    assert trip.place.asked("поменяй город на Казань", writer="Папа") == Order("live", "Казань")


# ------------------------------------------------------------------ приехали


def test_weather_and_clock_are_local_now(trip):
    trip.bells = True
    assert trip.say("мы приехали в Екатеринбург") == (
        "Запомнил: Екатеринбург. Часы перевёл на два часа вперёд: здесь четыре сорок пять дня. За окном минус "
        "пятнадцать, ясно. Будильники прозвонят по здешним часам. Вернёмся — скажи: «Мы снова дома».")
    assert trip.here == URAL and trip.place.position() == {
        "city": "Екатеринбург", "home": "Москва", "trip": "they took you along"}
    assert trip.say("мы приехали в Казань") == (
        "Запомнил: Казань. Часы перевёл на два часа назад: здесь два сорок пять дня. За окном минус восемь, небольшой "
        "снег. Будильники прозвонят по здешним часам.")
    assert trip.restarted().position()["home"] == "Москва"


def test_town_the_table_does_not_know_is_named_with_its_region(trip):
    """Красных Полян на карте не одна: что нашла, говорит вслух. Пояс — по тамошним часам."""
    assert trip.say("мы приехали в Шерегеш").startswith(
        "Запомнил: Шерегеш, Кемеровская область. Часы перевёл на четыре часа вперёд: здесь шесть сорок пять вечера.")
    assert trip.here == ("Шерегеш", "KRAT-7")
    trip.say("мы приехали в Дели")
    assert trip.here == ("Дели", "LMT-5:30")


def test_big_city_is_known_without_the_map(trip):
    trip.map = OSError("timed out")
    assert trip.say("мы приехали в Казань").startswith("Запомнил: Казань. Время как дома: два сорок пять дня. Вернёмся")
    assert trip.say("мы приехали в Шерегеш") == sp._NO_MAP and trip.here == KAZAN
    assert "«" not in trip.log[-1], "названия — личное, а журнал уходит с жалобой"


def test_same_town_is_not_a_trip(trip):
    assert trip.say("мы в Москве").startswith("Запомнил: Москва. Сейчас два сорок пять дня.")
    assert trip.here == ("Москва", "MSK-3") and not trip.place.away
    assert trip.say("мы живём в Москве") == "Помню: Москва. Сейчас два сорок пять дня. За окном ноль, пасмурно."


def test_new_home_is_not_a_trip(trip):
    trip.say("мы приехали в Казань")
    trip.say("мы переехали в Екатеринбург")
    assert trip.here == URAL and not trip.place.away and trip.place.asked("мы дома") is None


def test_place_without_a_name_is_asked_about(trip):
    """«Мы приехали к бабушке» — а в каком она городе? Ответ говорят без имени колонки."""
    assert trip.say("мы приехали к бабушке") == sp._WHICH[0]
    assert trip.place.asking() and not trip.place.asking()
    assert trip.say("в Турции", called=False) == sp._WHICH[0], "страна — ещё не город"
    assert trip.say("в Красном", called=False) == sp._NOT_FOUND[0]
    assert trip.say("Малиновка", called=False) == sp._GIVE_UP and not trip.place.puzzled
    assert trip.here == HOME


@pytest.mark.parametrize("phrase, called, order", [
    ("Казань", True, Order("go", "Казань")), ("шерегеш", False, Order("go", "шерегеш")), ("шерегеш", True, None),
    ("это под Тулой", True, Order("go", "Тула")), ("не знаю", False, Order("later")), ("да", False, Order("ask", "sure")),
    ("нет, просто роутер новый", False, Order("stay")), ("нет, мы дома", False, Order("stay")),
    ("включи музыку", False, None), ("спокойной ночи", False, None), ("какая погода", False, None),
    ("мы в гостях", False, None)])
def test_answer_to_which_town(trip, phrase, called, order):
    trip.say("мы приехали к бабушке")
    assert trip.place.asked(phrase, called) == order
    trip.now += sp.ASK_S + 1
    assert trip.place.asked(phrase, called) is None, "спрашивали давно"


# ------------------------------------------------------------------ домой


def test_home_network_brings_the_home_clock_back(trip):
    """Сказать, что вернулись, забудут: погода и часы остались бы чужими."""
    trip.place.seen("отель", ask=True)
    trip.say("мы приехали в Екатеринбург")
    assert trip.place.seen("отель") == "" and trip.here == URAL
    assert trip.restarted().seen("дом") == (
        "С возвращением! Снова Москва: два сорок пять дня. Часы перевёл обратно.")
    assert trip.here == HOME and not trip.place.away
    assert trip.place.seen("отель") == "Узнаю этот вайфай: Екатеринбург. Здесь четыре сорок пять дня."
    assert trip.place.away


def test_back_home_may_mean_back_from_a_walk(trip):
    """«Мы дома!» кричат и с порога гостиницы."""
    trip.place.seen("отель", ask=True)
    trip.say("мы приехали в Екатеринбург")
    assert trip.say("мы дома") == "Дом — это снова Москва?" and trip.place.asking()
    assert trip.say("нет", called=False) == "Понял, мы ещё тут: Екатеринбург." and trip.here == URAL
    assert trip.place.asked("мы дома") is None, "второй раз не переспрашивает"
    assert trip.say("мы вернулись в Москву").startswith("С возвращением! Снова Москва")

    trip.say("мы приехали в Екатеринбург")
    assert trip.say("мы вернулись домой") == "Дом — это снова Москва?"
    assert trip.say("да", called=False).startswith("С возвращением!") and trip.here == HOME


def test_phone_that_shares_the_home_network_name_tells_nothing(trip):
    """27.12 раздачу с телефона назвали как домашнюю сеть: по одному имени не понять, где мы."""
    trip.say("мы приехали в Екатеринбург")
    assert trip.restarted().seen("дом") == "" and trip.here == URAL
    trip.say("мы вернулись домой")
    trip.say("да", called=False)
    assert trip.here == HOME and trip.restarted().seen("дом") == "" and trip.here == HOME


def test_new_network_is_a_reason_to_ask_once(trip):
    assert trip.place.seen("отель") == "", "спрашивать некого — и не запоминаем, что спросили"
    assert trip.place.seen("отель", ask=True) == sp._NEW[0] and trip.place.asking()
    assert trip.place.asked("мы приехали").do == "ask"
    assert trip.say("нет", called=False) == sp._STAY[0]
    assert trip.place.seen("отель", ask=True) == "" and trip.here == HOME
    trip.place.seen("кафе", ask=True)
    assert trip.place.seen("кафе", ask=True) == "", "не ответили — второй раз не спрашивает"


def test_another_network_on_a_trip_may_be_home(trip):
    trip.place.seen("отель", ask=True)
    trip.say("мы приехали в Екатеринбург")
    assert trip.place.seen("новый роутер", ask=True) == sp._OTHER[0]
    assert trip.say("дома", called=False).startswith("С возвращением! Снова Москва")


def test_town_written_on_the_page_is_the_truth(trip):
    """Вписали руками — колонка не спорит: ни в домашней сети, ни в чужой."""
    trip.accept("Тверь", "MSK-3")
    assert trip.restarted().seen("дом") == "" and trip.here == ("Тверь", "MSK-3") and not trip.place.away
    trip.place.seen("отель", ask=True)
    trip.accept(*URAL)
    assert trip.place.seen("отель") == "" and trip.place.away and trip.here == URAL
    assert trip.place.seen("дом").startswith("С возвращением! Снова Тверь") and trip.here == ("Тверь", "MSK-3")
    trip.say("мы приехали в Екатеринбург")
    trip.accept("Тверь", "MSK-3")
    trip.place.seen("дом")
    assert not trip.place.away


def test_spoiled_book_is_a_new_book(trip):
    (trip.base / "places.json").write_text("[1, 2", encoding="utf-8")
    assert trip.restarted().seen("дом") == ""
    (trip.base / "places.json").write_text('{"nets": []}', encoding="utf-8")
    assert trip.restarted().seen("дом") == "" and trip.place.position() == {
        "city": "Москва", "guess": "by the time zone, nobody has told you"}


# ------------------------------------------------------------------ карта


@pytest.fixture
def atlas(monkeypatch):
    """Вместо погоды ядра — её словарь мест: одно имя, но место не первое в ответе."""
    rows = [{"name": "Поляна", "latitude": 1.5, "longitude": 2, "country": "Россия"},
            {"name": "Поляна", "latitude": 50, "longitude": 60.25, "country": "Россия", "population": 900,
             "admin1": "Кировская Область"}]
    told = types.SimpleNamespace(asked=[], place=rows[1], body="Сейчас (12:45): минус 6, ощущается как минус 10, снег, "
                                                               "ветер 3 м/с.")

    def forecast(_query, fetch, home):
        told.asked.append(home)
        if not told.place:
            return []
        fetch("https://places/?name=1")
        fetch(f"https://forecast/?latitude={told.place['latitude']}&longitude={told.place['longitude']}")
        return [{"title": "", "body": told.body, "url": ""}]

    core = types.ModuleType("rob_box_core")
    core.weather = types.SimpleNamespace(rows=forecast)
    monkeypatch.setitem(sys.modules, "rob_box_core", core)
    told.fetch = lambda url: {"results": [*rows, told.place]} if "places" in url else {"utc_offset_seconds": 10800}
    return told


def test_spot_on_the_map(atlas):
    assert sp.look("красную поляну", atlas.fetch) == Spot("Поляна", "Кировская область", 180, "минус шесть, снег")
    assert atlas.asked == ["красная поляну"], "падеж имени карта распутает сама, а прилагательное — нет"
    atlas.place = {"name": "Murmansk", "latitude": 7, "longitude": 8, "population": 270000, "country": "Россия"}
    atlas.body = "Сейчас (12:45): 0, ощущается как минус 5, пасмурно, ветер 3 м/с."
    assert sp.look("Мурманске", atlas.fetch) == Spot("Мурманск", "", 180, "ноль, пасмурно")
    atlas.place = {"name": "Турция", "latitude": 7, "longitude": 8, "country": "Турция", "feature_code": "PCLI"}
    assert sp.look("Турция", atlas.fetch).land
    atlas.place = None
    assert sp.look("альпийск", atlas.fetch) is None


@pytest.mark.parametrize("town, region", [
    ({"name": "Шерегеш", "admin1": "Кемеровская Область-Кузбасс", "country": "Россия"}, "Кемеровская область"),
    ({"name": "Анапа", "admin1": "Краснодарский Край", "country": "Россия"}, "Краснодарский край"),
    ({"name": "Ялта", "admin1": "Крым", "country": "Украина"}, "Крым"),
    ({"name": "Гудаури", "admin1": "Мцхета", "country": "Грузия"}, "Грузия"), ({"name": "Лужа"}, "")])
def test_region_as_people_say_it(town, region):
    assert sp._region(town) == region


# ------------------------------------------------------------------ в колонке


class _Live(types.SimpleNamespace):
    def __init__(self, trip, **more) -> None:
        self.lines, self.deeds, self.later = [], [], []
        super().__init__(place=trip.place, _ring=None, waiting=True, earcon=lambda: None, speak=self.lines.append,
                         say_offline=self.lines.append, busy=lambda: False,
                         did=lambda *deed: self.deeds.append(deed[1:3]), **more)

    async def drain(self) -> None:
        pass


def test_station_moves_and_then_does_the_rest(trip, monkeypatch):
    async def follow(deeds, live, *_rest):
        live.later += deeds

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "follow", follow)
    async def no_phone(_text):
        return ""

    live = _Live(trip)

    def hears(text: str) -> bool:
        return asyncio.run(sh.code_command(text, live, None, None, types.SimpleNamespace(handle=no_phone), None))

    assert hears("Игорёк, мы уже в Казани?") is False, "вопрос — модели"
    assert hears("Игорёк, мы приехали в Казань, какая тут завтра погода?")
    assert live.lines[0].startswith("Запомнил: Казань.") and live.later == ["какая тут завтра погода"]
    assert live.deeds == [("home_city", {"do": "go", "town": "Казань"})]
    assert hears("Игорёк, мы приехали на дачу.") and live.lines[-1] == sp._WHICH[0]


def test_tool_of_the_model_goes_the_same_way(trip):
    stand, writer = types.SimpleNamespace(tools=types.SimpleNamespace()), [""]
    sp.install_tool(stand, trip.place, lambda: writer[0])

    def called(**args):
        return asyncio.run(stand.tools._t_home_city(args))

    done, told = called(do="came", town="Екатеринбург")
    assert done and told["say"].startswith("Запомнил: Екатеринбург.") and trip.here == URAL
    assert called(do="came")[1]["say"] == sp._WHICH[0]
    assert not called(do="fly", town="Казань")[0]
    writer[0] = "Папа"
    assert not called(do="came", town="Казань")[0] and trip.here == URAL


@pytest.mark.parametrize("hour, greeted, told", [(12, True, 1), (12, False, 0), (3, True, 1)])
def test_station_asks_where_it_is_only_those_who_are_near(trip, monkeypatch, hour, greeted, told):
    """Спрашивает сразу после приветствия: ночью тоже — колонку только что включили."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "отель", "ip": "10.0.0.2"})
    monkeypatch.setattr(sh.time, "localtime", lambda *_: types.SimpleNamespace(tm_hour=hour))
    live, expected, naps = _Live(trip), [], []

    async def pause(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) > 3:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sh.place_keeper(live, greeted, lambda: expected.append(1), pause, clock=lambda: sum(naps)))
    assert len(live.lines) == len(expected) == told and naps[0] == sh.NET_SOON_S


def test_settling_in_changes_the_clock_and_the_lamp(tmp_path, monkeypatch):
    for name in ("RBX_PLACE", "RBX_TZ", "TZ"):
        monkeypatch.setenv(name, "MSK-3")
    log, lamp = [], []
    monkeypatch.setattr(sh, "log", log.append)
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(sh.time, "tzset", lambda: None, raising=False)
    light = types.SimpleNamespace(new_timezone=lambda: lamp.append(os.environ["TZ"]))
    sh.settle_in("Казань", "MSK-3", light)
    assert not lamp
    sh.settle_in("Омск", "OMST-6", light)
    assert lamp == ["OMST-6"] and json.loads(sh.SETTINGS.read_text(encoding="utf-8")) == {
        "RBX_PLACE": "Омск", "RBX_TZ": "OMST-6"}
    from station_setup import mask_speech

    assert "Омск" not in mask_speech("\n".join(log))


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="на Windows нет tzset")
def test_clock_of_this_process_really_moves(tmp_path, monkeypatch):
    for name in ("RBX_PLACE", "RBX_TZ", "TZ"):
        monkeypatch.setenv(name, "MSK-3")
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    try:
        sh.set_timezone()
        place = sp.Place(tmp_path, lambda line: None, look=lambda said: MAP["шерегеш"], accept=sh.settle_in)
        assert "Часы перевёл на четыре часа вперёд" in place.do(Order("go", "шерегеш"))
        assert time.localtime().tm_gmtoff == 7 * 3600
    finally:
        monkeypatch.undo()
        time.tzset()


def test_map_is_not_waited_for_too_long(monkeypatch):
    now = [0.0]

    class _Answer:
        def __enter__(self):
            now[0] += 7
            return self

        def __exit__(self, *_):
            pass

        def read(self) -> bytes:
            return b"{}"

    monkeypatch.setattr(sh.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(sh.station_media, "fetch", lambda url, **limits: _Answer())
    monkeypatch.setattr(sh.station_place, "look", lambda said, fetch: [fetch("https://map") for _ in range(5)])
    with pytest.raises(TimeoutError):
        sh.on_the_map("Казань")
    assert now[0] == 14
