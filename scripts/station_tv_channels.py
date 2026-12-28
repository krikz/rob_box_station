"""Телеканалы: как их называют → номер в приложении «Цифровое ТВ» (``limehd.ru.ctv``).

Канал в нём открывается ссылкой ``lhd://limehd.ru.ctv.video/<номер>`` — такие оно собирает и само. Номера сняты с
приложения 5.3.3, 28.12.2026: они же стоят в адресах логотипов."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from station_words import alike

#: Приложения одного издателя: ссылка у всех одна, отличается имя пакета.
APPS = ("limehd.ru.ctv", "limehd.ru.lite", "limehd.ru.ctvshka", "com.infolink.limeiptv")


class Channel(NamedTuple):
    """``names`` — как называют, когда ясно, что речь о канале; ``sure`` — имена, которые ни с чем не спутать."""

    title: str
    number: int
    names: tuple
    sure: tuple = ()


CHANNELS = (
    Channel("Первый канал", 105, ("первый", "1")),
    Channel("Россия 1", 115, ("россия", "россия 1", "россия один", "второй", "2")),
    Channel("Матч ТВ", 157, ("матч", "третий", "3", "спортивный"), ("матч тв",)),
    Channel("НТВ", 10100, ("четвертый", "4"), ("нтв",)),
    Channel("Пятый канал", 3, ("пятый", "5", "петербург")),
    Channel("Россия Культура", 83, ("культура", "россия культура", "россия к", "шестой", "6")),
    Channel("Новелла ТВ", 15576, ("новелла",), ("новелла тв",)),
)
_CALLED = re.compile(r"(?:теле)?канал\w{0,2}")
_TURN = frozenset("включи включите включить включай вруби покажи покажите поставь поставьте переключи переключите "
                  "переключить переключай запусти открой найди хочу хотим смотреть посмотреть посмотрим".split())
_BESIDE = frozenset("а и ну ка же ты бы можешь можете давай сейчас теперь опять снова мне нам нас там тут пожалуйста "
                    "на по в во".split())


def _fits(said: list, names: tuple) -> bool:
    """Одно из имён, в любом падеже. «ТВ» в конце может быть лишним: «Первый ТВ»."""
    forms = said, [word for word in said if word != "тв"]
    return any(alike(name.split(), form) for name in names for form in forms if form)


def _name(text: str) -> list:
    """Слова названия — без слова «канал»."""
    return [word for word in re.findall(r"\w+", text.lower().replace("ё", "е")) if not _CALLED.fullmatch(word)]


def named(title: str) -> Optional[Channel]:
    """Канал по названию: «Россию», «Первый канал»."""
    said = _name(title)
    return next((channel for channel in CHANNELS if _fits(said, channel.names + channel.sure)), None)


def asked(words: list, screen: bool) -> Optional[Channel]:
    """«Включи Первый канал», «переключи на НТВ». ``screen`` — о телевизоре уже сказали; без него нужно слово «канал»
    или имя, которое ни с чем не спутать."""
    rest = [word for word in words if word not in _BESIDE]
    turned = [word for word in rest if word in _TURN]
    if not turned or rest[:len(turned)] != turned:
        return None
    title = " ".join(rest[len(turned):])
    channel = named(title)
    sure = screen or any(_CALLED.fullmatch(word) for word in rest) or channel and _fits(_name(title), channel.sure)
    return channel if sure else None
