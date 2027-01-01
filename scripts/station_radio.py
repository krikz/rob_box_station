"""Станция, которой нет в комплекте: колонка находит её и настраивает поток сама — просьба хозяина 27.12.2026.

Ступени — от быстрой к долгой, до первой удачи:

1. ``radio-browser.info`` по имени, как его сказали, и латиницей: семьдесят тысяч станций;
2. модель говорит, как станция зовётся на своём языке («Голос Кореи» — Voice of Korea), а просили не станцию — что за
   страна, язык и музыка, и каталог спрашивают снова;
3. поиск в интернете: на страницах станции ищем ссылки на поток;
4. станции нет нигде — другая из той же страны, если она заграничная, или с той же музыкой, если её назвали («номер
   один техно»), и колонка так и скажет.

Из найденных впереди та, чей звук сюда доходит: провайдеры в России обрывают многие зарубежные серверы на первых
килобайтах, и такая станция замолкает через две секунды. Найденное помнится."""
from __future__ import annotations

import itertools
import json
import re
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Callable, Iterable, NamedTuple, Optional

import station_media as media
from station_hls import is_list
from station_keep import keep_json
from station_media import RADIO, Offline, Show
from station_stream import listed
from station_words import akin, words_of

#: Сколько станций предлагать на «другую» и сколько найденных помнить.
OFFERED, REMEMBERED = 16, 60
#: Сколько станций слушать разом — не играя: каждая занимает три мегабайта. Звук доходит, если пришло столько кусков
#: по 0,1 с: обрыв случается на второй секунде. Ждём этого не дольше, с, а зазвучала одна — столько ещё ждём тех, кто
#: в списке раньше неё.
WAVE, SOUNDS, LISTEN_S, GRACE_S = 8, 40, 8.0, 1.5
#: Сколько страниц из поиска открыть, сколько ссылок проверить и во скольких буквах от ссылки искать имя станции.
PAGES, LINKS, AROUND = 6, 12, 200
#: Сервер каталога думает дольше стольких секунд — спросить и следующий; столько ждём весь поиск.
HURRY_S, SEARCH_S = 1.5, 30.0
#: Сколько станций просить у каталога. Восемь — это десять килобайт: столько проходит и там, где провайдер обрывает
#: длинный ответ.
MANY, FEW = 30, 8
#: Станция не та, что назвали, а другая: из той же страны или с той же музыкой (``Show.by``).
NEARBY, ALIKE = "nearby", "alike"
#: Что спросить у модели.
ASK = """Человек попросил умную колонку включить радио. Скажи, что искать в международном каталоге станций.
Просьбу услышали на слух, в ней бывают ошибки. Верни только JSON, без пояснений:
{"names": [], "country": "", "language": "", "tag": ""}
names — если назвали станцию: до пяти её имён, настоящее на языке станции и по-английски; короткие, как в каталоге.
Просят не станцию, а страну, язык или музыку — names пуст.
country — код страны ISO: просят её радио или станция оттуда. language — язык вещания по-английски, если он ясен.
tag — жанр по-английски, одним-двумя словами, если просят музыку.
Примеры:
«голос кореи» — {"names": ["Voice of Korea", "조선의 소리"], "country": "KP", "language": "korean", "tag": ""}
«японии» — {"names": [], "country": "JP", "language": "japanese", "tag": ""}
«на испанском» — {"names": [], "country": "", "language": "spanish", "tag": ""}
«бразильскую самбу» — {"names": [], "country": "BR", "language": "", "tag": "samba"}"""
_LATIN = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                  "a b v g d e e zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya".split()))
_LINK = re.compile(r"""https?:(?:\\?/){2}[^\s"'<>()\[\]{}|`*]+""", re.I)
#: Так выглядят ссылки на эфир.
_AIR = re.compile(r"\.(?:mp3|aac|m3u8?|pls|ogg|opus)\b|:\d{4,5}/|/(?:stream|live|listen|radio|;)|\d{2,3}k?$", re.I)
#: А это не эфир: значки, страницы, скрипты и записи передач.
_NOT_AIR = re.compile(r"\.(?:js|css|png|jpe?g|svg|webp|gif|ico|html?|php|json|xml|woff2?)(?:[?#]|$)|podcast|/episode",
                      re.I)


class Unheard(Offline):
    """Станции нашлись, но звук ни одной из них сюда не доходит."""


class Hint(NamedTuple):
    """Что о станции знает модель."""

    names: list
    country: str = ""
    language: str = ""
    tag: str = ""


def latin(words: str) -> str:
    """«Наше радио» → «nashe radio»: у половины станций имя записано латиницей."""
    return "".join(_LATIN.get(letter, letter) for letter in words.lower()).replace("_", "")


