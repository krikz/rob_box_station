"""Что колонка говорит о машине: готовые фразы — и какая из них сейчас правда.

Фразы короткие и из закрытого списка: колонка озвучивает их заранее своим голосом (:mod:`station_offline`), и в дороге
без интернета они звучат так же. Поэтому числа округлены: температура — до пяти градусов, расход — до половины литра.
Точнее водителю и не нужно.

Ответ — список строк; строка — варианты от лучшего к запасному. Без интернета звучит первый озвученный."""

from __future__ import annotations

import zlib
from pathlib import Path
from typing import NamedTuple, Optional

from station_elm import CATALYST, CYLINDERS, MISSES
from station_rattle import SAYS as RATTLE_SAYS
from station_trace import SAYS
from station_trip import RUNS_RPM
from station_words import numeral, plural, spelled

_NTH = {name: words.split() for name, words in {
    "кто": "первая вторая третья четвёртая пятая шестая седьмая восьмая девятая десятая одиннадцатая двенадцатая",
    "чей": "первого второго третьего четвёртого пятого шестого седьмого восьмого девятого десятого одиннадцатого "
           "двенадцатого",
    "в": "первом втором третьем четвёртом пятом шестом седьмом восьмом девятом десятом одиннадцатом двенадцатом",
}.items()}
#: Насколько срочно, от худшего.
STOP, SOON, LATER = URGENT = ("стоп", "скоро", "можно")
_ADVICE = {STOP: "С этим дальше не едут: остановись и заглуши двигатель.",
           SOON: "Ехать можно, но без спешки, а на днях загляни в сервис.",
           LATER: "Ехать можно, это не срочно."}
#: Чья это часть машины — по первым знакам кода. Первое совпадение.
_AREAS = (("P03", "Дело в зажигании."), ("P04", "Дело в выхлопе."), ("P05", "Дело в электрике или холостом ходе."),
          ("P06", "Дело в электронике двигателя."), ("P07", "Дело в коробке передач."),
          ("P08", "Дело в коробке передач."), ("P09", "Дело в коробке передач."),
          ("P0A", "Дело в гибридной установке."),
          ("P0", "Дело в подаче топлива или воздуха."), ("P23", "Дело в зажигании."), ("P24", "Дело в выхлопе."),
          ("P27", "Дело в коробке передач."), ("P2", "Дело в подаче топлива или воздуха."),
          ("P", "Это код самого изготовителя."), ("C", "Дело в тормозах, подвеске или руле."),
          ("B", "Дело в кузове или салоне."), ("U", "Дело в связи между блоками машины."))

#: Как дела у двигателя: теплее стольких градусов — такая фраза.
_ENGINE = ((122, "Двигатель перегрелся! Остановись, заглуши его и дай остыть."),
           (115, "Двигатель горячее обычного. Следи за стрелкой и не газуй."),
           (75, "Двигатель прогрет."), (40, "Двигатель ещё греется."), (-60, "Двигатель холодный."))
#: Сколько в баке: больше стольких процентов — такая фраза.
_TANK = ((94, "Бак полный."), (81, "Бак почти полный."), (68, "В баке три четверти."), (57, "В баке больше половины."),
         (44, "В баке половина."), (32, "В баке чуть больше трети."), (20, "В баке четверть."),
         (12, "В баке меньше четверти, скоро на заправку."), (6, "Топлива мало, пора на заправку."),
         (-1, "Топливо на исходе! Заправляйся на ближайшей."))
#: Аккумулятор, пока двигатель работает и пока стоит: напряжение выше — такая фраза.
_CHARGING = ((15.8, "Напряжение слишком высокое: генератор перезаряжает аккумулятор."),
             (13.0, "Аккумулятор заряжается."),
             (11.9, "Сейчас генератор аккумулятор не заряжает: у новых машин так бывает. Спроси ещё раз минут через "
                    "десять."),
             (0, "Аккумулятор не заряжается, похоже, подвёл генератор или ремень. Далеко так не уедем."))
_RESTING = ((12.3, "Аккумулятор заряжен."),
            (11.9, "Аккумулятор подсел: прокатись подольше или поставь его на зарядку."),
            (0, "Аккумулятор почти сел: может не завестись."))
