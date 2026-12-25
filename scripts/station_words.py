"""Слова просьбы: общее у тех, кто разбирает речь кодом, — песни и лампа."""

from __future__ import annotations

import re
from functools import lru_cache
from os.path import commonprefix

UNITS = ("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать "
         "четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать").split()
TENS = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()


def words_of(text: str) -> list:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


#: Окончания тех форм, какими просят: кто, кого, какую. От слова остаётся не меньше двух букв.
_ENDING = re.compile("(?<=..)(?:ого|его|ый|ий|ой|ая|яя|ое|ее|ую|юю|ей|ые|ие|ых|их|ов|ев|ай|аи|оя|ою|ои|ея|ею|еи"
                     "|ья|ью|ье|ьи|[аяоеуюыиьй])$")
#: Ещё окончания: «над замком», «с щенками», «на волнах». От слова остаётся не меньше трёх букв: «гном» — не «гн».
_ENDING_TOO = re.compile("(?<=...)(?:ому|ему|ами|ями|ыми|ими|ом|ем|ам|ям|ах|ях|ым|им)$")
_FLEETING = re.compile("(?<=.)[ое](?=.$)")


def stem(word: str) -> str:
    """Слово без окончания и мягких знаков: «большую» — «болш»."""
    return _ENDING.sub("", word).replace("ь", "")


@lru_cache(maxsize=64)
def _roots(word: str) -> tuple:
    """Чем слово может быть без окончания и оно же без беглой гласной: «щенок» — «щенк»."""
    cut, whole = _ENDING_TOO.sub("", word), word.replace("ь", "")
    return {whole, stem(word), cut.replace("ь", ""), stem(cut)}, {_FLEETING.sub("", whole)}


def same(one: str, other: str) -> bool:
    """Одно слово в разных падежах: «замок» — «над замком», «лев» — «льва»."""
    (ones, short_one), (others, short_other) = _roots(one), _roots(other)
    return bool(ones & others or short_one & others or ones & short_other)


def alike(one: list, other: list) -> bool:
    """Одно имя в разных падежах, слово за словом: «белый медведь» — «белого медведя»."""
    return len(one) == len(other) and all(map(same, one, other))


def akin(one: str, other: str) -> bool:
    """Одно слово в разных формах: «новогоднюю» и «новогодняя»."""
    return one == other or len(commonprefix((one, other))) >= max(3, max(len(one), len(other)) - 2)