def _asked(**query) -> list:
    """Станции каталога, самые слушаемые — первыми. Сервер молчит — спросить и другой: чей ответ раньше, тот и взять.
    Молчат все — спросить у них же покороче."""
    asks = list(itertools.product((MANY, FEW), media.STATIONS))
    crew, places, waiting = ThreadPoolExecutor(len(asks)), iter(asks), set()
    try:
        while True:
            limit, place = next(places, (0, None))
            if place:
                waiting.add(crew.submit(media._json, place, hidebroken="true", order="clickcount", reverse="true",
                                        limit=limit, **query))
            elif not waiting:
                raise Offline("каталог радио не отвечает")
            done, waiting = wait(waiting, HURRY_S if place else None, FIRST_COMPLETED)
            for job in done:
                if not job.exception():
                    return job.result()
    finally:
        crew.shutdown(wait=False)


def _show(row: dict) -> Show:
    return Show(RADIO, " ".join(row["name"].split())[:80], row.get("url_resolved") or row["url"])


def _same(one: str, other: str) -> bool:
    """Одно слово имени. Русские слова склоняют, а латиницей имя пишут как есть: «Free Korea» — не «freefm.lk Korea»."""
    return one == other or bool(re.search("[а-я]", one)) and akin(one, other)


def _near(asked: list, row: dict) -> bool:
    """В имени станции есть все слова просьбы: каталог ищет и по куску слова — «вера» нашлась бы в «севера»."""
    words = words_of(row["name"])
    return all(any(_same(one, word) for word in words) for one in asked)


def _called(name: str) -> list:
    """Станции с таким именем. Имя целиком — раньше длинного."""
    asked = media._bare(words_of(name)) or words_of(name)
    rows = [row for row in _asked(name=name) if _near(asked, row)]
    if not rows and len(asked) > 1:  # каталог ищет слова подряд, а в имени они могут идти иначе
        rows = [row for row in _asked(name=max(asked, key=len)) if _near(asked, row)]
    return sorted(rows, key=lambda row: len(media._bare(words_of(row["name"]))) != len(asked))


def catalogue(names: Iterable[str]) -> list:
    """Станции с такими именами: чем раньше имя, тем раньше его станции."""
    names = list(dict.fromkeys(filter(None, names)))
    with ThreadPoolExecutor(max(1, len(names))) as crew:
        return _different(map(_show, itertools.chain.from_iterable(crew.map(_called, names))))


def _different(shows: Iterable[Show]) -> list:
    """Без повторов одного и того же потока."""
    found: dict = {}
    for show in shows:
        found.setdefault(show.link, show)
    return list(found.values())[:OFFERED]


def hinted(answer: str) -> Hint:
    """Ответ модели → подсказка; не разобрать — пустая."""
    try:
        told = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])
    except ValueError:
        return Hint([])
    if not isinstance(told, dict):
        return Hint([])
    names = told.get("names") if isinstance(told.get("names"), list) else []
    country, language, tag = (str(told.get(key) or "").strip() for key in ("country", "language", "tag"))
    return Hint([str(name).strip() for name in names if str(name).strip()][:5],
                country.upper() if re.fullmatch("[A-Za-z]{2}", country) else "", language.lower(), tag.lower())


def by_subject(hint: Hint) -> list:
    """Станции по жанру, стране и языку: сперва всё сразу, потом по одному."""
    found, about = [], {"tag": hint.tag, "countrycode": hint.country, "language": hint.language}
    known = [key for key, value in about.items() if value]
    alone = [[key] for key in known if len(known) == 1 or (key, about[key]) != ("countrycode", "RU")]
    for keys in ([known] if len(known) > 1 else []) + alone:  # «бурятское» — не любое из России
        if not found:
            exact = {"tagExact": "true"} if "tag" in keys else {}
            rows = _asked(**{key: about[key] for key in keys}, **exact)
            found = _different(map(_show, _fitting(hint.tag, rows)))
    return found


def _abroad(hint: Hint) -> list:
    """Другие станции той же страны. Своих это не касается: их знают по именам, и чужая вместо «Эха» — не ответ."""
    there = hint.country not in ("", "RU")
    return [show._replace(by=NEARBY) for show in by_subject(hint)] if there else []


def _alike(hint: Hint) -> list:
    """Станции с той музыкой, которую назвали вместе с именем."""
    return [show._replace(by=ALIKE) for show in by_subject(hint)] if hint.tag else []


def _fitting(genre: str, rows: list) -> list:
    """Впереди те, у кого жанр в имени, позади — кто назвался всеми жанрами сразу: у таких в каталоге по полсотни
    меток."""
    asked = words_of(genre)
    return sorted(rows, key=lambda row: (not _near(asked, row), (row.get("tags") or "").count(",") > 6))