HABITS = {
    "idle": "Много стоим с заведённым двигателем: на стоянке глуши его.",
    "fast": "Едем быстро: после ста десяти расход растёт быстрее всего. Сбавь — и на сотню уйдёт на литр меньше.",
    "revs": "Часто крутишь двигатель выше трёх тысяч: переключайся раньше.",
    "jerks": "Много резких разгонов: дави на газ мягче.",
    "brakes": "Часто тормозишь резко: держи дистанцию и подкатывайся накатом.",
    "cold": "Двигатель почти всю дорогу холодный, а холодный ест больше.",
    "": "Расход небольшой, менять ничего не надо.",
}
_USUAL = {"more": "Это больше обычного. Проверь давление в шинах и груз на крыше.",
          "less": "Это меньше обычного.", "same": "Это как обычно."}
#: Что видно по датчикам, хотя лампа молчит (:class:`station_doctor.Doctor`): что это и что с этим делать.
SIGNS = {
    "worn": ("Датчик за катализатором повторяет передний: похоже, отработал сам катализатор.",),
    "copes": ("Сейчас катализатор справляется: может быть, дело в датчике за ним.",),
    "lean": ("По датчикам двигателю не хватает топлива, и он доливает его сам.",
             "Пусть в сервисе проверят подсос воздуха и давление топлива."),
    "leak": ("По датчикам на холостых двигатель подсасывает лишний воздух.",
             "Пусть в сервисе проверят патрубки и прокладку впуска."),
    "rich": ("По датчикам топлива слишком много, и двигатель убавляет его сам.",
             "Пусть в сервисе проверят форсунки и воздушный фильтр."),
    "thermostat": ("В дороге двигатель не прогревается как надо: похоже, термостат не закрывается.",
                   "Ехать можно, но расход выше, а печка слабее."),
    "idle_high": ("Холостые обороты выше обычного.", "Пусть в сервисе проверят дроссельную заслонку."),
    "idle_rough": ("На холостых обороты плавают.", "Пусть в сервисе проверят свечи и дроссельную заслонку."),
    "slips": ("Под полным газом обороты убегают от скорости: похоже, пробуксовывает сцепление.",
              "Пусть в сервисе проверят сцепление."),
}
#: Что двигатель проверяет в себе сам (:class:`station_elm.Proof`): номера с какого по какой — и что это. Пропуски
#: зажигания — отдельно: у них не порог, а счёт.
_PROOFS = ((0x01, 0x10, "датчики кислорода"), (0x21, 0x24, "катализатор"), (0x31, 0x34, "возврат выхлопа"),
           (0x35, 0x38, "фазы распредвалов"), (0x39, 0x3D, "улавливание паров бензина"),
           (0x41, 0x50, "подогрев датчиков кислорода"), (0x61, 0x64, "подогрев катализатора"),
           (0x71, 0x74, "подача воздуха в выхлоп"), (0x81, 0x84, "подача топлива"), (0x85, 0x86, "наддув"),
           (0x90, 0x99, "очистка от окислов азота"), (0xB0, 0xB1, "сажевый фильтр"))
CAT_FINE, CAT_BAD, CAT_WAITS = ("Катализатор проверку прошёл.", "Катализатор проверку не прошёл.",
                                "Катализатор машина ещё не проверяла.")
#: Пропусков за поездку меньше этого — дело обычное: так считают диагносты, на живых машинах ещё не выверено.
FEW = 100
NO_MISS, FEW_MISS = "Пропусков зажигания машина не насчитала.", "Пропуски зажигания единичные, это не страшно."
SENSORS_FINE, REST_FINE = "По датчикам всё в порядке: смесь, прогрев, холостой ход.", "По датчикам остальное в порядке."
SENSORS_LATER = "Чтобы судить по датчикам, мне нужно минут пять дороги с прогретым двигателем."
#: Полная проверка: пока спрашивает машину, — и чем кончить. Подробности — листом (:mod:`station_car_sheet`).
INSPECTING = "Проверяю всё, что машина о себе знает. Это секунд двадцать."
SHEET, NO_SHEET = "Подробности — картинками в Телеграме.", "Подключи ко мне Телеграм — буду присылать туда и лист проверки."
WIPED = "Но память ошибок недавно чистили или снимали аккумулятор: машина ещё не успела проверить себя заново."
LASTS = "Ошибки стёрли, и лампа погасла, но причину машина ещё помнит."
WORSENED, BETTER = "С прошлой проверки кое-что стало хуже.", "С прошлой проверки стало лучше."
#: Чего машина ещё не проверила (:meth:`station_elm.Elm.unfinished`).
WAITS = {"misfire": "пропуски зажигания", "fuel": "подача топлива", "parts": "датчики и проводка",
         "catalyst": "катализатор", "cat_heat": "подогрев катализатора", "vapour": "улавливание паров бензина",
         "second_air": "подача воздуха в выхлоп", "filter": "фильтр выхлопа", "oxygen": "датчики кислорода",
         "oxygen_heat": "подогрев датчиков кислорода", "egr": "возврат выхлопа", "nox": "очистка от окислов азота",
         "boost": "наддув", "soot": "сажевый фильтр"}
