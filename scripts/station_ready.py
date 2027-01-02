"""«Игорёк, ты готов в дорогу?» — озвучено ли то, что звучит без интернета: игры, загадки, анекдоты, сказки.

Слова их ложатся впрок почти час после обновления, а уезжают когда придётся. Спросить — проще, чем проверять в первом же
туннеле (Шифу с детьми в машине, 30.12: «интернета нет» на каждую просьбу)."""
from __future__ import annotations

import re

import station_belief
import station_cities
import station_cry_game
import station_jokes
import station_riddles
import station_tales
import station_zoo
from station_words import numeral, plural, words_of

#: Столько уходит на одну фразу: синтез и запись, с. Замер 2.01: 260 фраз за восемь минут.
PHRASE_S = 2.0
KINDS = (station_zoo.AHEAD, station_riddles.AHEAD, station_cry_game.AHEAD, station_jokes.AHEAD, station_tales.AHEAD,
         station_belief.AHEAD, station_cities.AHEAD)
_FILL = r"(?:(?:а|и|ну|что|так|ты|вы|мы|все|уже|там|же|ли|скажи|сам|у|тебя) )*"
_NET = r"(?:интернета|связи|сети)"
_WHAT = r"(?:игры|слова(?: игр)?|города|загадки|анекдоты|сказки)"
_ASKS = re.compile(
    rf"{_FILL}(?:готов\w{{0,2}}|собрал(?:ся|ась|ись))(?: (?:ли|ты|вы|мы|уже|все|сам))*"
    rf" (?:в (?:дорогу|путь|поездку)|к (?:дороге|поездке|выезду|отъезду|пути)|ехать|выезжать|без {_NET})(?: без {_NET})?"
    rf"|{_FILL}{_WHAT}(?: (?:ли|уже|все|у тебя))* (?:готовы|озвучены)(?: в дорогу)?"
    rf"|{_FILL}(?:готовы|озвучены)(?: (?:ли|уже|все|у тебя))* {_WHAT}"
    rf"|{_FILL}озвучил(?:а)?(?: (?:ли|ты|уже|все|{_WHAT}))*"
    rf"|{_FILL}(?:что|чего)(?: (?:ты|у тебя|мы))* (?:можешь|умеешь|есть|будет)(?: (?:делать|у тебя|в дороге|в дорогу))* без {_NET}"
    rf"|{_FILL}без {_NET} (?:что|чего)(?: (?:ты|у тебя))* (?:можешь|умеешь|есть|будет)(?: (?:делать|у тебя))*")


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def _listed(parts: list) -> str:
    return " и ".join(filter(None, (", ".join(parts[:-1]), parts[-1])))


def _minutes(left: int) -> str:
    """Сколько ещё озвучивать — круглым числом: точного никто не ждёт."""
    minutes = left * PHRASE_S / 60
    return "пару минут" if minutes < 3 else f"минут {numeral(5 * max(1, round(minutes / 5)))}"


def told(laid, lost: bool, tight: bool = False) -> str:
    """Ответ. ``laid`` — :meth:`station_offline.OfflinePhrases.laid`: что этого рода озвучено и что должно быть; ``lost`` —
    нет интернета, ``tight`` — места на флешке."""
    there = {kind: laid(kind) for kind in KINDS}
    left = sum(len(all_ - done) for done, all_ in there.values())
    full = {kind for kind, (done, all_) in there.items() if all_ and not all_ - done}
    jokes = len(there[station_jokes.AHEAD][0])
    done, all_ = there[station_tales.AHEAD]
    tales = len({line.rpartition("-")[0] for line in all_} - {line.rpartition("-")[0] for line in all_ - done})
    have = [*["игры"] * (station_zoo.AHEAD in full), *["города"] * (station_cities.AHEAD in full),
            *["«верю — не верю»"] * (station_belief.AHEAD in full),
            *[f"{numeral(station_riddles.STOCK)} {plural(station_riddles.STOCK, 'загадка', 'загадки', 'загадок')}"]
            * (station_riddles.AHEAD in full),
            *[f"{numeral(jokes)} {plural(jokes, 'анекдот', 'анекдота', 'анекдотов')}"] * bool(jokes),
            *[f"{numeral(tales, she=True)} {plural(tales, 'сказка', 'сказки', 'сказок')}"] * bool(tales)]
    if not left:
        return f"Готов! Без интернета у меня есть {_listed(have)}. Таймер, будильник и всё о машине — тоже."
    already = f" Уже есть {_listed(have)}." if have else ""
    if tight:
        return f"Не совсем: место на флешке кончилось, остальное записать некуда.{already}"
    if lost:
        return f"Не совсем: интернета нет, и озвучить остальное не могу.{already}"
    return f"Ещё не совсем: побудь на связи {_minutes(left)}, озвучу остальное.{already}"