# ------------------------------------------------------------------ поиск в интернете


def links_in(page: str) -> list:
    """Всё, что на странице похоже на адрес: ссылка и где она. Не похоже — картинки, скрипты, записи передач."""
    found = ((match[0].replace("\\/", "/").replace("&amp;", "&").rstrip(".,;\\"), match.start(), match.end())
             for match in _LINK.finditer(page))
    return [(link, start, end) for link, start, end in found if not _NOT_AIR.search(link)]


def sounds(url: str, names: Iterable[str] = ()) -> bool:
    """По этому адресу — эфир: звук или список, который к нему ведёт. И не чужой: поток сам говорит, чей он."""
    try:
        with media.fetch(url, timeout=5, patience=0) as answer:
            kind = (answer.headers.get("Content-Type") or "").lower()
            owner = answer.headers.get("icy-name") or ""
            start = answer.read1(4096)
    except (Offline, OSError, ValueError):
        return False
    return bool(start) and not _another(list(names), owner) and (
        is_list(start) or bool(listed(start, url)) or kind.startswith("audio/") or "ogg" in kind
        or start[:3] == b"ID3" or start[:1] == b"\xff" and start[1:2] >= b"\xe0")  # метка и начало кадра MP3 и AAC


def _another(names: list, owner: str) -> bool:
    """Поток назвался другой станцией. 31.12 вместо «Radio №1» играло «Radio Paradise: Mellow Mix», а колонка сказала
    «включаю Radio №1». Имя без «радио» и «фм» — не имя станции: «AutoDJ», «128 kbps»."""
    words = words_of(owner)
    told = media._bare(words)
    if not names or not told or len(told) == len(words):
        return False
    return not any(_same(one, word) for name in names for one in _distinct(name) for word in told)


def _distinct(name: str) -> list:
    """Слова, по которым станцию узнают. От «Радио №1» без «радио» осталась бы единица — она есть на любой странице."""
    bare = media._bare(words_of(name))
    return bare if any(len(word) > 2 and not word.isdigit() for word in bare) else words_of(name)


def _page(url: str) -> str:
    try:
        with media.fetch(url, timeout=6, patience=0) as answer:
            return answer.read(600_000).decode("utf-8", "replace")
    except (Offline, OSError, ValueError):
        return ""


def on_the_web(names: list, search: Callable[[str], list]) -> list:
    """Поток со страниц, которые нашёл поиск. ``search`` — запрос → ``[{"title", "body", "url"}]``."""
    rows = {row.get("url", "").partition("#")[0]: row  # одна страница приходит и несколькими кусками
            for row in search(f"{names[0]} radio live stream url mp3 m3u8")}
    with ThreadPoolExecutor(PAGES) as crew:
        pages = crew.map(_page, list(rows)[:PAGES])
        told = Counter(link for url, page in zip(rows, pages)
                       for link in _about(names, f"{url} {rows[url].get('title', '')}", page))
        # на поток похоже больше — раньше, а из них — тот, о котором говорит больше страниц; без потерь — полтора
        # мегабита в секунду, мобильной сети не по силам
        links = sorted(told, key=lambda link: ("flac" in link.lower(), not _AIR.search(link), -told[link]))[:LINKS]
        good = list(crew.map(lambda link: sounds(link, names), links))
    return [Show(RADIO, names[0][:80], link) for link, fine in zip(links, good) if fine][:OFFERED]


