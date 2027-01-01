"""Снимки, на которые смотрит зрячая модель: чужой — чтобы узнать, как это выглядит, и свой — нарисовать по нему.

Чужой — из статьи Википедии, для художника (:mod:`station_artist`). 31.12 хозяин попросил нарисовать известный памятник,
вышло неузнаваемо, и он сказал: «не знаешь, что это такое, — зайди посмотри, как он выглядит». Статью берём только с тем
самым именем: похожая — это уже о другом. Снимок никуда не идёт: зрячая модель пересказывает его словами, а рисует художник
своё.

Свой присылают в чат (:mod:`station_telegram`). В тот же день хозяин кинул туда картинку, а бот ответил, что понимает только
слова: «он должен был по ней нарисовать на лампе». Зрячая модель говорит, что на ней, или отвечает, если о ней спросили."""

from __future__ import annotations

import base64
import json
import re
import ssl
import urllib.request
from http.client import HTTPException
from typing import Callable, NamedTuple, Optional
from urllib.parse import urlencode

import station_company as company

_API, _AGENT = "https://ru.wikipedia.org/w/api.php?", "igorek-speaker/1.0 (https://github.com/krikz/rob_box_station)"
#: Сколько ждём каждый ответ, с, какой ширины просим снимок и сколько байтов в нём, не больше.
_WITHIN_S, _WIDE, _MOST = 8, 400, 1_500_000
#: Начало файла → чем он назовётся зрячей модели. Чертежи и значки в статьях бывают и другими — их не берём.
_KINDS = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png", b"RIFF": "image/webp"}
#: Сколько ждём её слов о присланном, с, и о каждом из тех, кто на нём вместе, — их больше. И сколько раз спрашиваем: один
#: вопрос из десяти в плохой час зависает.
_LOOK_S, _PEOPLE_S, _LOOKS = 15, 20, 3
#: Что нарисовать по присланной картинке: человеку, художнику и близко ли снято. Вопрос и описание — по-английски:
#: по-русски она забывала то волосы, то бороду. И без примера ответа: с ним она трижды из четырнадцати пересказала не
#: картинку, а его (замеры 31.12).
_DRAW = """An artist will draw a tiny picture, 14x14 pixels, after this one, but cannot see it: tell the artist what to draw. Pick
the ONE main subject — the biggest or the one the picture is about; people posing together are one subject. Answer with three
lines and nothing else.
Line 1, in Russian, at most 10 words: who or what it is and what it is doing. Give no name you are not sure of.
Line 2, in English, at most 35 words: the same for the artist — what it is doing and with what, its colors and the features it
is recognized by; for a person or a character — the hair, the beard or glasses, the eyes if they are unusual, and the clothes.
Leave out small details, lettering, everything behind the subject and where in the frame it is.
Line 3, one word: group — the subject is two or more people or human-like characters together; face — it is one of them, shown
from the waist up or closer; whole — anything else."""
#: Подпись помогает выбрать, о чём рассказать: «только ёлку». А исполнит её режиссёр лампы: «пусть танцует» зрячей не даётся.
_CHOSEN = ("\nThe person who sent it wrote: «{words}». If these words name somebody or something in the picture, that is the "
           "subject.")
#: На снимке их несколько: по чему узнать каждого. Слова — только те, которые понимает код (:mod:`station_company`).
_PEOPLE = f"""An artist will draw the people of this picture side by side, each 7x15 pixels, but cannot see it: tell the artist
what each of them looks like. Take everybody the picture is about: people, people in costumes, human-like characters, — from
left to right, at most {company.MOST}; skip passers-by far behind them. Answer with JSON only: a list with one object for each of
them. The keys, and the only words allowed in each:
{chr(10).join(f"{key}: {', '.join(words)}" for key, words in company.TRAITS.items())}
hat_color, hat_trim (the color of its pompom, brim or stripes, or none), hair_color (or blond)
top (the color of the jacket, the shirt or the dress), scarf (its color, or none)
legs (the color of the trousers or the skirt, or none if they are not seen)
skin: light, tan, dark, or a color if it is not a human one
Colors: {', '.join(company.PAINTS)}."""
_ONLY = ("\nThe person who sent it wrote: «{words}». If these words name only some of the people in the picture, list only "
         "those.")