#: Кто отвечает: обычные адреса блоков в CAN, короткие и длинные, и на старых линиях.
BLOCKS = {"7E8": "двигатель", "7E9": "коробка передач", "18DAF110": "двигатель", "18DAF118": "коробка передач",
          "10": "двигатель", "18": "коробка передач"}
#: Подсказывает передачи по просьбе (:class:`station_gears.Coach`): о чём скажет — и что ответит на просьбу, смотря
#: какая коробка (:attr:`station_gears.Gears.kind`).
HINTS = {"up": "Пора повыше.", "down": "Пониже, двигателю тяжело.",
         "cold": "Двигатель ещё холодный, крути потише.",
         "roll": "На спуске оставь передачу: на нейтрали греются тормоза."}
COACH = {"hand": "Хорошо, подсказываю. Надоест — скажи «хватит подсказывать».",
         "": "Хорошо. Присмотрюсь к коробке пару минут и начну подсказывать.",
         "self": "Похоже, эта коробка переключает передачи сама: подсказывать тут нечего."}
HUSH = "Больше не подсказываю."
#: О чём скажет сама (:class:`station_trip.Guard`).
ALARMS = {"over": _ENGINE[0][1], "hot": _ENGINE[1][1], "weak": _CHARGING[-1][1], "strong": _CHARGING[0][1],
          "empty": _TANK[-1][1], "low": _TANK[-2][1],
          **{f"rest{hours}": f"Едем уже {spelled(hours)} {plural(hours, 'час', 'часа', 'часов')} без остановки. Пора "
                             "размяться." for hours in range(2, 9)}}
TROUBLE = {
    "absent": "Машину не слышу. Проверь, что адаптер в разъёме, а я недалеко от него.",
    "busy": "Адаптер меня не пускает. Если к нему подключён телефон, закрой там программу: он говорит только с одним.",
    "adapter": "Адаптер замолчал. Вынь его из разъёма, вставь обратно и спроси ещё раз.",
    "asleep": "Адаптер вижу, а машина не отвечает: включи зажигание.",
    "radio": "Блютуз не послушался. Попробуй ещё раз.",
}
HELLO, KNOWN, FREE, FORGOT = ("Машина на связи.", "Познакомились, машину запомнил.", "Отключился, адаптер свободен.",
                              "Адаптер забыл. Понадобится — скажи «подключись к машине».")
CLEAN, OLD_ERROR, NEW_ERROR = "Ошибок нет.", "Прежняя ошибка на месте.", "Машина нашла новую ошибку."
_COUNTS = {1: "Есть ошибка.", 2: "Ошибок две.", 3: "Ошибок три.", 4: "Ошибок четыре.", 5: "Ошибок пять."}
_MANY, MAYBE = "Ошибок много.", "Ошибок в памяти нет, но машина что-то заметила и проверяет."
READ_ONLY = "Ошибки я только читаю. Починят причину — и «чек» погаснет сам."
NOT_TOLD = {
    "engine": "Температуру двигателя эта машина не говорит.", "fuel": "Сколько топлива в баке, эта машина не говорит.",
    "battery": "Напряжение эта машина не говорит.", "rpm": "Обороты эта машина не говорит.",
    "speed": "Скорость эта машина не говорит.", "oil": "Температуру масла эта машина не говорит.",
    "outside": "Температуру за бортом эта машина не говорит.",
    "mileage": "Пробег эта машина не говорит, он на приборке.",
    "catalyst": "Ошибок о катализаторе нет, а больше эта машина о нём не говорит.",
    "misfire": "Ошибок о пропусках зажигания нет, а сама их эта машина не считает.",
    "burn": "Расход эта машина не считает. Скажи объём двигателя, например «двигатель один и шесть», и посчитаю я.",
    "diesel": "У дизеля расход не посчитать: машина его не говорит.",
}
DIPSTICK, EARLY = "Уровень масла машина не меряет: проверь щупом.", "Пока рано судить: едем недавно."
#: Давления масла в разъёме нет ни у кого: о нём знает только лампа на панели, и она самая срочная из всех.
OIL_LAMP = ("Горит красная маслёнка — остановись и заглуши двигатель. Мигает в поворотах — мало масла: проверь щупом "
            "и долей.")
