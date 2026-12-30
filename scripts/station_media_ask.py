"""Просьба о подкасте, радио или книге словами: то, что понятно без модели (ADR-0148). Остальное решает модель — у неё
есть тул."""
from __future__ import annotations

import re
from typing import NamedTuple, Optional

import station_noise
from station_media import BOOK, NOISE, PODCAST, RADIO, SONG, TALE, louder, taste
from station_when import Phrase, spans
from station_words import words_of

#: На столько мотаем, когда не сказано, на сколько, и столько спят под радио самое большее.
STEP_S, SLEEP_MAX_S = 30, 6 * 3600


class Order(NamedTuple):
    """Что сделать. ``what`` — имя или тема, ``topic`` — «про что-то», ``guess`` — радио не назвали («включи джаз»):
    слушаться, только если такой жанр или станция есть в списке."""

    do: str
    kind: str = ""
    what: str = ""
    topic: bool = False
    seconds: int = 0
    guess: bool = False


_START = (r"(?:включи(?:те|ть)?|включай|поставь(?:те)?|запусти(?:те)?|заведи(?:те)?|вруби|врубай|найди(?:те)?|открой"
          r"|(?:я )?хочу (?:послушать|слушать)|(?:давай )?послушаем|давай|проиграй|воспроизведи|почитай(?:те)?"
          r"|прочитай(?:те)?|можешь включить|можно(?: включить)?)")
_ANY = (r"(?:(?:мне|нам|пожалуйста|ка тогда|тогда|еще|(?:какой|какую|какое|какие|что) нибудь|любой|любую|любое"
        r"|самый|самую|хороший|хорошую|интересный|интересную|интересное) )*")
_FRESH = r"(?:(?:свежий|последний|новый|крайний|сегодняшний|свежую|последнюю|новую) )?"
_SHOWS = r"подкаст(?:а|ы|ик|ов)?|передач[уи]"
_ABOUT = r"(?:про|о|об|обо|на тему|по теме)"
_RULES = [(kind, re.compile(rf"{_START} {_ANY}{rule}")) for kind, rule in (
    (PODCAST, rf"{_FRESH}(?:выпуск|эпизод|серию) (?:(?:{_SHOWS}) )?(?P<what>.+)"),
    (PODCAST, rf"{_FRESH}(?:{_SHOWS})(?: (?P<about>{_ABOUT}))?(?: (?P<what>.+))?"),
    (BOOK, r"(?:аудио ?)?книг[уи](?: (?P<about>про|о|об))?(?: (?P<what>.+))?"),
    (TALE, r"(?:аудио ?)?сказк[уи](?: (?P<about>про|о|об))?(?: (?P<what>.+))?"),
    (TALE, r"(?P<what>\S+[ую]ю(?: \S+[ую]ю)?) (?:аудио ?)?сказку"),
    (RADIO, r"(?:(?:радио ?)?станцию|радио)(?: (?P<what>.+))?"),
    (RADIO, r"(?P<what>\S+(?: \S+)?) радио"),
    # «Включи голос Кореи» — станция, а не просьба говорить другим голосом
    (RADIO, r"(?P<what>голос (?:америки|кореи|китая|японии|турции|ирана|вьетнама|индии|россии|израиля|греции|армении"
            r"|грузии|монголии|кубы))"),
    (RADIO, r"(?:(?P<what>\S+(?: \S+){0,2}) )?(?P<music>музыку)(?: (?P<more>\S+(?: \S+)?))?"),
    (RADIO, r"(?P<what>(?:\S+[ыи]е )?\S+) (?P<music>песни)(?: (?P<more>для \S+))?"),
)]
_GUESS = re.compile(rf"{_START} {_ANY}(?P<what>\S+(?: \S+){{0,2}})")
_NOISE = re.compile(rf"(?:{_START} {_ANY})?(?P<what>.+)")

_THING = (r"(?:(?:этот|эту|это|наш|нашу|мой|мою) )?(?:подкаст|передачу|выпуск|радио|станцию|книгу|аудиокнигу|главу"
          r"|сказку|музыку|воспроизведение|звук|шум|слушать|играть|читать)")
