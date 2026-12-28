"""Просьбы к самому лицу в рамке: «надень корону», «превратись в мальчика», «подмигни».

Понимает код и только целиком: незнакомое слово — просьба не отсюда. Те же дела умеет и тул модели, для неё ``what`` —
слова рамки."""
from __future__ import annotations

import random
import re
from typing import NamedTuple, Optional

from station_face import WARDROBE, dressed
from station_lamp_ask import Order
from station_words import words_of

MOODS = ("calm", "happy", "laughing", "surprised", "sad", "grumpy", "tender", "sleepy", "thinking")
GESTURES = ("nod", "shake", "wink", "jump", "peek", "wander")
#: Дело → что при нём бывает в ``what``. Наряд — всё, что останется на лице, а с «+» и «-» — что надеть и что снять.
DEEDS = {"wear": WARDROBE, "morph": ("boy", "mask"), "mood": MOODS, "gesture": GESTURES}

_SENSE = re.compile("|".join(f"(?P<{sense}>{words})" for sense, words in {
    "on": r"надень(?:те)?|одень(?:те)?|примерь(?:те)?|нацепи(?:те)?|(?:на|о)деть",
    "off": r"сними(?:те)?|снять|сбрось(?:те)?|убери(?:те)?",
    "all": r"все|наряд\w*|одежд\w+",
    "hat": r"шляп\w{1,2}|шапк[ауи]|цилиндр|котелок", "crown": "корон[ауы]", "glasses": "очк(?:и|ов)|очочки",
    "bowtie": "бабочк[ауи]|галстук",
    "become": r"превратись|превращайся|обратись|обернись|стань|сделайся|покажись|будь|верни(?:сь)?",
    "boy": r"мальчи[кш]\w*|пацан\w*|человек\w*", "mask": r"маск\w+",
    "happy": "улыбнись|улыбайся", "laughing": "засмейся|рассмейся|посмейся|смейся|хохочи", "surprised": "удивись",
    "sad": "загрусти|погрусти|грусти", "grumpy": "нахмурься|хмурься|насупься|рассердись|разозлись",
    "nod": "кивни|кивай", "shake": "(?:по)?(?:мотай|качай|крути)", "head": "голов(?:ой|у)",
    "wink": "подмигни|моргни", "jump": "подпрыгни|прыгни|попрыгай|прыгай", "peek": "выгляни|высунись",
    "wander": "погуляй|побегай|полетай",
}.items()))
_FILLERS = frozenset(
    "а и ну ка же да пожалуйста теперь еще снова опять себе на с себя в во свою свой свои твою твой обратно лицо лице "
    "тебе мне нам давай можешь тоже раз разок рамке рамку игортрет игортрете глазом".split())
_WORD = {"hat": "шляпу", "crown": "корону", "glasses": "очки", "bowtie": "бабочку"}
_ON, _OFF, _BARE = ("Надел {}.", "Примерил {}."), ("Снял {}.", "Убрал {}."), ("Снял всё.", "Теперь без нарядов.")
_SAID = {"boy": ("Теперь я мальчишка.", "Превратился в мальчишку."), "mask": ("Вернул маску.", "Снова прежнее лицо."),
         "happy": ("Улыбаюсь.", "Улыбнулся."), "laughing": ("Смеюсь.", "Засмеялся."),
         "surprised": ("Удивился.", "Удивляюсь."), "sad": ("Загрустил.", "Грущу."),
         "grumpy": ("Нахмурился.", "Хмурюсь."), "wink": ("Подмигнул.", "Подмигиваю."), "nod": ("Кивнул.", "Киваю."),
         "shake": ("Покачал головой.", "Качаю головой."), "jump": ("Прыгнул.", "Прыгаю."),
         "peek": ("Выглянул.", "Выглядываю."), "wander": ("Прогулялся.", "Гуляю.")}
_DONE = ("Готово, на рамке.", "Сделал, на рамке.")


def asked(text: str) -> Optional[Order]:
    """Просьба, в которой понятно каждое слово, или ``None``."""
    found = [_SENSE.fullmatch(word) for word in words_of(text) if word not in _FILLERS]
    if not found or not all(found):
        return None
    senses = [match.lastgroup for match in found]
    things = [item for item in WARDROBE if item in senses]
    rest = set(senses) - set(things)
    if things and rest in ({"on"}, {"off"}):
        return Order("wear", ("+" if rest == {"on"} else "-") + " ".join(things))
    if rest == {"off", "all"}:
        return Order("wear")
    for who in DEEDS["morph"]:
        if rest == {"become", who} and not things:
            return Order("morph", who)
    head, moves = "head" in rest, rest - {"head"}
    move = "" if things or len(moves) != 1 else moves.pop()
    if move == "shake" and not head or head and move not in ("shake", "nod"):
        return None  # «покачай» — ещё не головой, а «подними голову» лицо не умеет
    deed = next((deed for deed in ("mood", "gesture") if move in DEEDS[deed]), "")
    return Order(deed, move) if deed else None


class Deed(NamedTuple):
    """``request`` — что послать рамке, ``seen`` — что она скажет о себе, когда послушалась, ``say`` — человеку."""

    request: dict
    seen: dict
    say: str


def deed(order: Order, wear: list) -> Optional[Deed]:
    """Просьба → движение. ``wear`` — что на лице сейчас. ``None`` — такого лицо не умеет."""
    asks = re.findall("[a-z]+", order.what.lower())
    if not set(asks) <= {*DEEDS[order.do]} or order.do != "wear" and len(asks) != 1:
        return None
    if order.do == "wear":
        return _dress(order.what.strip()[:1], [item for item in WARDROBE if item in asks], wear)
    what = asks[0]
    request = {"mood": {"mood": what, "for": 20}, "gesture": {"gesture": what, "over": 1.6},
               "morph": {"morph": what, "over": 2.2, "mood": "happy", "for": 10}}[order.do]
    return Deed(request, {} if order.do == "gesture" else {order.do: what}, random.choice(_SAID.get(what, _DONE)))


def _dress(sign: str, things: list, wear: list) -> Deed:
    if sign == "-":
        then, say = [item for item in wear if item not in things], _OFF
    else:
        then, say = dressed(wear if sign == "+" else [], things), _ON if things else _BARE
    *others, last = [_WORD[item] for item in things] or [""]
    named = f"{', '.join(others)} и {last}" if others else last
    return Deed({"wear": then, "gesture": "nod", "mood": "happy", "for": 10, "over": 1.3}, {"wear": then},
                random.choice(say).format(named))