NOTED, ONLINE_ONLY = "Запомнил, теперь посчитаю расход.", "Это скажу, когда появится интернет."
STANDING, ENGINE_OFF = "Стоим.", "Двигатель не работает."
#: «Около семидесяти километров в час», «около двух тысяч оборотов»: точное число заранее не озвучишь.
_TENS = "десяти двадцати тридцати сорока пятидесяти шестидесяти семидесяти восьмидесяти девяноста".split()
_SPEEDS = {10 * place: f"Около {words} километров в час."
           for place, words in enumerate([*_TENS, "ста", *(f"ста {ten}" for ten in _TENS[:8])], 1)}
_TURNS = {turns: f"Около {words} оборотов." for turns, words in {
    750: "семисот пятидесяти", 1000: "тысячи", 1500: "полутора тысяч", 2000: "двух тысяч",
    2500: "двух с половиной тысяч", 3000: "трёх тысяч", 3500: "трёх с половиной тысяч", 4000: "четырёх тысяч",
    4500: "четырёх с половиной тысяч", 5000: "пяти тысяч", 5500: "пяти с половиной тысяч", 6000: "шести тысяч"}.items()}
#: О каком расходе речь: за ним — :func:`litres`.
MEAN, LATELY, USUALLY = "Средний расход за поездку.", "Расход за последнюю минуту.", "В прошлых поездках было так."
#: Коды, что встречаются чаще прочих: их фразы озвучиваем заранее. Попался другой — как только встретится.
COMMON = ("P0011 P0016 P0087 P0101 P0102 P0106 P0113 P0118 P0121 P0128 P0130 P0133 P0135 P0136 P0141 P0171 P0172 P0174 "
          "P0175 P0217 P0299 P0300 P0301 P0302 P0303 P0304 P0325 P0335 P0340 P0401 P0420 P0430 P0440 P0442 P0455 P0457 "
          "P0480 P0500 P0505 P0506 P0507 P0524 P0562 P0563 P0700").split()


class Fault(NamedTuple):
    """Ошибка словами: насколько срочно, что это и что сделать самому."""

    code: str
    urgent: str
    what: str
    hint: str = ""


class Faults:
    """Что значат коды: ``assets/car/codes.txt``."""

    def __init__(self, path: Path) -> None:
        self._known: dict = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            span, urgent, what, hint = line.split("|")
            span, _, each = span.partition("/")
            first, _, last = span.partition("-")
            for number in range(int(first[1:]), int((last or first)[1:]) + 1):
                nth = (number - int(first[1:])) // int(each or 1)
                words = {name: rows[nth] for name, rows in _NTH.items()} if "{" in what else {}
                code = f"{first[0]}{number:04d}"
                told = what.format(**words).replace("в втором", "во втором")
                self._known[code] = Fault(code, urgent, _sentence(told), _sentence(hint))

    def find(self, code: str) -> Fault:
        """Чего в таблице нет — назовём по первым знакам, чья это часть машины."""
        return self._known.get(code) or Fault(code, SOON, area(code))


def area(code: str) -> str:
    return next(words for start, words in _AREAS if code.startswith(start))


def _sentence(words: str) -> str:
    return f"{words[0].upper()}{words[1:]}." if words else ""


def _rung(rungs: tuple, value: float) -> str:
    return next(words for least, words in rungs if value >= least)


# ------------------------------------------------------------------ числа словами


def degrees(value: float, step: int = 5) -> str:
    """«Девяносто градусов.» — до ``step`` градусов."""
    near = int(step * round(value / step))
    return f"{'Минус ' * (near < 0)}{numeral(abs(near))} {plural(near, 'градус', 'градуса', 'градусов')}.".capitalize()


