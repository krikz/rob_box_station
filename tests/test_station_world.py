"""Который час в другом городе и где уже Новый год — считает код."""
import asyncio
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
import station_midnight  # noqa: E402
import station_world as sw  # noqa: E402

#: Первый город пояса → как его зовёт база поясов: по ней и сверяемся.
IANA = {
    "Петропавловск-Камчатский": "Asia/Kamchatka", "Магадан": "Asia/Magadan", "Владивосток": "Asia/Vladivostok",
    "Якутск": "Asia/Yakutsk", "Иркутск": "Asia/Irkutsk", "Красноярск": "Asia/Krasnoyarsk",
    "Новосибирск": "Asia/Novosibirsk",
    "Омск": "Asia/Omsk", "Екатеринбург": "Asia/Yekaterinburg", "Самара": "Europe/Samara",
    "Астрахань": "Europe/Astrakhan",
    "Волгоград": "Europe/Volgograd", "Москва": "Europe/Moscow", "Калининград": "Europe/Kaliningrad",
    "Токио": "Asia/Tokyo",
    "Сеул": "Asia/Seoul", "Пекин": "Asia/Shanghai", "Сингапур": "Asia/Singapore", "Бангкок": "Asia/Bangkok",
    "Бишкек": "Asia/Bishkek", "Катманду": "Asia/Kathmandu", "Дели": "Asia/Kolkata", "Астана": "Asia/Almaty",
    "Ташкент": "Asia/Tashkent", "Дубай": "Asia/Dubai", "Ереван": "Asia/Yerevan", "Тегеран": "Asia/Tehran",
    "Стамбул": "Europe/Istanbul", "Минск": "Europe/Minsk", "Иерусалим": "Asia/Jerusalem", "Каир": "Africa/Cairo",
    "Афины": "Europe/Athens", "Хельсинки": "Europe/Helsinki", "Берлин": "Europe/Berlin", "Белград": "Europe/Belgrade",
    "Касабланка": "Africa/Casablanca", "Лондон": "Europe/London", "Рейкьявик": "Atlantic/Reykjavik",
    "Сан-Паулу": "America/Sao_Paulo", "Доминикана": "America/Santo_Domingo", "Нью-Йорк": "America/New_York",
    "Лима": "America/Lima", "Чикаго": "America/Chicago", "Мехико": "America/Mexico_City",
    "Денвер": "America/Denver", "Лос-Анджелес": "America/Los_Angeles", "Аляска": "America/Anchorage",
    "Гавайи": "Pacific/Honolulu", "Сидней": "Australia/Sydney", "Брисбен": "Australia/Brisbane",
    "Перт": "Australia/Perth",
    "Веллингтон": "Pacific/Auckland",
}


