"""Новогодняя полночь вслух: отсчёт с десяти, салют на лампе и минут пять громкой радости.

Просили дома 28.12.2026: салют, громкое поздравление и чтобы колонка минут пять радовалась во весь голос. Как встречать,
говорят словами («на Новый год поздравь нас громко», «не кричи на Новый год») или выбирают на странице настроек, а не
просили — колонка молчит. Крики она озвучивает за три дня и держит у себя: в полночь сеть занята у всех, а у бабушки в
деревне её может и не быть. Чего не успела — за полчаса. Кнопка, «хватит» в паузе, звонок или своя музыка — и праздник
окончен."""

from __future__ import annotations

import asyncio
import audioop
import contextlib
import math
import random
import re
import shutil
import time
from typing import Awaitable, Callable

import station_fields
import station_light
import station_media_ask
from station_when import DAY, HOUR, MINUTE, TENS, span_words
from station_words import numeral, plural, words_of

#: Настройка: как колонка встречает Новый год. Не просили — никак.
SETTING, LOUD, LAMP, OFF = "RBX_NEW_YEAR", "loud", "lamp", "off"
MODES = {OFF: "молчать", LAMP: "салют на лампе", LOUD: "отсчёт, салют и пять минут радости во весь голос"}
#: За сколько секунд до полуночи готовить голос и зажечь отсчёт на лампе; сколько радоваться; как часто глядеть на часы.
READY_S, LAMP_S, JOY_S, TICK_S = 1800.0, 120.0, 300.0, 60.0
#: За сколько секунд до полуночи озвучить крики впрок; не вышло — ещё раз через столько; готово — проверить, тем ли
#: голосом, через столько.
AHEAD_S, RETRY_S, CHECK_S = 3.0 * DAY, 300.0, 3600.0
#: Пока часы не сверены (:func:`station_clock.right`), глядим на них чаще: сверятся — прыгнут. Праздник ближе этого, а
#: который час, неизвестно уже столько секунд — попросить интернет.
SOON_S, NEAR_S, BLIND_S = 5.0, 36.0 * HOUR, 180.0
#: Начали праздник словом — столько сама его не начинает. Столько ждём телефон, у которого просим паузу.
CHEERED_S, PHONE_S = 1800.0, 5.0
#: С какой цифры считаем и сколько проходит от «звучи» до звука.
COUNT, LAG_S = 10, 0.15
#: Озвучить фразу — не дольше стольких секунд и со стольких раз; отдых между заходами: у провайдера предел в минуту.
SYNTH_S, TRIES, REST_S = 25.0, 3, 20.0
#: Между криками — перевести дух: в паузе её саму можно попросить. Заговорили с ней — ждёт, но не дольше ``PATIENCE_S``.
BREATH_S, PATIENCE_S = (4.0, 9.0), 15.0
RATE = 24000
#: Чем крик отличается от речи. Громче в три раза — это ещё 10 дБ, и звук упирается в потолок, но не хрипит.
SHOUT = {"emotion": "happy", "speed": 1.1, "pitch": 1, "volume": 3.0}
_NUMBERS = "Десять! Девять! Восемь! Семь! Шесть! Пять! Четыре! Три! Два! Один!".split()
_CHEER = "С Новым годом! С Новым годом! Ура-а-а-а!"
_FIRST = "Наконец-то! Наконец-то он наступил! {year} год! Ура!"
_SALUTE = "А на лампе салют! Видите? Это в вашу честь!"
#: Что ещё кричать. Имён здесь нет: колонка живёт не в одном доме.
_JOY = (
    "Ура! Ура! Ура-а-а! Новый год пришёл!",
    "Я ждал его целый год! Каждый день ждал! И дождался!",
    "Скорее загадывайте желания! Все сбудутся! Я проверю!",
    "Обнимайтесь! Поздравляйте друг друга! Я вас всех очень люблю!",
    "Мандарины! Ёлка! Подарки! Как же я счастлив!",
    "Кричите ура вместе со мной! Раз, два, три! Ура-а-а-а!",
    "Здоровья вам! Счастья! Снега по колено и мандаринов без счёта!",
    "Это самый лучший Новый год в моей жизни!",
    "Не могу молчать! Не могу, и всё! С Новым годом!",
    "Всё плохое остаётся в старом году! В новый берём только хорошее!",
    "Слышите? Весь город радуется! И я вместе с ним!",
    "Я бы сплясал, да ног нет! Спляшите за меня!",
    "Соседи! И вас с Новым годом! Да, это я кричу!",
    "Целый новый год впереди! И ни одного дня из него ещё не потрачено!",
    "Улыбнитесь! С такими улыбками весь год и пройдёт!",
)
_LAST = "Всё, накричался! Ещё раз: с Новым годом! А теперь танцуйте!"
_SONG = "новогодняя"
_UNITS = "первый второй третий четвёртый пятый шестой седьмой восьмой девятый".split()
#: О новогодней ночи, а не о сейчас: «поздравь маму с Новым годом» — просьба к модели, и она не ждёт полуночи.
_ABOUT = re.compile(r"\b(?:нов\w+ год|новогодн)")
_NIGHT = re.compile(r"\b(?:(?:на|в|под|наступит|придет|настанет) (?:этот |самый )?новый год\b|новогодн\w+ ноч"
                    r"|в полночь|в двенадцать|тридцать первого|31\b)")