#: Пиксельную картинку уже перенесли точка в точку (:mod:`station_pixelart`): осталось узнать, как на ней кого зовут.
_NAMES = """This is pixel art with {count} separate drawings on it. Name each of them from left to right, in Russian, in one to
three words: its main color and who or what it is. Answer with JSON only: a list of {count} strings."""
_ANSWER = ("A person sent this picture and asks: «{words}». Answer in Russian, warmly and briefly: one or two sentences. If the "
           "picture does not tell, say so honestly.")
#: Спрашивают о самой картинке: «что это?», «какая порода». А «нарисуешь?» и «можно такое на лампу?» — просьба.
_ASKS = re.compile(r".*\?\W*|\W*(?:(?:а|и|ну)\W+)*(?:что|кто|какой|какая|какое|какие|чей|чья|чьё|чьи|сколько|где|откуда"
                   r"|почему|зачем)\b(?!-).*", re.I | re.S)
#: Чем кончается неудачный вопрос облаку: сетью, отказом или ответом не о том.
_LOST = (OSError, HTTPException, ValueError, LookupError, TypeError, RuntimeError)
_GROUP = re.compile(r"(?im)^\W*(?:line\s*3\W*)?group\W*$")
_TO_DRAW = re.compile(r"рису(?:й|е|ю)|рисовать|изобраз|ламп", re.I)
_ON_LAMP = re.compile(r"\bна\s+(?:\w+\s+)?ламп\w+", re.I)


class Sitter(NamedTuple):
    """С кого рисовать: присланная картинка (:func:`address`), портрет ли это, а если их там несколько — приметы каждого. С
    пиксельной рисовать незачем: вместо примет — имена готовых рисунков."""

    picture: str
    face: bool
    people: tuple = ()


class Seen(NamedTuple):
    """Что на присланной картинке: словами для человека, по-английски для художника и сама она — ему же."""

    line: str
    look: str = ""
    sitter: Optional[Sitter] = None


def address(picture: bytes) -> str:
    """Картинка — адресом, каким её берёт облако. Не картинка — пусто."""
    kind = next((kind for start, kind in _KINDS.items() if picture.startswith(start)), "")
    return f"data:{kind};base64,{base64.b64encode(picture).decode()}" if kind else ""


def fetched(url: str) -> bytes:
    """Ответ сервера, не больше :data:`_MOST` байтов."""
    import certifi  # noqa: PLC0415

    request = urllib.request.Request(url, headers={"User-Agent": _AGENT})
    with urllib.request.urlopen(request, timeout=_WITHIN_S,
                                context=ssl.create_default_context(cafile=certifi.where())) as answer:
        return answer.read(_MOST)


def photo_of(article: str, fetch: Callable[[str], bytes] = fetched) -> tuple:
    """Снимок из статьи с таким именем: чем он назовётся и сами байты. Нет статьи или снимка — пусто."""
    page = json.loads(fetch(_API + urlencode({
        "action": "query", "format": "json", "formatversion": 2, "titles": article, "redirects": 1,
        "prop": "pageimages|pageprops", "piprop": "thumbnail", "pithumbsize": _WIDE, "ppprop": "disambiguation",
    })))["query"]["pages"][0]
    source = (page.get("thumbnail") or {}).get("source")
    if not source or "disambiguation" in page.get("pageprops", {}):  # «Мир» — это десяток статей, и снимок не о том
        return "", b""
    picture = fetch(source)
    return next(((kind, picture) for start, kind in _KINDS.items() if picture.startswith(start)), ("", b""))


def asks(words: str) -> bool:
    """О присланной картинке спрашивают, а рисовать не просят."""
    return bool(_ASKS.fullmatch(words)) and not _TO_DRAW.search(words)