def litres(value: float) -> str:
    """«Семь с половиной литров на сто.» — до половины литра."""
    near = max(round(value * 2) / 2, 1) if value < 15.25 else round(value)
    whole, half = int(near), near % 1 > 0
    if half:
        return f"{numeral(whole)} с половиной {'литра' if whole < 5 else 'литров'} на сто.".capitalize()
    return f"{numeral(whole)} {plural(whole, 'литр', 'литра', 'литров')} на сто.".capitalize()


def volts(value: float) -> str:
    """«Около двенадцати с половиной вольт.»"""
    near = min(max(round(value * 2) / 2, 9), 16)
    whole = {9: "девяти", 10: "десяти", 11: "одиннадцати", 12: "двенадцати", 13: "тринадцати", 14: "четырнадцати",
             15: "пятнадцати", 16: "шестнадцати"}[int(near)]
    return f"Около {whole}{' с половиной' if near % 1 else ''} вольт."


def spoken(code: str) -> str:
    """«P0301» — «пэ ноль триста один», «P0011» — «пэ ноль ноль одиннадцать»."""
    letters = {"P": "пэ", "C": "цэ", "B": "бэ", "U": "ю", "A": "а", "D": "дэ", "E": "е", "F": "эф"}
    first, rest = code[1], code[2:]
    if not rest.isdigit():
        tail = [letters.get(sign) or numeral(int(sign)) for sign in rest]
    else:
        tail = ["ноль"] * (len(rest) - len(rest.lstrip("0"))) + ([numeral(int(rest))] if int(rest) else [])
    return " ".join([letters[code[0]], numeral(int(first)), *tail])


# ------------------------------------------------------------------ ответы


def engine(seen: dict) -> list:
    warm = seen.get("coolant")
    return [(NOT_TOLD["engine"],)] if warm is None else [(_rung(_ENGINE, warm),), (degrees(warm),)]


def fuel(seen: dict) -> list:
    left = seen.get("fuel")
    return [(NOT_TOLD["fuel"] if left is None else _rung(_TANK, left),)]


def battery(seen: dict) -> list:
    power = seen.get("volts")
    if power is None:
        return [(NOT_TOLD["battery"],)]
    running = (seen.get("rpm") or 0) >= RUNS_RPM
    return [(_rung(_CHARGING if running else _RESTING, power),), (volts(power),)]


def errors(stored: list, fresh: list, faults: Faults, new: bool = False) -> list:
    """Ошибки: худшая — первой, совет — по ней. Больше двух вслух не запомнить: остальные — числом."""
    found = sorted((faults.find(code) for code in stored or fresh), key=lambda one: URGENT.index(one.urgent))
    if not found:
        return [(CLEAN,)]
    many = _COUNTS.get(len(found), _MANY)
    lines = [(NEW_ERROR if new else many if stored else MAYBE,)]
    lines += [(fault.what, area(fault.code)) for fault in found[:2]]
    if len(found) == 1:
        lines.append((f"Код {spoken(found[0].code)}.",))
    return lines + [(_ADVICE[found[0].urgent],)] + ([(found[0].hint,)] if found[0].hint else [])


def burn(average: Optional[float], habits: list, usual: str = "", why: str = "", lately: Optional[float] = None,
         before: Optional[float] = None) -> list:
    """Расход и совет. ``why`` — почему его не посчитать, ключ :data:`NOT_TOLD`; пусто — просто рано, тогда ``before`` —
    привычный. ``lately`` — спросили, какой он сейчас: этот и средний, без советов."""
    now = [(LATELY,), (litres(lately),)] if lately else []
    if average is None:
        past = [(USUALLY,), (litres(before),)] if before and not why else []
        return now or [(NOT_TOLD[why] if why else EARLY,)] + past + [(HABITS[name],) for name in habits[:1]]
    lines = now + [(MEAN,), (litres(average),)] + ([(_USUAL[usual],)] if usual else [])
    advice = [] if now else habits[:2] or ([""] if usual != "more" else [])
    return lines + [(HABITS[name],) for name in advice]


def check(seen: dict, faults: Faults, signs: list = ()) -> list:
    """Всё сразу и коротко: ошибки, а из показаний — тепло, топливо и то, что не в порядке, вместе с первым из
    подозрений (:data:`SIGNS`)."""
    lines = errors(seen.get("errors", []), seen.get("maybe", []), faults)
    power = battery(seen)[0] if seen.get("volts") is not None else ()
    fine = power and power[0] in (_CHARGING[1][1], _CHARGING[2][1], _RESTING[0][1])
    return (lines + (engine(seen)[:1] if seen.get("coolant") is not None else [])
            + (fuel(seen) if seen.get("fuel") is not None else []) + ([power] if power and not fine else [])
            + [SIGNS[name][:1] for name in signs[:1]])


