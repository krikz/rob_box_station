"""Слова просьбы: общее у тех, кто разбирает речь кодом, — песни, лампа и будильник."""

from __future__ import annotations

import re
from functools import lru_cache
from os.path import commonprefix

UNITS = ("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать "
         "четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать").split()
TENS = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
HUNDREDS = "сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()
#: Число до ста словом: «восемьдесят», «до восьмидесяти», «до ста».
VALUES = {word: value for value, word in enumerate(UNITS)}
for _tens in (TENS, "двадцати тридцати сорока пятидесяти шестидесяти семидесяти восьмидесяти девяноста".split()):
    VALUES.update((word, 10 * place) for place, word in enumerate(_tens, 2))
VALUES.update({"нуля": 0, "пяти": 5, "десяти": 10, "сто": 100, "ста": 100})


def spelled(number: int, one: str = "один", two: str = "два") -> str:
    """Число до девяноста девяти словами. ``one`` и ``two`` — в нужном роде: «двадцать одну», «две»."""
    tens, units = divmod(number, 10) if number > 19 else (0, number)
    word = {1: one, 2: two}.get(units, UNITS[units])
    return " ".join([TENS[tens - 2]] * bool(tens) + [word] * bool(units or not tens))


def quoted(said: str) -> str:
    """Слова для журнала. Человек сказал их колонке, а журнал уходит с жалобой в открытый GitHub: всё, что в кавычках,
    оттуда вырезают (``station_setup.mask_speech``)."""
    return "«" + said.replace("«", "“").replace("»", "”") + "»"


#: «[ответ действием: …]» — метка, которой ядро пишет дела прошлых ходов в разговор модели.
_LABEL = re.compile(r"\s*\[[^\[\]]*\]")


def without_labels(text: str) -> str:
    """Реплика без меток в квадратных скобках: модель, случается, отвечает такой же, как видела (29.12, «а осла?»)."""
    return _LABEL.sub("", text).strip()


def plural(number: int, one: str, few: str, many: str) -> str:
    """Слово при числе: «21 градус», «22 градуса», «25 градусов»."""
    last, tens = abs(number) % 10, abs(number) % 100
    return many if 10 < tens < 20 or last > 4 or not last else one if last == 1 else few


def numeral(number: int, she: bool = False) -> str:
    """Число до миллиона словами: «двести десять тысяч пятьсот один»; ``she`` — «пятьсот одна»."""
    thousands, (hundreds, rest) = number // 1000, divmod(number % 1000, 100)
    words = [numeral(thousands, she=True)] if thousands > 1 else []
    words += [plural(thousands, "тысяча", "тысячи", "тысяч")] * bool(thousands) + (
        [HUNDREDS[hundreds - 1]] if hundreds else [])
    if rest or not number:
        words.append(spelled(rest, *(("одна", "две") if she else ())))
    return " ".join(words)


def words_of(text: str) -> list:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


#: С этого ответ в игре не начинается: просят о другом.
ORDERS = frozenset(
    "включи включить выключи поставь сделай расскажи найди позвони спой нарисуй рисуй покажи останови добавь убери напомни "
    "разбуди скажи прочитай погаси зажги открой закрой передай запомни забудь пропылесось громче тише погромче потише "
    "какая какой какое какие сколько кто что где когда почему зачем как куда откуда чей кого кому объясни спасибо "
    "замолчи помолчи подожди игорек привет выбери брось угадай отгадай сыграй давай пока который которая которое "
    "которые чего чему чем можешь можно умеешь проверь верни продолжай пауза следующий".split())


#: Окончания тех форм, какими просят: кто, кого, какую. От слова остаётся не меньше двух букв.
_ENDING = re.compile("(?<=..)(?:ого|его|ый|ий|ой|ая|яя|ое|ее|ую|юю|ей|ые|ие|ых|их|ов|ев|ай|аи|оя|ою|ои|ея|ею|еи"
                     "|ья|ью|ье|ьи|[аяоеуюыиьй])$")
#: Ещё окончания: «над замком», «с щенками», «на волнах». От слова остаётся не меньше трёх букв: «гном» — не «гн».
_ENDING_TOO = re.compile("(?<=...)(?:ому|ему|ами|ями|ыми|ими|ом|ем|ам|ям|ах|ях|ым|им)$")
_FLEETING = re.compile("(?<=.)[ое](?=.$)")
#: «Заяц» — «зайца», «боец» — «бойца».
_GLIDING = re.compile("(?<=[аеиоуя])[ея](?=ц$)")


def stem(word: str) -> str:
    """Слово без окончания и мягких знаков: «большую» — «болш»."""
    return _ENDING.sub("", word).replace("ь", "")


@lru_cache(maxsize=64)
def _roots(word: str) -> tuple:
    """Чем слово может быть без окончания и оно же без беглой гласной: «щенок» — «щенк»."""
    cut, whole = _ENDING_TOO.sub("", word), word.replace("ь", "")
    return {whole, stem(word), cut.replace("ь", ""), stem(cut)}, {_FLEETING.sub("", whole), _GLIDING.sub("й", whole)}


def roots(word: str) -> set:
    """Все эти корни вместе: у слов, которые :func:`same`, есть общий."""
    whole, short = _roots(word)
    return whole | short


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
