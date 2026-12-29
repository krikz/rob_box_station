"""Шум вместо тишины: «включи шум дождя», «белый шум», «звуки моря», «треск камина» — под него засыпают.

Записей в комплекте нет: шум считает программа ``assets/noise/noise`` (исходник — ``tools/noise``), поэтому он не
кончается, не повторяется и не ждёт сети. До 29.12 на «включи шум дождя» колонка искала в интернете радио о дожде."""
from __future__ import annotations

import os
import random
import re
import subprocess
from pathlib import Path
from typing import NamedTuple, Optional

from station_stream import Blocks
from station_words import words_of

PROGRAM = "assets/noise/noise"


class Noise(NamedTuple):
    """``name`` — каким его знает программа, ``title`` — как зовёт человек, ``words`` — по каким словам узнаём."""

    name: str
    title: str
    words: str


NOISES = (
    Noise("rain", "шум дождя", r"дожд\w*|ливн\w*"),
    Noise("sea", "шум моря", r"мор\w+|прибо\w+|волн\w*|океан\w*"),
    Noise("fire", "треск костра", r"костр\w*|камин\w*|огня|огонь|дров"),
    Noise("stream", "журчание ручья", r"руч\w+|рек[аи]|речк\w+|водопад\w*|воды|вода"),
    Noise("night", "летнюю ночь", r"сверчк\w*|сверчок|кузнечик\w*|цикад\w*|ночи|летн\w+ ноч\w+"),
    Noise("wind", "шум ветра", r"ветр\w*|ветер|метел\w*|вьюг\w*|бур\w"),
    Noise("fan", "шум вентилятора", r"вентилятор\w*|фен\w?|кондиционер\w*|вытяжк\w"),
    Noise("white", "белый шум", r"бел\w+"),
    Noise("pink", "розовый шум", r"розов\w+"),
    Noise("brown", "коричневый шум", r"коричнев\w+"),
)
#: Под какие засыпают, когда не сказано, под какой, — и какие из них «звуки природы».
_LULLING, _NATURE = ("rain", "sea", "stream", "white"), ("rain", "sea", "stream", "night")
_FOR = r"(?: (?:для сна|на ночь|чтобы (?:уснуть|заснуть|спать)|за окном))?"
_SOUND = r"(?:шум\w{0,2}|звук\w{0,2}|треск\w?|вой|журчани\w|плеск\w?|шелест\w?|стрекот\w*|пени\w|гул)"
_COLOUR = re.compile(rf"(?P<what>бел\w+|розов\w+|коричнев\w+) шум{_FOR}")
_NAMED = re.compile(rf"{_SOUND} (?:(?:летнего|зимнего|морского|морских|ночных|горного|лесного|сильного) )?"
                    rf"(?P<what>\w+){_FOR}")
_ALONE = re.compile(rf"(?:морской )?(?P<what>прибой|сверчк\w*|летн\w+ ноч\w){_FOR}")
_ANY = re.compile(r"(?:(?:какой нибудь |любой |фоновый |монотонный )?шум (?:для сна|на ночь|чтобы (?:уснуть|заснуть))"
                  r"|(?P<nature>(?:звук\w|шум\w?) природы)(?: для сна| на ночь)?|фоновый шум"
                  r"|(?:что нибудь(?: такое)? )?(?:для сна|для засыпания|чтобы (?:уснуть|заснуть)))")


def called(line: str) -> Optional[Noise]:
    """Шум по словам просьбы без «включи»: «шум дождя», «звуки моря для сна». Просят не шум — ``None``."""
    some = _ANY.fullmatch(line)
    if some:
        return by_name(random.choice(_NATURE if some["nature"] else _LULLING))
    match = _COLOUR.fullmatch(line) or _NAMED.fullmatch(line) or _ALONE.fullmatch(line)
    return next((noise for noise in NOISES if re.fullmatch(noise.words, match["what"])), None) if match else None


def by_name(name: str) -> Noise:
    """Шум по имени у программы или у человека, хотя бы по одному слову из него; незнакомое — первый."""
    exact = (noise for noise in NOISES if name in (noise.name, noise.title))
    near = (noise for noise in NOISES if any(re.fullmatch(noise.words, word) for word in words_of(name)))
    return next(exact, None) or next(near, NOISES[0])


def program(base: Path) -> str:
    """Программа шума; нет её в установке (выпуск постарше) — пусто."""
    path = base / PROGRAM
    if not path.exists():
        return ""
    if not os.access(path, os.X_OK):
        path.chmod(0o755)  # обновление кладёт файлы без права запуска
    return str(path)


class Source(Blocks):
    """Шум под видом потока (:class:`station_stream.Stream`): те же куски, но без сети, места и конца."""

    def __init__(self, path: str, name: str) -> None:
        super().__init__(subprocess.Popen([path, name], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0))

    def read(self, wait: float = 0.25) -> Optional[bytes]:
        block = super().read(wait)
        if block == b"":
            self.trouble = "format"  # сама она не кончается: её сняли или она не запустилась
        return block

    def place(self, block: bytes) -> int:
        return 0