def doctor(seen: dict, faults: Faults, signs: list, ready: bool, proofs: list = ()) -> list:
    """Диагностика: ошибки, а за ними — чего не прошла самопроверка, хотя ошибок нет, и что видно по датчикам. Больше
    двух подозрений вслух не запомнить."""
    codes = [*seen.get("errors", []), *seen.get("maybe", [])]
    lines = errors(seen.get("errors", []), seen.get("maybe", []), faults)
    failed = [name for name, strain in strains(proofs).items() if strain > 1 and not codes]
    lines += [(f"Но проверку, которую машина делает сама, не прошли: {', '.join(failed[:3])}.",)] if failed else []
    lines += [(words,) for name in signs[:2] for words in SIGNS[name]]
    if not ready:
        return lines + [(SENSORS_LATER,)]
    return lines + ([] if set(signs) - {"worn", "copes"} else [(REST_FINE if codes or failed else SENSORS_FINE,)])


def inspected(seen: dict, faults: Faults, signs: list, ready: bool, proofs: list, wiped: bool, lasting: list,
              worse: Optional[bool]) -> list:
    """Полная проверка вслух: то же, что диагностика, — и чего она не скажет: ошибки стёрли, а причину машина помнит
    (``lasting`` — какую), стёрли недавно (``wiped``), с прошлого раза стало хуже или лучше (``worse``; ``None`` — всё
    по-прежнему). «Ошибок нет» в такой день — ещё не «всё хорошо», поэтому об этом — сразу, а не в конце."""
    lines = doctor(seen, faults, signs, ready, proofs)
    if lines[0] == (CLEAN,) and lasting:
        lines[:1] = [(LASTS,), (faults.find(lasting[0]).what,)]
    elif lines[0] == (CLEAN,) and wiped:
        lines[1:1] = [(WIPED,)]
    return lines + ([] if worse is None else [(WORSENED if worse else BETTER,)])


def verdict(stored: list, fresh: list, signs: list, tests: dict, waits: list, faults: Faults, lasting: list = (),
            wiped: bool = False) -> tuple:
    """Строка наверху листа: 0 — всё хорошо, 1 — есть замечания, 2 — ехать нельзя, — и словами, теми же, что вслух
    (:func:`errors`, :func:`inspected`). ``waits`` — самопроверки, которых двигатель ещё не закончил. По этой строке
    покупают машину: стёртые ошибки — не «всё в порядке»."""
    found = sorted((faults.find(code) for code in stored or fresh), key=lambda one: URGENT.index(one.urgent))
    failed = [name for name, spent in tests.items() if spent > 1]
    if found:
        many = _COUNTS.get(len(found), _MANY) if stored else MAYBE
        return 2 if found[0].urgent == STOP else 1, f"{many} {found[0].what} {_ADVICE[found[0].urgent]}"
    if lasting:
        return 1, f"{LASTS} {faults.find(lasting[0]).what}"
    if failed:
        return 1, f"Ошибок нет, но самопроверку не прошли: {', '.join(failed)}."
    if signs:
        return 1, f"Ошибок нет, но есть замечания. {SIGNS[signs[0]][0]}"
    if wiped:
        return 1, f"{CLEAN} {WIPED}"
    if not tests:
        return 0, "Ошибок нет. О самопроверках двигателя машина не рассказывает."
    return 0, ("Ошибок нет. Самопроверки, какие двигатель успел закончить, пройдены." if waits else
               "Всё в порядке: ошибок нет, самопроверки пройдены.")


def strains(proofs: list) -> dict:
    """Самопроверки: что проверяли → сколько дозволенного израсходовано (:attr:`station_elm.Proof.strain`), худшее из
    опытов. Тех, что ещё не проходили, нет."""
    found: dict = {}
    for proof in proofs:
        for first, last, name in _PROOFS:
            if first <= proof.monitor <= last and proof.done:
                found[name] = max(found.get(name, 0.0), proof.strain)
    return found


