"""Сон: «Игорёк, усни» — и колонка молчит, пока её не разбудят.

Просили об этом 30.12 и 31.12, и оба раза зря: модель ответила «уснуть я не могу, но слушать буду тихо» — пообещала то,
чего никто не делал. Спящая, она ничего не играет, на имя не отзывается и сама не заговаривает, а из сказанного рядом ей
нужно одно — не будят ли её: без имени в облако не уходит ничего. Будят «Игорёк, проснись», кнопка сверху и будильник, а
утром она просыпается сама: забытая во сне, она казалась бы сломанной. О беде с машиной говорит и спящей."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

import station_when
import station_whisper
from station_when import Phrase
from station_words import words_of

#: До какого времени спит (секунды эпохи), в настройках: перезапуск ночью её не разбудит.
SETTING = "RBX_NAP"
#: До утра осталось меньше — спит и утром: в половине седьмого просят не о получасе. Дольше суток не спит.
LEAST, MOST = timedelta(hours=2), timedelta(days=1)
#: Позвали, а она спит, — сказать, как её разбудить, но не чаще, с: дети зовут и по десять раз подряд.
EXPLAIN_S = 600.0

_SLEEP = set("усни засни спи поспи засыпай подремли вздремни".split())
#: Эти — и о людях: «пора спать». Ей — только если её и отправляют: «ложись спать», «можешь поспать».
_BED, _SEND = set("спать уснуть заснуть поспать баиньки".split()), set("ложись иди ступай отправляйся можешь тебе".split())
#: «Не слушай нас» — то же самое; «помолчи» — только с часом, а без него это «хватит».
_NOT, _QUIET = set("слушай подслушивай отзывайся".split()), set("помолчи молчи замолчи".split())
_NEAR = set("ты и а ну да все уже же пожалуйста пока давай немного немножко чуть нас меня сам себе спокойно сладко крепко "
            "теперь тоже еще можно пора".split())
#: «До вечера» — это во сколько; «до утра», «до завтра», «на ночь» — когда она проснулась бы и сама.
_PART = re.compile(r"(?:до|на) (?P<part>утра|завтра|завтрашнего утра|рассвета|ночь|всю ночь|обеда|вечера)(?!\S)")
_HOURS = {"обеда": 12, "вечера": 18}
#: Как говорят о времени после «до» и по-домашнему → как его понимает :mod:`station_when`.
_SAME = ((r"\bчасок\b", "час"), (r"\bполовины\b", "половине"), (r"\bдо\b", "в"))

_WAKE = re.compile(
    r"(?:(?:ну|а|эй|вс[её]|давай|пожалуйста|уже|так|тебе|пора|можешь|можно)\W+)*"
    r"(?:проснись|просыпайся|пробудись|пробуждайся|проснуться|просыпаться|очнись|вставай|вставать|подъ[её]м|хватит спать"
    r"|не спи)\b(?:\W+(?:пожалуйста|уже|скорее|давай|же|пора|соня|засоня))*\W*(?:и\s+)?", re.IGNORECASE)
_MORNING = re.compile(r"(?:с )?добр(?:ое|ым) утр(?:о|ом)\b", re.IGNORECASE)


class Order(NamedTuple):
    """Просят спать: до какого времени и, если о нём сказали, каким его поняли: «через час», «в семь утра»."""

    until: datetime
    told: str = ""


def asked(text: str, now: datetime) -> Optional[Order]:
    """Просят ли спать и до каких пор; просят о другом — ``None``."""
    morning = datetime.fromtimestamp(station_whisper.morning(now.timestamp()))
    until, told, rest = _till(text, now, morning)
    words = set(rest.line.split())
    sent = words & _SLEEP or words & _BED and words & _SEND or until and words & _QUIET
    known = _SLEEP | _BED | _SEND | _QUIET | _NEAR
    if "не" in words:  # «не спи» — наоборот, а «не слушай» — об этом же
        sent, known = words & _NOT, _NOT | _NEAR | {"не"}
    if not sent or words - known:
        return None
    if until is None:
        return Order(max(morning, now + LEAST))
    return Order(min(until, now + MOST), told if until < now + MOST else "через сутки")


#: «Скажи Маше: ложись и спи» — это не ей.
_TOLD_TO_OTHERS = frozenset("скажи скажите передай напиши произнеси повтори спроси ответь объяви крикни прочитай".split())
#: Чем дело связано со сном. «Анекдот и усни» облако пишет и как «анекдоты усни».
_THEN = re.compile(r"[\s,]+(?:а\s+)?(?:и|потом|затем)(?:\s+(?:потом|затем|сам|сама))?\s+"
                   r"|(?<=[ыи])\s+(?=(?:усни|засни|спи|поспи|ложись)\b)", re.IGNORECASE)


def parted(text: str, now: datetime) -> tuple:
    """«Погаси свет и усни», «включи шум дождя, а потом усни»: сперва дело, потом сон. Одно «усни» — дела нет; просят о
    другом — нет и сна."""
    order = asked(text, now)
    if order:
        return "", order
    for link in _THEN.finditer(text):
        order, first = asked(text[link.end():], now), text[:link.start()]
        if order and not _TOLD_TO_OTHERS & set(words_of(first)):
            return first, order
    return "", None


def _till(text: str, now: datetime, morning: datetime) -> tuple:
    """До какого времени, каким его поняли и просьба без этих слов. Не сказали — ``None``."""
    phrase = Phrase(text)
    part = _PART.search(phrase.line)
    if part:
        at = now.replace(hour=_HOURS.get(part["part"], 0), minute=0, second=0, microsecond=0)
        at = morning if part["part"] not in _HOURS else at if at > now else at + timedelta(days=1)
        return at, _hour(at), phrase.cut(*part.span())
    before = "до" in phrase.line.split()
    for said, meant in _SAME:
        text = re.sub(said, meant, text, flags=re.IGNORECASE)
    phrase = Phrase(text)
    if before:  # «до семи» — тот же час, что и «в семь»
        moment, rest = station_when.moment(phrase, now)
        return (moment.at, _hour(moment.at), rest) if moment else (None, "", rest)
    span = next((span for span in station_when.spans(phrase.line) if span.link != "через"), None)
    if not span:
        return None, "", phrase
    return (now + timedelta(seconds=span.seconds), f"через {station_when.span_words(span.seconds)}",
            phrase.cut(span.start, span.end))


def _hour(at: datetime) -> str:
    return f"в {station_when.hour_words(at.hour, at.minute)}"


def roused(text: str) -> Optional[str]:
    """Что сказали вместе с «проснись»: «проснись и включи радио» — «включи радио», просто «проснись» — пусто. Не будят —
    ``None``. «Доброе утро» будит тоже, и ответить на него надо."""
    woken = _WAKE.match(text)
    if woken:
        return text[woken.end():].strip(" ,.!?;:—-")
    return text if _MORNING.match(text) else None


def until() -> float:
    """До какого времени спит; не спит — ноль."""
    try:
        end = float(os.environ.get(SETTING) or 0)
    except ValueError:
        return 0.0
    return end if time.time() < end else 0.0


def on() -> bool:
    return until() > 0


def clock() -> str:
    """До скольких спит, цифрами — журналу, странице и модели; не спит — пусто."""
    return time.strftime("%H:%M", time.localtime(until())) if on() else ""


#: Когда в последний раз говорила спросонья, как её разбудить.
_EXPLAINED = [float("-inf")]


def lie_down(until: datetime) -> str:
    """Новый сон: что записать в настройку. Кто бы ни позвал первым, ему объяснит."""
    _EXPLAINED[0] = float("-inf")
    return f"{until.timestamp():.0f}"


def explains(now: float) -> bool:
    """Пора ли объяснить тому, кто зовёт, что она спит."""
    due = now - _EXPLAINED[0] >= EXPLAIN_S
    if due:
        _EXPLAINED[0] = now
    return due