def _at(*when) -> float:
    return datetime(*when, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def world():
    """Дом — в Москве; ``set`` переводит часы, время — по Гринвичу."""
    now = [_at(2026, 12, 29, 12, 34)]
    made = sw.World(clock=lambda: now[0], home=lambda: 180)
    made.set = lambda *when: now.__setitem__(0, _at(*when))
    made.wait = lambda seconds: now.__setitem__(0, now[0] + seconds)
    return made


@pytest.mark.parametrize("asked, told", [
    ("сколько времени в Токио", "В Токио сейчас девять тридцать четыре вечера. Это на шесть часов больше, чем у нас."),
    ("Который час во Владивостоке?",
     "Во Владивостоке сейчас десять тридцать четыре вечера. Это на семь часов больше, чем у нас."),
    ("сколько сейчас времени в нью-йорке",
     "В Нью-Йорке сейчас семь тридцать четыре утра. Это на восемь часов меньше, чем у нас."),
    ("время в Дели", "В Дели сейчас шесть ноль четыре вечера. Это на два часа тридцать минут больше, чем у нас."),
    ("в Пекине который час", "В Пекине сейчас восемь тридцать четыре вечера. Это на пять часов больше, чем у нас."),
    ("сколько времени в Сочи", "В Сочи сейчас три тридцать четыре дня. Столько же, сколько у нас."),
    ("который час в Ростове-на-Дону", "В Ростове-на-Дону сейчас три тридцать четыре дня. Столько же, сколько у нас."),
    ("который час на Камчатке",
     "На Камчатке сейчас двенадцать тридцать четыре ночи, уже завтра. Это на девять часов больше, чем у нас."),
    ("сколько времени в Америке",
     "В Нью-Йорке — семь тридцать четыре утра, а в Лос-Анджелесе — четыре тридцать четыре утра."),
    ("какая разница во времени с Новосибирском", "Там на четыре часа больше, чем у нас."),
    ("когда Новый год во Владивостоке",
     "Во Владивостоке Новый год наступит послезавтра в пять вечера по нашему времени."),
    ("во сколько в Токио наступит Новый год",
     "В Токио Новый год наступит послезавтра в шесть вечера по нашему времени."),
    ("где уже Новый год?", "Пока нигде. Раньше всех его встретят на островах Кирибати: послезавтра в час дня по нашему "
                           "времени.")])
def test_what_time_it_is_there(world, asked, told):
    """29.12 модель о Токио: «почти половина десятого вечера — девятого часа нет, скоро девять»."""
    assert world.asked(asked) == told


@pytest.mark.parametrize("asked", ["сколько времени", "который час", "сколько времени в дороге", "а в Лондоне?", "",
                                   "какая погода в Токио", "когда Новый год", "расскажи про Новый год в Японии",
                                   "сколько времени лететь в Токио"])
def test_the_rest_is_for_others(world, asked):
    assert world.asked(asked) == ""


def test_and_in_london(world):
    assert world.asked("сколько времени в Токио")
    assert world.asked("а в Лондоне?").startswith("В Лондоне сейчас двенадцать")
    assert world.asked("а в Париже").startswith("В Париже сейчас час тридцать четыре дня")
    assert not world.asked("включи свет") and not world.asked("а в Лондоне?"), "говорили о другом"
    assert world.asked("сколько времени в Токио")
    world.wait(sw.NEAR_S + 1)
    assert not world.asked("а в Лондоне?")


def test_where_the_new_year_is_already(world):
    world.set(2026, 12, 31, 15, 20)
    told = world.asked("где уже наступил Новый год")
    assert told.startswith("Уже наступил на островах Кирибати, ") and "Якутске" in told
    assert told.endswith("Следующий — в Иркутске, Улан-Удэ и Китае: через сорок минут.")
    assert world.asked("когда Новый год в Иркутске") == (
        "В Иркутске Новый год наступит сегодня в семь вечера по нашему времени. Осталось сорок минут.")
    assert world.asked("когда новый год на Камчатке") == "На Камчатке Новый год уже наступил!"
    world.set(2027, 1, 1, 9, 59)
    assert world.asked("где ещё не наступил новый год").endswith("Следующий — на Гавайях: через минуту.")
    world.set(2027, 1, 1, 10, 0)
    assert world.asked("где уже новый год") == "Новый год уже везде, даже на Гавайях!"


def test_every_place_is_found_in_any_case():
    seen: dict = {}
    for zone in sw.ZONES:
        for name in zone.names:
            assert sw.find(name) is zone, name
            seen.setdefault(name, []).append(zone)
    assert not [name for name, zones in seen.items() if len(zones) > 1] and len(seen) > 250
    for where, name in (("в Орле", "Орёл"), ("в Нижнем Новгороде", "Нижний Новгород"), ("в Великом Устюге",
                                                                                        "Великий Устюг"),
                        ("в Петропавловске-Камчатском", "Петропавловск-Камчатский"), ("на Бали", "Бали"),
                        ("в Перми", "Пермь"), ("в Твери", "Тверь"), ("в Риме", "Рим"), ("в Лос-Анджелесе",
                                                                                        "Лос-Анджелес")):
        assert sw.find(where) and name in sw.find(where).names, where


@pytest.mark.parametrize("city, name", IANA.items())
def test_zones_are_right_all_the_year_round(city, name):
    """Сверка с настоящей базой поясов: каждый третий день двух лет и каждый час вокруг переходов."""
    zoneinfo = pytest.importorskip("zoneinfo")
    try:
        real = zoneinfo.ZoneInfo(name)
    except zoneinfo.ZoneInfoNotFoundError:
        pytest.skip("базы поясов здесь нет")
    zone, moment = sw.find(city), datetime(2026, 1, 1, 12)
    if city == "Касабланка":  # с двадцатого сентября 2026 года Марокко живёт по Гринвичу
        moment = datetime(2026, 10, 1, 12)
    while moment < datetime(2027, 12, 31):
        shift = moment.replace(tzinfo=timezone.utc).astimezone(real).utcoffset()
        assert zone.shift(moment) == shift, (city, moment)
        moment += timedelta(hours=67)
    if zone.summer:
        for year in (2026, 2027):
            for turn in sw._SUMMER[zone.summer]:
                around = sw._turn(year, *turn) - timedelta(minutes=0 if zone.summer == "eu" else zone.minutes)
                for minutes in (-61, -1, 1, 61):
                    at = around + timedelta(minutes=minutes)
                    assert zone.shift(at) == at.replace(tzinfo=timezone.utc).astimezone(real).utcoffset(), (city, at)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="на Windows нет tzset")
