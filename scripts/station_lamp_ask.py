"""Просьба к лампе словами: то, что понятно без модели (ADR-0148). Остальное решает модель — у неё есть тул."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from station_lux import colour
from station_words import TENS, UNITS, words_of


class Order(NamedTuple):
    """Что сделать с лампой. ``guess`` — её не назвали («включи огонь»): слушаться, только если лампа в доме есть и
    названное ей знакомо."""

    do: str
    what: str = ""
    guess: bool = False


# ------------------------------------------------------------------ «сделай поярче»

#: Слово → его смысл. Незнакомое слово, кроме :data:`_FILLERS`, — просьба не отсюда: «включи свет через час».
_SENSE = re.compile("|".join(f"(?P<{sense}>{words})" for sense, words in {
    "lamp": r"ламп(?:а|у|е|ы|ой)|лампочк\w+|светильник\w*|свет[ауе]?|светом",
    "on": "включи(?:те|ть)?|включай|зажги(?:те)?|зажигай|зажечь|вруби|врубай|будет",
    "off": "выключи(?:те|ть)?|выключай|отключи(?:те)?|выруби|вырубай",
    "out": "погаси(?:те|ть)?|гаси|потуши(?:те|ть)?|туши",
    "brighter": "(?:по)?(?:ярче|светлее)",
    "dimmer": "(?:по)?(?:темнее|тусклее)|приглуши(?:те)?|притуши(?:те)?",
    "up": "прибавь(?:те)?|увеличь(?:те)?|добавь(?:те)?|повысь|подними|(?:по)?больше",
    "down": "убавь(?:те)?|уменьши(?:те)?|снизь|(?:по)?меньше",
    "bright": r"яркост\w+",
    "to": "до",
    "most": r"максимум|максимальн\w+|полную",
    "half": r"половин\w+",
    "least": r"минимум|минимальн\w+",
    "paint": "цвет(?:а|у|ом)?",
    "next": r"следующ\w+|друг(?:ой|ую|ое|ая)|смени(?:те)?|поменяй(?:те)?|переключи(?:те)?|переключай|дальше",
    "show": r"эффект\w*|картинк\w+|рисун\w+|анимаци\w+|режим\w*",
    "make": "сделай(?:те)?|поставь(?:те)?|установи(?:те)?|покажи(?:те)?|пусть",
    "burn": r"горит|светит(?:ся)?|включен\w*|работает|погаснет|выключится",
    "ask": "что|какой|какая|какое|какую|сколько|когда",
    "which": "какие",
    "warmth": r"температур\w+|градус\w*",
    "damp": r"влажност\w+",
    "home": "дома|доме|комнате|квартире|помещении",
}.items()))
_FILLERS = set("а и ну ка же да ли на в во по за у пожалуйста мне нам наш нашу моя мою эту этот эта это есть сейчас "
               "теперь давай можешь можете немного немножко чуть чуточку еще опять снова обратно ее его лучше тогда "
               "так процент процента процентов".split())

#: Смыслы, без которых это не просьба; смыслы, которые рядом ничего не меняют; что сделать.
_RULES = [(set(needed.split()), set((needed + " " + beside).split()), order) for needed, beside, order in (
    ("out", "lamp show", Order("off")),
    ("off lamp", "show", Order("off")),
    ("on lamp", "make", Order("on")),
    ("brighter", "lamp make bright", Order("brighter")),
    ("dimmer", "lamp make bright", Order("dimmer")),
    ("up bright", "lamp make", Order("brighter")),
    ("up lamp", "make", Order("brighter")),
    ("down bright", "lamp make", Order("dimmer")),
    ("down lamp", "make", Order("dimmer")),
    ("bright", "lamp ask", Order("brightness")),
    ("next show", "lamp on make", Order("next")),
    ("next lamp", "on make", Order("next")),
    ("which show", "lamp", Order("list")),
    ("ask lamp", "burn show", Order("now")),
    ("burn lamp", "show", Order("now")),
    ("warmth home", "ask damp lamp", Order("climate", guess=True)),
    ("warmth lamp", "ask damp", Order("climate", guess=True)),
    ("damp", "ask warmth home lamp", Order("climate", guess=True)),
)]

_VALUES = {word: value for value, word in enumerate(UNITS)}
for _tens in (TENS, "двадцати тридцати сорока пятидесяти шестидесяти семидесяти восьмидесяти девяноста".split()):
    _VALUES.update((word, 10 * place) for place, word in enumerate(_tens, 2))
_VALUES.update({"десяти": 10, "сто": 100, "ста": 100})
_LEVELS = {"most": 100, "half": 50, "least": 1}


def _painted(words: list) -> tuple:
    """Цвет и остальные слова: «сделай свет тёмно-синим» → «темно синим» и «сделай свет»."""
    for size in (2, 1):
        for first in range(len(words) - size + 1):
            named = " ".join(words[first:first + size])
            if colour(named):
                return named, words[:first] + words[first + size:]
    return "", words


def _closed(text: str, near: bool) -> Optional[Order]:
    """Просьба, в которой понятно каждое слово."""
    named, words = _painted(words_of(text))
    numbers = [int(word) if word.isdigit() else _VALUES[word] for word in words if word.isdigit() or word in _VALUES]
    found = [_SENSE.fullmatch(word) for word in words if not (word.isdigit() or word in _VALUES or word in _FILLERS)]
    if not all(found):
        return None
    senses = {match.lastgroup for match in found}
    if near and senses.isdisjoint({"ask", "warmth", "damp"}):
        senses.add("lamp")
    level = [_LEVELS[sense] for sense in senses & set(_LEVELS)] or numbers and [sum(numbers)]
    if named:
        doing = {"make", "on", "next"}
        about = "lamp" in senses or "paint" in senses and senses & doing
        return Order("color", named) if about and not level and senses <= {"lamp", "paint"} | doing else None
    if level:
        aside = {"lamp", "bright", "make", "on", "up", "down", "to", *_LEVELS}
        if senses.isdisjoint({"lamp", "bright"}) or not senses <= aside or level[0] > 100:
            return None
        sign = "" if "to" in senses else "+" if "up" in senses else "-" if "down" in senses else ""
        return Order("brightness", f"{sign}{level[0]}")
    return next((order for needed, allowed, order in _RULES if needed <= senses <= allowed), None)


# ------------------------------------------------------------------ «погаси свет через полчаса»

_AMOUNTS = {**{word: str(value) for word, value in _VALUES.items()}, "одну": "1", "две": "2", "пару": "2",
            "полтора": "1.5"}
_NUMBER = r"\d+(?:\.5)?"
_MINUTES, _HOURS = r"минут(?:у|ы|ку|ок)?", r"час(?:а|ов|ик)?"
#: Через сколько: «через полчаса», «через 1.5 часа», «через час 20», «через минут 20», «минут через 20».
_SPAN = re.compile(
    rf"(?:(?P<early>{_MINUTES}|{_HOURS}) )?(?:через|на) (?:(?P<half>полчас\w*|пол часа)|(?P<number>{_NUMBER})(?: "
    rf"(?P<unit>{_MINUTES}|{_HOURS}))?|(?P<bare>{_MINUTES}|{_HOURS}))(?: (?P<more>\d+)(?: {_MINUTES})?)?(?= |$)")
_TIMER = re.compile(r"(?:таймер|сна|сон|поставь(?:те)?|включи(?:те)?|заведи(?:те)?|установи(?:те)?|запусти(?:те)?)")
_CALL_OFF = re.compile(r"(?:отмени(?:те)?|сбрось(?:те)?|убери(?:те)?|выключи(?:те)?|отключи(?:те)?)")


def _minutes(span: re.Match) -> int:
    """Сколько это минут; 0 — так не говорят."""
    units = [word for word in (span["early"], span["unit"], span["bare"]) if word]
    more = int(span["more"] or 0)
    if span["half"]:
        return 0 if units or more else 30
    if len(units) != 1:  # «через двадцать», «минут через два часа»
        return 0
    unit = 60 if units[0].startswith("час") else 1
    if span["bare"] and more and units[0] != "час":  # «через минут двадцать», «через часа два»
        return more * unit
    if more and unit == 1:
        return 0
    return round(float(span["number"] or 1) * unit) + more


def _sleepy(text: str, near: bool) -> Optional[Order]:
    """Погаснуть позже: «выключи лампу через полчаса», «таймер сна на час», «отмени таймер лампы»."""
    words = [_AMOUNTS.get(word, word) for word in words_of(text)]
    sums: list = []
    for word in words:  # «двадцать пять» → 25
        if word.isdigit() and sums and sums[-1].isdigit() and int(sums[-1]) % 10 == 0 and int(word) < 10:
            sums[-1] = str(int(sums[-1]) + int(word))
        else:
            sums.append(word)
    said = " ".join(sums)
    timer = "таймер" in sums
    span = _SPAN.search(said)
    if span and (timer or "через" in span[0]):
        rest, minutes = [*said[:span.start()].split(), *said[span.end():].split()], _minutes(span)
        if not 0 < minutes <= 720:
            return None
        if not timer:
            put_out = _closed(" ".join(rest), near)
            return Order("sleep", str(minutes)) if put_out == Order("off") else None
        return Order("sleep", str(minutes)) if _about_sleep(rest, near) else None
    rest = [word for word in sums if not _CALL_OFF.fullmatch(word)]
    called_off = timer and len(rest) < len(sums) and _about_sleep(rest, near)
    return Order("sleep", "0") if called_off else None


def _about_sleep(words: list, near: bool) -> bool:
    """Все слова понятны, и речь о лампе: таймер бывает и для пиццы."""
    lamp = {word for word in words if (sense := _SENSE.fullmatch(word)) and sense.lastgroup == "lamp"}
    clear = all(word in lamp or word in _FILLERS or _TIMER.fullmatch(word) for word in words)
    return clear and (near or bool(lamp) or "сна" in words)


# ------------------------------------------------------------------ «нарисуй на лампе кота»

_ON_LAMP = re.compile(r"\bна\s+(?:(?:нашей|нашу|моей|мою|этой|эту)\s+)?(?:ламп\w+|светильник\w*)", re.I)
_VERBS = {
    "text": "напиши(?:те)?|написать|выведи(?:те)?|вывести|напечатай(?:те)?",
    "draw": "нарисуй(?:те)?|нарисовать|рисуй|изобрази(?:те)?",
    "show": "покажи(?:те)?|показать",
    "light": "включи(?:те|ть)?|поставь(?:те)?|поставить|запусти(?:те|ть)?|зажги(?:те)?|зажечь|сделай(?:те)?",
}
_LEAD = r"\W*(?:(?:а|и|ну|давай|пожалуйста|можешь|можете|теперь|тогда|лучше|попробуй)\W+)*"
_OPEN = re.compile(_LEAD + "(?:" + "|".join(f"(?P<{do}>{verbs})" for do, verbs in _VERBS.items())
                   + r")\b(?:-ка\b)?(?:\W+(?:мне|нам|пожалуйста)\b)*\W*(?P<what>.*)", re.I | re.S)
_TICKER = re.compile(_LEAD + r"(?:\w+\W+)?бегущ\w+\W+строк\w+\W*(?:со?\W+(?:словами|текстом|надписью)\W+)?(?P<what>.+)",
                     re.I | re.S)
_ANYTHING = re.compile(r"(?:что|чего)\W?(?:нибудь|угодно|то|хочешь)(?:\W+(?:друго\w+|новое|красивое|интересное))?",
                       re.I)
#: Смысл этих слов знает только разговор: «напиши моё имя», «нарисуй это же, но зелёное».
_REFERS = re.compile(r"\b(?:мо[йяеию]|моего|моей|меня|нас|это|этого|этот|эту|то|того|его|ее|её|их|сколько|имя|врем\w+"
                     r"|дат[ауы]|погод\w+|температур\w+)\b", re.I)
#: А этих — только не в рисунке: «напиши, какой сегодня день», но «нарисуй, как жираф ест листья».
_ASKS = re.compile(r"\b(?:как|какой|какая|какое|который|букв\w+|цветом)\b", re.I)
#: Вторая просьба в той же фразе: «нарисуй кота и спой песню».
_AND_MORE = re.compile(r"\b(?:и|а|потом|затем)\W+(?:скажи|спой|включи|выключи|расскажи|сделай|поставь|напиши|нарисуй"
                       r"|покажи)\b", re.I)


def _open(text: str, near: bool) -> Optional[Order]:
    """Просьба с чем угодно внутри: что написать, что нарисовать, какой эффект включить."""
    bare = _ON_LAMP.sub(" ", text)
    ticker, asked = _TICKER.fullmatch(bare), _OPEN.fullmatch(bare)
    if not (ticker or asked):
        return None
    do = "text" if ticker else next(verb for verb in _VERBS if asked[verb])
    what = re.sub(r"\W*\bпожалуйста\W*$", "", (ticker or asked)["what"], flags=re.I).strip(" .,:;—–-«»\"“”")
    effect = re.match(r"(?:эффект|картинк\w+|анимаци\w+|режим)\b\W*(?=\w)", what, re.I)
    about = bare != text or bool(ticker or effect and effect[0].lower().startswith("эффект")) or near and do == "show"
    if not what or _AND_MORE.search(what):
        return None
    if do == "text":
        what = re.sub(r"^(?:что|слово|слова|надпись|текст|фразу)\W+", "", what, flags=re.I).strip("«»\"“” ")
        return Order("text", what) if about and what and not (_REFERS.search(what) or _ASKS.search(what)) else None
    if _ANYTHING.fullmatch(what):
        return Order("draw", "", not about) if do == "draw" else Order("next") if about else None
    if _REFERS.search(what) or do != "draw" and _ASKS.search(what):
        return None
    what = what.rstrip("!?")
    if do == "draw":  # «изобрази» без лампы — просьба голосу: «изобрази корову»
        return Order("draw", what, not about) if about or not asked["draw"].lower().startswith("изобра") else None
    return Order("effect", what[effect.end():] if effect else what, not about)


#: «Раз, два, три, ёлочка, гори!»
_TREE = re.compile(r"\W*(?:(?:раз|два|три|ну|ка|а|наша)\W+)*[её]л(?:очк|к)а\W+(?:гори|зажгись|зажигайся|светись)\W*",
                   re.I)


def asked(text: str, near: bool = False) -> Optional[Order]:
    """Фраза без имени колонки → просьба к лампе или ``None``: решит модель. ``near`` — только что говорили о лампе:
    «выключи», «другой», «синий» — это о ней."""
    if _TREE.fullmatch(text):
        return Order("effect", "ёлочка", guess=True)
    return _sleepy(text, near) or _closed(text, near) or _open(text, near)