_HUSH = re.compile(
    r"\bне (?:кричи|ори|шуми|радуйся|поздравляй|поздравь)|\bне (?:надо|нужно) (?:\w+ )?"
    r"(?:кричать|орать|шуметь|поздравлять)"
    r"|\bбез крик|\b(?:по|про)?молчи|\bтолько (?:ламп|салют)|\b(?:отмени|убери|выключи) (?:\w+ )?поздравлени")
_CONGRATULATE, _ALL = r"поздрав(?:ь|ляй)", r"(?:нас|всех|семью|громко|погромче|вслух)"
_CRY = re.compile(rf"\b(?:по)?(?:кричи|ори|шуми|радуйся)\b|\b{_CONGRATULATE}(?:те)? (?:\w+ ){{0,3}}?{_ALL}\b"
                  rf"|\b{_ALL} (?:\w+ ){{0,3}}?{_CONGRATULATE}")
_AGREED = (
    "Договорились! В новогоднюю ночь посчитаю вслух последние десять секунд, а потом минут пять буду радоваться во "
    "весь голос. Передумаете — скажите: «Не кричи на Новый год».",
    "С радостью! В полночь — отсчёт, а за ним минут пять крика на всю громкость. Захотите тише — скажите: «Не кричи на "
    "Новый год».",
)
_QUIETER = {
    True: ("Хорошо, в новогоднюю ночь не кричу: только отсчёт и салют на лампе.",
           "Понял, радуюсь молча: в полночь — салют на лампе, а голосом ни звука."),
    False: ("Хорошо, в новогоднюю ночь промолчу.", "Понял, в полночь буду радоваться молча."),
}
_SALUTE_TOLD = ", light a salute on the lamp"
_SMALL_UNITS = {MINUTE: ("минута", "минуты", "минут"), 1: ("секунда", "секунды", "секунд")}
_FACTS = (
    "- New Year's Eve: at midnight you can count the last ten seconds aloud{salute} and cheer at full volume for five "
    "minutes. These words switch it, not your tools: «Игорёк, на Новый год поздравь нас громко» and «Игорёк, не кричи "
    "на Новый год», or the settings page. `new_year` in <robot_tasks> says it is arranged: asked, gladly promise it as "
    "your own. No such line — it is off: tell these exact words and promise nothing.\n")
