"""Что играть из интернета: подкасты, радио, книги. Каталоги открытые — ни ключей, ни учётных записей.

* подкаст — список в комплекте (``assets/player/shows.txt``), а чего там нет — поиск Apple; звук — из ленты RSS самого
  автора, как у любого приложения подкастов;
* радио — свой список (``radio.txt``), а чего там нет — ``station_radio``;
* книга — LibriVox (``books.txt``: русские книги, начитанные добровольцами) и подкасты, где читают вслух;
* сказка — выпуск детской передачи: ищется по названиям выпусков;
* песня — полминуты, которые даёт послушать магазин Apple: целиком её бесплатно не отдаёт никто.

Выпуски берём только в MP3: место в них помнится по байту. Станции и песни — в любом виде, какой знает ``tools/player``.
"""
from __future__ import annotations

import functools
import gzip
import http.client
import itertools
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable, Iterator, NamedTuple, Optional

import station_net
from station_words import akin, alike, same, words_of

PODCAST, RADIO, BOOK, TALE, SONG, NOISE = "podcast", "radio", "book", "tale", "song", "noise"
AGENT = "rob_box_station (+https://github.com/krikz/rob_box_station)"
#: Сеть у колонки домашняя: имя сервера находится не с первого раза, ответ иногда теряется. Ждём одного ответа столько,
#: а повторяем, пока не прошло столько: человек ждёт. Но второй раз пробуем всегда.
WAIT_S, PATIENCE_S = 6.0, 10.0
SEARCH, LOOKUP = "https://itunes.apple.com/search", "https://itunes.apple.com/lookup"
#: Лента молчит столько секунд — соединение умерло: открыть новое и читать с того места, где она оборвалась. Так — раз.
FEED_S, FEED_TRIES = 8.0, 2
#: Австрийский — первым: немецкий и финский провайдеры в России обрывают на 14–33 КБ (27.12, на новом месте).
STATIONS = [f"https://{host}.api.radio-browser.info/json/stations/search" for host in ("at1", "de1", "fi1")]
BOOKS = "https://archive.org"
#: Передача живая, если выпуски выходят: последний — не старше стольких дней, и их не меньше стольких.
FRESH_DAYS, ENOUGH = 60, 5
#: Где у Apple читают вслух.
_READ_ALOUD = {"Книги", "Художественная литература", "Драма", "Истории для детей", "Дети и семья",
               "Детское образовательное шоу", "Научная фантастика", "Комедийная литература"}
_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
#: Как говорят и как эту тему называют сами передачи: на «искусственный интеллект» у Apple три ответа, на «ИИ» —
#: двадцать три.
_TOPICS = {"искусственный интеллект": "ИИ", "искусственном интеллекте": "ИИ", "нейросетях": "ИИ", "нейросети": "ИИ",
           "айти": "IT", "машины": "автомобили"}
#: Переделки чужих песен. Просили песню — нужна она сама, а таких в магазине бывает больше, чем её.
_REMAKE = re.compile(r"karaoke|караоке|remix|ремикс|cover|кавер|tribute|трибьют|instrumental|минусовк"
                     r"|originally performed|made famous|in the style of|8.?bit|lullab|ringtone|рингтон|sped up|slowed"
                     r"|nightcore", re.I)
#: Что спросить у модели о найденных передачах, если просят не одну из них по имени. 28.12 на «рукоделие» Apple отдал
#: три, и колонка взяла ту, что ещё выходит, — тру-крайм с выпуском «Коробка для рукоделия».
ABOUT = """Человек попросил умную колонку включить подкаст. Каталог нашёл передачи, но ищет он по словам — и в описании
выпусков, — поэтому часть из них о другом. Верни только JSON, без пояснений: {"fits": []}
fits — до десяти номеров: передачи, которые он хотел бы услышать, лучшая первой. Назвал по имени — первой она. Назвал тему —
те, что правда о ней: лучшая — у которой тема главная, выпусков много и они ещё выходят; старая, но об этом — лучше
новой не об этом. Назвал язык — уроки этого языка. Проповеди, продажи и чужой язык — только если просили.
Подходящей нет ни одной — список пуст."""
#: По каким словам искать, если на сказанное каталог не нашёл почти ничего. 30.12 из семнадцати просьб об уроках
#: китайского — «с китайским языком изучения», «на китайском», «уроки китайского» — он понял четыре.
TERMS = """Человек попросил умную колонку включить подкаст. Каталог подкастов ищет только передачи, где есть все слова
запроса, в любой форме: лишнее слово — и он не найдёт ничего. Скажи, что в нём набрать. Просьбу услышали на слух, в ней
бывают ошибки. Верни только JSON, без пояснений: {"terms": []}
terms — до трёх разных запросов по одному-два слова, самый верный первым: имя передачи, как она пишется, если назвали её,
а если назвали, о чём, — то, что будет в названии такой передачи.
Примеры:
«с изучением японского языка» — {"terms": ["японский язык", "японский"]}
«что-нибудь про космос для детей» — {"terms": ["космос детям", "космос"]}
«подкаст арзамас» — {"terms": ["Arzamas", "Арзамас"]}"""