def misses(proofs: list) -> dict:
    """Цилиндр → сколько за поездку пропусков зажигания: в среднем или в последней — где больше."""
    found: dict = {}
    for proof in proofs:
        if proof.monitor in CYLINDERS and proof.test in MISSES:
            place = CYLINDERS.index(proof.monitor) + 1
            found[place] = max(found.get(place, 0), proof.value)
    return found


def missed(proofs: list) -> dict:
    """То же для модели — и много ли это: судит код."""
    counts = misses(proofs)
    if not counts:
        return {}
    worst = max(counts.values())
    verdict = "none" if not worst else "single ones, this is normal" if worst < FEW else "too many: see a mechanic"
    return {"verdict": verdict, **{f"cylinder {place}": count for place, count in counts.items() if count}}


def _margin(strain: float) -> str:
    """«Запас до порога — сорок процентов.», «Хуже порога на двадцать процентов.»; на сколько, неизвестно — пусто."""
    if strain > 2:
        return "" if strain == float("inf") else "Хуже порога больше чем вдвое."
    near = round(100 * abs(1 - strain))
    return f"{'Запас до порога —' if strain <= 1 else 'Хуже порога на'} {numeral(near)} " \
           f"{plural(near, 'процент', 'процента', 'процентов')}."


def catalyst(codes: list, proofs: list, signs: list, faults: Faults) -> list:
    """Катализатор: жалуется ли на него машина, что она намерила сама и что видно по датчикам (``signs``)."""
    blamed = [faults.find(code) for code in codes if code in ("P0420", "P0430")][:1]
    mine, spent = [proof for proof in proofs if proof.monitor in CATALYST], strains(proofs).get("катализатор")
    lines = [(fault.what,) for fault in blamed]
    if spent is not None:
        lines += [(CAT_BAD if spent > 1 else CAT_FINE,)] + ([(_margin(spent),)] if _margin(spent) else [])
    elif not blamed:
        lines.append((CAT_WAITS if mine else NOT_TOLD["catalyst"],))
    lines += [(words,) for name in signs for words in SIGNS[name]]
    return lines + [(_ADVICE[fault.urgent],) for fault in blamed]


def misfire(codes: list, proofs: list, faults: Faults) -> list:
    """Пропуски зажигания: много ли их и в каком цилиндре."""
    counts, blamed = misses(proofs), [code for code in codes if code.startswith(("P030", "P031"))]
    worst = max(counts.values(), default=0)
    guilty = [place for place, count in counts.items() if count >= max(FEW, worst / 2)]
    if not guilty and not blamed:
        if not worst:
            return [(NO_MISS if counts else NOT_TOLD["misfire"],)]
        place = _NTH["в"][max(counts, key=counts.get) - 1]
        return [(FEW_MISS,), (f"Больше всего {'во' if place == 'втором' else 'в'} {place} цилиндре: "
                              f"{numeral(worst)} за поездку.",)]
    fault = faults.find(f"P03{guilty[0]:02d}" if len(guilty) == 1 else "P0300" if guilty else blamed[0])
    lines = [(fault.what,)] + ([(f"За поездку их {numeral(worst)}.",)] if guilty else [])
    return lines + [(line,) for line in (_ADVICE[fault.urgent], fault.hint) if line]


def report(codes: list, road: dict, proofs: list, faults: Faults) -> str:
    """То же письмом, к графикам: ошибки, самопроверки, пропуски зажигания. ``road`` — сколько проехали с лампой «чек» и
    с тех пор, как ошибки стирали."""
    lines = [f"Ошибки: {' '.join(f'{code} — {faults.find(code).what}' for code in codes)}" if codes else CLEAN]
    for name, words in (("lamp_km", "С лампой «чек» проехали"), ("clear_km", "С тех пор как ошибки стирали, проехали")):
        lines += [f"{words} {road[name]:.0f} км."] if road.get(name) else []
    tested = [f"{name} — " + (f"в норме, запас {100 * (1 - spent):.0f} %" if spent <= 1 else "не в норме" + (
        f", {100 * spent:.0f} % от порога" if spent < float("inf") else "")) for name, spent in strains(proofs).items()]
    lines += ["Самопроверки двигателя:", *tested] if tested else []
    counts = misses(proofs)
    if counts:
        lines.append("Пропуски зажигания по цилиндрам: " + ", ".join(map(str, counts.values())) + ".")
    return "\n".join(lines)


