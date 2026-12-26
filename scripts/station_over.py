"""Колонка слышит своё имя, пока звучит сама: говорит, поёт, звонит.

На это время микрофон заглушён — громче всех в нём слышна сама колонка. Но что играет динамик, известно точно, и свой
звук из микрофона вычитается (``station_hearing``). Остаток слушают своё ухо и заводские слова, и только они: в облако
он не уходит. Услышано имя — колонка замолкает и слышит просьбу целиком, вместе с именем: последние полторы секунды
звука сохранены.
"""
from __future__ import annotations

import collections
from typing import Callable, Iterable

import station_name
from station_words import words_of

#: Столько звука помним: имя и запас до него, кадров по 30 мс.
KEEP = 50
#: Насколько должно быть слышно имя. Ниже обычного порога (0,8): эхо самой колонки за две минуты речи, музыки, песен и
#: звонка не поднялось выше 0,23, а громкую песню голос перекрывает не весь.
CALLED = 0.6
#: «Стоп» без имени: под звонок его ждут, а поверх рассказа и песни в комнате говорят и о другом. За час чужой речи и
#: музыки до 0,5 оно поднималось 11 раз, до 0,8 — раз.
STOPPED_RINGING, STOPPED = 0.5, 0.8
#: Просят замолчать; рядом может стоять только ``_NEAR``, иначе просят уже о другом («хватит ли молока»).
_HUSH = set("стоп стой остановись хватит довольно достаточно замолчи помолчи молчи тихо тишина умолкни заткнись "
            "перестань прекрати отстань".split())
_NEAR = set("а ну да и все уже же пожалуйста надоело говорить болтать петь рассказывать читать слушать".split())


def told_to_hush(text: str) -> bool:
    """«Хватит», «ну всё, замолчи»: слова эти — колонке, и ответ на них — тишина."""
    words = set(words_of(text))
    return bool(words & _HUSH) and words <= _HUSH | _NEAR


def word_for_me(heard: dict, wake_words: Iterable[str], ringing: bool) -> str:
    """Что из услышанного — колонке: имя или «стоп»; ничего — пусто."""
    if station_name.in_sound(heard, wake_words) >= CALLED:
        return station_name.NAME
    enough = STOPPED_RINGING if ringing else STOPPED
    return station_name.STOP if heard.get(station_name.STOP, 0.0) >= enough else ""


class Over:
    """Уши поверх своего голоса. Кадры даёт микрофон, пока он заглушён, — из своего потока."""

    def __init__(self, ears: list, word: Callable[[dict], str], act: Callable[[str, list], None], words=None) -> None:
        """``ears`` — по уху на канал: обработанный и «без шума». Второй слышит сквозь громкую песню, но того, кто зовёт
        второй раз с того же места, сам считает шумом — тогда слышит первый. ``word`` — что важного в их ответе: слово
        или пусто; ``act`` — что тогда делать: слово и кадры с ним, каждый — (когда записан, звук); ``words`` —
        слушатель заводских слов (``station_hearing.Words``)."""
        self.ears, self.word, self.act, self.words = ears, word, act, words
        self.kept: collections.deque = collections.deque(maxlen=KEEP)
        #: Колонка только что зазвучала: что ухо слышало в прошлый раз, уже не к месту.
        self.fresh = True
        #: Колонка сама называет своё имя («Игорёк на связи») или говорит «стоп» — это не ей.
        self.deaf = False

    def __call__(self, frames: list, at: float, block: bytes = b"") -> None:
        """``frames`` — кадр каждого канала, первый — главный: из него потом и просьба. ``block`` — все каналы
        вперемешку."""
        if self.words and block:
            self.words.hear(block)
        if self.fresh:
            self.fresh = False
            self.kept.clear()
            for ear in self.ears:
                ear.hear(bytes(2 * station_name.RATE))  # секунда тишины — столько ухо помнит
        self.kept.append((at, frames[0]))
        answers = [ear.hear(frame) for ear, frame in zip(self.ears, frames)]
        heard = {word: max(answer.get(word, 0.0) for answer in answers) for answer in answers for word in answer}
        said = self.word(heard) if heard and not self.deaf else ""
        if said:
            self.fresh = True  # второй раз на то же слово не откликаемся
            self.act(said, list(self.kept))
