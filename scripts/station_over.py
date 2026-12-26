"""Колонка слышит своё имя, пока звучит сама: говорит, поёт, звонит.

На это время микрофон заглушён — громче всех в нём слышна сама колонка. Но что играет динамик, известно точно, это
опорный канал, и программа ``echo`` (``tools/echo``) вычитает его из звука. Остаток слушает своё ухо, и только оно: в
облако он не уходит. Услышало имя — колонка замолкает и слышит просьбу целиком, вместе с именем: последние полторы
секунды звука сохранены.
"""
from __future__ import annotations

import collections
from pathlib import Path
from typing import Callable, Iterable

import station_name
from station_words import words_of

PROGRAM = "assets/echo/echo"
#: Столько звука помним: имя и запас до него, кадров по 30 мс.
KEEP = 50
#: Насколько должны быть слышны имя и «стоп». Ниже обычного порога (0,8): эхо самой колонки за две минуты речи, музыки,
#: песен и звонка не поднялось выше 0,23 и 0,34, а громкую песню голос перекрывает не весь.
CALLED, STOPPED = 0.6, 0.5
#: Просят замолчать; рядом может стоять только ``_NEAR``, иначе просят уже о другом («хватит ли молока»).
_HUSH = set("стоп стой остановись хватит довольно достаточно замолчи помолчи молчи тихо тишина умолкни заткнись "
            "перестань прекрати отстань".split())
_NEAR = set("а ну да и все уже же пожалуйста надоело говорить болтать петь рассказывать читать слушать".split())


def told_to_hush(text: str) -> bool:
    """«Хватит», «ну всё, замолчи»: слова эти — колонке, и ответ на них — тишина."""
    words = set(words_of(text))
    return bool(words & _HUSH) and words <= _HUSH | _NEAR


def word_for_me(heard: dict, wake_words: Iterable[str], ringing: bool) -> str:
    """Что из услышанного — колонке: имя, а под звонок и «стоп»; ничего — пусто."""
    if station_name.in_sound(heard, wake_words) >= CALLED:
        return station_name.NAME
    return station_name.STOP if ringing and heard.get(station_name.STOP, 0.0) >= STOPPED else ""


class Over:
    """Ухо поверх своего голоса. Кадры даёт микрофон, пока он заглушён, — из своего потока."""

    def __init__(self, ear, word: Callable[[dict], str], act: Callable[[str, list], None]) -> None:
        """``word`` — что важного в ответе уха: слово или пусто; ``act`` — что тогда делать: слово и кадры с ним,
        каждый — (когда записан, звук)."""
        self.ear, self.word, self.act = ear, word, act
        self.kept: collections.deque = collections.deque(maxlen=KEEP)
        #: Колонка только что зазвучала: что ухо слышало в прошлый раз, уже не к месту.
        self.fresh = True
        #: Колонка сама называет своё имя («Игорёк на связи») — это не её зовут.
        self.deaf = False

    def __call__(self, frame: bytes, at: float) -> None:
        if self.fresh:
            self.fresh = False
            self.kept.clear()
            self.ear.hear(bytes(2 * station_name.RATE))  # секунда тишины — столько ухо помнит
        self.kept.append((at, frame))
        heard = self.ear.hear(frame)
        said = self.word(heard) if heard and not self.deaf else ""
        if said:
            self.fresh = True  # второй раз на то же слово не откликаемся
            self.act(said, list(self.kept))


def program(base: Path) -> str:
    """Путь к ``echo``, готовой к запуску; нет её — пусто, и колонка слушает по-старому."""
    path = base / PROGRAM
    try:
        path.chmod(0o755)  # обновление кладёт файлы без права запуска
    except OSError:
        return ""
    return str(path)
