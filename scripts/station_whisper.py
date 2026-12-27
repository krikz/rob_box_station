"""Шёпот: «говори шёпотом» — до утра или до «говори нормально», «расскажи сказку шёпотом» — один ответ.

Шепчет MiniMax, своей моделью: в замере 27.12 звонких кадров у такой речи 3–16 % против 45 % у обычной, а whisper turbo
разобрал в ней все слова. Умеют это не все голоса: «Привлекательный парень» бормочет, «Добрая бабушка» теряет слова.
Поэтому шепчут двое — мужчина и женщина, смотря чьим голосом колонка говорит.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta

from station_words import words_of

#: До какого времени шепчем (секунды эпохи), в настройках: перезапуск ночью не должен никого разбудить.
SETTING = "RBX_WHISPER"
#: В этот час утра колонка снова говорит вслух, если раньше не попросили.
MORNING_HOUR = 7
#: Чем и чьим голосом шепчем: модель, настроение, голос и во сколько раз громче. Женский шёпот вдвое тише мужского.
MODEL, MOOD = "speech-2.6-turbo", "whisper"
WHISPERERS = {"male": ("Russian_ReliableMan", 2.5), "female": ("Russian_CrazyQueen", 5.0)}
#: Заранее записанные фразы и запасной голос шептать не умеют — звучат тише.
HUSHED_GAIN = 0.3
STARTED = ("Хорошо, шёпотом. Вслух — утром или когда скажешь «говори нормально».",
           "Шепчу. Утром снова буду говорить вслух, а раньше — скажи «говори нормально».")
ENDED = ("Снова говорю вслух.", "Всё, вслух.")
#: Что знает модель, пока колонка шепчет: 27.12 она ответила шёпотом «замечу деликатно: я и не шептал».
TOLD = {"manner": "шёпотом, до утра; вслух — когда скажут «говори нормально»"}

_ALOUD = {"вслух"}
_NO = set("не хватит перестань перестаньте прекрати прекратите выключи выключай отключи убери довольно достаточно "
          "больше".split())
#: О том, как говорить, а не что сказать: просьба только из таких слов — о каждом ответе.
_MANNER = set("говори говорите говорить отвечай отвечайте отвечать разговаривай разговаривать общайся давай перейди "
              "переходи включи сделай режим теперь дальше пожалуйста со мной с нами нам мне на в только можешь можно мог "
              "бы ли ты а и ну ка тихо тихим тише тихонько будем буду всегда пока".split())
#: Что-то сказать — но шёпотом: этот ответ.
_SAY = set("скажи расскажи ответь прочитай прочти зачитай повтори пожелай объясни назови подскажи перескажи произнеси "
           "поздоровайся попрощайся".split())
_WORD = re.compile(r"[\s,]*\b(?:полу)?ш[её]потом\b", re.IGNORECASE)


def asked(text: str) -> str:
    """О чём просят: ``on`` — шептать, ``off`` — говорить вслух, ``once`` — шёпотом этот ответ. Не о том или о самом
    шёпоте («почему люди говорят шёпотом») — пусто."""
    words = set(words_of(text))
    others = {word for word in words if not word.removeprefix("полу").startswith(("шепот", "шепч", "шептат"))}
    if others == words:
        return "off" if words & _ALOUD and words <= _ALOUD | _MANNER | _NO else ""
    if others <= _NO | _MANNER | _ALOUD:
        return "off" if others & (_NO | _ALOUD) else "on"
    return "once" if others & _SAY and bare(text) != text else ""


def bare(text: str) -> str:
    """Просьба без слова «шёпотом»: с ним модель убавляла громкость, а не меняла голос."""
    return _WORD.sub("", text)


def morning(now: float) -> float:
    """Ближайшее утро после ``now``."""
    moment = datetime.fromtimestamp(now)
    until = moment.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0)
    return (until if until > moment else until + timedelta(days=1)).timestamp()


def on() -> bool:
    try:
        return time.time() < float(os.environ.get(SETTING) or 0)
    except ValueError:
        return False


def manner(gender: str) -> dict:
    """Чем и чьим голосом шептать вместо голоса этого пола."""
    voice, volume = WHISPERERS.get(gender, WHISPERERS["male"])
    return {"voice": voice, "model": MODEL, "emotion": MOOD, "volume": volume}