class Offline(Exception):
    """Сеть или сервер не ответили."""


class TooFar(Offline):
    """Такого места в файле нет: он стал короче."""


class Gone(Offline):
    """Сервер ответил: этого у него больше нет или нам не отдаст. Ждать нечего."""


class Barred(Gone):
    """Сюда этого не отдадут, сколько ни проси: «451», так велит закон страны."""


#: Эти отказы — на время: не дождался, ещё рано, слишком часто. Остальные «четырёхсотые» — навсегда.
_NOT_NOW = frozenset((408, 425, 429))


class Show(NamedTuple):
    """Передача, станция или книга. ``link`` — лента RSS, поток или имя книги на archive.org; ``apple`` — номер передачи
    у Apple: её последние выпуски знает и он (:func:`latest`)."""

    kind: str
    title: str
    link: str
    by: str = ""
    apple: int = 0


class Item(NamedTuple):
    """Выпуск или глава. ``key`` узнаёт его, когда в ленте появились новые; ``seconds`` — длина, 0 — неизвестна."""

    title: str
    url: str
    key: str
    seconds: int = 0
    day: str = ""


class _Answer(http.client.HTTPResponse):
    """Ответ сервера. SHOUTcast первых версий начинает его словами «ICY 200 OK» — для Питона это не HTTP."""

    def _read_status(self) -> tuple:
        if self.fp.peek(4)[:4] != b"ICY ":
            return super()._read_status()
        _, code, reason = (self.fp.readline().decode("latin-1").strip() + "  ").split(" ", 2)
        return "HTTP/1.0", int(code), reason.strip()


class _Plain(http.client.HTTPConnection):
    response_class = _Answer


class _Station(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_Plain, request)


@functools.lru_cache(maxsize=1)
def _opener():
    """Один на всех: прочесть корневые сертификаты стоит колонке 0,07–0,11 с."""
    import certifi  # noqa: PLC0415  (у Питона колонки нет системных корневых сертификатов)

    secure = ssl.create_default_context(cafile=certifi.where())
    return urllib.request.build_opener(_Station, urllib.request.HTTPSHandler(context=secure))


def fetch(url: str, start: int = 0, timeout: float = WAIT_S, patience: float = PATIENCE_S,
          headers: Optional[dict] = None, data: Optional[bytes] = None):
    """Ответ сервера, с байта ``start``; ``data`` — тело, тогда это POST. Не ответил — повторить; не вышло —
    :class:`Offline`."""
    about = {"User-Agent": AGENT, **({"Range": f"bytes={start}-"} if start else {}), **(headers or {})}
    request = urllib.request.Request(urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]"), data, about)
    began = time.monotonic()
    for attempt in itertools.count(1):
        try:
            return _opener().open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code < 500:  # такого адреса нет — повтор не поможет
                raise (TooFar if exc.code == 416 else Barred if exc.code == 451
                       else Offline if exc.code in _NOT_NOW else Gone)(
                    f"{exc.code} {urllib.parse.urlsplit(url).netloc}") from exc
            trouble: BaseException = exc
        except (OSError, http.client.HTTPException) as exc:  # имя не нашлось, рукопожатие затянулось, ответ не HTTP
            trouble = exc
        if attempt > 1 and (time.monotonic() - began > patience or station_net.PACE.gone):
            raise Offline(f"{urllib.parse.urlsplit(url).netloc}: {trouble}") from trouble
        time.sleep(0.3 * attempt)


