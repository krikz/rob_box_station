"""Просьба к лампе словами: то, что понятно без модели (ADR-0148). Остальное решает модель — у неё есть тул."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

import station_picture_game
from station_lux import colour
from station_when import MINUTE, Phrase, spans
from station_words import VALUES, words_of


class Order(NamedTuple):
    """Что сделать с лампой. ``guess`` — её не назвали («включи огонь»): слушаться, только если лампа в доме есть и
    названное ей знакомо."""

    do: str
    what: str = ""
    guess: bool = False


# ------------------------------------------------------------------ «на градуснике двадцать два, поправь лампу»

#: Датчик стоит рядом с огоньками, и они его греют: 30.12 он показывал 36 градусов. Поправить просят словом и числом;
#: какое из чисел настоящее, видно по словам перед ним: «показывает 36, а в комнате 22».
_MEND = re.compile(r"поправ|исправ|калибр|врет|неправ|неверн|ошиба|завыша")
_DEGREES = re.compile(r"градус|температур|термометр|калибр")
_DEGREE = r"\d\d?(?:\.\d)?(?!\S)"
_TRULY = re.compile(rf"(?:градусник\w*|термометр\w*|на самом деле|комнат\w+|дома|должн\w+ быть|правильно|настоящ\w+)"
                    rf"(?: (?!\d)\S+){{0,4}}? (?P<warm>{_DEGREE})")
#: Сколько показывает она сама и на сколько врёт — не то число.
_LAMPS_OWN = re.compile(rf"(?:показыва\w*(?: (?!\d)\S+){{0,3}}?|(?:врет|завыша\w*|ошиба\w*)(?: (?!\d)\S+)? на) "
                        rf"{_DEGREE}")
_UNMEND = re.compile(r"(?:убери|отмени|сбрось|сними|забудь)\w* (?:\S+ ){0,3}?(?:поправк|калибров)")
_BARE = re.compile(rf"(?:(?:ну|а|там|сейчас|в|на|комнате|градуснике|термометре|примерно|около|где|то) )*"
                   rf"(?P<warm>{_DEGREE})(?: \d)?(?: градус\w*)?")


def _exactly(warm: str, text: str) -> str:
    """«22,5» разбор фразы читает как «22 5» — взять, как сказано."""
    whole = re.search(rf"(?<!\d){warm}[.,]\d(?!\d)", text) if warm.isdigit() else None
    return whole[0].replace(",", ".") if whole else warm


def warmth_said(text: str) -> str:
    """Ответ на «сколько на градуснике?»: «22», «там двадцать два градуса»."""
    said = _BARE.fullmatch(Phrase(text).line)
    return _exactly(said["warm"], text) if said else ""


def _thermometer(text: str, near: bool) -> Optional[Order]:
    """«Лампа врёт, на градуснике 22», «поправь лампу: в комнате 21 градус», «убери у лампы поправку». Число не
    назвали — пустое: спросить."""
    line = Phrase(text).line
    if not near and "ламп" not in line:
        return None
    if _UNMEND.search(line):
        return Order("thermometer", "0")
    if not _MEND.search(line) or not _DEGREES.search(line):
        return None
    truly, others = _TRULY.search(line), re.findall(rf"(?<!\S){_DEGREE}", _LAMPS_OWN.sub("", line))
    warm = truly["warm"] if truly else others[0] if len(others) == 1 else ""
    return Order("thermometer", _exactly(warm, text))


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
    "address": r"адрес\w{0,2}|айпи|ip|ссылк\w{1,2}",
    "tell": "(?:под)?скажи(?:те)?|назови(?:те)?|продиктуй(?:те)?|напомни(?:те)?|повтори(?:те)?|дай(?:те)?",
    "net": r"сет[иь]|интернете|браузер\w?|страни(?:ц|чк)\w+|сайта?|телефон[ае]",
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
    ("address lamp", "ask tell net", Order("address")),
)]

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
    numbers = [int(word) if word.isdigit() else VALUES[word] for word in words if word.isdigit() or word in VALUES]
    found = [_SENSE.fullmatch(word) for word in words if not (word.isdigit() or word in VALUES or word in _FILLERS)]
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

_TIMER = re.compile(r"(?:таймер|сна|сон|поставь(?:те)?|включи(?:те)?|заведи(?:те)?|установи(?:те)?|запусти(?:те)?)")
_CALL_OFF = re.compile(r"(?:отмени(?:те)?|сбрось(?:те)?|убери(?:те)?|выключи(?:те)?|отключи(?:те)?)")


def _sleepy(text: str, near: bool) -> Optional[Order]:
    """Погаснуть позже: «выключи лампу через полчаса», «таймер сна на час», «отмени таймер лампы». Просто «таймер на
    пять минут» — не о лампе, даже если только что говорили о ней: таймеры у колонки свои."""
    phrase = Phrase(text)
    words = phrase.line.split()
    timer = "таймер" in words
    span = next((span for span in spans(phrase.line) if span.link == "через" or timer and span.link), None)
    if span:
        rest, minutes = phrase.cut(span.start, span.end).line, round(span.seconds / MINUTE)
        about = _about_sleep(rest.split(), False) if timer else _closed(rest, near) == Order("off")
        return Order("sleep", str(minutes)) if about and 0 < minutes <= 720 else None
    rest = [word for word in words if not _CALL_OFF.fullmatch(word)]
    called_off = timer and len(rest) < len(words) and _about_sleep(rest, near)
    return Order("sleep", "0") if called_off else None


def _about_sleep(words: list, near: bool) -> bool:
    """Все слова понятны, и речь о лампе: таймер бывает и для пиццы."""
    lamp = {word for word in words if (sense := _SENSE.fullmatch(word)) and sense.lastgroup == "lamp"}
    clear = all(word in lamp or word in _FILLERS or _TIMER.fullmatch(word) for word in words)
    return clear and (near or bool(lamp) or "сна" in words)


# ------------------------------------------------------------------ «нарисуй на лампе кота»

_ON_LAMP = re.compile(r"\bна\s+(?:(?:нашей|нашу|моей|мою|этой|эту)\s+)?(?:ламп\w+|светильник\w*)", re.I)
#: «Нарисуй на лапе эквалайзер» — так лампу слышит распознаватель. Но «кота с бантом на лапе» — это о коте.
_ON_PAW = re.compile(r"^(\W*(?:\w+\W+)?(?:(?:на)?рису|вывед|вывод|(?:на)?пиш|покаж|включ)\w*(?:\W+(?:мне|нам))?\W+)"
                     r"на\W+лап[уе]\b", re.I)
_VERBS = {
    "text": "(?:на)?пиши(?:те)?|написать|напечатай(?:те)?",
    "put": "выв(?:еди|оди)(?:те)?|вывести",
    # «Игорёк, нарисует кота», «нарисую ещё веселее» — это «нарисуй»: так просьбу пишет распознаватель
    "draw": "нарису(?:й(?:те)?|ет|ешь|ю)|нарисовать|рисуй|изобрази(?:те)?",
    "show": "покажи(?:те)?|показать",
    "light": "включи(?:те|ть)?|поставь(?:те)?|поставить|запусти(?:те|ть)?|зажги(?:те)?|зажечь|сделай(?:те)?",
}
_LEAD = r"\W*(?:(?:а|и|ну|давай|пожалуйста|можешь|можете|теперь|тогда|лучше|попробуй)\W+)*"
_OPEN = re.compile(_LEAD + "(?:" + "|".join(f"(?P<{do}>{verbs})" for do, verbs in _VERBS.items())
                   + r")\b(?:-ка\b)?(?:\W+(?:мне|нам|пожалуйста)\b)*\W*(?P<what>.*)", re.I | re.S)
_TICKER = re.compile(_LEAD + r"(?:\w+\W+)?бегущ\w+\W+строк\w+\W*(?:со?\W+(?:словами|текстом|надписью)\W+)?(?P<what>.+)",
                     re.I | re.S)
#: «Я просил тебя множество Мандельброта нарисуй»: глагол в конце, а в начале — напоминание.
_OPEN_LATE = re.compile(_LEAD + r"""(?:(?:я|же|тебя|тебе|вообще-то|просила?|говорила?|сказала?)\W+)*
    (?:нарисовать\W+(?P<what>.+) | (?P<late>\w.*?)\W+(?:(?:мне|нам)\W+)?нарисуй(?:те)?)\W*""", re.I | re.S | re.X)
_ANYTHING = re.compile(r"(?:(?:ещё|еще)\W*)?(?:(?:что|чего)\W?(?:нибудь|угодно|то|хочешь)"
                       r"(?:\W+(?:друго\w+|новое|красивое|интересное))?|(?:одн[уо]\W+)?(?:картинк\w+|рисун\w+))?", re.I)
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
    bare = _ON_LAMP.sub(" ", _ON_PAW.sub(r"\1на лампе", text))
    ticker, asked = _TICKER.fullmatch(bare), _OPEN.fullmatch(bare)
    late = None if ticker or asked else _OPEN_LATE.fullmatch(bare)
    if not (ticker or asked or late):
        return None
    do = "text" if ticker else "draw" if late else next(verb for verb in _VERBS if asked[verb])
    said = late["what"] or late["late"] if late else (ticker or asked)["what"]
    if late and _ELSEWHERE.search(said):
        return None
    what = re.sub(r"\W*\bпожалуйста\W*$", "", said, flags=re.I).strip(" .,:;—–-«»\"“”")
    effect = re.match(r"(?:эффект|картинк\w+|анимаци\w+|режим)\b\W*(?=\w)", what, re.I)
    about = bare != text or bool(ticker or effect and effect[0].lower().startswith("эффект")) or near and do == "show"
    if not what or _AND_MORE.search(what):
        return None
    if do in ("text", "put"):
        words = re.sub(r"^(?:что|слово|слова|надпись|текст|фразу)\W+", "", what, flags=re.I).strip("«»\"“” ")
        do = "text" if words != what else do
        return Order(do, words) if about and words and not (_REFERS.search(words) or _ASKS.search(words)) else None
    if _ANYTHING.fullmatch(what):
        return Order("draw", "", not about) if do == "draw" else Order("next") if about else None
    if _REFERS.search(what) or do != "draw" and _ASKS.search(what):
        return None
    what = what.rstrip("!?")
    if do == "draw":  # «изобрази» без лампы — просьба голосу: «изобрази корову»
        aloud = asked and asked["draw"].lower().startswith("изобра")
        return Order("draw", what, not about) if about or not aloud else None
    return Order("effect", what[effect.end():] if effect else what, not about)


# ------------------------------------------------------------------ «хочу порисовать», «покажи наши рисунки»

#: Рисовать хотят сами. «Можешь нарисовать кота?» — не сюда: рисует колонка.
_BY_HAND = re.compile(_LEAD + r"""
  (?:  (?:(?:я|мы|дети|детям|ребёнок|ребенок|они|нам|мне|им|тоже|очень|сам[аи]?|руками|рукой|пальцем|тут|здесь|опять
          |снова|ещё|еще)\W+)*
       (?:хо(?:чу|тим|тят|чет)|хотел\w*|можно|дай(?:те)?|давай(?:те)?|пора|будем|буду|как|где|научи(?:те)?|пойд[её]м)\W+
       (?:(?:я|мы|нам|мне|им|детям|тебя|тобой|с|на|ламп\w+|тоже|вместе|сам\w*|руками|рукой|пальцем|немного
          |немножко|чуть-чуть)\W+)*
       (?:(?:по)?рисовать|порисуем|порису[ею]т?|рисуют|нарисовать\W+сам\w*|сам\w*\W+нарисовать)
    |  (?:(?:открой|включи|покажи|запусти)(?:те)?\W+)?(?:как\W+открыть\W+|где\W+)?рисовалк\w+
  )
  (?:\W+(?:на|в|у|ламп\w+|сам\w*|руками|рукой|пальцем|картин\w+|рисун\w+|пожалуйста|вместе|немного|немножко))*\W*""",
                      re.I | re.X)
#: Рисунки, сделанные руками, и чьи они: просто «покажи рисунки» — это любые, их выберет колонка.
_WHOSE = re.compile(r"\b(?:мои|наши|свои|детские|детей|дочк\w+|сына|рисова\w+|нарисова\w+)\b", re.I)
_OURS_DRAWN = re.compile(_LEAD + r"""
  (?:покажи(?:те)?|показывай(?:те)?|включи(?:те)?|поставь(?:те)?|выведи(?:те)?|запусти(?:те)?|зажги(?:те)?)\W+
  (?:(?:мне|нам|всем|гостям|бабушке|маме|папе|на|ламп\w+|все|мои|наши|свои|детские|по|очереди)\W+)*
  (?: рисунки | что\W+(?:мы|я|дети|дочк\w+|сын\w*|ребята|они|он[аи]?)\W+(?:на)?рисова\w+ )
  (?:\W+(?:мои|наши|детские|детей|на|с|ламп\w+|по|очереди|пожалуйста|дочк\w+|сына))*\W*""", re.I | re.X)


def drawn_here(what: str) -> bool:
    """«Наши рисунки» вместо имени картинки: так их зовёт кнопка на странице, так их может назвать и модель."""
    return bool(re.fullmatch(r"\W*(?:все\W+)?(?:мои|наши|детские)\W+рисунки\W*", what, re.I))


#: Прислать хотят свою картинку, с телефона: «как тебе передать картинку?», «загрузи фото из телефона».
_SNAP = r"(?:картинк\w+|фото\w*|фотк\w+|снимк\w+|снимок|рисун\w+|изображени\w+|гифк\w+|мем\w*)"
_SEND = re.compile(_LEAD + rf"""
  (?:  (?:как|где|куда|можно|можешь|могу|можем|хо(?:чу|тим|чет|тят)|хотел\w*|надо|нужно|научи)\W+
       (?:(?:я|мы|нам|мне|тебе|на|в|ламп\w+|тут|здесь|свою?|мо[юией]\w*|туда|как[- ]?(?:то|нибудь)|ли|бы)\W+)*
       (?:пере(?:дать|кинуть)|отправить|послать|прислать|загрузить|скинуть|закинуть|залить|показать|поставить
          |вывести)\W+
       (?:(?:тебе|на|в|ламп\w+|свою?|мо[юией]\w*|туда|эту?|какую[- ]?(?:то|нибудь)|любую)\W+)*{_SNAP}
    |  (?:(?:покажи|поставь|выведи|загрузи|включи|возьми|прими)(?:те)?\W+)?
       (?:(?:на|ламп\w+|мою|моё|мое|эту)\W+)*{_SNAP}\W+(?:на\W+ламп\w+\W+)?(?:с|со|из)\W+(?:моего\W+|своего\W+)?(?:телефона|планшета|компьютера|галереи)
  )
  (?:\W+(?:тебе|на|в|с|со|из|ламп\w+|мо[йеюи]\w*|свои?х?|своего|моего|телефон\w*|планшет\w*|галере\w+
       |пожалуйста))*\W*""", re.I | re.X)


def _hands(text: str) -> Optional[Order]:
    """Рисунки, которые делают руками на странице лампы: показать их или сказать, где рисуют и как прислать свой."""
    if _OURS_DRAWN.fullmatch(text) and _WHOSE.search(text):
        return Order("exhibit", guess=True)
    if _SEND.fullmatch(text):
        return Order("photo", guess=True)
    return Order("studio", guess=True) if _BY_HAND.fullmatch(text) else None


#: В чат прислали картинку (:mod:`station_telegram`): что на ней, зрячая модель уже рассказала, и разбирать тут нечего.
_AFTER, _WISH = "Нарисуй на лампе, ", " Просьба к ней: "
_PICTURED = re.compile(r"как на картинке: (?P<line>.+?)(?:\. .*|\.?)", re.S)


def after_picture(line: str, look: str, words: str) -> str:
    """Просьба нарисовать по присланной картинке: ``line`` — что на ней, ``look`` — то же для художника, ``words`` —
    подпись."""
    return f"{_AFTER}как на картинке: {line}. {look[:260]}." + f"{_WISH}«{words[:100]}»." * bool(words)


def pictured(what: str) -> str:
    """Что на картинке, по которой рисуют; просят не по картинке — пусто."""
    said = _PICTURED.fullmatch(what.removeprefix(_AFTER))
    return said["line"] if said else ""


def under_picture(what: str) -> str:
    """О чём попросили в подписи к присланной картинке. Ни о чём — пусто."""
    return what.partition(_WISH)[2].strip("«». ") if pictured(what) else ""


def as_it_is(what: str) -> bool:
    """Прислали картинку, а о ней ничего не попросили."""
    return bool(pictured(what)) and not under_picture(what)


# ------------------------------------------------------------------ «пусть он прыгает выше»

#: Так говорят, когда рисунок не понравился.
_GRUMBLE = (r"плохо|некрасив\w*|крив\w*|слабо|слабенько|скучн\w*|непонятн\w*|неправильно|неверно|страшненьк\w*"
            r"|фигово|уродлив\w*|фигн\w*|ерунд\w*|чушь|чепух\w*|отстой|бред|мазн\w*|хрен\w*|хер[но]\w*|ужас\w*"
            r"|кошмар\w*|гадост\w*|туфт\w*|халтур\w*|позор\w*|каляк\w*|маляк\w*")
_SORE = re.compile(rf"\b(?:{_GRUMBLE}|(?:пере|до)(?:рису|дела)\w+|заново|иначе|сначала|еще раз|по ?(?:другому|новой)"
                   r"|не (?:то|так\w*|очень|красив\w*|похож\w*|нрав\w*|получ\w*|вышл\w*|годится|пойдет)"
                   r"|(?:нарисуй|сделай)(?:те)? (?:нормально|получше|покрасивее|аккуратн\w+|как следует|как надо"
                   r"|по человечески))\b")
#: А рядом с этим такие слова ничего не уточняют: «опять какая-то ерунда у тебя получилась».
_BESIDE = re.compile(r"а|и|ну|нет|не|да|это|эт[аоу]т?|вс[её]|таки|как\w*|то|очень|совсем|вообще|полн\w*|опять"
                     r"|снова|разок|у|ты|тебя|мне|получ\w+|вышл\w*|вышел|выходит|нарис\w+|рисуй|рисун\w+|картин\w+|так"
                     r"|пожалуйста|давай|попробуй|можешь|можно|лучше|красивее|нормально|хорошо|на|ламп\w+|его|ее|их|же"
                     r"|я|говорю|сказал\w*|просил\w*|сделай|просто")

#: По чему узнают человека на лампе: «у папы шапка синяя», «мама без очков», «мальчик в зелёной куртке».
_DRESS = (r"(?:шап(?:к|оч)\w*|шляп\w*|кепк\w*|капюшон\w*|шлем\w*|корон\w*|куртк\w*|комбинезон\w*|кофт\w*|свитер\w*"
          r"|футболк\w*|плать\w*|шарф\w*|штан\w*|брюк\w*|юбк\w*|варежк\w*|волос\w*|кос(?:а|ы|ой|ичк\w*)|хвостик\w*"
          r"|бород\w*|ус(?:ы|ов|ами)|очк(?:и|ов|ах|ами)|маск\w*)")

#: Так говорят о рисунке, который только что вышел: о его герое, о том, чего в нём не хватает и что не понравилось.
_AMENDS = re.compile(_LEAD + r"""
  (?:(?:можно|хочу|надо|нужно|бы|я|же|мне|тебе|тебя|говор\w+|сказал\w*|просил\w*|нет|опять|снова|вс[её]\W+равно|сейчас
      |теперь|этот|эта|это)\W+)*
  (?:
    (?:(?:нарисуй|покажи)(?:те)?\W+)? (?:так\W+)? чтобы?\b
  | (?:нарисуй|покажи)(?:те)?\b .* \b(?:его|ее|её|их|им|ему|ей|это|этого|эту|такого|такую|такое|то)\b
  | (?:пусть|пускай)\b
  | (?:(?:до|при|у)бав(?:ь|ить)|уб(?:ери|рать)|(?:пере|с)дела(?:й|ть)|поменя(?:й|ть)|(?:с|за)мени(?:ть)?
      |(?:рас|пере|по)крас(?:ь|ить)|(?:пере|до)рис(?:уй|овать)|(?:ис|по)прав(?:ь|ить)|увелич(?:ь|ить)|уменьши(?:ть)?
      |посади(?:ть)?|(?:о|на)де(?:нь|ть)|синхронизир\w+)(?:те)?\b
  | (?:еще|ещё|только|мало|много|слишком|это\W+не)\b
  | (?:он|она|оно|они)\b
  | у\W+(?:него|нее|неё|них)\b
  | у\W+\w+\W+(?:\w+\W+){0,3}""" + _DRESS + r"""\b | \w+\W+(?:в|с|со|без)\W+(?:\w+\W+){0,2}""" + _DRESS + r"""\b
  | по\W+(?:кругу|(?:всей\W+)?лампе)\b | вокруг\b | (?:стоит|стоят)\W+на\W+месте\b
  | (?:рук[аиу]|ног[аиу]|голов[ау]|колени|шапк[ау]|шляп[ау])\W+(?:\w+\W+){0,2}
      (?:не\W+(?:так\w*|там|туда|двига\w*|шевел\w*|видно|хватает)|должн\w+|надо|нужно|выше|ниже|сильнее)\b
  | так\W+(?:\w+\W+){0,2}не\W+(?:танцу|пляш|ход|дела|двига|дерут|дерет)\w*
  | (?:как(?:-?то|(?:ая|ой)-?то)\W+|очень\W+|совсем\W+|полн\w+\W+)* (?:""" + _GRUMBLE + r"""
      |не\W+(?:очень|то|так\w*|похож\w*|нрав\w*|видно|двига\w*|шевел\w*|получ\w*|интересно|круто
          |\w+[аеёиуюя]т(?:ся)?))\b
  | (?:по)?(?:больше|меньше|крупнее|мельче|быстрее|медленнее|веселее|живее|красивее)\b
  | (?:\w+\W+){1,2}по(?:больше|меньше|крупнее|мельче|выше|ниже|длиннее|короче|толще|тоньше|шире)(?:\W+пожалуйста)?\W*$
  )""", re.I | re.X)
#: А эти слова — уже не о рисунке, а о колонке, песне, будильнике, письме.
_ELSEWHERE = re.compile(r"\b(?:громч|громк|потише|тише|тихо|звук|звуч|голос|песн|спой|петь|пой|поёшь|музык|таймер"
                        r"|будильник|напомн|разбуд|звон|набер|погод|новост|расска[жз]|скажи|сказк|анекдот|отвеч|ответ"
                        r"|найди|поищи|радио|подкаст|книг|спис|обнов|включ|выключ|стоп|хватит|замолч|говори|слыш"
                        r"|переда[йтл]|сообщи|письм|бригад|разработчик|жалоб|пожалу(?:йся|юсь))\w*",
                        re.I)
_QUESTION = re.compile(_LEAD + r"(?:кто|что|где|куда|когда|почему|зачем|отчего|сколько|как(?:ой|ая|ое|ие)?|чей)\b"
                       r"(?!-то\b)", re.I)


def amends(text: str) -> bool:
    """Это поправка к рисунку на лампе: «так, чтобы он прыгал», «добавь луну», «он плохо прыгает», «не похоже».
    Спрашивать, только если рисунок свежий и только что говорили о лампе."""
    return bool(_AMENDS.match(text)) and not _ELSEWHERE.search(text) and not _QUESTION.match(text)


def complains(text: str) -> bool:
    """Рисунок не понравился, а что в нём поправить, не сказано: «ерунда получилась, перерисуй», «ещё раз»."""
    line = " ".join(words_of(text))
    rest = _SORE.sub(" ", line)
    return rest != line and all(map(_BESIDE.fullmatch, rest.split()))


def redraws(text: str) -> bool:
    """Жалоба, в которой сказано «рисуй»: «перерисуй», «нарисуй нормально». Она о рисунке, когда бы ни прозвучала."""
    return complains(text) and "рису" in text.lower()


#: «Покажи на лампе, сколько осталось до Нового года»: «сколько» — обычно вопрос разговору, но это — картинка.
_NEW_YEAR = re.compile(r"(?!.*\b(?:не|хватит|убери|выключи|погаси)\b)(?=.*\b(?:сколько|отсч[её]т\w*|считай|считает)\b)"
                       r"(?=.*\b(?:ламп\w+|покажи|показывай|выведи|включи)\b).*\bдо\W+нового\W+года\b.*", re.I | re.S)
#: «Раз, два, три, ёлочка, гори!» Числа распознаватель пишет и цифрами, а «гори» после них — и «горит».
_TREE = re.compile(r"\W*(?:(?:раз|два|три|[123]|ну|ка|а|и|давай(?:те)?|все|вместе|наша)\W+)*[её]л(?:очк|к)а\W+"
                   r"(?:гори|зажгись|зажигайся|загорись|засияй|светись|сверкай|(?<=[три3]\W[её]лочка\W)горит)"
                   r"(?:\W+(?:ярче|ярко|гори|пожалуйста))*\W*", re.I)


# ------------------------------------------------------------------ «обновляй лампу раз в пять минут»

_CHANGE = (r"(?:(?:обновля|меня|сменя|изменя|перерисовыва|рису|показыва|подбира|придумыва)(?:й(?:те)?|ет(?:ся)?)"
           r"|(?:обновля|меня|сменя|изменя|перерисовыва|рисова|показыва|подбира|придумыва)ть(?:ся)?)")
_CHANGES, _OURS = re.compile(_CHANGE), re.compile(r"ламп\w+|картин\w+|рисун\w+|анимаци\w+|эффект\w*")
_EVERY = re.compile(r"\b(?:(?:1 )?раз(?:ик)? (?:в|во|на)(?: кажд\w+)?|(?:через )?кажд\w+) $")
_ENOUGH = re.compile(rf"\b(?:(?:больше )?не|перестань(?:те)?|хватит|прекрати(?:те)?|довольно|закончи(?:те)?)"
                     rf"(?: больше)? (?={_CHANGE}\b)")
#: О чём рисовать: «то, что играет», «под музыку». Само по себе «радио» — это о нём: «меняй радио каждый час».
_SOUNDS = re.compile(r"играет|звучит|слыш\w+|слуша\w+|говор(?:ят|им|ит|ится)|рассказыва\w+|обсужда\w+|происходит"
                     r"|речь")
_UNDER = re.compile(r"\b(?:под|по|про|к|о|об|в такт) (?:(?:эт\w+|мо\w+|наш\w*) )?(?:музык\w+|радио|песн\w+|трек\w*"
                    r"|подкаст\w*|передач\w+|книг\w+|сказк\w+|разговор\w*|контекст\w*|настроени\w+|тем[уеы]"
                    r"|эфир\w*|звук\w*)(?!\S)")
_BY_THE_WAY = _FILLERS | set(
    "под про к о об обо от с со то тот том тому того тем чем чему что кто какой нибудь себя сам сама самостоятельно "
    "новую новые новый новое другую другие другой другое разные разное всегда постоянно все время вместе мной нами я "
    "ты мы он она они будешь хочу чтобы чтоб пусть пускай здесь вокруг рядом автоматически зависимости идет".split())


#: «Меняй новогодние картинки», «показывай рисунки про море»: о чём они, сказано. Картинок много — одну просят нарисовать,
#: а «покажи», «включи» — и о телевизоре: это только о названной лампе.
_THEMED = re.compile(r"(?:(?P<kind>\w+[ыи]е) )?(?P<shows>картинки|рисунки|анимации)(?P<about> (?:про|о|об|на тему) .+)?"
                     r"|(?P<these>картинки|рисунки|анимации) на (?P<other>\w+[ыи]е)")
_AT_ONCE = r"(?:(?:включ|покаж|запуст)и(?:те)?|поставь(?:те)?)"
#: Какие они, а не о чём: «живые картинки» — это одна из готовых, «детские рисунки» — те, что нарисовали дети.
_NO_THEME = _BY_THE_WAY | set("живые математические готовые последние прошлые старые наши свои мои ваши детские такие "
                              "красивые интересные классные прикольные".split())
_AROUND = re.compile(r"\b(?:на лампе|на лампу|мне|нам|пожалуйста|только|лучше)\b")


def _themed(line: str) -> str:
    """О чём менять картинки: «новогодние картинки», «рисунки про море». Не сказано — пусто."""
    verb = rf"(?:{_CHANGE}|{_AT_ONCE})" if "ламп" in line else _CHANGE
    said = re.fullmatch(rf"(?P<before>(?:\w+ )*?){verb} (?P<what>.+)", " ".join(_AROUND.sub(" ", line).split()))
    match = _THEMED.fullmatch(said["what"]) if said and set(said["before"].split()) <= _BY_THE_WAY | {"лампа"} else None
    if not match:
        return ""
    kind, shows, about = match["kind"] or match["other"], match["shows"] or match["these"], match["about"] or ""
    kind = "" if kind in _NO_THEME else kind
    return " ".join(f"{kind or ''} {shows}{about}".split()) if kind or about else ""


def _follows(text: str) -> Optional[Order]:
    """Менять картинку самой: «обновляй лампу раз в пять минут», «рисуй на лампе то, что играет». ``what`` — раз в
    сколько минут: пусто — не сказали, «0» — больше не менять, — а за ним о чём: «5 новогодние картинки». Непонятное
    слово («рисуй кота») — просьба не отсюда."""
    line, every = Phrase(text).line, ""
    for span in spans(line):
        if lead := _EVERY.search(line[:span.start]):
            line, every = line[:lead.start()] + line[span.end:], str(max(1, round(span.seconds / MINUTE)))
            break
    bare = _ENOUGH.sub("", line)
    words = _UNDER.sub("", bare).split()
    goes, ours, sounds = ([word for word in words if kind.fullmatch(word)] for kind in (_CHANGES, _OURS, _SOUNDS))
    if not goes or not set(words) <= {*goes, *ours, *sounds, *_BY_THE_WAY}:
        theme = _themed(" ".join(bare.split()))
        return Order("follow", "0" if bare != line else f"{every} {theme}".strip(), "ламп" not in line) if theme else None
    if bare != line:
        return Order("follow", "0", not ours)
    return Order("follow", every, not ours) if every or sounds or _UNDER.search(bare) else None


#: «Пусть танцует под музыку», «не танцуй». Просто «пусть танцует» — поправка к картинке: танец в ней, без музыки.
_DANCES = re.compile(
    r"(?:(?:а|и|ну|давай|пожалуйста|пусть|пускай|чтобы?) )*"
    r"(?P<ours>(?:лампа|картинк[аи]|рисун(?:ок|ки)) )?(?:он[аи]? )?"
    r"(?P<enough>(?:больше )?не |хватит |перестань(?:те)? )?(?:больше )?"
    r"(?:танц(?:уют|ует|уй|евать)|пля(?:шут|шет|ши|сать))(?: на лампе)?"
    r"(?P<music> (?:под|в такт) (?:музык\w+|песн\w+|радио))?(?: на лампе)?(?: пожалуйста)?", re.I)


def _dances(text: str) -> Optional[Order]:
    """Плясать ли тому, что нарисовано, под музыку: ``what`` — «1» или «0»."""
    said = _DANCES.fullmatch(" ".join(re.findall(r"[\w-]+", text)))
    if not said or not (said["enough"] or said["music"]):
        return None
    return Order("dance", "0" if said["enough"] else "1", guess="ламп" not in text.lower() and not said["ours"])


#: «Найди лампу», «ты видишь лампу?», «лампа на связи?» 2.01 на первое колонка продиктовала её адрес.
_LOOKS = re.compile(
    r"(?:(?:а|и|ну|ка|ты|пожалуйста|теперь|снова|опять|попробуй|тогда) )*"
    r"(?:(?:найди|найти|поищи|ищи|отыщи|подключись к|подключайся к|подключи|соединись с)"
    r" (?:(?:нашу|свою|мою|эту|нашей|своей|моей) )?ламп(?:у|е|ой)"
    r"|(?:видишь|нашел|нашла|слышишь)(?: ли)?(?: ты)? ламп[уы]|ламп[уы] (?:видишь|нашел|нашла|слышишь)"
    r"|где (?:(?:наша|моя) )?лампа"
    r"|лампа (?:нашлась|на связи|в сети|подключена|подключилась|видна|на месте)|(?:есть )?связь с лампой(?: есть)?)"
    r"(?: (?:снова|опять|заново|еще раз|пожалуйста|в сети|по сети))*")


def asked(text: str, near: bool = False) -> Optional[Order]:
    """Фраза без имени колонки → просьба к лампе или ``None``: решит модель. ``near`` — только что говорили о лампе:
    «выключи», «другой», «синий» — это о ней."""
    if station_picture_game.asked(text):  # «поставь на лампе игру» — не рисунок «Игра», а игра
        return None
    if text.startswith(_AFTER) and pictured(text):
        return Order("draw", text.removeprefix(_AFTER))
    if _TREE.fullmatch(text):
        return Order("effect", "ёлочка гори", guess=True)
    if mended := _thermometer(text, near):
        return mended
    if dances := _dances(text):
        return dances
    if _LOOKS.fullmatch(" ".join(words_of(text))):
        return Order("look")
    if _NEW_YEAR.fullmatch(text):
        return Order("effect", "новогодний отсчёт", guess="ламп" not in text.lower())
    return _hands(text) or _follows(text) or _sleepy(text, near) or _closed(text, near) or _open(text, near)
