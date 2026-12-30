"""Где колонка: «мы приехали в Казань», «мы снова дома», «поменяй город на Самару».

30.12.2026 её взяли с собой на праздники, а город и часовой пояс меняла только страница настроек: погода осталась бы
домашней, а в чужом поясе и новогодняя полночь наступила бы не в полночь. Место ищем на той же карте, что и погоду
(Open-Meteo), и вслух называем, что нашли: Красных Полян в стране не одна. Дорогу домой колонка узнаёт и сама, по
вайфаю: с каждым местом связана его сеть. Одно имя у двух мест — раздача с телефона, и по нему место не узнать: 27.12
её так и назвали, как домашнюю."""
from __future__ import annotations

import json
import os
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, NamedTuple, Optional
from urllib.parse import parse_qs, urlsplit

import station_world
from station_keep import keep_json
from station_when import hour_words, span_words
from station_words import ORDERS, alike, quoted, same, spelled, words_of

#: Столько после своего вопроса ждём название города; спросить не больше стольких раз подряд.
ASK_S, TRIES = 60.0, 2
#: Столько слов в самом длинном названии («Комсомольск-на-Амуре»); столько жителей — город, который знают и без области.
_LONGEST, _KNOWN_CITY = 4, 100_000


class Order(NamedTuple):
    """``go`` — приехали, ``live`` — здесь живём, ``home`` — вернулись, ``ask`` — города не назвали, ``stay`` — никуда не
    ездили, ``lodge`` — «домой» — это сюда, ``later`` — не знают. ``rest`` — просьба следом: «…, какая тут погода»."""

    do: str
    where: str = ""
    rest: str = ""


# ------------------------------------------------------------------ слова


_PREP = frozenset("в во на под до".split())
#: Перед названием: «в городе Плёсе», «в деревню Лужки».
_KINDS = frozenset("город городе города поселок поселке поселка деревню деревне деревни село селе села станицу станице "
                   "курорт курорте".split())
#: Не города. По первым колонка у кого-то в гостях, и город надо спросить.
_VISITING = ("гости дача деревня село поселок отель гостиница санаторий пансионат лагерь хостел база коттедж домик "
             "турбаза место родители бабушка дедушка родственники друзья").split()
_NOT_TOWNS = _VISITING + (
    "дом квартира подъезд гараж машина такси автобус поезд электричка метро самолет велосипед лыжи пробка дорога баня "
    "аэропорт вокзал станция магазин рынок кафе ресторан кино театр цирк музей школа садик работа больница поликлиника "
    "аптека лес горы горка море река озеро пляж парк природа рыбалка охота экскурсия концерт праздник каникулы отпуск "
    "выходные кровать постель кухня комната ванная туалет эфир шок восторг курс порядок раз час время год день утро "
    "вечер ночь привет ладно").split()
#: Края и страны, а не города: погоду там спросишь только про город.
_LANDS = [words_of(name) for name in (
    "Камчатка", "Чукотка", "Сахалин", "Приморье", "Якутия", "Байкал", "Бурятия", "Алтай", "Кузбасс", "Урал", "Башкирия",
    "Удмуртия", "Татарстан", "Дагестан", "Чечня", "Карелия", "Крым", "Сибирь", "Кавказ", "Подмосковье", "Кубань",
    "Дальний Восток", "Россия", "Америка", "США", "Канада", "Австралия", "Европа")]
_FILL = ("а и ну вот все ура итак короче слушай представляешь представь кстати знаешь запомни учти что мы ты теперь уже "
         "наконец то сейчас снова опять сегодня вчера только недавно благополучно вместе семьей всей").split()
_LEAD = rf"(?:(?:{'|'.join(_FILL)}|со? \w+) )*"
_CAME = re.compile(rf"{_LEAD}(?P<verb>приехал|прилетел|доехал|долетел|добрал|прибыл|приплыл|перебрал|переехал|вернул)"
                   r"(?P<many>и|ись|ся|а)?(?: (?P<tail>.+))?")
