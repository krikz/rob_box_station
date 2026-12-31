"""Который час в другом городе — и где уже Новый год. Считает код: 29.12 на «сколько времени в Токио» модель ответила
«почти половина десятого вечера — девятого часа нет, скоро девять».

База часовых поясов на колонке не лежит (мегабайт ради двух вопросов), поэтому поясов здесь столько, сколько о них
спрашивают: города, смещение от Гринвича в минутах и чьё летнее время."""
from __future__ import annotations

import random
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, NamedTuple, Optional

from station_midnight import left_words
from station_when import day_words, hour_words, span_words
from station_words import alike, words_of

_TABLE = """
Петропавловск-Камчатский, Камчатка, Анадырь, Чукотка|720
Магадан, Сахалин, Южно-Сахалинск|660
Владивосток, Хабаровск, Комсомольск-на-Амуре, Уссурийск, Находка, Приморье|600
Якутск, Якутия, Чита, Благовещенск, Нерюнгри|540
Иркутск, Улан-Удэ, Братск, Ангарск, Байкал, Бурятия|480
Красноярск, Новосибирск, Томск, Кемерово, Барнаул, Новокузнецк, Абакан, Норильск, Горно-Алтайск, Алтай, Кузбасс,
Бийск|420
Омск|360
Екатеринбург, Челябинск, Уфа, Пермь, Тюмень, Сургут, Оренбург, Курган, Магнитогорск, Ханты-Мансийск, Нижневартовск,
Новый Уренгой, Салехард, Нижний Тагил, Урал, Башкирия, Стерлитамак, Тобольск|300
Самара, Саратов, Ижевск, Ульяновск, Астрахань, Тольятти, Удмуртия|240
Москва, Санкт-Петербург, Питер, Петербург, Казань, Нижний Новгород, Ростов, Ростов-на-Дону, Краснодар, Сочи, Воронеж,
Волгоград, Мурманск, Архангельск, Крым, Симферополь, Севастополь, Тверь, Тула, Рязань, Калуга, Ярославль, Кострома,
Вологда, Псков, Великий Новгород, Петрозаводск, Сыктывкар, Пенза, Липецк, Тамбов, Курск, Белгород, Орёл, Брянск,
Смоленск, Ставрополь, Махачкала, Грозный, Владикавказ, Нальчик, Элиста, Йошкар-Ола, Чебоксары, Саранск, Киров, Иваново,
Владимир, Череповец, Анапа, Геленджик, Новороссийск, Великий Устюг, Набережные Челны, Татарстан, Дагестан, Чечня,
Карелия|180
Калининград|120
Токио, Япония, Осака, Киото, Сеул, Корея, Пхеньян, Пусан|540
Пекин, Китай, Шанхай, Гонконг, Харбин, Тайвань, Тайбэй, Сингапур, Малайзия, Куала-Лумпур, Филиппины, Манила, Бали,
Перт|480
Бангкок, Таиланд, Тайланд, Пхукет, Паттайя, Вьетнам, Ханой, Хошимин, Нячанг, Джакарта, Индонезия, Камбоджа, Лаос|420
Бишкек, Киргизия, Кыргызстан|360
Катманду, Непал|345
Дели, Индия, Гоа, Мумбаи, Шри-Ланка|330
Астана, Казахстан, Алматы, Алма-Ата, Ташкент, Узбекистан, Самарканд, Душанбе, Таджикистан, Ашхабад, Туркмения,
Мальдивы, Пакистан|300
Дубай, Эмираты, Абу-Даби, Тбилиси, Грузия, Батуми, Ереван, Армения, Баку, Азербайджан, Маврикий, Сейшелы, Оман|240
Тегеран, Иран|210
Стамбул, Турция, Анкара, Анталья, Анталия, Минск, Белоруссия, Беларусь, Гомель, Брест, Багдад, Ирак, Катар, Доха,
Кения, Найроби, Занзибар, Танзания, Мадагаскар|180
Иерусалим, Израиль, Тель-Авив, Хайфа|120|il
Каир, Египет, Хургада, Шарм-эш-Шейх|120|eg
Киев, Украина, Одесса, Харьков, Львов, Хельсинки, Финляндия, Рига, Латвия, Вильнюс, Литва, Таллин, Эстония, Кишинёв,
Молдавия, Бухарест, Румыния, София, Болгария, Варна, Афины, Греция, Крит, Кипр, Лимассол, Бейрут|120|eu
Кейптаун, Йоханнесбург|120
Берлин, Германия, Мюнхен, Гамбург, Франкфурт, Париж, Франция, Ницца, Рим, Италия, Милан, Венеция, Неаполь, Мадрид,
Испания, Барселона, Вена, Австрия, Прага, Чехия, Варшава, Польша, Краков, Гданьск, Будапешт, Венгрия, Белград, Сербия,
Загреб, Хорватия, Черногория, Подгорица, Любляна, Словения, Братислава, Словакия, Стокгольм, Швеция, Осло, Норвегия,
Копенгаген, Дания, Амстердам, Нидерланды, Голландия, Брюссель, Бельгия, Цюрих, Женева, Швейцария, Мальта, Монако,
Ватикан, Албания, Македония|60|eu
Тунис, Алжир|60
Лондон, Англия, Великобритания, Британия, Манчестер, Эдинбург, Шотландия, Дублин, Ирландия, Лиссабон, Португалия|0|eu
Рейкьявик, Исландия, Марокко, Касабланка|0
Рио-де-Жанейро, Бразилия, Сан-Паулу, Буэнос-Айрес, Аргентина, Уругвай|-180
Доминикана, Пунта-Кана, Боливия, Венесуэла, Каракас|-240
Нью-Йорк, Вашингтон, Бостон, Майами, Филадельфия, Детройт, Атланта, Торонто, Монреаль, Флорида|-300|us
Лима, Перу, Колумбия, Богота, Ямайка, Эквадор|-300
Чикаго, Хьюстон, Даллас, Техас, Новый Орлеан|-360|us
Мехико, Мексика, Гватемала, Коста-Рика|-360
Денвер, Колорадо, Солт-Лейк-Сити|-420|us
Лос-Анджелес, Сан-Франциско, Калифорния, Голливуд, Сиэтл, Лас-Вегас, Сан-Диего, Ванкувер|-480|us
Аляска, Анкоридж|-540|us
Гавайи, Гонолулу|-600
Сидней, Мельбурн, Канберра|600|au
Брисбен|600
Веллингтон, Новая Зеландия, Окленд|720|nz
"""
#: Поясов несколько — ответить по краям.
_WIDE = {"америка": ("в Нью-Йорке", "в Лос-Анджелесе"), "сша": ("в Нью-Йорке", "в Лос-Анджелесе"),
         "штаты": ("в Нью-Йорке", "в Лос-Анджелесе"), "канада": ("в Торонто", "в Ванкувере"),
         "австралия": ("в Сиднее", "в Перте"), "сибирь": ("в Омске", "в Иркутске"),
         "дальний восток": ("в Якутске", "на Камчатке"), "россия": ("в Калининграде", "на Камчатке")}