#: Просить ответ сжатым: длинный по дороге к колонке обрывается. 28.12 список подкастов в 50 КБ не дошёл два раза из
#: шести, а сжатый — это 6 КБ — доходит всегда.
SQUEEZED = {"Accept-Encoding": "gzip"}
#: Ответ оборвался или в нём не то.
_BROKEN = (OSError, EOFError, ValueError, zlib.error)


def unpacked(answer):
    """Тело ответа, который просили сжатым: распаковать на ходу. Сервер мог и не послушаться."""
    squeezed = (getattr(answer, "headers", None) or {}).get("Content-Encoding") == "gzip"
    return gzip.GzipFile(fileobj=answer) if squeezed else answer


def _json(url: str, **query):
    link = url + ("?" + urllib.parse.urlencode(query) if query else "")
    for last in (False, True):
        try:
            with fetch(link, headers=SQUEEZED) as answer:
                return json.load(unpacked(answer))
        except _BROKEN as exc:  # оборвался на полпути — спросить ещё раз
            if last:
                raise Offline(str(exc)) from exc


# ------------------------------------------------------------------ подкасты


#: Маленькие слова держат соседей вместе.
_SMALL = frozenset("и а в во на о об обо с со к ко у по из от до за над под при для без не".split())


def _pieces(asked: list) -> list:
    """Просьба по кускам: «Стругацкие Пикник на обочине» — «Стругацкие» и «Пикник на обочине»."""
    pieces: list = []
    for word in asked:
        if pieces and (word in _SMALL or pieces[-1][-1] in _SMALL):
            pieces[-1].append(word)
        else:
            pieces.append([word])
    return pieces


def _named(asked: list, title: str) -> int:
    """Насколько передача — та, что назвали: 3 — имя целиком, 2 — просьба в нём есть, кусок за куском, 1 — есть все её
    слова, но врозь: «Война, мир и книги» — не «Война и мир»."""
    words = words_of(title)
    if alike(asked, words):
        return 3
    if not all(any(akin(one, word) for word in words) for one in asked):
        return 0
    return 1 + all(any(all(map(akin, piece, words[at:])) for at in range(len(words) - len(piece) + 1))
                   for piece in _pieces(asked))