#: Чем зовут то, что играет по радио: «другую музыку» — это другая станция, а не станция «Другая».
_ON_AIR = r"(?:радио)?станци[юя]|волн[уа]|музык[уа]|песн[юяи]|мелоди[юя]|трек"
#: О чём спрашивают: «что это за станция».
_IS = "(?:подкаст|передача|выпуск|станция|радио|книга|сказка|песня|музыка)"
#: Пульт. ``free`` — слова называют передачу, и понятно это всегда; остальные — пока что-то играет или стоит на паузе.
#: «Выключен» и «в продаже» — «выключи» и «продолжи», какими их записывает облако (26.12, живая колонка).
_CONTROLS = [(Order(do, seconds=seconds), re.compile(rule), free) for do, seconds, rule, free in (
    ("pause", 0, rf"(?:поставь )?(?:на )?пауз[ау](?: {_THING})?|приостанови(?: {_THING})?|останови(?:сь)?", False),
    ("stop", 0, rf"(?:выключи|останови|заверши|убери|закрой) {_THING}|хватит {_THING}", True),
    ("stop", 0, "выключи(?:сь)?|выключай|отключи(?:сь)?|выключен[ао]?", False),
    ("resume", 0, rf"(?:продолжи(?:ть|м)?|продолжай|возобнови|верни|включи дальше|включи обратно) {_THING}"
                  rf"(?: дальше)?|(?:читай|играй|слушаем) дальше|сними с паузы", True),
    ("resume", 0, "продолжи(?:ть|м)?|продолжай|включи дальше|играй|верни|включи(?: обратно)?|в продаже", False),
    ("next", 0, r"(?:включи |давай |поставь )?следующ\w+(?: (?:выпуск|глав[уа]|часть|серию|эпизод|рассказ|сказк[уа]))?"
                r"|дальше|листай|переключи|пропусти(?: выпуск| главу| песню| трек)?", False),
    ("other", 0, r"(?:включи |давай |поставь |переключи на |найди |хочу )?(?:друг\w+|следующ\w+"
                 r"|(?:что|чего) нибудь друго\w+)"
                 rf"(?: (?:подкаст|передач[уа]|радио|книг[уа]|сказк[уа]|{_ON_AIR}))?"
                 rf"|(?:смени|поменяй|переключи) (?:радио|{_ON_AIR})", False),
    ("previous", 0, r"(?:включи |давай |верни )?предыдущ\w+(?: (?:выпуск|глав[уа]|часть|серию|эпизод))?", False),
    ("back", STEP_S, "(?:перемотай |отмотай |промотай )?(?:немного |чуть )?назад", False),
    ("ahead", STEP_S, "(?:перемотай |промотай )?(?:немного |чуть )?вперед", False),
    ("again", 0, rf"(?:включи |начни |давай )?(?:{_THING} )?(?:с начала|сначала|заново)", False),
    ("now", 0, rf"что (?:это )?(?:сейчас )?(?:играет|звучит|включено)|что (?:это )?за {_IS}(?: играет)?"
               rf"|как (?:это )?называется(?: (?:этот |эта |это )?{_IS})?|(?:какой|какая|какое) это {_IS}"
               r"|сколько осталось(?: слушать)?", False),
)]


#: Что продолжить: «продолжи книгу».
_KINDS = {PODCAST: "подкаст|передачу|выпуск", BOOK: "книгу|аудиокнигу|главу", TALE: "сказку",
          RADIO: "радио|станцию|музыку", SONG: "песню|трек"}


def _kind_in(line: str) -> str:
    return next((kind for kind, words in _KINDS.items() if re.search(rf"\b(?:{words})\b", line)), "")


def _clean(text: str) -> str:
    """Слова просьбы в одном виде: без знаков, «ё» и вежливости в конце."""
    line = re.sub(r"^(?:ну |а |и |так |слушай |давай ка |ка )+", "", " ".join(words_of(text)))
    return re.sub(r"(?: пожалуйста| будь добра?)+$", "", line)


def _timed(text: str, near: bool) -> Optional[Order]:
    """«Перемотай на минуту назад», «выключи радио через полчаса»."""
    phrase = Phrase(text)
    span = next(iter(spans(phrase.line)), None)
    if not span:
        return None
    rest = _clean(phrase.cut(span.start, span.end).line)
    if span.link == "через":
        off = re.fullmatch(rf"(?:выключи|останови) (?:{_THING})|(?:выключись|выключи|остановись)", rest)
        about = off and (near or rest not in ("выключись", "выключи", "остановись"))
        return Order("sleep", seconds=span.seconds) if about and 0 < span.seconds <= SLEEP_MAX_S else None
    move = re.fullmatch(r"(?:перемотай|отмотай|промотай|мотай)?(?: на)? ?(назад|вперед)", rest)
    return Order("back" if move[1] == "назад" else "ahead", seconds=span.seconds) if near and move else None


def asked(text: str, near: bool = False) -> Optional[Order]:
    """Фраза без имени колонки → просьба или ``None``: решит модель. ``near`` — что-то играет или стоит на паузе:
    «дальше» и «выключи» — об этом."""
    line = _clean(text)
    timed = _timed(text, near)
    if timed:
        return timed
    for order, rule, free in _CONTROLS:
        if (near or free) and rule.fullmatch(line):
            return order._replace(kind=_kind_in(line)) if order.do == "resume" else order
    noise = station_noise.called(_NOISE.fullmatch(line)["what"]) if line else None
    if noise:  # «включи шум дождя», «звуки моря»: раньше радио, у которого есть и такое
        return Order("start", NOISE, noise.title)
    for kind, rule in _RULES:
        match = rule.fullmatch(line)
        if match:
            named = match.groupdict()
            what = " ".join(filter(None, map(named.get, ("what", "music", "more"))))
            if named.get("music"):  # «старую музыку»: без этого слова нашлось бы «Старое радио», а в нём — спектакли
                genre = taste(what)
                if near and louder(what) and genre == named["music"]:
                    return None  # «включи музыку погромче», а она играет, — о громкости
                what = genre if genre != named["music"] else ""
            if kind == RADIO and re.fullmatch(r"друг\w+", what):  # «другое радио», когда ничего не играет, — любое
                what = ""
            return Order("start", kind, what, bool(named.get("about")))
    match = _GUESS.fullmatch(line)
    return Order("start", RADIO, match["what"], guess=True) if match else None