#: Летнее время: с какого дня и по какой (месяц, день недели, который по счёту или −1 — последний, минут от полуночи).
#: Отсчёт — в зимнем времени этого места, а у Европы — по Гринвичу. В южном полушарии лето — с октября по апрель.
_SUMMER = {"eu": ((3, 6, -1, 60), (10, 6, -1, 60)), "us": ((3, 6, 2, 120), (11, 6, 1, 60)),
           "au": ((10, 6, 1, 120), (4, 6, 1, 120)), "nz": ((9, 6, -1, 120), (4, 6, 1, 120)),
           "il": ((3, 4, -1, 120), (10, 6, -1, 60)), "eg": ((4, 4, -1, 0), (10, 3, -1, 1380))}
#: Где Новый год встречают, с востока на запад: пояс и как сказать, где он уже есть.
_PARADE = (("Кирибати", 840, "на островах Кирибати"), ("Веллингтон", None, "в Новой Зеландии"),
           ("Камчатка", None, "на Камчатке и Чукотке"), ("Магадан", None, "в Магадане, на Сахалине и в Сиднее"),
           ("Владивосток", None, "во Владивостоке и Хабаровске"), ("Якутск", None, "в Якутске, Японии и Корее"),
           ("Иркутск", None, "в Иркутске, Улан-Удэ и Китае"),
           ("Новосибирск", None, "в Новосибирске, Красноярске и Таиланде"), ("Омск", None, "в Омске и Бишкеке"),
           ("Екатеринбург", None, "на Урале и в Казахстане"), ("Самара", None, "в Самаре, Ереване и Тбилиси"),
           ("Москва", None, "в Москве, Питере и Стамбуле"), ("Калининград", None, "в Калининграде и Греции"),
           ("Берлин", None, "в Берлине, Париже и Риме"), ("Лондон", None, "в Лондоне и Лиссабоне"),
           ("Бразилия", None, "в Бразилии и Аргентине"), ("Нью-Йорк", None, "в Нью-Йорке и Торонто"),
           ("Чикаго", None, "в Чикаго и Мексике"), ("Лос-Анджелес", None, "в Лос-Анджелесе"),
           ("Гавайи", None, "на Гавайях"))