def seen(picture: bytes, words: str, ask: Callable[[str, dict, float], dict], log: Callable[[str], None],
         exact: Callable[[], list] = list) -> Seen:
    """Присланная картинка и слова при ней → что на ней нарисовать, а спросили (:func:`asks`) — ответ в ``line``. ``ask`` —
    облако (:func:`station_artist.asked`), ``exact`` — кого с картинки уже перенесли точка в точку, по именам. Не разглядеть —
    пусто."""
    shown, named = address(picture), " ".join(_ON_LAMP.sub(" ", words).split())
    chosen = _CHOSEN.format(words=named) if re.search(r"\w", named) else ""
    question = _ANSWER.format(words=words) if asks(words) else _DRAW + chosen
    for _ in range(_LOOKS * bool(shown)):
        try:
            said = str(ask("coding_plan/vlm", {"prompt": question, "image_url": shown}, _LOOK_S)["content"])
            told = Seen(_plain(said)) if asks(words) else _drawn(said, shown)
        except _LOST as exc:
            log(f"🔎 картинку не разглядел: {type(exc).__name__}: {exc}")
            continue
        if told.sitter and (ready := exact()):
            return told._replace(sitter=Sitter(shown, False, tuple(ready)))
        if told.sitter and _GROUP.search(said):
            return told._replace(sitter=Sitter(shown, False, tuple(together(shown, named, ask, log))))
        return told
    ready = exact()  # облако молчит, а точки — вот они
    return Seen("пиксельный рисунок", "pixel art", Sitter(shown, False, tuple(ready))) if ready else Seen("")


def called(shown: str, count: int, ask: Callable[[str, dict, float], dict], log: Callable[[str], None]) -> list:
    """Как зовут рисунки с пиксельной картинки, слева направо. Не сказала или двоих назвала одинаково — по порядку."""
    try:
        said = str(ask("coding_plan/vlm", {"prompt": _NAMES.format(count=count), "image_url": shown}, _LOOK_S)["content"])
        names = [" ".join(re.findall(r"[\w-]+", str(name).lower())) for name in json.loads(
            said[said.find("["):said.rfind("]") + 1])]
        if len(set(names)) == count and all(names):
            return names
        log(f"🔎 рисунков {count}, а имён {names}")
    except _LOST as exc:
        log(f"🔎 кто на пиксельной картинке, не разобрал: {type(exc).__name__}: {exc}")
    return [f"рисунок {number}" for number in range(1, count + 1)]


def together(shown: str, words: str, ask: Callable[[str, dict, float], dict], log: Callable[[str], None]) -> list:
    """Кто на снимке вместе, слева направо: приметы каждого. Не вышло — пусто: нарисуют их одной картинкой."""
    question = _PEOPLE + _ONLY.format(words=words) * bool(re.search(r"\w", words))
    for _ in range(_LOOKS - 1):
        try:
            said = str(ask("coding_plan/vlm", {"prompt": question, "image_url": shown}, _PEOPLE_S)["content"])
            if people := company.listed(json.loads(said[said.find("["):said.rfind("]") + 1])):
                log(f"🔎 на снимке их {len(people)}: " + "; ".join(" ".join(one.values()) for one in people))
                return people
        except _LOST as exc:
            log(f"🔎 кто на снимке, не разобрал: {type(exc).__name__}: {exc}")
    return []


def _plain(said: str) -> str:
    """Слова без разметки. Посреди русских у модели проскакивают иероглифы: их человеку не надо."""
    return " ".join(re.sub(r"[\u2e80-\uffef]+", " ", re.sub(r"[*`#]+", "", said)).split())


def _drawn(said: str, shown: str) -> Seen:
    """Строки её ответа по порядку. Пришла одна — она и художнику."""
    lines = [re.sub(r"(?i)^\W*(?:line|строка)\s*\d\W*", "", line).strip(" .") for line in map(_plain, said.splitlines())]
    line, *more = filter(None, lines)
    look = " ".join(one for one in more if len(one.split()) > 1)
    return Seen(line[:1].lower() + line[1:], look or line, Sitter(shown, "face" in map(str.lower, more)))
