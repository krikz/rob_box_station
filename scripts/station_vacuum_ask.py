"""Просьба к пылесосу словами: то, что понятно без модели (ADR-0148). Остальное решает модель — у неё есть тул."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from station_words import words_of


class Order(NamedTuple):
    """Что сделать. ``what`` — сила уборки или место. ``guess`` — пылесос не назвали («уберись»): слушаться, только если
    он в доме есть."""

    do: str
    what: str = ""
    guess: bool = False


#: Слово → его смысл. Незнакомое слово, кроме :data:`_FILLERS`, — просьба не отсюда: «пропылесось через час».
_SENSE = re.compile("|".join(f"(?P<{sense}>{words})" for sense, words in {
    "clean": "(?:про|по)пылесос(?:ь|ьте|ить|им|ит|ишь)?|(?:про|по)?пылесуй(?:те)?|пылесось(?:те)?|пылесосить"
             "|пылесосит",
    "vac": r"пылесос(?:а|у|ом|е|ик\w*)?",
    "tidy": r"уберись|уберитесь|приберись|приберитесь|уберется|уберет|приберется|уборк\w+|убираться|прибраться|убраться"
            "|подмети(?:те)?",
    "place": r"комнат\w+|квартир\w+|доме?|пол[ыау]?|полу|ковр\w+",
    "room": r"кухн\w+|спальн\w+|детск\w+|гостин\w+|зал[аеуы]?|коридор\w*|прихож\w+|ванн\w+|туалет\w*|балкон\w*"
            r"|кабинет\w*",
    "begin": "включи(?:те|ть)?|включай|запусти(?:те|ть)?|запускай|начни(?:те)?|начинай|начать|пусти|старт|стартуй",
    "make": "сделай(?:те)?|устрой|проведи|пора",
    "stop": "останови(?:те|ть|сь|тесь)?|останавливай(?:ся)?|остановится|стоп|стой|хватит|выключи(?:те|ть|сь)?"
            "|выключай|пауз[ау]|приостанови(?:те)?|заверши(?:те)?|закончи|заканчивай|прекрати(?:те)?|перестань|выруби",
    "resume": "продолжи(?:ть)?|продолжай|продолжает",
    "to": "базу|станцию|зарядку|заряжаться|зарядиться|домой|место",
    "at": "базе|станции|зарядке",
    "send": "верни(?:те|сь)?|возвращайся|вернется|отправь(?:те)?|отправляй(?:ся)?|поезжай|езжай|едь|иди|гони|загони"
            "|уведи|поставь(?:те)?",
    "come": "подъедь(?:те)?|подъезжай(?:те)?|подъехать|съезди|приедь|приезжай|подойди|подкати|встань|доедь"
            "|доезжай|отправься|двигай(?:ся)?",
    "find": "найди(?:те)?|найдись|отзовись|отзовется|откликнись|поищи|ищи|потерял(?:ся|и)?|подай|подаст|пикни",
    "voice": "голос",
    "where": "где|куда",
    "stands": "стоит",
    "done": "закончил(?:ась)?|кончилась|убрался|убрал|доделал|убирает|убирается|работает|делает|застрял|доехал|чистит"
            "|занят|заряжается|идет|едет|возвращается|дела",
    "how": "что|как|чем",
    "ask": "какой|какая|сколько|когда",
    "charge": r"зарядк[иа]|заряд[а]?|заряжен\w*|зарядился|батаре\w+|аккумулятор\w*|процент\w*",
    "quiet": "(?:по)?тише|тихо|тихий|тихом|(?:по)?слабее",
    "usual": "обычн(?:о|ый|ом)|нормальн(?:о|ый|ом)|стандартн(?:о|ый|ом)",
    "strong": "(?:по)?сильнее|(?:по)?мощнее|посильней|сильный|сильном|сильно",
    "most": r"максимум|максимальн\w+|турбо|полную",
    "power": "режим[е]?|мощност[ьи]|силу",
    "wear": r"щетк\w+|щеток|фильтр\w*|расходник\w*",
    "change": "менять|поменять|заменить|чистить|почистить|износ|осталось",
    "join": "подключи(?:те|ть)?|подключить|подключен|настрой(?:те)?|настроить|привяжи|привязать",
}.items()))
_FILLERS = set("а и ну ка же да ли на в во по за у к с со до мне нам наш нашего нашему нашу этот этого там тут он его "
               "ему ее ты сейчас теперь давай можешь можете нужно надо немного немножко чуть еще опять снова уже тогда "
               "робот робота роботу пожалуйста пусть пускай лучше все всю свое здесь быстро быстренько тебя работать "
               "есть это про говорю".split())
_POWERS = ("quiet", "0"), ("usual", "1"), ("strong", "2"), ("most", "3")
#: Смыслы, без которых это не просьба; те, что рядом ничего не меняют; что сделать.
_RULES = [(set(needed.split()), set((needed + " " + beside).split()), order) for needed, beside, order in (
    ("clean stop", "vac", Order("stop")),
    *((f"clean {how}", "vac power begin", Order("power", level)) for how, level in _POWERS),
    ("clean", "vac begin tidy place room make", Order("start")),
    ("vac join", "how", Order("join")),
    ("vac wear", "how ask change done", Order("wear")),
    *((f"vac {how}", "power begin make done send", Order("power", level)) for how, level in _POWERS),
    ("vac stop", "tidy done", Order("stop")),
    ("tidy stop", "place room", Order("stop", guess=True)),
    ("vac resume", "tidy", Order("resume")),
    ("tidy resume", "place room", Order("resume", guess=True)),
    ("vac to", "send make done", Order("home")),
    ("vac come", "place room", Order("goto")),
    ("vac send room", "place", Order("goto")),
    ("vac send", "place", Order("home")),
    ("vac where", "ask done at stands", Order("where")),
    ("vac find", "voice", Order("find")),
    ("vac charge", "how ask done at", Order("status")),
    ("vac at", "how ask done stands", Order("status")),
    ("vac done", "how ask tidy place room", Order("status")),
    ("vac how", "tidy stands", Order("status")),
    ("vac stands", "", Order("status")),
    ("tidy how", "done place room", Order("status", guess=True)),
    ("tidy done", "place room", Order("status", guess=True)),
    ("vac begin", "tidy place room make", Order("start")),
    ("vac tidy", "place room make", Order("start")),
    ("vac", "", Order("start")),  # «про пылесос» — так распознаватель пишет «пропылесось»; а запуск всё равно спросит
    ("tidy", "begin place room make", Order("start", guess=True)),
)]
#: То же без слова «пылесос» — сразу после разговора о нём.
_NEAR = [(set(needed.split()), set((needed + " " + beside).split()), order) for needed, beside, order in (
    ("stop", "", Order("stop")), ("resume", "", Order("resume")), ("to", "send", Order("home")),
    ("send", "", Order("home")), ("come", "", Order("goto")), ("where", "done at stands", Order("where")),
    ("find", "voice", Order("find")),
    ("charge", "how ask", Order("status")), ("done", "how ask", Order("status")),
    ("wear", "how ask change", Order("wear")), ("quiet power", "begin", Order("power", "0")),
    ("strong", "power begin", Order("power", "2")), ("most", "power begin", Order("power", "3")),
)]

#: «Убери на кухне»: место названо, и ясно, о чём речь. Без места «убери» — не к пылесосу.
_THERE = re.compile("(?:уб[еи]ри|убирай|прибери|помой|почисти|вычисти|подмети)(?:те)?")

#: Ответ на «запустить?».
_YES = re.compile(r"(?:(?:да|ага|угу|давай|запускай|запусти|включай|включи|поехали|конечно|можно|ладно|хорошо"
                  r"|начинай|вперед"
                  r"|чисто|убрал[аи]?|убрано|готово|все|его|уже|пусть|едет|убирает|ок|окей|пожалуйста|верно) ?)+")
_NO = re.compile(r"(?:(?:нет|не|надо|нужно|запускай|отмена|отмени|потом|позже|подожди|погоди|стой|стоп|передумал[аи]?"
                 r"|сейчас|рано|сначала|уберу|пока|спасибо|ну|хватит) ?)+")


def asked(text: str, near: bool = False) -> Optional[Order]:
    """Фраза без имени колонки → просьба или ``None``: решит модель. ``near`` — только что говорили о пылесосе."""
    found = [_SENSE.fullmatch(word) for word in words_of(text) if word not in _FILLERS]
    if not found or not all(found):
        return None
    senses = {match.lastgroup for match in found}
    order = next((order for needed, allowed, order in _RULES + _NEAR * near if needed <= senses <= allowed), None)
    rooms = [match.group() for match in found if match.lastgroup == "room"]
    return order._replace(what=" ".join(rooms)) if order and rooms and order.do in ("start", "goto") else order


def asked_there(text: str, near: bool = False) -> Optional[Order]:
    """Просьба, из которой вынули название места: убрать там или туда подъехать. Другое места не касается."""
    order = asked(text, near)
    if order:
        do = {"start": "start", "home": "goto", "goto": "goto"}.get(order.do)
        return order._replace(do=do) if do else None
    words = [word for word in words_of(text) if word not in _FILLERS]
    return Order("start", guess=True) if words and all(map(_THERE.fullmatch, words)) else None


def answered(text: str) -> Optional[bool]:
    """Ответ на вопрос «запустить?»: да, нет или вовсе не ответ (``None``)."""
    line = " ".join(words_of(text))
    if _YES.fullmatch(line):
        return True
    return False if _NO.fullmatch(line) else None