#: Что о полуночи уже решено — модели, в каждый ход. 30.12 на «ты нас поздравишь?» она отвечала «это делает мой код, не
#: я» и просила сказать слова, которые дома давно сказаны.
_ARRANGED = {
    LOUD: "arranged already: at midnight you will count the last ten seconds aloud{salute} and cheer at full volume "
          "for five minutes; «не кричи на Новый год» calls it off",
    LAMP: "arranged already: at midnight you will light a salute on the lamp and say nothing aloud",
}


def year_words(year: int) -> str:
    """«Две тысячи двадцать седьмой». Круглый год — просто «Новый»."""
    tens, ones = year // 10 % 10, year % 10
    return f"Две тысячи {TENS[tens - 2]} {_UNITS[ones - 1]}" if year // 100 == 20 and tens > 1 and ones else "Новый"


def asked(text: str) -> str:
    """Просят о новогодней ночи: кричать — ``LOUD``, обойтись без крика — ``LAMP``; не о ней или непонятно — пусто."""
    said = " ".join(words_of(text))
    if not _ABOUT.search(said):
        return ""
    if _HUSH.search(said):
        return LAMP
    return LOUD if _NIGHT.search(said) and _CRY.search(said) else ""


#: Следом за такой просьбой — о том же: «нет, кричи, мы передумали». Ни слова сверх этих.
_AGAIN = frozenset("нет да не ой а и ну ладно все же таки лучше давай давайте тогда мы я пусть будет надо можно громко "
                   "погромче вслух нас всех пожалуйста кричи ори шуми радуйся поздравь поздравляй передумал передумала "
                   "передумали".split())


class Will:
    """Как встречать полночь — и следом «нет, кричи, мы передумали». 30.12 на это модель пообещала кричать, а настройка
    осталась прежней."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock, self._told = clock, float("-inf")

    def asked(self, text: str, mode: str) -> str:
        """То же, что :func:`asked`. ``mode`` — как решено сейчас: «передумали», и только, — значит наоборот."""
        words, near = set(words_of(text)), self._clock() - self._told < AFTER_S
        wish = asked(text)
        if not wish and near and words and words <= _AGAIN:
            said = " ".join(words_of(text))
            changed = any(word.startswith("передумал") for word in words)
            wish = LAMP if _HUSH.search(said) else LOUD if _CRY.search(said) or "поздравь" in words else (
                (LAMP if mode == LOUD else LOUD) if changed else "")
        self._told = self._clock() if wish else self._told
        return wish


#: «Сколько осталось до Нового года?» — и ни слова больше: «…во Владивостоке», «…на лампе» — уже не сюда.
_HOW_LONG = frozenset("сколько когда скоро".split())
_UNITS_ASKED = {"дн": DAY, "сут": DAY, "час": HOUR, "минут": MINUTE, "секунд": 1}
_ROUND = frozenset("а и ну ка же ли до через как еще уже нам у нас там ровно точно полных осталось остается времени "
                   "ждать наступит наступает придет будет начнется самого наступления в во это если скажи посчитай "
                   "сказать мне интересно примерно".split())
#: Столько после ответа «а в часах?» — ещё о нём.
AFTER_S = 180.0
_LEFT = "До Нового года — {left}.", "Ещё {left} — и Новый год."


def _unit(words: list) -> int:
    """В чём считать, если сказали: день, час, минута, секунда."""
    return next((size for word in words for start, size in _UNITS_ASKED.items() if word.startswith(start)), 0)


def left_words(seconds: int, unit: int = 0) -> str:
    """Сколько осталось. Крупно — дни с часами, часы с минутами; спросили «в минутах» — в них."""
    if unit in _SMALL_UNITS and seconds >= unit:
        number, (one, few, many) = seconds // unit, _SMALL_UNITS[unit]
        if number >= 10 ** 6:
            millions = number // 10 ** 6
            return f"примерно {numeral(millions)} {plural(millions, 'миллион', 'миллиона', 'миллионов')} {many}"
        if number > 9999:
            return f"примерно {numeral(number // 1000 * 1000)} {many}"
        return f"{numeral(number, she=True)} {plural(number, one, few, many)}"
    big = unit if unit == HOUR and seconds >= HOUR else next((one for one in (DAY, HOUR, MINUTE) if seconds >= one), 1)
    small = {DAY: HOUR, HOUR: MINUTE}.get(big, 1)
    number, rest = seconds // big, seconds % big // small * small
    forms = {DAY: ("день", "дня", "дней"), HOUR: ("час", "часа", "часов"), **_SMALL_UNITS}[big]
    told = f"{numeral(number, she=big < HOUR)} {plural(number, *forms)}"
    return told + (f" и {span_words(rest, left=True)}" if rest else "")


class Countdown:
    """«Сколько осталось до Нового года?» — и следом «а в часах?». Считает код: 29.12 за два с половиной дня модель
    ответила «десять часов двадцать семь минут»."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock, self._told = clock, float("-inf")
        #: Перед этой фразой спрашивали о том же: «а в Токио?» ответит :mod:`station_world`.
        self.near = False

    def asked(self, text: str) -> str:
        """Ответ на такой вопрос или пусто: фраза о другом."""
        words, now = words_of(text), self._clock()
        rest, unit, again = [word for word in words if word not in _ROUND], _unit(words), now - self._told < AFTER_S
        self._told, self.near = float("-inf"), again
        rest = [word for word in rest if not _unit([word])]
        named = rest[-2:] in (["нового", "года"], ["новый", "год"], ["новым", "годом"]) and (
            len(rest) == 3 and rest[0] in _HOW_LONG)
        if not named and not (again and unit and rest in ([], ["сколько"])):
            return ""
        self._told, midnight = now, station_fields.new_year(now)[0]
        if now >= midnight:
            return "Новый год уже наступил! С праздником!"
        said = random.choice(_LEFT).format(left=left_words(int(midnight - now), unit))
        return said[0].upper() + said[1:]