def rpm(seen: dict) -> list:
    """Обороты: точно, а без интернета — «около двух тысяч»."""
    turns = seen.get("rpm")
    if turns is None:
        return [(NOT_TOLD["rpm"],)]
    if turns < RUNS_RPM:
        return [(ENGINE_OFF,)]
    near = int(50 * round(turns / 50))
    return [(f"{numeral(near).capitalize()} {plural(near, 'оборот', 'оборота', 'оборотов')} в минуту.",
             _around(_TURNS, turns))]


def speed(seen: dict) -> list:
    """Скорость: точно, а без интернета — до десяти километров в час."""
    fast = seen.get("speed")
    if fast is None:
        return [(NOT_TOLD["speed"],)]
    near = int(round(fast))
    if not near:
        return [(STANDING,)]
    return [(f"{numeral(near).capitalize()} {plural(near, 'километр', 'километра', 'километров')} в час.",
             _around(_SPEEDS, fast))]


def _around(book: dict, value: float) -> str:
    return book[min(book, key=lambda near: abs(near - value))]


def oil(seen: dict) -> list:
    warm = seen.get("oil")
    return [(NOT_TOLD["oil"] if warm is None else f"Масло — {degrees(warm).lower()}",), (DIPSTICK,)]


def outside(seen: dict) -> list:
    air = seen.get("outside")
    return [(NOT_TOLD["outside"] if air is None else f"За бортом {degrees(air, 1).lower()}",)]


def mileage(seen: dict) -> list:
    road = seen.get("mileage")
    return [(NOT_TOLD["mileage"] if road is None else f"Пробег — {_road(road)}.",)]


def _road(km: float) -> str:
    near = int(round(km, -3 if km >= 10000 else 0))
    return f"{numeral(near)} {plural(near if near % 1000 else 0, 'километр', 'километра', 'километров')}"


def trip(km: float, seconds: float) -> list:
    """Сколько проехали и за сколько."""
    minutes = int(seconds // 60)
    hours, left = divmod(minutes, 60)
    spent = [f"{numeral(hours) + ' ' if hours > 1 else ''}{plural(hours, 'час', 'часа', 'часов')}"] * bool(hours) + [
        f"{numeral(left, she=True)} {plural(left, 'минуту', 'минуты', 'минут')}"] * bool(left or not hours)
    lasted = " ".join(spent).replace("одна минуту", "одну минуту")
    return [(f"Проехали {_road(km)} за {lasted}." if km >= 1 else "Ещё и километра не проехали.",)]


def phrases(faults: Faults, codes: list = ()) -> dict:
    """Всё, что озвучить заранее: ключ → фраза. ``codes`` — ошибки, которые у этой машины уже бывали."""
    said = [HELLO, KNOWN, FREE, FORGOT, CLEAN, OLD_ERROR, NEW_ERROR, _MANY, MAYBE, READ_ONLY, DIPSTICK, EARLY, NOTED,
            ONLINE_ONLY, MEAN, LATELY, USUALLY, STANDING, ENGINE_OFF, *_SPEEDS.values(), *_TURNS.values(), *SAYS, *RATTLE_SAYS,
            CAT_FINE, CAT_BAD, CAT_WAITS, NO_MISS, FEW_MISS, OIL_LAMP, INSPECTING, SHEET, NO_SHEET, WIPED, LASTS,
            WORSENED, BETTER]
    for table in (_ADVICE, HABITS, _USUAL, ALARMS, TROUBLE, _COUNTS, HINTS):
        said += table.values()
    said += [words for rungs in (_ENGINE, _TANK, _CHARGING, _RESTING, _AREAS) for _, words in rungs]
    said += [NOT_TOLD[name] for name in ("engine", "fuel", "battery", "burn", "diesel")]
    said += [SENSORS_FINE, REST_FINE, SENSORS_LATER, *(words for sign in SIGNS.values() for words in sign)]
    said += [degrees(value) for value in range(-30, 131, 5)] + [volts(value / 2) for value in range(22, 32)]
    said += [litres(value / 2) for value in range(6, 31)] + [litres(value) for value in range(16, 26)]
    for fault in map(faults.find, dict.fromkeys([*codes, *COMMON])):  # номер кода в дороге ни к чему
        said += [line for line in (fault.what, fault.hint) if line]
    # ключ — от самих слов: появится новая фраза — прежние озвучивать заново незачем
    return {f"car-{zlib.crc32(words.encode('utf-8')):08x}": words for words in dict.fromkeys(said)}