_BROUGHT = re.compile(rf"{_LEAD}(?:привезли|взяли|захватили) тебя (?P<tail>.+)")
_LIVE = re.compile(rf"{_LEAD}(?:живем|живешь|поселились) (?P<tail>.+)")
_HERE = re.compile(rf"{_LEAD}(?:(?:находимся|находишься|остановились|гостим|отдыхаем|празднуем) )?"
                   r"(?P<tail>(?:в|во|на|под|у) .+)")
_CHANGE = re.compile(
    rf"{_LEAD}(?:(?P<verb>поменяй|смени|измени|исправь|переключи|укажи|обнови)|поставь|установи)? ?"
    r"(?:(?:у|нас|меня|наш|мой|свой|твой|мне|нам|домашний|теперь|сейчас|пожалуйста) )*(?:город|местоположение)"
    r"(?: (?:теперь|сейчас|у|нас|наш|это|другой|на|в|для|погоды|пожалуйста))*(?: (?P<tail>.+))?")
_BACK = re.compile(rf"{_LEAD}(?:(?:вернулись|приехали|добрались|доехали|прилетели|вернулся|приехал) )?"
                   r"(?:(?:наконец|то|уже|назад|обратно|снова|опять|все) )*(?:домой|дома)(?: (?P<tail>.+))?")
#: Не о том, где мы сейчас: «если мы приехали», «мы не в Казани», «мы были в Туле».
_NOT_NOW = frozenset("не если когда бы скоро завтра послезавтра будем поедем едем хотим хотели собираемся мечтаем были "
                     "был была раньше жили почему зачем чтобы будто".split())
_IDLE = ("и мы вот уже наконец то сегодня вчера только что все вместе семьей всей благополучно отдыхать погостить гулять "
         "кататься праздновать отмечать встречать ура представляешь теперь сейчас снова опять тут здесь пожалуйста").split()
_BESIDE = rf"(?:(?:{'|'.join(_IDLE)}|(?:в|во|на|к|ко|с|со|из|от|до|у|за|по|для) \w+(?: \w+)??)(?: |$))*"
#: После города — слова ни о чём, а за ними, бывает, ещё одна просьба.
_ORDERS = "|".join(sorted(ORDERS | set("поздравь подскажи посоветуй напиши отправь запусти сыграй".split())))
_AFTER = re.compile(rf"{_BESIDE}(?P<rest>(?:(?:а|и|ну|так|теперь|пожалуйста) )*(?:{_ORDERS})\b.*)?")
_BEFORE = re.compile(_BESIDE)
#: Ответ на вопрос колонки — и слова, которые в нём ничего не меняют.
_YES, _NO = frozenset("да ага угу конечно верно точно приехали".split()), frozenset("нет не неа никуда".split())
_SOFT = _YES | _NO | frozenset("а и ну вот это мы я ты уже сейчас теперь наверное кажется вроде приехал прилетели город "
                               "городе называется тут здесь же то наконец еще нигде ездили".split())
_HOMEWARD = frozenset("дома домой дом вернулись снова опять обратно".split())
_SHRUG = frozenset("знаю помню важно неважно потом позже отстань отмена хватит стоп никакой какая разница надо".split())
_SAME_PLACE = frozenset("просто новый роутер вайфай поменяли сменили провайдер провайдера интернет сеть там "
                        "переименовали имя".split())


def _named(words: list, sure: bool) -> Optional[Order]:
    """Город из хвоста фразы: «к бабушке в Казань на неделю, какая там погода». Сначала — те, что знает таблица поясов;
    ``sure`` — сказано прямо, что приехали: годится и незнакомое имя, а есть ли оно, скажет карта."""
    starts = []
    for at, word in enumerate(words):
        if word in _PREP and _BEFORE.fullmatch(" ".join(words[:at])):
            kind = words[at + 1:at + 2] and words[at + 1] in _KINDS
            starts.append((at + 1 + bool(kind), word, bool(kind)))
    for known in (True, False):
        for start, link, kind in starts:
            for size in range(min(_LONGEST, len(words) - start), 0, -1):
                name, after = words[start:start + size], _AFTER.fullmatch(" ".join(words[start + size:]))
                if not after:
                    continue
                if any(alike(land, name) for land in _LANDS):
                    return Order("ask", rest=after["rest"] or "")
                where = station_world.named(" ".join(name))[0] if known else ""
                if not known and (sure or kind) and _like_a_town(name):
                    where = " ".join(_nominative(name) if link == "до" else name)
                if where:
                    return Order("go", where, after["rest"] or "")
    return None