def test_zone_written_for_the_clock_means_the_same(monkeypatch):
    """Пояс, который колонка ставит часам, — тот же, что и в таблице: два года и каждый переход."""
    try:
        for zone in sw.ZONES:
            monkeypatch.setenv("TZ", sw.posix(zone))
            time.tzset()
            moments = [datetime(2026, 1, 1, 12) + timedelta(hours=67 * step) for step in range(261)]
            for year in (2026, 2027):
                for turn in sw._SUMMER.get(zone.summer, ()):
                    around = sw._turn(year, *turn) - timedelta(minutes=0 if zone.summer == "eu" else zone.minutes)
                    moments += [around + timedelta(minutes=minutes) for minutes in (-61, -1, 1, 61)]
            for moment in moments:
                gone = time.localtime(moment.replace(tzinfo=timezone.utc).timestamp()).tm_gmtoff
                assert timedelta(seconds=gone) == zone.shift(moment), (zone.names[0], sw.posix(zone), moment)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_zones_of_the_page_and_of_the_lamp_keep_their_names():
    """Страница настроек и лампа узнают пояс по строке — своя, пусть и о том же, им чужая."""
    import station_setup

    ours = {sw.posix(zone) for zone in sw.ZONES}
    assert set(station_setup.TIMEZONES) <= ours
    assert {"EET-2EEST,M3.5.0/3,M10.5.0/4", "EST5EDT,M3.2.0/2,M11.1.0/2", "PST8PDT,M3.2.0/2,M11.1.0/2"} <= ours
    assert sw.posix(sw.find("Дели")) == "LMT-5:30" and sw.posix(sw.find("Лондон")) == "LMT0LST,M3.5.0/1,M10.5.0/2"
    assert sw.named("во владивостоке")[0] == "Владивосток" and sw.named("на луне") == ("", None)


def test_station_answers_by_the_code(monkeypatch):
    said = []

    async def drain():
        pass

    live = types.SimpleNamespace(countdown=station_midnight.Countdown(), world=sw.World(), earcon=lambda: None,
                                 drain=drain,
                                 answer=lambda asked, told: said.append(told))
    monkeypatch.setattr(sh, "log", lambda line: None)
    assert asyncio.run(sh.code_command("Игорёк, сколько времени в Токио?", live, None, None, None, None))
    assert said and said[0].startswith("В Токио сейчас ")


@pytest.mark.parametrize("asked", [
    "сколько до нового года во владивостоке", "Сколько времени осталось до Нового года во Владивостоке?",
    "а сколько ещё до нового года там, во Владивостоке?", "во Владивостоке сколько осталось до нового года"])
def test_how_long_till_the_new_year_there(world, asked):
    """30.12 модель решила, что во Владивостоке осталось двадцать минут, а было больше суток."""
    assert world.asked(asked) == ("Во Владивостоке до Нового года — два дня и час: наступит послезавтра в пять вечера "
                                  "по нашему времени.")


def test_and_in_another_city(world):
    """«А в Токио?» — о том, о чём спрашивали только что: о времени или о том, сколько ждать."""
    assert world.asked("а в Токио?") == ""
    assert "до Нового года" in world.asked("а в Токио?", eve=True) and "до Нового года" in world.asked("а в Лондоне?")
    assert "сейчас" in world.asked("сколько времени в Токио") and "сейчас" in world.asked("а в Лондоне?")
    assert world.asked("сколько до нового года на лампе") == ""
    world.set(2026, 12, 31, 14, 0)
    assert world.asked("сколько до нового года во Владивостоке") == "Во Владивостоке Новый год уже наступил!"