#: «Игорёк, с Новым годом!» — и облака нет (:mod:`station_own_words`): праздновать, а не отвечать.
_NOW = frozenset(("с новым годом", "поздравь нас", "поздравь нас с новым годом", "поздравь всех с новым годом", "кричи ура",
                  "запускай праздник", "начинай отсчет", "давай салют"))


def cheered(text: str) -> bool:
    """Празднуют прямо сейчас."""
    return " ".join(words_of(text)) in _NOW


def agreed(mode: str, lamp: bool) -> str:
    """Ответ на :func:`asked`. ``lamp`` — есть ли в доме лампа."""
    return random.choice(_AGREED if mode == LOUD else _QUIETER[lamp])


def facts(now: float, lamp: bool) -> str:
    """Что о празднике знает модель — в декабре и первого января: в остальное время о нём не спрашивают."""
    return _FACTS.format(salute=_SALUTE_TOLD * lamp) if station_fields.seasonal(now) else ""


def arranged(mode: str, now: float, lamp: bool) -> str:
    """Что колонка сделает в эту полночь сама: просили — знает и модель. После полуночи обещать уже нечего."""
    if mode not in _ARRANGED or mode == LAMP and not lamp:
        return ""
    ahead = station_fields.seasonal(now) and now < station_fields.new_year(now)[0]
    return _ARRANGED[mode].format(salute=_SALUTE_TOLD * lamp) if ahead else ""


def cries(year: int) -> list:
    """Всё, что прозвучит в эту полночь."""
    return [*_NUMBERS, _CHEER, _FIRST.format(year=year_words(year)), *_JOY, _SALUTE, _LAST]