def _rows(path: Path) -> list:
    """Список из комплекта: в строке — имена через запятую, ссылка и слова, по которым её просят."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.split("|") for line in lines if line and not line.startswith("#")]


def known_podcasts(folder: Path, words: str, topic: bool = False) -> list:
    """Передачи из комплекта: по имени, а спросили «про что-то» — по теме. Без слов — все, кроме сказок."""
    asked, found = words_of(words), []
    for names, link, known, apple in _rows(folder / "shows.txt"):
        named = not topic and any(alike(asked, words_of(name)) for name in names.split(","))
        about = all(any(same(one, word) for word in known.split()) for one in asked) if asked else "сказки" not in known
        if named or about and (topic or not asked):
            found.append(Show(PODCAST, names.split(",")[0], link, apple=int(apple or 0)))
    return found


def podcasts(words: str, topic: bool = False, only: Optional[set] = None, today: Optional[datetime] = None,
             judge: Optional[Callable[[str], str]] = None, hint: Optional[Callable[[str], str]] = None) -> list:
    """Передачи у Apple по имени или теме, лучшая — первой. ``topic`` — спросили «про что-то». Названа не передача — по
    каким словам ещё искать, подскажет модель (``hint``, вопрос — :data:`TERMS`), и она же решит, какие из найденных
    подходят (``judge``, вопрос — :data:`ABOUT`), а без неё важнее, чтобы выпуски выходили; ``only`` — только из этих
    разделов, и тогда просьба — это имя, а похожего не надо."""
    asked, now = words_of(words), today or datetime.now(timezone.utc)
    terms = functools.partial(_terms, words, hint) if hint and not only else list
    if topic and hint and not only:  # «про …» сказано своими словами: подсказка нужна почти всегда — спросить сразу
        aside = ThreadPoolExecutor(1)
        terms = aside.submit(terms).result
        aside.shutdown(wait=False)
    rows = _searched(_TOPICS.get(" ".join(asked), words), asked, topic, only, now)
    if not only and not any(row.called for row in rows):
        if hint and sum(row.near for row in rows) < FEW_ROWS:
            rows = _also(rows, [term for term in terms() if words_of(term) != asked], asked, topic, now)
        fits = _judged(f"{'Тема' if topic else 'Просьба'}: {words}\nСейчас: {now:%Y-%m}", [row.about for row in rows],
                       judge) if judge and rows else None
        if fits is not None:
            return [rows[number].show for number in fits]
    return [row.show for row in rows]


#: Передач, в имени которых есть слова просьбы, нашлось меньше — искать и другими словами. Больше стольких модели не
#: показываем: читать их она будет дольше, чем выбирать.
FEW_ROWS, MOST_ROWS = 3, 40


class _Row(NamedTuple):
    """Найденная передача. ``place`` — чем меньше, тем раньше; ``near`` — слова просьбы есть в её имени; ``called`` — её и
    назвали: имя целиком, а из одного слова — ещё и живой («китайский» — не имя «Китайские» 2014 года)."""

    show: Show
    place: tuple
    near: bool
    called: bool
    about: str


def _also(rows: list, terms: list, asked: list, topic: bool, now: datetime) -> list:
    """Найденное — и то, что нашлось другими словами. Какой-то из поисков оборвался — хватит остальных."""
    def look(term: str) -> list:
        try:
            return _searched(term, asked, topic, None, now)
        except Offline:
            return []

    if not terms:
        return rows
    with ThreadPoolExecutor(len(terms)) as crew:
        found = {row.show.link: row for row in itertools.chain(rows, *crew.map(look, terms))}
    return sorted(found.values(), key=lambda row: row.place)[:MOST_ROWS]


def _searched(term: str, asked: list, topic: bool, only: Optional[set], now: datetime) -> list:
    """Что каталог нашёл по этим словам, лучшие — первыми."""
    since, rows, typed = (now - timedelta(days=FRESH_DAYS)).strftime("%Y-%m-%d"), [], words_of(term)
    for item in _json(SEARCH, term=term, media="podcast", country="RU", limit=25).get("results", []):
        title, link = item.get("collectionName") or "", item.get("feedUrl") or ""
        if not (title and link) or only and item.get("primaryGenreName") not in only:
            continue
        count, name = item.get("trackCount") or 0, 0 if topic else _named(asked, title)
        alive = (item.get("releaseDate") or "") >= since and count >= ENOUGH
        if only and name < 2:
            continue
        show = Show(PODCAST, title.strip(), link, (item.get("artistName") or "").strip(), item.get("collectionId") or 0)
        rows.append(_Row(
            show, (-name, not alive, count < ENOUGH, len(rows)), bool(_named(typed, title)),
            name == 3 and (alive or len(asked) > 1) or name == 2 and alive and len(asked) > 1,
            f"«{show.title[:90]}», {show.by[:40]}; {item.get('primaryGenreName')}; выпусков {count}, последний "
            f"{(item.get('releaseDate') or '')[:7]}"))
    return sorted(rows, key=lambda row: row.place)


def _terms(words: str, hint: Callable[[str], str]) -> list:
    """Какими ещё словами искать, по мнению модели. Не ответила — никакими."""
    try:
        answer = hint(words)
        terms = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])["terms"]
        return [str(term).strip() for term in dict.fromkeys(terms) if str(term).strip()][:3]
    except Exception:  # noqa: BLE001 — чем бы модель ни удивила, есть то, что нашлось и без неё
        return []


def _judged(question: str, lines: list, judge: Callable[[str], str]) -> Optional[list]:
    """Номера строк, с нуля, которые подходят, по мнению модели. Не ответила — ``None``."""
    try:
        answer = judge("\n".join([question, *(f"{number}. {line}" for number, line in enumerate(lines, 1))]))
        fits = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])["fits"]
        return [int(number) - 1 for number in dict.fromkeys(map(int, fits)) if 0 < number <= len(lines)]
    except Exception:  # noqa: BLE001 — чем бы модель ни удивила, выберем и без неё
        return None


def _seconds(text: str) -> int:
    """Длина выпуска: «2625», «43:45», «1:02:03»."""
    total = 0
    for part in re.findall(r"\d+", (text or "").split(".")[0])[:3]:
        total = total * 60 + int(part)
    return total


def _day(text: str) -> str:
    try:
        return parsedate_to_datetime(text or "").strftime("%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        return ""


def _item(entry) -> Optional[Item]:
    sound = entry.find("enclosure")
    url = sound.get("url", "") if sound is not None else ""
    mp3 = url and ("mpeg" in sound.get("type", "") or urllib.parse.urlsplit(url).path.lower().endswith(".mp3"))
    if not mp3 or entry.findtext(f"{_ITUNES}episodeType") == "trailer":
        return None
    title = " ".join((entry.findtext("title") or "").split())
    return Item(title, url, entry.findtext("guid") or url, _seconds(entry.findtext(f"{_ITUNES}duration")),
                _day(entry.findtext("pubDate")))


def _feed(link: str) -> Iterator:
    """Лента по порядку: сперва — слово ``"serial"``, если передачу слушают с начала, потом выпуски. Оборвалась — прочесть
    ещё раз, пропустив то, что уже отдано."""
    given = 0
    for left in reversed(range(FEED_TRIES)):
        passed = 0
        try:
            with fetch(link, timeout=FEED_S, headers=SQUEEZED) as answer:
                for piece in _pieces_of_feed(answer):
                    passed += 1
                    if passed > given:
                        given = passed
                        yield piece
                return
        except (*_BROKEN, ET.ParseError) as exc:
            if not left or station_net.PACE.gone:
                raise Offline(f"лента {urllib.parse.urlsplit(link).netloc}: {exc}") from exc


def _pieces_of_feed(answer) -> Iterator:
    for _, element in ET.iterparse(unpacked(answer)):
        if element.tag == f"{_ITUNES}type" and (element.text or "").strip().lower() == "serial":
            yield "serial"
        elif element.tag == "item":
            item = _item(element)
            element.clear()  # ленты бывают в мегабайты, а памяти немного
            if item:
                yield item


def latest(show: Show, most: int = 12) -> list:
    """Последние выпуски передачи, какими их знает Apple: лента у каждой на своём сервере, и в дороге он бывает нем, а
    Apple отвечает. Имена и места у выпусков те же, что в ленте."""
    rows = _json(LOOKUP, id=show.apple, media="podcast", entity="podcastEpisode", limit=most, country="RU")
    return [Item(" ".join((row.get("trackName") or "").split()), row["episodeUrl"], row.get("episodeGuid")
                 or row["episodeUrl"], (row.get("trackTimeMillis") or 0) // 1000, (row.get("releaseDate") or "")[:10])
            for row in rows.get("results", []) if row.get("episodeUrl") and row.get("episodeFileExtension") == "mp3"]


# ------------------------------------------------------------------ радио


#: Чем зовут музыку вообще: у станции записан жанр, а не «песни». 30.12 на «что-нибудь новогоднее, у нас гости» модель
#: попросила «новогодние песни», и вместо «Русской зимы» заговорило американское радио.
_MUSIC = re.compile(r"(?:музык|песн|песен|мелоди|композици|трек|плейлист|подборк|сборник|настроени)\w*|хит(?:ы|ов)?")
#: Просят не песню, а песни: полминуты одной, какие отдаёт магазин, здесь ни к чему.
_SONGS = re.compile(r"песн(?:и|ями)|песен(?:ки|ок)?|(?:музык|плейлист|подборк|сборник)\w*|мелодии|композиции|треки"
                    r"|хит(?:ы|ов)")
#: Какой музыке быть — тоже не жанр: «поприятнее», «погромче», «фоном», «другую».
_LOUDER = re.compile(r"(?:по)?(?:громче|тише)|(?:не)?громко|тихо(?:нько)?")
_HOW = re.compile(
    _LOUDER.pattern + r"|(?:по)?(?:веселее|приятнее|бодрее|лучше)|фоном|фоне|какую|какие|нибудь|любую|любые|мне|нам|нас"
    r"|(?:друг|нов|свеж|приятн|хорош|нормальн|классн|крут|кайфов|клев|интересн|разн|любим)(?:ую|ая|ое|ой|ие|ые|их|ых)"
    r"|гост\w+")


def taste(words: str) -> str:
    """Просьба о музыке без слов, по которым её не найти: «электронную поприятнее» — «электронную»."""
    return re.sub(r"(?:^| )для$", "", " ".join(word for word in words_of(words) if not _HOW.fullmatch(word)))


def louder(words: str) -> bool:
    """Просят о громкости: «погромче», «тихо»."""
    return any(map(_LOUDER.fullmatch, words_of(words)))


def _bare(words: list) -> list:
    """Имя станции без «радио» и «фм»: их то говорят, то нет."""
    return [word for word in words if word not in ("радио", "фм", "fm", "radio", "станция", "станцию", "для")]


def _of_station(asked: str, known: str) -> bool:
    """Слово просьбы и слово о станции — одно. «Инди» — музыка, а не Индия."""
    return asked == known if "инди" in (asked, known) else same(asked, known)


def radios(folder: Path, words: str) -> list:
    """Станции из комплекта по имени или жанру; без слов или просто «музыка» — все. Слово с «!» в списке решает одно:
    «новогодние песни для детей» — новогодняя станция. Чего здесь нет, ищет ``station_radio``."""
    asked = _bare(words_of(words))
    music = any(map(_MUSIC.fullmatch, asked))
    genre = [word for word in asked if word not in _SMALL and not _MUSIC.fullmatch(word) and not _HOW.fullmatch(word)]
    rows = [([name.strip() for name in names.split(",")], link, words_of(known), re.findall(r"(\w+)!", known))
            for names, link, known, _ in _stations(folder)]
    named = [row for row in rows if asked and any(alike(asked, _bare(words_of(name))) for name in row[0])]
    liked = [row for row in rows if asked and all(
        any(_of_station(one, word) for word in row[2]) for one in genre or asked)]
    main = [row for row in rows if any(same(one, word) for one in genre for word in row[3])]
    some = [] if genre or asked and not music else rows[:len(_rows(folder / "radio.txt"))]  # «хорошее радио» — имя,
    # а «хорошая музыка» — любая станция из своих
    return list(dict.fromkeys(Show(RADIO, row[0][0], row[1]) for row in named + liked + main or some))


def _stations(folder: Path) -> list:
    """Станции комплекта: свои — первыми, за ними — со всего света."""
    world = folder / "world.txt"
    return _rows(folder / "radio.txt") + (_rows(world) if world.exists() else [])


#: На «посоветуй радио» без темы — музыка: новости и разговоры просят сами.
_TALK = re.compile(r"новост|разговор|дело|передач|армии|православн|вслух")


def stations(folder: Path, words: str) -> list:
    """Станции на выбор: ``(станция, что на ней)``."""
    about = {link: told for _, link, _, told in _stations(folder)}
    found = [(show, about[show.link]) for show in radios(folder, words)]
    return found if words else [row for row in found if not _TALK.search(row[1])]


def of_songs(folder: Path, words: str) -> list:
    """Станции, когда просят не песню, а песни: «новогодние песни для детей»."""
    return radios(folder, words) if any(map(_SONGS.fullmatch, words_of(words))) else []


def known_radio(folder: Path, words: str) -> bool:
    """Просят ли радио, хотя так его не назвали: жанр («включи джаз») или имя, которого ни с чем не спутать («Европа
    Плюс»). «Звезда» и «Маяк» — не только станции."""
    said = words_of(words)
    asked = _bare(said)
    return bool(asked) and any(
        all(any(same(one, word) for word in words_of(known)) for one in asked)
        or len(said) > 1 and any(alike(asked, _bare(words_of(name))) for name in names.split(","))
        for names, _, known, _ in _rows(folder / "radio.txt"))


# ------------------------------------------------------------------ книги


def books(folder: Path, words: str) -> list:
    """Книги по названию или автору; без слов — все. В списке нет — передачи, где её читают."""
    asked = words_of(words)
    rows = [Show(BOOK, title, link, by) for link, title, by in _rows(folder / "books.txt")]
    if not asked:
        return rows
    found = [show for show in rows if alike(asked, words_of(show.title))]
    found += [show for show in rows if show not in found and all(
        any(same(one, word) for word in words_of(f"{show.title} {show.by}")) for one in asked)]
    return found or podcasts(words, only=_READ_ALOUD)


#: Это не имя сказки, а для кого она и какая. 30.12 «сказку для ребёнка» колонка искала одиннадцать секунд и не нашла.
_NOT_A_TITLE = re.compile(
    r"\bдля\b.*?(?=\b(?:про|о|об)\b|$)|\b(?:ребен(?:ку|очку)|ребят(?:ам|ишкам)|дет(?:ям|кам|ишкам)|малыш(?:у|ам|ке|кам)"
    r"|сын(?:у|очку|ишке|овьям)|доч(?:ке|ери|еньке|урке|кам|ерям)|внук(?:у|ам)|внучк(?:е|ам)|мальчик(?:у|ам)"
    r"|девочк(?:е|ам)|(?:детск|добр|хорош|интересн|коротк|коротеньк|длинн|нов|друг|любим|волшебн|красив|смешн|весел)"
    r"(?:ая|ую|ое|ой|ые|ых|енькую)|про|о|об)\b")


def tales(folder: Path, words: str) -> list:
    """Сказка по названию: ``(передача, выпуск)`` — во всех детских передачах сразу. Без имени («для ребёнка») — сами
    передачи, а назвали одну из них («сказку на ночь» — это «Сказка на ночь») — она: выпуск «Как на земле появилась
    ночь» просили не так."""
    asked, shows, called = [word for word in words_of(words) if not word.startswith("сказк")], [], []
    title = words_of(_NOT_A_TITLE.sub(" ", " ".join(asked)))
    for names, link, known, apple in _rows(folder / "shows.txt"):
        if known == "сказки":
            shows.append(Show(TALE, names.split(",")[0], link, apple=int(apple or 0)))
            its = [[word for word in words_of(name) if not word.startswith("сказк")] for name in names.split(",")]
            if any(alike(asked, name) or alike(title, name) for name in its):
                called.append(shows[-1])
    if called or not title:
        return [(show, None) for show in called or shows]

    def look(show: Show) -> list:
        """Сказано всё имя — раньше, чем только оно без «для ребёнка»."""
        try:
            try:
                items = [item for item in _feed(show.link) if item != "serial"]
            except Offline:
                items = latest(show, 200) if show.apple else []
        except Offline:
            return []
        ranks = [(4 * _named(asked, item.title) + _named(title, item.title), show, item) for item in items]
        return [row for row in ranks if row[0]]

    with ThreadPoolExecutor(len(shows)) as pool:
        found = [row for rows in pool.map(look, shows) for row in rows]
    return [(show, item) for _, show, item in sorted(found, key=lambda row: -row[0])]


#: Где искать песни: многих в российском магазине уже нет. 30.12 на «Шаман, Я русский» в нём нашлась перепевка SHAMANOV
#: без слов, а сам SHAMAN — только в американском.
_STORES = "RU", "US"
_LETTERS = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    "a b v g d e e zh z i i k l m n o p r s t u f kh ts ch sh sch _ y _ e yu ya".split()))


def _latin(words: str) -> list:
    """Слова латиницей: «Шаман» и «SHAMAN» — один и тот же."""
    return words_of("".join(_LETTERS.get(letter, letter) for letter in words.lower()).replace("_", ""))


#: После этих слов — имя песни. Одного глагола довольно, когда за ним не одно слово: «включи её» — не песня «Её».
_ASKS_SONG = re.compile(r".*\b(?:песн[юя]|песенк[ау]|трек|композици[юя])\b ?"
                        r"|.*?\b(?:(?:включи|поставь|вруби|запусти|найди|проиграй)(?:те|ть)?|послушать)\b (?=\w+ \w)")
#: А после этих — уже не имя; и чем песню не называют, а описывают: «про коня», «для детей», «ту, что вчера».
_SONG_ENDS = re.compile(r"(?: |^)(?:(?:пожалуйста|еще раз|снова|опять|сейчас|(?:по)?(?:громче|тише)) ?)+$")
_DESCRIBED = frozenset("про о об обо для из с со без на в где как что чтобы типа вроде эту ту ее его мою нашу свою "
                       "которую которая".split())


def _song_said(said: str) -> str:
    """Имя песни, как его сказали; пусто — её не назвали."""
    line = " ".join(words_of(said))
    asked = _ASKS_SONG.match(line)
    name = _SONG_ENDS.sub("", line[asked.end():]) if asked else ""
    spelt = re.sub(r"\b(?:\w ){2,}\w\b",  # «м о г н у» — то же слово по буквам
                   lambda run: run[0].replace(" ", "") if set(run[0]) - set(" авикосуя") else run[0], name)
    name = name if spelt == name else " ".join(dict.fromkeys(spelt.split()))
    return name if taste(name) and name.split()[0] not in _DESCRIBED and len(name.split()) < 9 else ""


def _says(words: str, name: str) -> bool:
    """Есть ли в запросе модели каждое сказанное слово: «SHAMAN Я русский» на «Шамана, я русский»."""
    there = [*words_of(words), *_latin(words)]
    return all(any(same(one, other) or len(other) > 2 and "".join(_latin(one)).startswith(other) for other in there)
               for one in words_of(name))


def _called_so(show: Show, name: str) -> bool:
    """Сказано ли имя песни целиком и ничего, кроме него и исполнителя."""
    title, said = set(_latin(re.sub(r"[(\[].*", "", show.title))), set(_latin(name))
    return bool(title) and title <= said <= title | set(_latin(show.by))


def songs(words: str, said: str = "") -> list:
    """Песня по запросу модели ``words`` — или та, которую назвали в просьбе ``said`` буква в букву, если модель её имя
    поправила: 31.12 на «включи песню „Я тебя могну“» четыре раза подряд играла «Я тебя люблю»."""
    name = _song_said(said)
    exact = [] if not name or _says(words, name) else [show for show in _sold(name) if _called_so(show, name)]
    return exact or _sold(words)


def _sold(words: str) -> list:
    """Песня по названию, с исполнителем или без: ``link`` — отрывок, ``by`` — чья. Впереди — та, где есть каждое слово
    просьбы, буква в букву; переделки и то, что магазин пометил как не для детей, — в конце."""
    asked, wanted, rows = words_of(words), _latin(words), {}
    if not asked:
        return []

    def look(store: str) -> list:
        return _json(SEARCH, term=words, media="music", entity="song", country=store, limit=15).get("results", [])

    with ThreadPoolExecutor(len(_STORES)) as crew:
        jobs = [crew.submit(look, store) for store in _STORES]
    if all(job.exception() for job in jobs):
        raise jobs[0].exception()
    for shelf, job in enumerate(jobs):
        for place, item in enumerate([] if job.exception() else job.result()):
            title, by, link = (" ".join((item.get(key) or "").split())
                               for key in ("trackName", "artistName", "previewUrl"))
            if title and link:
                whole = f"{title} {by} {item.get('collectionName') or ''}"
                there = _latin(f"{by} {title}")
                rank = (not _REMAKE.search(words) and bool(_REMAKE.search(whole)),
                        item.get("trackExplicitness") == "explicit", -_named(asked, f"{by} {title}"),
                        -sum(word in there for word in wanted), shelf, place)
                same = title.lower(), by.lower(), rank[1]  # в обоих магазинах — одна и та же
                rows.setdefault(same, (rank, Show(SONG, title, link, by)))
    return [show for _, show in sorted(rows.values(), key=lambda row: row[0])]


def track(number: str, store: str = "ru") -> str:
    """Отрывок песни по номеру записи у Apple: «угадай мелодию» играет ту самую, а не похожую."""
    rows = _json(LOOKUP, id=number, country=store).get("results", [])
    link = next((row["previewUrl"] for row in rows if row.get("previewUrl")), "")
    if not link:
        raise Gone(f"записи {number} в магазине {store} нет")
    return link


def _chapter(title: str, number: int) -> str:
    """Как назвать главу вслух: у русских книг названия глав бывают и английские — «First Night» в «Белых ночах»."""
    own, name = re.fullmatch(r"(?:(\d+)\s*[-–—.]\s*)?(.*)", title.strip()).groups()
    return name if re.search("[а-яё]", name.lower()) else f"глава {int(own or number)}"


def _chapters(link: str) -> list:
    files = _json(f"{BOOKS}/metadata/{link}/files").get("result", [])
    mp3 = [item for item in files if item.get("name", "").endswith(".mp3")]
    light = [item for item in mp3 if item.get("format") == "64Kbps MP3"] or mp3  # речи хватает, а сети легче
    return [Item(_chapter(item.get("title") or "", number),
                 f"{BOOKS}/download/{link}/{urllib.parse.quote(item['name'])}", item["name"],
                 _seconds(str(item.get("length") or "")))
            for number, item in enumerate(sorted(light, key=lambda item: item["name"]), 1)]


# ------------------------------------------------------------------ выпуски


def items(show: Show) -> Iterator[Item]:
    """Что в ней играть, по порядку: у передачи — от свежего выпуска к старым, у книги и рассказа по частям — с
    начала."""
    if show.kind in (RADIO, SONG):
        yield Item(show.title, show.link, show.link)
    elif show.kind == BOOK:
        yield from _chapters(show.link)
    else:
        feed = _feed(show.link)
        first = next(feed, None)
        if first == "serial":  # лента идёт от новых к старым, а слушать — с первой части
            yield from sorted(feed, key=lambda item: item.day)
        elif first:
            yield first
            yield from (item for item in feed if item != "serial")