_ASK = r"(?:(?:а|и|ну|скажи|подскажи|посмотри|узнай|интересно|не знаешь|знаешь) )*"
_WHERE = r"(?P<where>(?:в|во|на) .+?)"
_TIME = re.compile(
    rf"{_ASK}(?:сколько (?:сейчас )?(?:времени|время|часов)|который (?:сейчас |там )?час|какое (?:сейчас )?время"
    rf"|время)(?: сейчас)? {_WHERE}(?: сейчас)?")
_TIME_LAST = re.compile(
    rf"{_ASK}{_WHERE} (?:сейчас )?(?:сколько (?:сейчас )?(?:времени|время)|который (?:сейчас )?час)")
_NEXT = re.compile(rf"(?:а|и|ну а)(?: сейчас)? {_WHERE}(?: сейчас)?")
_APART = re.compile(rf"{_ASK}(?:какая |сколько )?(?:у нас )?разниц[аы] (?:во |по )?(?:времени )?(?:у нас )?(?:с|со) "
                    r"(?P<with>.+)")
_COMES = r"(?:(?:наступит|будет|придет|наступает|встретят|встречают|там) )*"
_NEW_YEAR = re.compile(
    rf"{_ASK}(?:когда|во сколько|через сколько) {_COMES}(?:новый год {_COMES}{_WHERE}"
    rf"|{_WHERE.replace('where', 'there')} {_COMES}новый год)(?: наступит| будет)?")
_PLACES = re.compile(
    rf"{_ASK}(?:где|в каких (?:странах|городах)|у кого|кто)(?: (?:сейчас|уже|там|следующим|следующий|первым|первыми"
    r"|раньше|всех|наступил|наступает|встретили?|встречает|встречают|празднуют|отмечают|самый|еще|не))* новый год"
    r"(?: (?:сейчас|уже|наступил|встретили?|встречают|первым|первыми|раньше|всех|следующим|еще|не))*")
#: «Сколько времени ещё осталось до Нового года там, во Владивостоке?» — без слов, которые ничего не меняют.
_IDLE = frozenset("а и ну же скажи подскажи посчитай интересно знаешь времени часов дней минут осталось остается еще там "
                  "сейчас ждать им примерно".split())
_LEFT = re.compile(rf"(?:сколько|скоро) до нового года {_WHERE}"
                   rf"|{_WHERE.replace('where', 'there')} (?:сколько|скоро) до нового года")
#: Не с большой буквы: «в Ростове-на-Дону», «в Рио-де-Жанейро».
_LITTLE = frozenset("в во на де эш".split())
#: Столько после ответа «а в Лондоне?» — ещё о времени.
NEAR_S = 180.0


class Zone(NamedTuple):
    names: tuple
    minutes: int
    summer: str = ""

    def shift(self, moment: datetime) -> timedelta:
        """На сколько местное время впереди Гринвича в этот миг."""
        return timedelta(minutes=self.minutes + 60 * _is_summer(self, moment))


def _table() -> list:
    zones, row = [], ""
    for line in _TABLE.strip().splitlines():
        row = f"{row} {line}".strip()
        if "|" in line:
            names, minutes, *summer = row.split("|")
            zones.append(Zone(tuple(name.strip() for name in names.split(",")), int(minutes), *summer))
            row = ""
    return zones


ZONES = _table()


def _turn(year: int, month: int, weekday: int, which: int, minutes: int) -> datetime:
    """Миг перехода: «последнее воскресенье марта, час ночи»."""
    if which > 0:
        first = date(year, month, 1)
        day = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (which - 1))
    else:
        last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        day = last - timedelta(days=(last.weekday() - weekday) % 7)
    return datetime(day.year, day.month, day.day) + timedelta(minutes=minutes)


def _is_summer(zone: Zone, moment: datetime) -> bool:
    if not zone.summer:
        return False
    local = moment if zone.summer == "eu" else moment + timedelta(minutes=zone.minutes)
    begin, end = (_turn(local.year, *day) for day in _SUMMER[zone.summer])
    return begin <= local < end if begin < end else not end <= local < begin


def named(where: str) -> tuple:
    """Город или страна в любом падеже: как записаны здесь и их пояс. Нет таких — ``("", None)``."""
    said = words_of(where)
    said = said[1:] if said[:1] and said[0] in ("в", "во", "на") else said
    return next(((name, zone) for zone in ZONES for name in zone.names if alike(words_of(name), said)), ("", None))


