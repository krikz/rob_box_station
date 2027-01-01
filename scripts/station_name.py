"""Звали ли колонку: имя в тексте облака и в самом звуке — его слышит своё ухо (``station_ear``).

Облако пишет имя как попало: 25.12 «Игорёк» стал «Чеком», «Кошельком», «Серёгой» и «Горелком», и на каждую такую
просьбу колонка промолчала — человек звал снова. Ухо слышит само слово, поэтому решают вместе (:func:`called`):

* облако записало имя или почти имя — звали;
* имя слышно (:data:`MAYBE`), а облако записало на его месте слово с тем же концом («Кошелёк, нарисуй…») — звали; это
  слово и было именем, в просьбу оно не идёт;
* имя слышно ясно (:data:`CLEAR`), первое слово на него не похоже, а сразу за ним — просьба («Греб нарисуй…») — то же.
  Колонку уже позвали поверх её голоса — начало имени срезано («Сбер включи…»), и хватит того, что оно похоже на имя;
* имя слышно уверенно (:data:`SURE`), а в тексте его нет вовсе («Нарисуй…») — звали, текст остаётся целиком.
"""
from __future__ import annotations

import audioop  # в 3.12 ещё есть (удалён в 3.13), как и в station_host
import re
from typing import Callable, Iterable

from station_words import ORDERS

RATE = 16000
#: Как слова зовёт модель: имя и «стоп» (ещё она знает «громче» и «тише»).
NAME, STOP = "igorek", "stop"
#: Имя слышно наверняка; ясно; слышно; похоже на имя. Как часто ошибается каждое — ``training/kws/README.md``.
SURE, CLEAR, HEARD, MAYBE = 0.95, 0.9, 0.8, 0.5
#: Имя ищется в начале фразы: запас до неё (``station_host.LEAD_S``) и две секунды её самой.
HEAD_S = 3.2
#: Пик (из 32768), тише которого имя без слов облака — шум комнаты. Замер 23.12 на записях ``10.1.1.13``: из 65 «имён»
#: без слов тише 600 — 62; из 105 настоящих обращений — одно, и его разобрало облако.
LOUD_PEAK = 600
#: С этим обращаются к колонке: следом за «Игорь» или «Игорю» — к ней и при тихом имени.
DEEDS = frozenset("включи включить выключи выключить поставь нарисуй спой погаси потуши зажги громче тише погромче потише "
                  "пропылесось".split())
#: Чем кончается имя, каким его слышит облако: «Чек», «Кошелёк», «Серёг», «Горелок».
ENDS_LIKE_NAME = re.compile(r"(?:е[кг]|ок|ик)$")
#: MiniMax, бывает, пишет имя по-украински: «Ігорьок» (27.12).
_UKRAINIAN = str.maketrans("іїєґ", "ииег")


def learnt(wake_words: Iterable[str]) -> bool:
    """Знает ли своё ухо это имя: выучило оно одного «Игорька»."""
    return any(_plain(word).startswith("игор") for word in wake_words)


def in_sound(heard: dict, wake_words: Iterable[str]) -> float:
    """Насколько слышно имя. Колонку зовут иначе, чем выучило ухо, — оно не считается."""
    return heard.get(NAME, 0.0) if learnt(wake_words) else 0.0


def loudest(heard: dict) -> str:
    """Самое слышное слово — для лога: «igorek 0.97»."""
    word = max(heard, key=heard.get, default="")
    return f"{word} {heard[word]:.2f}" if word else ""


def loud(pcm: bytes, peak: int = LOUD_PEAK) -> bool:
    """Начало фразы громче шума комнаты: верить своему уху, когда облако слов не нашло. ``peak`` — пик, тише которого
    шум: после заводской обработки он другой (``station_hearing.Levels``)."""
    return audioop.max(pcm[: int(RATE * HEAD_S) * 2], 2) >= peak


def words_of(text: str) -> list:
    return [w for w in (word.strip(",.!?;:«»\"'—–-").lower() for word in (text or "").split()) if w]


def in_text(text: str, wake_words: Iterable[str]) -> str:
    """Имя в тексте: ``start`` — первым словом, ``inside`` — где-то дальше, ``none`` — нет, ``empty`` — текста нет."""
    words = words_of(text)
    if not words:
        return "empty"
    wake = set(wake_words)
    if words[0] in wake:
        return "start"
    return "inside" if set(words) & wake else "none"


def alone(text: str, wake_words: Iterable[str]) -> bool:
    """В тексте одно имя, хоть и не раз: «Игорёк, Игорёк»."""
    words = words_of(text)
    return bool(words) and set(words) <= set(wake_words)


def called(text: str, wake_words: list, name: float, log: Callable[[str], None], awaited: bool = False) -> str:
    """Фраза с именем впереди, если колонку звали; не звали — какой была. Решает код, а не модель диалога (ADR-0148).

    ``name`` — насколько имя слышно (:func:`in_sound`). По созвучию: первое слово (или два слитно: «и горек») ближе к
    имени, чем на одну правку, а если имя слышно — на две («Игорь» и «Егорка» сами по себе — обычные имена). На две — и
    когда следом просят включить или нарисовать: «Игорю включи радио» 1.01 она пропустила, имя было слышно на 0,29.
    ``awaited`` — просьбы уже ждут без имени.
    """
    if in_text(text, wake_words) != "none":
        return text
    words = text.split()
    clean = [_plain(word) for word in words[:2]]
    forms = {_plain(word) for word in wake_words}
    for count, tried in ((1, clean[0]), (2, "".join(clean))):
        if count > len(clean) or len(tried) < 5:
            continue
        edits = min(distance(tried, form) for form in forms)
        sure = name >= MAYBE or count == 1 and clean[1:] and clean[1] in DEEDS
        if edits <= (2 if sure else 1) and not (count == 2 and edits and name < MAYBE):
            return _named(words, count, wake_words, f"по созвучию, правок {edits}", name, log)
    if name >= MAYBE and ENDS_LIKE_NAME.search(clean[0]):
        return _named(words, 1, wake_words, "по звуку и концу слова", name, log)
    if name >= (MAYBE if awaited else CLEAR) and len(clean[0]) > 2 and clean[0] not in ORDERS and (
            clean[1:] and clean[1] in ORDERS):
        return _named(words, 1, wake_words, "по звуку и просьбе следом", name, log)
    if name >= SURE:
        return _named(words, 0, wake_words, "по звуку", name, log)
    return text


def _named(words: list, count: int, wake_words: list, why: str, name: float, log: Callable[[str], None]) -> str:
    """Имя впереди вместо первых ``count`` слов — ими его записало облако."""
    log(f"🔑 имя {why} ({name:.2f}): " + (f"вместо «{' '.join(words[:count])}»" if count else "в тексте его нет"))
    return " ".join([f"{wake_words[0]},", *words[count:]])


def _plain(word: str) -> str:
    return word.strip(",.!?;:«»\"'—–-").lower().translate(_UKRAINIAN).replace("ьо", "е").replace("ё", "е")


def distance(a: str, b: str) -> int:
    """Расстояние правки (слова короткие — квадрат не страшен)."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
