"""Просьба к телевизору словами: то, что понятно без модели (ADR-0148). Остальное решает модель — у неё есть тул."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

import station_tv_channels
from station_tv_channels import CALLED
from station_when import Phrase, spans


class Order(NamedTuple):
    """Что сделать. ``what`` — что искать, какое приложение или какой канал открыть, сколько процентов громкости."""

    do: str
    what: str = ""


#: «Следующий канал»: что листать — видео листает плеер, а каналы колонка сама.
CHANNEL = "канал"
_TV = re.compile(r"телевизор\w{0,2}|телек\w{0,2}|телик\w{0,2}|тв|твбокс\w{0,2}|приставк\w{1,2}")
_TUBE = r"ют(?:у|ю|ью)б(?:е|а|у|ом|ик\w{0,2}|чик\w{0,2})?|youtube"
#: Где искать видео: «Простоквашино на ютубе», «в ВК видео».
_PLACE = re.compile(rf"(?:\b(?:на|в|во|из|с|по)\s+)?\b(?:(?P<youtube>{_TUBE})|(?P<vk>(?:вк|vk)(?:\s+(?:видео|video))?|"
                    r"вконтакте))\b", re.IGNORECASE)
#: За этими именами — приложение, а не то, что в нём искать: «включи ютуб», «запусти Кинопоиск».
_APP = re.compile(rf"{_TUBE}|(?:вк|vk)(?: (?:видео|video))?|вконтакте|кинопоиск\w?|иви|окко|кион\w?|винк\w?|wink|"
                  r"рутуб\w?|rutube|нетфликс\w?|netflix|тик ?ток\w?|tiktok|премьер|амедиатек\w|коди|kodi|браузер\w?")
#: Чем закрывают приложение и что ещё при этом говорят: «потуши ВК видео», «убери вкладку ВК видео».
_CLOSE = frozenset("закрой закройте закрыть закрывай выключи выключите выключить потуши потушите убери уберите убрать "
                   "сверни сверните выйди выйдите".split())
_PANE = re.compile(r"вкладк\w+|ок(?:н|ошк)\w+|приложени\w+|картинк\w+")
#: Стоят перед «телевизором» и уходят вместе с ним: «на телевизоре», «по телику».
_AT = frozenset("на по у в с к из о про".split())
#: Слово → его смысл. Незнакомое слово, кроме :data:`_FILLERS`, — это уже то, что показать.
_SENSE = re.compile("|".join(f"(?P<{sense}>{words})" for sense, words in {
    "on": "включи(?:те|ть)?|включай|разбуди(?:те)?|вруби(?:те)?",
    "off": "выключи(?:те|ть|сь)?|выключай|отключи(?:те)?|выруби(?:те)?|вырубай|погаси(?:те)?|усыпи",
    "pause": "пауз[ауеы]|приостанови(?:те)?|останови(?:те)?|стоп|стой|замри|хватит",
    "go": "продолжи(?:те|ть)?|продолжа(?:й|йте|ем)|продолжено|играй|запускай",
    "next": r"следующ\w+|дальше|другой|другое|другую|переключи(?:те)?",
    "previous": r"предыдущ\w+|прошл\w+",
    "back": "назад|обратно|вернись|верни(?:те)?",
    "home": r"домой|главн\w+|меню",
    "close": "закро(?:й|йте)|закрыть|закрывай|сверни(?:те)?|выйди(?:те)?|выход",
    "start": "начала|сначала|заново",
    "begin": "начни(?:те)?|начать",
    "louder": "(?:по)?громче|прибавь(?:те)?",
    "quieter": "(?:по)?тише|убавь(?:те)?",
    "sound": r"звук\w*|громкост\w*",
    "without": "без",
    "hush": "заглуши(?:те)?",
    "number": r"\d{1,3}",
    "most": "максимум|полную",
    "least": "минимум",
    "put": "поставь(?:те)?|сними(?:те)?|сделай(?:те)?|нажми(?:те)?",
    "film": r"видео|ролик\w*|фильм\w*|кино(?:шк\w+)?|мульт\w*|сери[яию]|серий|сериал\w*|передач\w+|просмотр\w?",
    "thing": rf"экран\w*|(?:теле)?канал\w*|приложени\w+|{_TUBE}",
    "what": "что|какой|какая|какое|каком|чего",
    "runs": r"идет|показыва\w+|играет|включен\w*|работает|крутят|смотрим|там|сети|связи",
    "check": "найди(?:те)?|поищи(?:те)?|отыщи|проверь(?:те)?",
}.items()))
_FILLERS = frozenset("а и ну ка же да ли на во в по за у к с со до из мне нам наш это этот эту его ее ты он сейчас "
                     "теперь давай можешь можете нужно надо немного немножко чуть еще опять снова уже пожалуйста пусть "
                     "пускай все всю свой процент процента процентов".split())
#: Смыслы, без которых это не просьба; те, что рядом ничего не меняют; что сделать.
_RULES = [(set(needed.split()), set((needed + " " + beside).split()), order) for needed, beside, order in (
    ("off sound", "", Order("mute")), ("without sound", "put on", Order("mute")), ("hush", "sound", Order("mute")),
    ("on sound", "", Order("loud")), ("back sound", "", Order("loud")),
    ("sound number", "put", Order("volume")), ("sound most", "put on", Order("volume", "100")),
    ("sound least", "put on", Order("volume", "10")),
    ("louder", "put sound thing", Order("louder")), ("quieter", "put sound thing", Order("quieter")),
    ("pause", "put thing on", Order("pause")), ("go", "thing", Order("play")),
    ("next back", "thing", Order("previous")), ("next", "thing on put", Order("next")),
    ("previous", "thing on put back", Order("previous")),
    ("start", "thing on put begin", Order("wind", "0")),
    ("back", "thing", Order("back")), ("home", "thing back close", Order("home")), ("close", "thing", Order("home")),
    ("what runs", "thing", Order("status")), ("runs", "", Order("status")), ("check", "runs", Order("status")),
    ("off", "thing", Order("off")), ("on", "", Order("on")),
)]
#: «Перемотай на пять минут назад»: глагол и на сколько мотать, когда не сказано, с. «Отмотай» — это назад.
_WIND, WIND_S = re.compile("(?:пере|про|от)?мотай(?:те)?"), 30
#: С чего начинается просьба показать. Дальше — то, что искать, как человек и сказал.
_SHOW = frozenset("включи включите включить включай вруби покажи покажите показать показывай найди найдите найти поищи "
                  "отыщи поставь поставьте поставить запусти запустите запустить запускай хочу хотим посмотреть "
                  "смотреть посмотрим глянуть открой откройте открыть".split())
#: Бывают между глаголами: «ты можешь мне включить и найти». Название с таких слов тоже начинается: «Ну, погоди!».
_LEAD = frozenset("а и ну ка же ты бы можешь можете давай сейчас теперь еще опять снова".split())
_MINE = frozenset("мне нам нас там тут пожалуйста".split())
#: Это смотрят, а экран в доме один: «поставь фильм на паузу», «включи мультик про кота». Одно «включи видео» — мало:
#: какое, спросит модель. А рядом с тем, что слушают, — не телевизору: «музыку из фильма», «включи на лампе мультик».
_CARTOON = re.compile(r"мульт(?:ик\w{0,2}|фильм\w{0,2}|яшк\w{1,2}|ы)?")
_FILM = re.compile(r"фильм\w{0,2}|кино\w{0,3}|сериал\w{0,2}|видео\w{0,5}|ролик\w{0,2}|клип\w{0,2}|просмотр\w?")
_HEARD = re.compile(r"ламп\w+|светильник\w*|пес[не]\w+|музык\w+|мелоди\w+|радио|подкаст\w*|сказк\w+|аудио\w*|"
                    r"книг\w+|колонк\w+|пылесос\w*")
#: Описали, а не назвали: «смешной фильм», «фильм про любовь», «мультик для малышей», «какой-нибудь боевик». Название
#: выберет модель: YouTube на такие слова отвечает чем попало.
_MOVIE = r"(?:фильм\w{0,2}|кино\w{0,3}|сериал\w{0,2})"
_DESCRIBED = re.compile(rf"(?:\S+ ){{0,3}}{_MOVIE}|{_MOVIE} (?:про|о|об|для|с|со) .+|мульт\S* для .+|"
                        r"(?:.+ )?(?:\w+-)?(?:нибудь|любо[йе]|любую)(?: .+)?")
#: «Что-нибудь» — это не то, что искать: выберет тоже она.
_ANY = frozenset("что то что-то интересное хорошее веселое".split())
#: «Покажи на телевизоре надпись: ужин готов» — написать, а не искать видео: это умеет тул модели (``note``).
_WRITTEN = re.compile(r"надпис\w*|сообщени\w*|текст\w{0,2}|напоминани\w*|записк\w*")


def _own(text: str) -> str:
    """Просьбы две подряд, и одна — самой колонке: «поставь на паузу колонку и включи телевизор». Вернуть вторую."""
    parts = re.split(r",?\s+и\s+", text)
    rest = " и ".join(part for part in parts if not _to_speaker(part))
    return rest if names_tv(rest) else text


def _to_speaker(part: str) -> bool:
    """«Выключи музыку» — это ей, а «найди там сказку» — телевизору."""
    _own_words, words, tv = _said(part)
    return bool(words) and not tv and not {"там", "нем"} & set(words) and any(map(_HEARD.fullmatch, words)) and bool(
        words[0] in _SHOW or _SENSE.fullmatch(words[0]))


def _said(text: str) -> tuple:
    """Слова как есть, они же для сравнения и на каких местах из них телевизор. «Матч ТВ» — название, а не он."""
    said = re.findall(r"\w+(?:-\w+)*", text)
    words = [word.lower().replace("ё", "е") for word in said]
    return said, words, [number for number, word in enumerate(words) if _TV.fullmatch(word) and not (
        station_tv_channels.spelled(words, number))]


def names_tv(text: str) -> bool:
    """Телевизор назвали прямо."""
    return bool(_said(text)[2])


def place(wish: str) -> tuple:
    """«Простоквашино на ютубе» → где искать, ``youtube`` или ``vk``, и что. Места не назвали — пусто."""
    found = _PLACE.search(wish)
    if not found:
        return "", wish
    return found.lastgroup, " ".join(f"{wish[:found.start()]} {wish[found.end():]}".split())


def asked(text: str, near: bool = False, others: tuple = ()) -> Optional[Order]:
    """Фраза без имени колонки → просьба или ``None``: решит модель. ``near`` — только что говорили о телевизоре. О нём
    же и «включи ютуб»: у самой колонки экрана нет. ``others`` — :func:`station_tv_channels.shelf`."""
    text = _own(text)
    said, words, named = _said(text)
    gone = {*named, *(number - 1 for number in named if number and words[number - 1] in _AT)}
    rest = [(word, own) for number, (word, own) in enumerate(zip(words, said)) if number not in gone]
    channel = station_tv_channels.asked([word for word, _own in rest], bool(named or near), others)
    if channel:
        return Order("channel", channel.title)
    tube = any(re.fullmatch(_TUBE, word) for word in words)
    closed = _closed([word for word, _own in rest])
    if closed:
        return closed
    seen = not any(map(_HEARD.fullmatch, words)) and any(
        _CARTOON.fullmatch(word) or _FILM.fullmatch(word) or CALLED.fullmatch(word) for word in words)
    if not (named or near or tube or seen):
        return None
    return _wound(text) or _deed([word for word, _own in rest], bool(named)) or (
        _wish(rest) if named or tube or seen and _watched(words) else None)


def _closed(words: list) -> Optional[Order]:
    """«Закрой ютуб», «потуши ВК видео»: просят закрыть приложение, а такие есть только на телевизоре."""
    rest = [word for word in words if word not in _FILLERS and not _PANE.fullmatch(word)]
    app = " ".join(rest[1:])
    return Order("close", app) if rest and rest[0] in _CLOSE and _APP.fullmatch(app) else None


def _watched(words: list) -> bool:
    """«Включи фильм Один дома 3», «поставь мультики»: просят именно его, и сказано достаточно, чтобы искать."""
    after = [word for word in words if word not in _SHOW | _LEAD | _MINE | _FILLERS]
    return bool(after and (_CARTOON.fullmatch(after[0]) or _FILM.fullmatch(after[0]) and len(after) > 1))


def _wound(text: str) -> Optional[Order]:
    """«Перемотай на пять минут вперёд», «на минуту назад»."""
    phrase = Phrase(text)
    span = next(iter(spans(phrase.line)), None)
    words = (phrase.cut(span.start, span.end) if span else phrase).line.split()
    verb = next((word for word in words if _WIND.fullmatch(word)), "")
    ways = {word for word in words if word != verb and word not in _FILLERS | _AT and not _TV.fullmatch(word) and not (
        (sense := _SENSE.fullmatch(word)) and sense.lastgroup in ("film", "thing"))}
    if not ways <= {"вперед", "назад"} or not (verb or span and ways):
        return None
    back = "назад" in ways or verb.startswith("от") and not ways
    return Order("wind", f"{'-' if back else '+'}{span.seconds if span else WIND_S}")


def _deed(words: list, named: bool) -> Optional[Order]:
    """Пульт: каждое слово понятно, искать нечего."""
    found = [_SENSE.fullmatch(word) for word in words if word not in _FILLERS]
    if not found or not all(found):
        return None
    senses, channel = {match.lastgroup for match in found}, any(map(CALLED.fullmatch, words))
    if senses == {"back", "film"}:  # «верни фильм», «вернись к мультику»
        return Order("play")
    if "film" in senses:
        senses = senses - {"film"} | {"thing"}
    if named and senses == {"what"} or channel and senses == {"what", "thing"}:  # «что по телевизору», «что за канал»
        return Order("status")
    order = next((order for needed, allowed, order in _RULES if needed <= senses <= allowed), None)
    if order and channel and order.do in ("next", "previous"):
        return order._replace(what=CHANNEL)
    number = next((match.group() for match in found if match.lastgroup == "number"), "")
    return order._replace(what=number) if order and number else order


def _wish(rest: list) -> Optional[Order]:
    """«Включи», «покажи», «найди» — и то, что показать, или имя приложения. Открыть просят приложение."""
    lead = next((at for at, (word, _own) in enumerate(rest) if word not in _SHOW | _LEAD | _MINE), len(rest))
    verbs = [at for at in range(lead) if rest[at][0] in _SHOW]
    if not verbs:
        return None
    wish = rest[verbs[-1] + 1:]
    while wish and wish[0][0] in _MINE:
        wish = wish[1:]
    while wish and wish[-1][0] in _MINE:
        wish = wish[:-1]
    if all(word in _ANY | _FILLERS for word, _own in wish) or _DESCRIBED.fullmatch(
            " ".join(word for word, _own in wish)) or any(_WRITTEN.fullmatch(word) for word, _own in wish[:3]):
        return None
    opens = any(rest[at][0] in ("открой", "откройте", "открыть") for at in verbs) or _APP.fullmatch(
        " ".join(word for word, _own in wish))
    what = re.sub(r"\b1 дома\b", "Один дома", " ".join(own for _word, own in wish))  # Яндекс пишет цифрой
    return Order("open" if opens else "show", what)
