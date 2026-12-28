"""Телеканалы: как их называют → номер в приложении «Цифровое ТВ» (``limehd.ru.ctv``).

Канал в нём открывается ссылкой ``lhd://limehd.ru.ctv.video/<номер>`` — такие оно собирает и само. Здесь — главные, как
их называют вслух; остальные три сотни — в ``assets/tv/channels.txt``, по имени и со словом «канал»: «включи канал
Дон 24»."""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple, Optional

from station_words import alike

#: Приложения одного издателя: ссылка у всех одна, отличается имя пакета.
APPS = ("limehd.ru.ctv", "limehd.ru.lite", "limehd.ru.ctvshka", "com.infolink.limeiptv")


class Channel(NamedTuple):
    """``names`` — как называют, когда ясно, что речь о канале; ``sure`` — имена, которые ни с чем не спутать."""

    title: str
    number: int
    names: tuple = ()
    sure: tuple = ()


_PLACES = ("первый второй третий четвертый пятый шестой седьмой восьмой девятый десятый одиннадцатый двенадцатый "
           "тринадцатый четырнадцатый пятнадцатый шестнадцатый семнадцатый восемнадцатый девятнадцатый "
           "двадцатый").split()
#: Двадцатка, которая есть у всех, в своём порядке: канал зовут и по месту — «седьмой», «7».
_FIRST = (
    Channel("Первый канал", 105),
    Channel("Россия 1", 115, ("россия", "россия 1", "россия один")),
    Channel("Матч ТВ", 157, ("матч", "спортивный"), ("матч тв",)),
    Channel("НТВ", 10100, (), ("нтв",)),
    Channel("Пятый канал", 3, ("петербург",)),
    Channel("Россия Культура", 83, ("культура", "россия культура", "россия к")),
    Channel("Россия 24", 148, ("россия двадцать четыре", "вести"), ("россия 24",)),
    Channel("Карусель", 78, ("карусель",)),
    Channel("ОТР", 101, ("общественное", "общественное телевидение"), ("отр",)),
    Channel("ТВ Центр", 129, ("центр",), ("тв центр", "твц")),
    Channel("РЕН ТВ", 113, ("рен",), ("рен тв",)),
    Channel("Спас", 124, ("спас",)),
    Channel("СТС", 126, (), ("стс",)),
    Channel("Домашний", 67, ("домашний",)),
    Channel("ТВ-3", 130, (), ("тв 3", "тв три", "тв3")),
    Channel("Пятница", 109, ("пятница",)),
    Channel("Звезда", 72, ("звезда",)),
    Channel("Мир", 88, ("мир",)),
    Channel("ТНТ", 136, (), ("тнт",)),
    Channel("Муз-ТВ", 93, ("муз",), ("муз тв",)),
)
CHANNELS = (
    *(channel._replace(names=(*channel.names, place, str(number)))
      for number, (place, channel) in enumerate(zip(_PLACES, _FIRST), 1)),
    Channel("Солнце", 77, ("солнце",)),
    Channel("Мультиландия", 96, (), ("мультиландия",)),
    Channel("2х2", 1, ("2 на 2", "2 2", "два на два", "два два", "дважды два"), ("2х2", "2x2")),
    Channel("ТНТ 4", 168, (), ("тнт 4", "тнт4", "тнт четыре")),
    Channel("Че", 167, ("че",)),
    Channel("Ю", 146, ("ю",)),
    Channel("Суббота", 10184, ("суббота",)),
    Channel("РБК", 112, (), ("рбк",)),
    Channel("Известия", 10143, ("известия",)),
    Channel("Москва 24", 10185, ("москва двадцать четыре",), ("москва 24",)),
    Channel("РУ ТВ", 45, ("ру",), ("ру тв",)),
    Channel("Новелла ТВ", 15576, ("новелла",), ("новелла тв",)),
)
CALLED = re.compile(r"(?:теле)?канал\w{0,2}")
_TURN = frozenset("включи включите включить включай вруби покажи покажите поставь поставьте переключи переключите "
                  "переключить переключай верни верните запусти открой найди хочу хотим смотреть посмотреть "
                  "посмотрим".split())
_BESIDE = frozenset("а и ну ка же ты бы можешь можете давай сейчас теперь опять снова мне нам нас там тут пожалуйста "
                    "на по в во".split())


def shelf(path: Path) -> tuple:
    """Остальные каналы приложения; списка нет — пусто. «Дон 24 (Ростов-на-Дону)» узнаётся и с городом, и без него."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    found = []
    for line in lines:
        number, _, whole = line.partition(" ")
        title = re.sub(r"\s*\(.*?\)", "", whole)
        if number.isdigit() and _name(title):
            found.append(Channel(title, int(number), (" ".join(_name(title)), " ".join(_name(whole)))))
    return tuple(found)


def _fits(said: list, names: tuple) -> bool:
    """Одно из имён, в любом падеже."""
    return bool(said) and any(alike(name.split(), said) for name in names)


def _name(text: str) -> list:
    """Слова названия — без слова «канал»."""
    return [word for word in re.findall(r"\w+", text.lower().replace("ё", "е")) if not CALLED.fullmatch(word)]


def named(title: str, others: tuple = ()) -> Optional[Channel]:
    """Канал по названию: «Россию», «Первый канал». ``others`` — :func:`shelf`, если речь точно о канале. «ТВ» в имени
    бывает и лишним, «Первый ТВ», — но сперва ищем как сказано: «ТВ 3» — это не третий."""
    said = _name(title)
    return next((channel for form in (said, [word for word in said if word != "тв"]) for channel in (*CHANNELS, *others)
                 if _fits(form, channel.names + channel.sure)), None)


def beside(title: str, step: int) -> Channel:
    """Соседний канал двадцатки, по кругу. Был не из неё или неизвестно какой — первый."""
    titles = [channel.title for channel in _FIRST]
    return _FIRST[(titles.index(title) + step) % len(_FIRST) if title in titles else 0]


def spelled(words: list, number: int) -> bool:
    """Слово «ТВ» под этим номером — часть имени, а не телевизор: «Матч ТВ», «ТВ 3», «Первый ТВ»."""
    if words[number] != "тв":
        return False
    for name in (name.split() for channel in CHANNELS for name in channel.sure if "тв" in name.split()):
        start = number - name.index("тв")
        if start >= 0 and alike(name, words[start:start + len(name)]):
            return True
    return bool(number and named(words[number - 1]))


def asked(words: list, screen: bool, others: tuple = ()) -> Optional[Channel]:
    """«Включи Первый канал», «переключи на НТВ». ``screen`` — о телевизоре уже сказали; без него нужно слово «канал»,
    «ТВ» в имени или имя, которое ни с чем не спутать."""
    rest = [word for word in words if word not in _BESIDE]
    turned = [word for word in rest if word in _TURN]
    if not turned or rest[:len(turned)] != turned:
        return None
    title, called = " ".join(rest[len(turned):]), any(map(CALLED.fullmatch, rest))
    channel, said = named(title, others if called else ()), _name(title)
    return channel if called or screen or "тв" in said or channel and _fits(said, channel.sure) else None