def _one_of(word: str, nouns: list) -> bool:
    return any(same(word, noun) for noun in nouns)


def _like_a_town(name: list) -> bool:
    """Имя, которого таблица поясов не знает, — место, а не «дача», «баня» или «кататься»."""
    odd = _PREP | ORDERS | set(_IDLE)
    return not (odd & set(name) or _one_of(name[0], _NOT_TOWNS) or _one_of(name[-1], _NOT_TOWNS)
                or any(word.endswith(("ть", "ться", "ти")) for word in name[1:]) or max(map(len, name)) < 3)


def _nominative(name: list) -> list:
    """«До Шерегеша» — «Шерегеш». Остальные падежи распутывает карта."""
    last = name[-1]
    return [*name[:-1], last[:-1] + "ь" * last.endswith("я") if last.endswith(("а", "я")) else last]


# ------------------------------------------------------------------ карта


class Spot(NamedTuple):
    """Место на карте: ``minutes`` — на сколько оно сейчас впереди Гринвича, ``outside`` — что за окном, ``land`` — это
    страна, а не город."""

    name: str
    region: str = ""
    minutes: int = 0
    outside: str = ""
    land: bool = False


_NOW = re.compile(r"Сейчас \([\d:]+\): (?P<sign>(?:минус|плюс) )?(?P<warmth>\d+), [^,]+, (?P<sky>[^,]+),")