def _about(names: list, title: str, page: str) -> set:
    """Ссылки рядом с именем станции, а страница целиком о ней — все, что похожи на эфир, если их немного."""
    called = [_distinct(name) for name in names]
    links = links_in(page)
    near = {link for link, start, end in links
            if _named(called, page[max(0, start - AROUND):end + AROUND // 2])}
    likely = {link for link, *_ in links if _AIR.search(link)}
    return near or (likely if len(likely) <= 3 and _named(called, title) else set())


def _named(called: list, text: str) -> bool:
    """В тексте есть имя целиком, слово за словом: порознь «free» и «korea» найдутся в любом списке станций."""
    words = words_of(text)
    return any(all(map(_same, name, words[at:at + len(name)]))
               for name in called for at in range(len(words) - len(name) + 1))


# ------------------------------------------------------------------ всё вместе


class Finder:
    """Ищет станции и помнит найденные: ``radio_found.json``, имя просьбы → станции."""

    def __init__(self, path: Path, log: Callable[[str], None], think: Optional[Callable[[str], str]] = None,
                 search: Optional[Callable[[str], list]] = None, stream: Optional[Callable] = None) -> None:
        """``stream`` — открыть поток по адресу (``station_stream.Stream``): послушать, доходит ли звук."""
        self._path, self._log, self._think, self._search, self._stream = path, log, think, search, stream
        self._crew = ThreadPoolExecutor(2)

    def __call__(self, words: str) -> list:
        """Станции на эту просьбу, лучшая — первой. Каталог не ответил или поиск затянулся — :class:`Offline`; но что
        найдётся потом, запомнится, и на вторую просьбу станция включится сразу."""
        key = " ".join(words_of(words))
        kept = self._read().get(key)
        if kept:
            return [Show(RADIO, *row) for row in kept]
        try:
            return self._crew.submit(self._look, key, words).result(SEARCH_S)
        except TimeoutError as exc:
            raise Offline(f"радио «{words}»: ищу дольше {SEARCH_S:.0f} с") from exc

    def _look(self, key: str, words: str) -> list:
        troubles: list = []

        def heard(look: Callable[..., list], *about) -> list:
            """Каталог не отвечает или звук не доходит — искать дальше."""
            try:
                return self._heard(look(*about))
            except Offline as exc:
                troubles.append(exc)
                return []

        found = heard(catalogue, (words, latin(words)))
        if found:
            return found
        hint = self._hint(words)
        if hint.names:
            found = (heard(catalogue, hint.names) or heard(self._web, [*hint.names, words]) or heard(_abroad, hint)
                     or heard(_alike, hint))
        else:
            found = heard(by_subject, hint) or heard(self._web, [words])
        if found:
            self._keep({**self._read(), key: [[show.title, show.link, show.by] for show in found]})
        elif troubles:
            raise troubles[-1]
        return found

    def _heard(self, shows: list) -> list:
        """Станции, чей звук доходит, а за ними — те, кого дослушать не успели."""
        if self._stream is None or not shows:
            return shows
        for first in range(0, len(shows), WAVE):
            sounding, unknown = self._listen(shows[first:first + WAVE])
            if sounding:
                return [*sounding, *unknown, *shows[first + WAVE:]]
        self._log(f"📻 звук не доходит ни от одной из {len(shows)}")
        raise Unheard("звук не доходит")

    def _listen(self, shows: list) -> tuple:
        """Послушать все разом: кто зазвучал и кто ещё нет. Замолчавших здесь нет."""
        crew = ThreadPoolExecutor(len(shows))
        jobs = [crew.submit(self._sounds, show.link) for show in shows]
        crew.shutdown(wait=False)
        late = None  # до этого часа ждём тех, кто в списке раньше зазвучавшей
        while True:
            best = next((job for job in jobs if not job.done() or job.result()), None)
            if best is None or best.done() or late and time.monotonic() >= late:
                break
            if late is None and any(job.done() and job.result() for job in jobs):
                late = time.monotonic() + GRACE_S
            wait([job for job in jobs if not job.done()], late and max(0.0, late - time.monotonic()), FIRST_COMPLETED)
        told = list(zip(shows, jobs))
        return ([show for show, job in told if job.done() and job.result()],
                [show for show, job in told if not job.done()])

    def _sounds(self, link: str) -> bool:
        """Звук оттуда идёт и дальше первых килобайт."""
        got, until = 0, time.monotonic() + LISTEN_S
        try:
            stream = self._stream(link)
        except OSError:
            return False
        try:
            while got < SOUNDS and time.monotonic() < until:
                block = stream.read()
                if block == b"":
                    break
                got += bool(block)
        finally:
            stream.close()
        return got >= SOUNDS

    def forget(self, link: str) -> None:
        """Станция больше не играет: в следующий раз искать заново."""
        kept = self._read()
        left = {key: rows for key, rows in kept.items() if not any(row[1] == link for row in rows)}
        if left != kept:
            self._keep(left)

    def _hint(self, words: str) -> Hint:
        if not self._think:
            return Hint([])
        try:
            hint = hinted(self._think(f"Просьба: радио {words}"))
        except Exception as exc:  # noqa: BLE001 — модель не ответила: ищем, как сказано
            self._log(f"📻 подсказки нет: {type(exc).__name__}: {exc}")
            return Hint([])
        self._log(f"📻 может быть, это {hint}")
        return hint

    def _web(self, names: list) -> list:
        if not self._search:
            return []
        try:
            found = on_the_web(names, self._search)
        except Exception as exc:  # noqa: BLE001 — поиск не ответил
            self._log(f"📻 поиск в интернете: {type(exc).__name__}: {exc}")
            return []
        self._log(f"📻 нашёл в интернете: {[show.link for show in found]}")
        return found

    def _read(self) -> dict:
        try:
            kept = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return kept if isinstance(kept, dict) else {}

    def _keep(self, kept: dict) -> None:
        try:
            keep_json(self._path, dict(list(kept.items())[-REMEMBERED:]))
        except OSError as exc:  # не записалось — найдём ещё раз
            self._log(f"📻 radio_found.json не записан: {exc}")