def find(where: str) -> Optional[Zone]:
    """Пояс города или страны в любом падеже: «во Владивостоке», «Нью-Йорком»."""
    return named(where)[1]


#: Как эти пояса зовут страница настроек и лампа: чьё у них лето и на сколько минут они впереди Гринвича.
_POSIX = {("", 0): "UTC0", ("", 120): "EET-2", ("", 180): "MSK-3", ("", 240): "SAMT-4", ("", 300): "YEKT-5",
          ("", 360): "OMST-6", ("", 420): "KRAT-7", ("", 480): "IRKT-8", ("", 540): "YAKT-9", ("", 600): "VLAT-10",
          ("", 660): "MAGT-11", ("", 720): "PETT-12", ("eu", 60): "CET-1CEST,M3.5.0,M10.5.0/3",
          ("eu", 120): "EET-2EEST,M3.5.0/3,M10.5.0/4", ("us", -300): "EST5EDT,M3.2.0/2,M11.1.0/2",
          ("us", -480): "PST8PDT,M3.2.0/2,M11.1.0/2"}


def _hours(minutes: int) -> str:
    whole, rest = divmod(abs(minutes), 60)
    return f"{'-' * (minutes < 0)}{whole}{f':{rest:02d}' * bool(rest)}"


def posix(zone: Zone) -> str:
    """Пояс строкой POSIX — часам колонки и лампы: базы поясов у них нет. Знак в ней обратный: ``MSK-3`` — это на три
    часа впереди Гринвича."""
    known, own = _POSIX.get((zone.summer, zone.minutes)), f"LMT{_hours(-zone.minutes)}"
    if known or not zone.summer:
        return known or own
    # на лето часы переводят по зимнему времени места, обратно — уже по летнему; Европа вся разом — по Гринвичу
    late = zone.minutes if zone.summer == "eu" else 0
    turns = [f"M{month}.{which if which > 0 else 5}.{(weekday + 1) % 7}/{_hours(at + late + hour)}"
             for (month, weekday, which, at), hour in zip(_SUMMER[zone.summer], (0, 60))]
    return ",".join((f"{own}LST", *turns))


def _spoken(where: str) -> str:
    """Город, как его назвал человек, но с большой буквы: «во владивостоке» — «Во Владивостоке»."""
    words = [part if part in _LITTLE else part[:1].upper() + part[1:] for part in re.split(r"([ -])", where)]
    return "".join([words[0].capitalize(), *words[1:]])