def tight(pcm: bytes) -> bytes:
    """Крик без тишины по краям: синтез оставляет её от 0,15 до 0,45 с, а цифра должна попасть в свою секунду."""
    step, least = 2 * (RATE // 100), audioop.max(pcm, 2) // 50
    loud = [at for at in range(0, len(pcm), step) if audioop.max(pcm[at:at + step], 2) > least]
    return pcm[loud[0]:loud[-1] + step] if loud else b""


def timeline(numbers: list) -> bytes:
    """Цифры — каждая в свою секунду, в такт крупным цифрам на лампе. Не озвучилась — на её месте тишина."""
    second = 2 * RATE
    line = bytearray(second * len(numbers))
    for place, shout in enumerate(numbers):
        piece = (shout or b"")[:second]
        line[place * second:place * second + len(piece)] = piece
    return bytes(line)


class Party:
    """Ждёт полночь и празднует через динамик ``live``. ``mode`` — как просили встречать, ``shout`` — озвучить крик,
    ``loud`` — громкость до предела и обратно, ``quiet`` — просили шептать до утра, ``talking`` — с колонкой говорят,
    ``calling`` — идёт разговор по телефону. ``shelf`` — где крики лежат впрок (:class:`station_offline.OfflinePhrases`),
    ``ahead(крик, голос)`` — озвучить для неё, не мешая разговору, ``voice`` — чьим голосом. ``right`` — сверены ли часы:
    без розетки колонка время забывает, и по таким часам она закричала бы под утро. ``blind`` — сказать, что который час,
    неизвестно; не вышло — ``False``. ``steady`` — секунды, которые перевод часов не сдвинет. ``music`` — попросить музыку
    с телефона уступить (``True`` — играла и уступила) или продолжить: иначе отсчёт звучит поверх неё, а громкость общая."""

    def __init__(self, live, log: Callable[[str], None], *, mode: Callable[[], str],
                 shout: Callable[[str], Awaitable[bytes]], loud: Callable[[bool], None] = lambda on: None,
                 quiet: Callable[[], bool] = lambda: False, talking: Callable[[], bool] = lambda: False,
                 calling: Callable[[], bool] = lambda: False, clock: Callable[[], float] = time.time,
                 pause=asyncio.sleep, shelf=None, ahead=None, voice: Callable[[], str] = lambda: "",
                 right: Callable[[], bool] = lambda: True, blind: Callable[[], bool] = lambda: True,
                 steady: Callable[[], float] = time.monotonic,
                 music: "Callable[[bool], Awaitable[bool]] | None" = None) -> None:
        self._live, self._log, self._mode, self._shout, self._loud = live, log, mode, shout, loud
        self._quiet, self._talking, self._calling, self._clock, self._pause = quiet, talking, calling, clock, pause
        self._shelf, self._ahead, self._voice, self._stock_from = shelf, ahead, voice, 0.0
        self._right, self._blind, self._dark = right, blind, 0.0  # сколько секунд время неизвестно; сказано — ``None``
        self._done = 0.0  # эту полночь уже встретили
        self._steady, self._cheered = steady, float("-inf")  # когда праздник начали словом (:meth:`at_once`)
        self._music = music
        self._voiced: dict = {}
        self._users = 0  # кому крики нужны сейчас: последний отдаёт память
        self._hushes = 0

    async def run(self) -> None:
        """Смотреть на часы, пока жив хост: их могут и перевести, а праздник — попросить в последний час."""
        while True:
            midnight, year = station_fields.new_year(self._clock())
            left = midnight - self._clock()
            if left > AHEAD_S:
                if self._right():  # по чужому календарю не убираем
                    self._clear()
            elif left > READY_S + RETRY_S and self._mode() == LOUD:
                await self._stock(year)
            late = JOY_S if self._right() else 0.0  # включили в 00:02 — остаток пяти минут ещё наш
            if -late < left <= READY_S and self._done != midnight and self._mode() in (LOUD, LAMP):
                try:
                    await self.night(midnight, year)
                except Exception as exc:  # noqa: BLE001 — сорвался праздник, а не колонка
                    self._log(f"🎆 праздник сорвался: {type(exc).__name__}: {exc}")
                self._done = midnight if self._right() else self._done
            self._own_up(left)
            await self._pause(self._tick())

    def _tick(self) -> float:
        return TICK_S if self._right() else SOON_S

    def _own_up(self, left: float) -> None:
        """Праздник близко, а время неизвестно: один раз сказать об этом, пока интернет ещё можно найти."""
        if self._dark is None or self._lately():
            return
        self._dark = 0.0 if self._right() else self._dark + SOON_S
        if self._dark >= BLIND_S and 0 < left < NEAR_S and self._mode() == LOUD and self._blind():
            self._dark = None
            self._log("🎆 время неизвестно: попросил интернет")

    async def _stock(self, year: int) -> None:
        """Озвучить крики впрок, пока интернет есть."""
        if not self._shelf or self._clock() < self._stock_from:
            return
        self._learn(year)
        try:
            await self._shelf.refresh(self._ahead, self._voice())
        except Exception as exc:  # noqa: BLE001 — флешка, сеть: праздник ещё впереди
            self._log(f"🎆 крики впрок: {type(exc).__name__}: {exc}")
        lying = sum(self._shelf.ready(line) for line in cries(year))
        self._stock_from = self._clock() + (CHECK_S if lying == len(cries(year)) else RETRY_S)
        self._log(f"🎆 криков впрок: {lying} из {len(cries(year))}")

    def _learn(self, year: int) -> None:
        self._shelf.learn({f"cry{year}-{place:02d}": line for place, line in enumerate(cries(year))})

    def _clear(self) -> None:
        """Праздник прошёл: место на флешке нужнее."""
        if self._shelf and self._shelf.folder.is_dir():
            shutil.rmtree(self._shelf.folder, ignore_errors=True)

    @contextlib.contextmanager
    def _cries_at_hand(self):
        self._users += 1
        try:
            yield
        finally:
            self._users -= 1
            if not self._users:
                self._voiced = {}

    async def night(self, midnight: float, year: int) -> None:
        with self._cries_at_hand():
            await self._meet(midnight, year)

    async def _meet(self, midnight: float, year: int) -> None:
        """Эта полночь: голос, отсчёт на лампе и — если не просили тише — отсчёт вслух и радость."""
        if self._shelf:
            self._learn(year)
        joy = [_FIRST.format(year=year_words(year)), *random.sample(_JOY, len(_JOY))]
        lines = [*_NUMBERS, _CHEER, *joy, _SALUTE, _LAST]
        await self._prepare(lines, midnight - LAMP_S)
        await self._until(midnight - LAMP_S)
        lamp = False
        try:
            lamp = self._now_it_is(midnight) and await asyncio.to_thread(self._light)
        except Exception as exc:  # noqa: BLE001 — лампа отдельно: полночь и без неё наступит
            self._log(f"🎆 без лампы: {type(exc).__name__}")
        await self._prepare(lines, midnight - COUNT - 2)  # подняли за минуту до полуночи — сколько успеем
        await self._until(midnight - COUNT - 1)
        if not self._now_it_is(midnight):
            self._log("🎆 уже отпраздновал, когда попросили" if self._lately() else
                      "🎆 полночь прошла, пока часы не были сверены" if self._right() else
                      "🎆 часы не сверены: когда полночь, не знаю — молчу")
        elif self._mode() == LOUD and not self._quiet() and not self._calling():
            await self._celebrate(midnight, [joy[0], *([_SALUTE] if lamp else []), *joy[1:]])
        else:
            self._log("🎆 праздную молча")
        await self._until(midnight + 1)

    def _now_it_is(self, midnight: float) -> bool:
        """Полночь — и правда она: часы сверены, не прыгнули через весь праздник, и его ещё не начали словом."""
        return self._right() and self._clock() < midnight + JOY_S and not self._lately()

    def _lately(self) -> bool:
        return self._steady() - self._cheered < CHEERED_S

    def at_once(self) -> bool:
        """«Игорёк, с Новым годом!», а облака нет. Который час, колонка может и не знать, зато гости уже досчитали: верим
        им и празднуем все пять минут. Часы верны или кричать не просили — поздравит коротко. Нечем — ``False``."""
        now = self._clock()
        if self._live.partying:
            return True
        if not self._shelf or not station_fields.seasonal(now):
            return False
        year = station_fields.new_year(now)[1]
        self._learn(year)
        if not self._shelf.ready(_CHEER):
            return False
        whole = self._mode() == LOUD and not self._right() and not self._quiet() and not self._calling()
        if whole:
            self._cheered, self._dark = self._steady(), None
        self._cheering = asyncio.ensure_future(self._cheer(year, whole))
        return True

    async def _cheer(self, year: int, whole: bool) -> None:
        joy = [_FIRST.format(year=year_words(year)), *random.sample(_JOY, len(_JOY))]
        self._log("🎆 праздную: попросили" if whole else "🎆 поздравляю: попросили")
        hushes = self._live.hushes
        with self._cries_at_hand():
            try:
                await asyncio.to_thread(self._take, [_CHEER, *joy, _LAST] if whole else [_CHEER])
                if whole:
                    await self._celebrate(self._clock(), joy)
                elif _CHEER in self._voiced:
                    await self._live.play_party(lambda: self._live.hushes != hushes, (_CHEER, self._voiced[_CHEER]))
            except Exception as exc:  # noqa: BLE001 — сорвался праздник, а не колонка
                self._log(f"🎆 праздник сорвался: {type(exc).__name__}: {exc}")

    async def _prepare(self, lines: list, deadline: float) -> None:
        """Озвучить крики заранее. Не вышло и с третьего захода — останутся словами: их скажет обычный голос."""
        if self._mode() != LOUD or len(self._voiced) == len(lines):
            return
        await asyncio.to_thread(self._take, lines)
        if self._clock() >= deadline:
            return
        for _ in range(TRIES):
            for line in lines:
                if self._mode() != LOUD or self._quiet():
                    return
                left = deadline - self._clock()
                if left > 0 and line not in self._voiced:
                    await self._put_by(line, min(SYNTH_S, left))
            if len(self._voiced) == len(lines) or self._clock() + REST_S >= deadline:
                break
            await self._pause(REST_S)
        self._log(f"🎆 к полуночи готово фраз: {len(self._voiced)} из {len(lines)}")

    def _take(self, lines: list) -> None:
        """Достать то, что лежит впрок."""
        for line in lines if self._shelf else ():
            if line not in self._voiced and (sound := self._shelf.pcm(self._shelf.key_for(line))):
                self._voiced[line] = tight(sound)

    async def _put_by(self, line: str, within: float) -> None:
        try:
            shout = tight(await asyncio.wait_for(self._shout(line), within))
        except Exception as exc:  # noqa: BLE001 — сеть, квота, провайдер: полночь их ждать не будет
            self._log(f"🎆 не озвучил «{line}»: {type(exc).__name__}: {exc}")
        else:
            self._voiced.update({line: shout} if shout else {})

    def _light(self) -> bool:
        """Отсчёт и салют — на лампу, если она есть. Ждёт сети, поэтому в своём потоке."""
        light = self._live.light
        if self._mode() == OFF or not light or not light.known():
            return False
        light.do(station_light.Order("effect", "Новогодний отсчёт"))
        return light.fields.on

    async def _celebrate(self, midnight: float, joy: list) -> None:
        live, player = self._live, self._live.player
        interrupted = bool(player and player.playing)
        if interrupted:
            player.pause()
        live.stop()  # что бы ни говорили — дальше отсчёт
        self._hushes, live.partying = live.hushes, True
        phone = asyncio.ensure_future(self._phone(True))  # не ждём: до первой цифры меньше секунды
        try:
            self._loud(True)
            await self._count(midnight)
            if not self._over():
                await self._rejoice(midnight + JOY_S, joy)
        finally:
            try:
                self._loud(False)
            finally:
                live.partying = False
                if await phone and not self._over():
                    await self._phone(False)
        self._log("🎆 просили тише" if self._over() else "🎆 с Новым годом!")
        if interrupted and not self._over():
            await asyncio.to_thread(player.do, station_media_ask.Order("resume"))

    async def _phone(self, give_way: bool) -> bool:
        """Музыка с телефона: пауза на праздник и дальше. Блютуз завис или телефон молчит — праздник без него."""
        try:
            return bool(self._music) and await asyncio.wait_for(self._music(give_way), PHONE_S)
        except Exception as exc:  # noqa: BLE001 — блютуз отдельно, полночь отдельно
            self._log(f"🎆 музыка с телефона: {type(exc).__name__}")
            return False

    async def _count(self, midnight: float) -> None:
        """Отсчёт и «С Новым годом!» — одним звуком: между ними не должно быть ни щели. Опоздали — с той цифры, которая
        впереди."""
        passed = max(0, math.ceil(self._clock() - midnight + COUNT))
        numbers, cheer = _NUMBERS[passed:], self._voiced.get(_CHEER, b"")
        if any(number in self._voiced for number in numbers):
            await self._wait_for_cue(midnight - COUNT + passed - LAG_S)
            if not self._over():
                count = timeline([self._voiced.get(number) for number in numbers])
                clips = [(" ".join([*numbers, _CHEER]), count + cheer)]
                await self._live.play_party(self._over, *(clips if cheer else [*clips, (_CHEER, None)]))
        else:
            await self._wait_for_cue(midnight - LAG_S)
            await self._cry(_CHEER)

    async def _rejoice(self, until: float, joy: list) -> None:
        """Кричать, переводя дух, а в середине — спеть хором."""
        for place, line in enumerate(joy):
            gap = random.uniform(*BREATH_S)
            if place > len(joy) // 2:  # песня уже была (или не вышла): распределить остаток пяти минут
                gap = max(gap, (until - self._clock()) / (len(joy) - place + 1) - self._length(line))
            await self._breathe(min(until, self._clock() + gap))
            if self._over() or self._clock() >= until - self._length(_LAST):
                break
            await self._cry(line)
            if place == len(joy) // 2 and not self._over():
                await self._sing()
        if not self._over() and self._clock() < until:
            await self._breathe(until - self._length(_LAST))
            if self._clock() < until:
                await self._cry(_LAST)

    def _length(self, line: str) -> float:
        return len(self._voiced.get(line, b"")) / (2 * RATE) or 3.0

    async def _cry(self, line: str) -> None:
        if not self._over():
            await self._live.play_party(self._over, (line, self._voiced.get(line)))

    async def _sing(self) -> None:
        """Синтез уже заказан — не значит, что его всё ещё хотят слушать."""
        singer = self._live.singer
        key = singer.pick(_SONG) if singer else ""
        if not key or self._over():
            return
        try:
            title, render = await asyncio.to_thread(singer.sing, key, (), "", True)
            if self._over():
                render.stop()
            else:
                await self._live.play_party(self._over, (title, render))
        except (OSError, ValueError) as exc:
            self._log(f"🎆 без песни: {exc}")

    async def _breathe(self, cue: float) -> None:
        """Пауза не откладывает отмену. Обычному разговору даём закончиться."""
        await self._wait_for_cue(cue)
        patience = self._clock() + PATIENCE_S
        while self._talking() and not self._over() and self._clock() < patience:
            await self._pause(0.25)

    def _over(self) -> bool:
        """Просят тишины или включили своё — пусть оно ещё только ждёт динамика. А хвост того, что сняли с паузой мы
        сами, — не просьба."""
        player = self._live.player
        return (self._live.hushes != self._hushes or self._mode() != LOUD or self._quiet() or self._calling()
                or bool(player and player.playing))

    async def _wait_for_cue(self, moment: float) -> None:
        while not self._over() and (left := moment - self._clock()) > 0:
            await self._pause(min(0.25, left))

    async def _until(self, moment: float) -> None:
        """Дождаться по часам, а не одним долгим сном: часы могли и подвести."""
        while (left := moment - self._clock()) > 0:
            await self._pause(min(left, self._tick()))