def look(said: str, fetch: Callable[[str], dict]) -> Optional[Spot]:
    """Место — на карте, по которой колонка узнаёт и погоду: другое место с тем же именем они не выберут. Нет такого —
    ``None``, карта молчит — исключение."""
    from rob_box_core import weather  # noqa: PLC0415

    seen: list = []

    def spy(url: str) -> dict:
        seen.append((url, fetch(url)))
        return seen[-1][1]

    rows = weather.rows("", spy, re.sub(r"ую (?=\w)", "ая ", re.sub(r"юю (?=\w)", "яя ", said)))  # «в Красную Поляну»
    if not rows:
        return None
    link, forecast = seen[-1]
    at = [parse_qs(urlsplit(link).query)[name] for name in ("latitude", "longitude")]
    town = next(row for _, told in seen for row in told.get("results") or ()
                if [[str(row["latitude"])], [str(row["longitude"])]] == at)
    now, outside, name = _NOW.match(rows[0]["body"]), "", town["name"]
    if now:
        outside = f"{now['sign'] or ''}{spelled(int(now['warmth']))}, {now['sky']}"
    if re.search("[a-z]", name):  # «Murmansk»: русского имени на карте нет
        name = station_world.named(said)[0] or said.title()
    return Spot(name, "" if (town.get("population") or 0) >= _KNOWN_CITY else _region(town),
                forecast["utc_offset_seconds"] // 60, outside, str(town.get("feature_code") or "").startswith("PCL"))


def _region(town: dict) -> str:
    """Где это: «Кемеровская область», а в дальних краях — страна."""
    if town.get("country") not in (None, "Россия", "Украина"):
        return town["country"]
    region = re.sub(r"(?i) область.*", " область", town.get("admin1") or "")
    region = re.sub(r" (Край|Автономный Округ)", lambda found: found[0].lower(), region)
    return "" if region == town["name"] else region


# ------------------------------------------------------------------ книга


_GOT = ("Запомнил: {}.", "Принято: {}.", "С приездом! Запомнил: {}.")
_WHICH = ("А какой здесь город? Назови — и погода с часами будут здешние.",
          "А какой город рядом? Назови — и погода с часами будут здешние.")
_NEW = ("Вайфай здесь новый. Мы куда-то приехали? Назови город — и погода с часами будут здешние.",
        "Незнакомый вайфай! Мы в гостях? Скажи, в каком городе, — и погода с часами будут здешние.")
_OTHER = ("Вайфай здесь другой. Мы дома или в новом городе? Назови его — и погода с часами будут здешние.",)
_NOT_FOUND = ("Такого места на карте не нашёл. Назови город покрупнее, который рядом.",
              "Не вижу такого на карте. А какой город рядом побольше?")
_GIVE_UP = "И такого не нашёл. Город можно вписать на моей странице настроек."
_NO_MAP = "Карта не отвечает. Повтори чуть позже, а пока всё по-старому."
_STAY = ("Понял, всё по-прежнему.", "Хорошо, оставлю как было.")
_LATER = "Хорошо. Узнаешь — скажи: «Мы приехали в…» — и назови город."


class Place:
    """Где колонка и где её дом. ``look`` — найти место на карте, ``accept`` — принять город и пояс: настройки, часы,
    лампа; ``guess`` — город по одному поясу, пока его не называли; ``bells`` — стоит ли будильник; ``offset`` — на
    сколько минут часы колонки впереди Гринвича."""

    def __init__(self, base: Path, log: Callable[[str], None], *, look: Callable[[str], Optional[Spot]],
                 accept: Callable[[str, str], None], guess: Callable[[str], str] = lambda zone: "Москва",
                 bells: Callable[[], bool] = lambda: False, clock: Callable[[], float] = time.time,
                 offset: Optional[Callable[[], int]] = None) -> None:
        self._path, self._log = base / "places.json", log
        self._look, self._accept, self._guess, self._bells, self._clock = look, accept, guess, bells, clock
        self._offset = offset or (lambda: time.localtime(clock()).tm_gmtoff // 60)
        #: ``home`` — откуда уехали, ``here`` — где мы, ``nets`` — сеть → место; пусто — одна на два места, ``None`` —
        #: спрашивали, не ответили; ``lodging`` — сеть, где «домой» — это сюда.
        self._book = {"home": None, "here": None, "nets": {}, "lodging": "", **self._read()}
        self._network, self._asked_at, self._tries = "", float("-inf"), 0
        self._asks = self._homeward = False
        #: Что сказано последним: в журнале — только в кавычках (``station_host.said_in_log``).
        self.told = ""

    @property
    def away(self) -> bool:
        return bool(self._book["home"])

    def position(self) -> dict:
        """Где мы — модели, в каждый ход."""
        place, zone = self._here()
        known = {"city": place or self._guess(zone)}
        if not place:
            known["guess"] = "by the time zone, nobody has told you"
        if self.away:
            known.update(home=self._city(self._book["home"]), trip="they took you along")
        return known

    def asking(self) -> bool:
        """Спросила ли сейчас сама. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    @property
    def puzzled(self) -> bool:
        """Город ещё не понят: спросила и ждёт ответа."""
        return self._asks

    # -------------------------------------------------------------- слова

    def asked(self, text: str, called: bool = True, writer: str = "") -> Optional[Order]:
        """Сказали, где мы, — что сделать; фраза о другом — ``None``. ``writer`` — пишут из чата: «мы приехали» там
        говорит тот, кто уехал без колонки. ``called`` — назвали её по имени, а не просто ответили на вопрос."""
        words, question = words_of(text), text.rstrip().endswith("?")
        waits = self._clock() - self._asked_at < ASK_S
        if waits and not question and not writer:
            order = self._answered(words, called)
            if order:
                return order
        self._tries = self._tries if waits else 0
        said = " ".join(words)
        change = _CHANGE.fullmatch(said)
        if change:
            named = change["tail"] and _named(["в", *change["tail"].split()], bool(change["verb"]))
            order = self._for_good(named) if named else Order("ask") if change["verb"] and not change["tail"] else None
        else:
            order = None if writer else self._arrived(said, words)
        if not order or question and not order.rest:  # «мы уже в Казани?» — а «мы в Казани, какая тут погода?» годится
            return None
        return None if _NOT_NOW & set(words[:len(words) - len(order.rest.split())]) else order

    def _arrived(self, said: str, words: list) -> Optional[Order]:
        back = _BACK.fullmatch(said)
        if back:
            if not self.away:
                return None
            idle = _AFTER.fullmatch(back["tail"] or "")
            return _named((back["tail"] or "").split(), False) or (
                Order("home", rest=idle["rest"] or "") if idle and not self._lodged() else None)
        # «ты в Москве» без «теперь» — скорее вопрос, у которого не расслышали знак
        ours = "мы" in words or {"ты", "теперь"} <= set(words)
        live, came = _LIVE.fullmatch(said) if ours else None, _CAME.fullmatch(said) or _BROUGHT.fullmatch(said)
        if live:
            return self._for_good(_named(live["tail"].split(), False))
        if not came:
            here = _HERE.fullmatch(said) if ours else None
            return _named(here["tail"].split(), False) if here else None
        verb = came.groupdict().get("verb", "")
        if verb and came["many"] not in ("и", "ись") and "ты" not in words or verb == "вернул" and not self.away:
            return None  # «папа приехал в Казань» — не о ней, а вернулись без неё — ничего и не сменилось
        tail = (came["tail"] or "").split()
        named = _named(tail, True)
        if named:
            return self._for_good(named) if verb == "переехал" else named
        return Order("ask") if self._visiting(tail) else None

    def _visiting(self, tail: list) -> bool:
        """Приехали, а города не назвали: «к бабушке», «на дачу» — или одно «приехали» в незнакомой сети."""
        if not tail:
            return self._network in self._book["nets"] and self._book["nets"][self._network] is None
        if ORDERS & set(tail):
            return False
        return tail[0] in ("к", "ко") or tail[0] in _PREP and any(_one_of(word, _VISITING) for word in tail[1:4])

    @staticmethod
    def _for_good(named: Optional[Order]) -> Optional[Order]:
        return named and named._replace(do="live" if named.do == "go" else named.do)

    def _answered(self, words: list, called: bool) -> Optional[Order]:
        """Ответ на «в какой город?»: «в Казань», «это под Тулой», «никуда», «мы дома»."""
        said = [word for word in words if word not in _SOFT]
        if not said:
            if _NO & set(words):
                return Order("lodge" if self._homeward else "stay")
            return Order("home" if self._homeward else "ask", "sure") if _YES & set(words) else None
        if set(said) <= _HOMEWARD:
            return Order("home", "sure") if self.away else Order("stay")
        if set(said) <= _SHRUG:
            return Order("later")
        if set(said) <= _SAME_PLACE:
            return Order("stay")
        plain = said[0] not in _PREP and not {"это", "город", "городе"} & set(words)
        return _named(["в", *said] if said[0] not in _PREP else said, not (plain and called))

    # -------------------------------------------------------------- дело

    def do(self, order: Order) -> str:
        """Исполнить и сказать, что вышло. Ходит в сеть: звать в своём потоке."""
        self.told = self._done(order)
        return self.told

    def _done(self, order: Order) -> str:
        homeward, self._homeward, self._asks = self._homeward, False, False
        if order.do == "home":
            return self._home(bool(order.where))
        if order.do == "ask":
            return self._ask(random.choice(_WHICH))
        self._asked_at = float("-inf")
        if order.do in ("stay", "lodge", "later"):
            if order.do == "lodge" or homeward:
                self._keep(lodging=self._network)
                return f"Понял, мы ещё тут: {self._city(self._here())}."
            if order.do == "stay":
                self._bind(self._here(), for_good=True)
                self._keep()
            return _LATER if order.do == "later" else random.choice(_STAY)
        try:
            spot = self._look(order.where)
        except Exception as exc:  # noqa: BLE001 — сеть, чужой ответ: большие города знаем и без карты
            self._log(f"📍 карта не ответила: {type(exc).__name__}: {str(exc)[:200]}")
            name, zone = station_world.named(order.where)
            if not zone:
                return _NO_MAP
            spot = Spot(name, minutes=int(zone.shift(self._utc()).total_seconds() // 60))
        if spot is None:
            self._tries += 1
            return self._ask(random.choice(_NOT_FOUND)) if self._tries < TRIES else self._enough(_GIVE_UP)
        return self._ask(random.choice(_WHICH)) if spot.land else self._move(spot, order.do == "live")

    def _move(self, spot: Spot, for_good: bool) -> str:
        """Мы здесь. Первый отъезд запоминает, где дом."""
        here, home, before = self._here(), self._book["home"], self._offset()
        if home and spot.name == self._city(home) and not for_good:
            return self._home(True)
        place = (spot.name, self._zone(spot))
        same = spot.name == self._city(here) and place[1] == here[1]
        self._book["home"] = None if for_good else home if home or same else list(here)
        self._settle(place, for_good)
        told, clock = ", ".join(filter(None, (spot.name, spot.region))), self._clock_words()
        said = [f"Помню: {told}." if same and here[0] else random.choice(_GOT[:2 if for_good or same else 3]).format(told)]
        shift = self._offset() - before
        if shift:
            said.append(f"Часы перевёл на {span_words(60 * abs(shift))} {'вперёд' if shift > 0 else 'назад'}: здесь "
                        f"{clock}.")
        else:
            said.append(f"Время как дома: {clock}." if self.away else f"Сейчас {clock}.")
        said += [f"За окном {spot.outside}."] if spot.outside else []
        said += ["Будильники прозвонят по здешним часам."] if shift and self._bells() else []
        if self.away and not home and not self._book["nets"].get(self._network):  # дорогу домой по сети не узнать
            said.append("Вернёмся — скажи: «Мы снова дома».")
        return " ".join(said)

    def _home(self, sure: bool) -> str:
        """«Мы вернулись домой» — а может, с прогулки: сеть не скажет — переспросить."""
        home = self._book["home"]
        if not home:
            return random.choice(_STAY)
        if not sure and self._book["nets"].get(self._network) != home:
            self._homeward = True
            return self._ask(f"Дом — это снова {self._city(home)}?")
        before = self._offset()
        self._settle(tuple(home))
        self._keep(home=None)
        shifted = " Часы перевёл обратно." if self._offset() != before else ""
        return f"С возвращением! Снова {self._city(home)}: {self._clock_words()}.{shifted}"

    def seen(self, network: str, ask: bool = False) -> str:
        """Колонка в этой сети. Место знакомое — вернуться в его город и часы, новое — спросить (``ask`` — есть у кого);
        ничего не изменилось — пусто."""
        nets, here = self._book["nets"], self._here()
        self._network = network or self._network
        if not network:
            return ""
        if not nets or self._book["here"] != list(here):  # первый запуск — или город вписали на странице
            if self._book["home"] == list(here):
                self._book["home"] = None
            elif nets and not nets.get(network) and not self.away:
                self._book["home"] = self._book["here"]  # в незнакомой сети: уехали и вписали
            self._bind(here, for_good=True)
            self._keep(here=list(here))
            return ""
        if network not in nets:
            if not ask:
                return ""
            nets[network] = None
            self._keep()
            self.told = self._ask(random.choice(_OTHER if self.away else _NEW))
            return self.told
        known = nets[network]
        if not known or known == list(here):
            return ""
        if known == self._book["home"]:
            self.told = self._home(True)
            return self.told
        self._book["home"] = self._book["home"] or list(here)
        self._settle(tuple(known))
        self.told = f"Узнаю этот вайфай: {self._city(known)}. Здесь {self._clock_words()}."
        return self.told

    # -------------------------------------------------------------- мелочи

    @staticmethod
    def _here() -> tuple:
        return os.environ.get("RBX_PLACE", "").strip(), os.environ.get("RBX_TZ", "")

    def _city(self, place) -> str:
        return place[0] or self._guess(place[1])

    def _utc(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), timezone.utc).replace(tzinfo=None)

    def _clock_words(self) -> str:
        now = self._utc() + timedelta(minutes=self._offset())
        return hour_words(now.hour, now.minute)

    def _zone(self, spot: Spot) -> str:
        """Пояс места. Летнее время знает таблица, а место помельче живёт по часам, какие там сейчас."""
        zone = station_world.find(spot.name)
        if not zone or zone.shift(self._utc()) != timedelta(minutes=spot.minutes):
            zone = station_world.Zone((), spot.minutes)
        return station_world.posix(zone)

    def _ask(self, question: str) -> str:
        self._asked_at, self._asks = self._clock(), True
        return question

    def _enough(self, said: str) -> str:
        self._tries, self._asked_at = 0, float("-inf")
        return said

    def _lodged(self) -> bool:
        """В этой сети уже сказали: «домой» — это сюда, а не в свой город."""
        return bool(self._network) and self._book["lodging"] == self._network

    def _settle(self, place: tuple, for_good: bool = False) -> None:
        self._log(f"📍 мы теперь здесь: {quoted(self._city(place))}, пояс {place[1]}")
        self._accept(*place)
        self._bind(place, for_good)
        self._enough("")
        self._keep(here=list(place), lodging="")

    def _bind(self, place: tuple, for_good: bool = False) -> None:
        """Связать место с сетью. Она уже связана с домом, а мы не там (или наоборот) — это раздача с телефона."""
        nets, network, home = self._book["nets"], self._network, self._book["home"]
        bound = nets.get(network)
        if not network or bound == "" and not for_good:
            return
        nets[network] = "" if not for_good and bound and bound != list(place) and home in (
            bound, list(place)) else list(place)

    def _read(self) -> dict:
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return book if isinstance(book, dict) and isinstance(book.get("nets"), dict) else {}

    def _keep(self, **news) -> None:
        self._book.update(news)
        try:
            keep_json(self._path, self._book, 0o600)
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self._log(f"📍 places.json не записан: {exc}")


# ------------------------------------------------------------------ тул модели


PLACE_TOOL = "home_city"
#: Без этих слов тула у модели нет: в обычном разговоре города только называют.
PLACE_WORDS = tuple("приехал прилетел доехал долетел добрал прибыл приплыл переехал перебрал вернул город пояс".split())


def tool_row() -> tuple:
    """Строка каталога: имя, описание, параметры, класс и поле, которое звучит."""
    return PLACE_TOOL, (
        "The town your weather, clock and New Year follow. Call it when the person says that all of you, you included, "
        "have come to another town, moved or returned home («доехали наконец, Казань!», «ну всё, мы снова дома»), or "
        "asks to change your town. Never for a town they only talk about, plan or remember. Say nothing yourself: your "
        "code finds the place and tells the result."), {
        "type": "object", "required": ["do"], "properties": {
            "do": {"type": "string", "enum": ["came", "live", "back"], "description": (
                "`came` — on a trip or a visit, `live` — this is the home town, `back` — they are home again.")},
            "town": {"type": "string", "description": (
                "For `came` and `live`, in the nominative: «Казань», «Красная Поляна». Corrected («не та Поляна») — the "
                "bigger town near it.")}}}, "action.local", "say"


def install_tool(stand, place: Place, writer: Callable[[], str] = str) -> None:
    """Обработчик тула: человеку отвечает сама колонка (``say``), а не модель. ``writer`` — кто пишет из чата."""
    import asyncio  # noqa: PLC0415

    async def city(args: dict) -> tuple:
        do, town = args.get("do"), str(args.get("town") or "").strip()
        if writer():
            return False, {"status": "rejected", "detail": "пишут из чата: тот, кто уехал, колонку с собой не брал"}
        if do not in ("came", "live", "back"):
            return False, {"status": "rejected", "detail": f"с городом не сделать «{do}»"}
        order = Order("home") if do == "back" else Order("go" if do == "came" else do, town) if town else Order("ask")
        return True, {"status": "done", "say": await asyncio.to_thread(place.do, order)}

    setattr(stand.tools, f"_t_{PLACE_TOOL}", city)