class World:
    """Вопросы о времени там, где колонки нет. ``home`` — на сколько минут дом впереди Гринвича."""

    def __init__(self, clock: Callable[[], float] = time.time, home: Optional[Callable[[], int]] = None) -> None:
        self._clock, self._told, self._counted = clock, float("-inf"), False
        self._home = home or (lambda: time.localtime(clock()).tm_gmtoff // 60)

    def asked(self, text: str, eve: bool = False) -> str:
        """Ответ — или пусто: спросили о другом или о месте, которого здесь нет. ``eve`` — только что спрашивали,
        сколько до Нового года дома: «а в Лондоне?» — о том же."""
        said, now = " ".join(words_of(text)), self._clock()
        near, self._told = now - self._told < NEAR_S, float("-inf")
        moment = datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None)
        left = self._left(text, said, eve or near and self._counted, moment)
        self._counted = bool(left)
        answer = left or self._time(text, said, near, moment) or self._apart(said, moment) or self._new_year(
            text, said, moment)
        if answer:
            self._told = now
        return answer

    def _named(self, text: str, where: str) -> str:
        """Место словами самого человека: «Нью-Йорке», а не «нью йорке»."""
        found = re.search(r"[\s,-]+".join(map(re.escape, where.split())), text.replace("ё", "е"), re.IGNORECASE)
        return text[found.start():found.end()].lower() if found else where

    def _time(self, text: str, said: str, near: bool, moment: datetime) -> str:
        match = _TIME.fullmatch(said) or _TIME_LAST.fullmatch(said) or (_NEXT.fullmatch(said) if near else None)
        if not match:
            return ""
        where = match["where"]
        wide = next((places for name, places in _WIDE.items() if alike(words_of(name), where.split()[1:])), None)
        if wide:
            told = [f"{place} — {self._clock_of(find(place), moment)}" for place in wide]
            return f"{told[0][0].upper()}{told[0][1:]}, а {told[1]}."
        zone = find(where)
        if not zone:
            return ""
        apart = self._apart_words(zone, moment)
        return f"{_spoken(self._named(text, where))} сейчас {self._clock_of(zone, moment)}. {apart}"

    def _clock_of(self, zone: Zone, moment: datetime) -> str:
        """«Девять тридцать вечера», а дата другая — «час ночи, уже завтра»."""
        there, here = moment + zone.shift(moment), moment + timedelta(minutes=self._home())
        ahead = (there.date() - here.date()).days
        return hour_words(there.hour, there.minute) + {1: ", уже завтра", -1: ", ещё вчера"}.get(ahead, "")

    def _apart_words(self, zone: Zone, moment: datetime) -> str:
        minutes = int(zone.shift(moment).total_seconds() // 60) - self._home()
        if not minutes:
            return "Столько же, сколько у нас."
        return f"Это на {span_words(abs(minutes) * 60)} {'больше' if minutes > 0 else 'меньше'}, чем у нас."

    def _apart(self, said: str, moment: datetime) -> str:
        match = _APART.fullmatch(said)
        zone = find(match["with"]) if match else None
        return self._apart_words(zone, moment).replace("Это на", "Там на", 1) if zone else ""

    # ---------------------------------------------------------------- Новый год

    def _new_year(self, text: str, said: str, moment: datetime) -> str:
        match = _NEW_YEAR.fullmatch(said)
        if match:
            where = match["where"] or match["there"]
            zone = find(where)
            return self._midnight(_spoken(self._named(text, where)), zone, moment) if zone else ""
        return self._parade(moment) if _PLACES.fullmatch(said) else ""

    def _left(self, text: str, said: str, near: bool, moment: datetime) -> str:
        """Сколько там до Нового года. 30.12 модель решила, что во Владивостоке осталось двадцать минут, а было больше
        суток."""
        match = _LEFT.fullmatch(" ".join(word for word in said.split() if word not in _IDLE))
        match = match or (_NEXT.fullmatch(said) if near else None)
        where = match and (match["where"] or match.groupdict().get("there"))
        zone = find(where) if where else None
        if not zone:
            return ""
        eve, named = self._eve(zone, moment), _spoken(self._named(text, where))
        if eve <= moment:
            return f"{named} Новый год уже наступил!"
        here, today = eve + timedelta(minutes=self._home()), moment + timedelta(minutes=self._home())
        return (f"{named} до Нового года — {left_words(int((eve - moment).total_seconds()))}: наступит "
                f"{day_words(here.date(), today.date())} в {hour_words(here.hour, here.minute)} по нашему времени.")

    def _eve(self, zone: Zone, moment: datetime) -> datetime:
        """Полночь первого января там, по Гринвичу: ближайшая к этому дню."""
        midnight = datetime((moment + timedelta(days=180)).year, 1, 1)
        return midnight - zone.shift(midnight)

    def _midnight(self, where: str, zone: Zone, moment: datetime) -> str:
        eve = self._eve(zone, moment)
        if eve <= moment:
            return f"{where} Новый год уже наступил!"
        here, today = eve + timedelta(minutes=self._home()), moment + timedelta(minutes=self._home())
        left = int((eve - moment).total_seconds()) // 60 * 60
        soon = f" Осталось {span_words(left, left=True)}." if left and left < 12 * 3600 else ""
        return (f"{where} Новый год наступит {day_words(here.date(), today.date())} в "
                f"{hour_words(here.hour, here.minute)} по нашему времени.{soon}")

    def _parade(self, moment: datetime) -> str:
        """Где уже встретили и кто следующий."""
        line = [(zone if minutes is None else Zone((name,), minutes), told) for name, minutes, told in _PARADE
                for zone in (find(name),)]
        eves = [(self._eve(zone, moment), told) for zone, told in line]
        came = [told for eve, told in eves if eve <= moment]
        ahead = [(eve, told) for eve, told in eves if eve > moment]
        if came and not ahead:
            return "Новый год уже везде, даже на Гавайях!"
        eve, first = ahead[0] if ahead else eves[0]
        left = max(60, int((eve - moment).total_seconds()) // 60 * 60)
        if not came:
            here, today = eve + timedelta(minutes=self._home()), moment + timedelta(minutes=self._home())
            return (f"Пока нигде. Раньше всех его встретят {first}: {day_words(here.date(), today.date())} в "
                    f"{hour_words(here.hour, here.minute)} по нашему времени.")
        shown = came if len(came) < 4 else [came[0], *random.sample(came[1:-1], 1), came[-1]]
        return f"Уже наступил {', '.join(shown)}. Следующий — {first}: через {span_words(left)}."
