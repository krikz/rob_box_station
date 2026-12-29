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
#: Насколько должно быть слышно имя — по ушам. Обработанный канал принимал за имя слова радио и сказок (до 0,7), и ему
#: веры как обычно, 0,8; «без шума» за шестнадцать минут передач вслух не поднялся и до 0,4. Ухо одно (``echo``) — 0,6.
CALLED = {1: (0.6,), 2: (0.8, 0.5)}
#: «Стоп» без имени: под звонок его ждут, а поверх рассказа и песни в комнате говорят и о другом. За час чужой речи и
#: музыки до 0,5 оно поднималось 11 раз, до 0,8 — раз.
STOPPED_RINGING, STOPPED = 0.5, 0.8
#: Просят замолчать; рядом может стоять только ``_NEAR``, иначе просят уже о другом («хватит ли молока»).
_HUSH = set("стоп стой остановись хватит довольно достаточно замолчи помолчи молчи тихо тишина умолкни заткнись "
            "перестань прекрати отстань".split())
_NEAR = set("а ну да и все уже же пожалуйста надоело говорить болтать петь рассказывать читать слушать кричать орать "
            "шуметь радоваться поздравлять".split())
#: «Выключись»: погасить себя колонка не может, а замолчать — да.
_OFF = set("выключись выключайся отключись отключайся вырубись вырубайся".split())
_OFF_SELF = set("выключи отключи выруби себя".split())
#: «Перезагрузись»: это она может.
_ANEW = set("перезагрузись перезагружайся перезапустись перезапускайся ребутнись".split())
_ANEW_WHAT = set("перезагрузи перезапусти ребутни".split())


def told_to_hush(text: str) -> bool:
    """«Хватит», «ну всё, замолчи»: слова эти — колонке, и ответ на них — тишина."""
    words = set(words_of(text))
    return bool(words & _HUSH) and words <= _HUSH | _NEAR


def told_to_turn_off(text: str) -> bool:
    """«Выключись», «отключи себя». Без кода модель в ответ на «выключайся» погасила лампу (28.12)."""
    words = set(words_of(text))
    itself = "себя" in words and len(words & _OFF_SELF) > 1
    return bool(words & _OFF or itself) and words <= _OFF | _OFF_SELF | _NEAR


def told_to_restart(text: str) -> bool:
    """«Перезагрузись», «перезапусти себя». 29.12 модель посоветовала выключить её и включить кнопкой сверху — а та
    только останавливает речь."""
    words = set(words_of(text))
    itself = bool(words & _ANEW_WHAT) and bool(words & {"себя", "сам", "колонку"})
    return bool(words & _ANEW or itself) and words <= _ANEW | _ANEW_WHAT | _NEAR | {"себя", "сам", "колонку", "ка"}


def word_for_me(answers: list, wake_words: Iterable[str], ringing: bool) -> str:
    """Что из услышанного — колонке: имя или «стоп»; ничего — пусто. ``answers`` — что ответило каждое ухо."""
    if any(station_name.in_sound(heard, wake_words) >= enough for heard, enough in zip(answers, CALLED[len(answers)])):
        return station_name.NAME
    stopped = max(heard.get(station_name.STOP, 0.0) for heard in answers)
    return station_name.STOP if stopped >= (STOPPED_RINGING if ringing else STOPPED) else ""


class Over:
    """Уши поверх своего голоса. Кадры даёт микрофон, пока он заглушён, — из своего потока."""

    def __init__(self, ears: list, word: Callable[[list], str], act: Callable[[str, list], None], words=None) -> None:
        """``ears`` — по уху на канал: обработанный и «без шума». Второй слышит сквозь громкую песню, но того, кто зовёт
        второй раз с того же места, сам считает шумом — тогда слышит первый. ``word`` — что важного в их ответах: слово
        или пусто; ``act`` — что тогда делать: слово и кадры с ним, каждый — (когда записан, звук); ``words`` —
        слушатель заводских слов (``station_hearing.Words``)."""
        self.ears, self.word, self.act, self.words = ears, word, act, words
        self.kept: collections.deque = collections.deque(maxlen=KEEP)
        #: Колонка только что зазвучала: что ухо слышало в прошлый раз, уже не к месту.
        self.fresh = True
        #: Колонка сама называет своё имя («Игорёк на связи») или говорит «стоп» — это не ей.
        self.deaf = False
        #: Насколько уверенно каждое ухо услышало последнее слово — в журнал.
        self.sure = ""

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
        said = self.word(answers) if any(answers) and not self.deaf else ""
        if said:
            self.fresh = True  # второй раз на то же слово не откликаемся
            self.sure = "/".join(f"{heard.get(said, 0.0):.2f}" for heard in answers)
            self.act(said, list(self.kept))
