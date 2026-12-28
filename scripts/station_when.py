"""Когда: слова о времени → срок или час и дни, и обратно в слова. Общее у таймеров, будильника и лампы.

Слова сначала приводятся к одному виду (:class:`Phrase`): «без четверти восемь», «7:45» и «семь сорок пять» — одно и
то же, как бы их ни записало распознавание. Неясное не угадывается: времени в просьбе нет — так и сказано."""

from __future__ import annotations

import contextlib
import re
from datetime import date, datetime, time, timedelta
from typing import Iterator, NamedTuple, Optional

from station_words import TENS, UNITS, plural, spelled

MINUTE, HOUR, DAY, WEEK = 60, 3600, 86400, 604800

_HOURS = r"ч(?:ас(?:а|ов|ам|ик|ика|иков)?)?"
_MINUTES = r"мин(?:ут(?:а|у|ы|ку|ки|ок|очку|очек)?)?"
_SECONDS = r"сек(?:унд(?:а|у|ы|ку|очку|очек)?)?"
_UNIT = rf"{_HOURS}|{_MINUTES}|{_SECONDS}|день|дня|дней|недел(?:ю|и|ь)"
_SIZES = {"ч": HOUR, "м": MINUTE, "с": 1, "д": DAY, "н": WEEK}

# ------------------------------------------------------------------ слова в одном виде

_ONES = {word: number for number, word in enumerate(UNITS)}
_ONES.update((word, number) for number, word in enumerate(
    "одного двух трех четырех пяти шести семи восьми девяти десяти одиннадцати двенадцати тринадцати четырнадцати "
    "пятнадцати шестнадцати семнадцати восемнадцати девятнадцати".split(), 1))
_ONES.update({"одну": 1, "одна": 1, "одной": 1, "две": 2, "двум": 2, "трем": 3, "четырем": 4, "пару": 2})
_TENS = {word: 10 * ten for ten, word in enumerate(TENS, 2)}
_TENS.update((word, 10 * ten) for ten, word in enumerate("двадцати тридцати сорока пятидесяти".split(), 2))
_ORDER = ("первого второго третьего четвертого пятого шестого седьмого восьмого девятого десятого одиннадцатого "
          "двенадцатого тринадцатого четырнадцатого пятнадцатого шестнадцатого семнадцатого восемнадцатого "
          "девятнадцатого двадцатого").split()
_ORDINALS = {**{word: number for number, word in enumerate(_ORDER, 1)}, "тридцатого": 30}
_SHARES = {"пол": "0.5", "половина": "0.5", "половину": "0.5", "половине": "0.5", "четверть": "0.25",
           "четверти": "0.25", "полтора": "1.5", "полторы": "1.5", "сто": "100"}
_TOKEN = re.compile(r"\d+[.,]\d(?=\s*(?:ч|мин))|\d+|[^\W\d_]+")
_HALF_OF = re.compile(rf"пол({_HOURS}|{_MINUTES}|{'|'.join(_ORDER[:12])})")


class Word(NamedTuple):
    """Слово просьбы в общем виде и где оно в ней стоит."""

    said: str
    start: int
    end: int


def _words(text: str) -> list:
    """«двадцать пять» — «25», «восьмого» — «#8», «полтора» — «1.5», «ноль пять» — «05», «полчаса» — «0.5 часа»."""
    words: list = []
    tens = zero = False  # прошлое слово — «двадцать», которое ждёт единиц; «ноль» или «0», который ждёт минут
    for token in _TOKEN.finditer(text.lower().replace("ё", "е")):
        said, (start, end) = token[0].replace(",", "."), token.span()
        half = _HALF_OF.fullmatch(said)
        if half:
            words.append(Word("0.5", start, start + 3))
            said, start = half[1], start + 3
        if said == "половиной" and len(words) > 1 and words[-1].said == "с":
            _add_half(words, end)
        elif said in ("го", "ого") and words and words[-1].said.isdigit() and start - words[-1].end < 2:
            words[-1] = Word(f"#{words[-1].said}", words[-1].start, end)
        else:
            number = int(said) if zero and re.fullmatch(r"\d", said) else _ONES.get(said, _ORDINALS.get(said, 10))
            # «без двадцати восемь» — это не двадцать восемь: «двадцати восьми» сказали бы в одном падеже
            apart = len(words) > 1 and words[-2].said == "без" and said in UNITS
            if (tens and 0 < number or zero) and number < 10 and not apart:
                start, number = words[-1].start, number + int(words.pop().said)
                put = f"0{number}" if zero else f"#{number}" if said in _ORDINALS else str(number)
            elif said in _ORDINALS:
                put = f"#{_ORDINALS[said]}"
            else:
                put = str(_ONES.get(said, _TENS.get(said, _SHARES.get(said, said))))
            words.append(Word(put, start, end))
            tens, zero = said in _TENS, said in ("ноль", "0") and not zero
            continue
        tens = zero = False
    return words


def _add_half(words: list, end: int) -> None:
    """«два с половиной часа», «два часа с половиной», «час с половиной»: полтора и два с половиной — числом."""
    words.pop()  # «с»
    last = words.pop()
    if last.said.isdigit():
        words.append(Word(f"{last.said}.5", last.start, end))
    elif words and words[-1].said.isdigit():
        words[-1:] = [Word(f"{words[-1].said}.5", words[-1].start, words[-1].end), Word(last.said, last.start, end)]
    else:
        words += [Word("1.5", last.start, last.start), Word(last.said, last.start, end)]


class Phrase:
    """Просьба: ``text`` — как сказана, ``line`` — она же в общем виде, слова через пробел."""

    def __init__(self, text: str, words: Optional[list] = None) -> None:
        self.text = text
        self.words = _words(text) if words is None else words
        self.line = " ".join(word.said for word in self.words)

    def cut(self, start: int, end: int, put: str = "") -> "Phrase":
        """Она же без слов ``line[start:end]``; ``put`` — что поставить на их место."""
        first = self.line.count(" ", 0, start)
        last = first + self.line.count(" ", start, end) + 1
        mark = [Word(put, self.words[first].start, self.words[first].start)] if put else []
        return Phrase(self.text, self.words[:first] + mark + self.words[last:])

    def spoken(self) -> str:
        """Оставшиеся слова так, как их сказали: с большими буквами и запятыми."""
        parts: list = []
        for word in self.words:
            if parts and not re.search(r"\w", self.text[parts[-1][1]:word.start]):
                parts[-1][1] = word.end
            else:
                parts.append([word.start, word.end])
        return " ".join(self.text[start:end] for start, end in parts)


# ------------------------------------------------------------------ срок: «через полтора часа», «на 10 минут»

_NUMBER = r"\d+(?:\.\d+)?"
_PIECE = re.compile(rf"(?:и )?(?:(?P<number>{_NUMBER}) )?(?P<unit>{_UNIT})(?!\S)")
#: Без числа это одна штука: «через час», «на минутку». «Минут» и «часа» без числа не говорят.
_SINGLE = re.compile("час|часик|минут(?:у|ку|очку)|секунд(?:у|очку)|день|неделю")
_MORE = re.compile(r"(?:и )?(?P<number>\d+)(?!\S)")
#: «минут через 20», «через минут 20», «часа на 2».
_ABOUT = re.compile(r"(?:(?P<link>через|на) )?(?P<unit>часа|часов|минут|секунд|дня|дней) (?:(?P<inner>через|на) )?"
                    r"(?P<number>\d+)(?!\S)")
_LINK = re.compile(r"(?:(?P<link>через|на) )?")


class Span(NamedTuple):
    """Срок в просьбе: сколько секунд, с каким предлогом назван и где стоит."""

    seconds: int
    link: str
    start: int
    end: int


def _length(line: str, at: int) -> tuple:
    """Срок, который начинается с этого места, и где он кончился: «час двадцать», «2 минуты 30 секунд»."""
    total, size, end = 0.0, WEEK + 1, at
    while piece := _PIECE.match(line, at):
        unit = _SIZES[piece["unit"][0]]
        if unit >= size or not (piece["number"] or _SINGLE.fullmatch(piece["unit"])):
            break
        total, size, end = total + float(piece["number"] or 1) * unit, unit, piece.end()
        at = end + 1
    more = _MORE.match(line, at) if size in (HOUR, MINUTE) else None
    if more and int(more["number"]) < 60:  # «час двадцать»
        total, end = total + int(more["number"]) * size / 60, more.end()
    return round(total), end


def spans(line: str) -> Iterator[Span]:
    """Все сроки просьбы, слева направо. С предлогом срок идёт раньше, чем он же без предлога."""
    for word in re.finditer(r"\S+", line):
        start = word.start()
        about, lead = _ABOUT.match(line, start), _LINK.match(line, start)
        if about:
            seconds, end = int(about["number"]) * _SIZES[about["unit"][0]], about.end()
        else:
            seconds, end = _length(line, lead.end())
        if seconds:
            yield Span(seconds, (about and about["inner"]) or lead["link"] or "", start, end)


# ------------------------------------------------------------------ час и день: «завтра в семь», «по будням в 7:30»

_AT = r"(?:(?:часов |часа |часиков )?(?:в|во|на|к|ко) )?"
_HOUR = r"(?P<hour>\d+|час)"
_PART = r"(?: (?P<part>утра|дня|вечера|ночи))"
#: Как называют время, от ясного к неясному: «в 7» последним — за ним может стоять что угодно.
_TIMES = [re.compile(rf"(?<!\S){form}(?!\S)") for form in (
    rf"{_AT}(?P<whole>полдень|полночь)",
    rf"{_AT}без (?P<less>\d+|0\.25)(?: (?:{_MINUTES}))? {_HOUR}(?: (?:{_HOURS}))?{_PART}?",
    rf"{_AT}(?P<past>0\.5|0\.25|\d+ (?:{_MINUTES})) #?(?P<next>\d+){_PART}?",
    rf"{_AT}{_HOUR}(?: (?:{_HOURS}))? (?P<minute>\d\d)(?: (?:{_MINUTES}))?{_PART}?",
    rf"{_AT}{_HOUR} (?:{_HOURS}) (?P<minute>\d) (?:{_MINUTES}){_PART}?",
    rf"{_AT}{_HOUR}(?: (?:{_HOURS}))?{_PART}",
    rf"{_AT}(?P<hour>\d+) (?:{_HOURS})",
    r"(?:часов |часа |часиков )?(?:в|во|на|к|ко) (?P<hour>\d+)(?! (?:мин|сек|дн|ден|недел|раз|процент|градус|#))",
    r"(?:в|к) (?P<hour>час)",
)]

_WEEKDAY = "(?:понедельника?|вторника?|сред[ауы]|четверга?|пятниц[ауы]|суббот[ауы]|воскресень[ея])"
_WEEKDAYS = "(?:понедельникам|вторникам|средам|четвергам|пятницам|субботам|воскресеньям)"
_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_DAILY = "0123456"
_DAYS = re.compile(
    rf"(?<!\S)(?:со? (?P<since>{_WEEKDAY}) по (?P<till>{_WEEKDAY})"
    rf"|(?P<weekly>по {_WEEKDAYS}(?:(?: и| по| и по)? {_WEEKDAYS})*|кажд\w+ {_WEEKDAY}(?:(?: и)? {_WEEKDAY})*)"
    r"|(?P<daily>ежедневно|кажд\w+ день|кажд\w+ (?:утро|вечер|ночь)|по (?:утрам|вечерам|ночам))"
    r"|(?P<work>(?:по|в|кажд\w+) (?:будн|рабоч)\w+(?: день| дни| дням)?)"
    r"|(?P<rest>(?:по|в|кажд\w+) выходн\w+(?: день| дни| дням)?)"
    r"|(?:на )?(?P<near>сегодня|завтра|послезавтра)"
    rf"|(?:в|во|на)(?: эт\w+| ближайш\w+)? (?P<week>{_WEEKDAY})"
    rf"|(?:на )?#?(?P<number>\d+) (?:(?P<month>{'|'.join(_MONTHS)})|числа)"
    # «тридцать первого в девять»: до двенадцатого не угадать — «в десять минут девятого» тоже так говорят
    r"|(?:на )?#(?P<alone>1[3-9]|2\d|3[01])"
    r"|(?:на )?(?P<part>утром|днем|вечером|ночью|утро|вечер))(?!\S)")


class Moment(NamedTuple):
    """Когда: местное время первого раза, дни недели повтора («01234» — по будням) и — если сказали «через» — через
    сколько секунд."""

    at: datetime
    days: str = ""
    after: int = 0


def moment(phrase: Phrase, now: datetime, waking: bool = False, free: bool = False) -> tuple:
    """Когда и просьба без этих слов. Времени в ней нет — ``None`` и она сама.

    ``waking`` — просят разбудить: «в семь» — скорее утра. ``free`` — в просьбе есть и свои слова («купить билеты на
    завтра»): тогда день берём, только если он стоит рядом со временем или в самом начале."""
    later = _later(phrase.line)
    named = next((match for form in _TIMES for match in form.finditer(phrase.line)
                  if _clock(match) and not (later and match.start() < later.end and later.start < match.end())), None)
    if later and not (named and (named.start() < later.start or later.seconds % DAY == 0)):
        return (Moment(now + timedelta(seconds=later.seconds), after=later.seconds),
                phrase.cut(later.start, later.end))
    if not named:
        return None, phrase
    rest = phrase.cut(*named.span(), put="@")
    days, day, week, part = "", None, 0, named.groupdict().get("part") or ""
    if later and later.seconds % DAY == 0:  # «через два дня в десять утра»
        later = _later(rest.line)
        day, rest = now.date() + timedelta(seconds=later.seconds), rest.cut(later.start, later.end)
    while found := next((match for match in _DAYS.finditer(rest.line) if not free or _beside(rest.line, match)), None):
        if found["near"]:
            ahead = ("сегодня", "завтра", "послезавтра").index(found["near"])
            # ложась в половине второго, «разбуди завтра в семь» говорят об этом же утре
            day = now.date() + timedelta(days=ahead - (ahead > 0 and now.hour < 4))
        elif found["week"]:
            day, week = now.date() + timedelta(days=(_weekday(found["week"]) - now.weekday()) % 7), 7
        elif found["number"] or found["alone"]:
            day = _dated(int(found["number"] or found["alone"]), found["month"], now.date())
        elif not found["part"]:  # «по утрам в будни»: и то и другое
            days = "".join(one for one in _repeats(found) if one in (days or _DAILY))
        part = part or _part_in(found[0])
        rest = rest.cut(*found.span())
    hour, minute = _clock(named)
    hours = _hours(hour, part, named)
    at = _first(now, hours, minute, day, days, waking)
    if week and at <= now:  # «в пятницу в семь» в пятницу вечером — о следующей
        at = _first(now, hours, minute, day + timedelta(days=week), days, waking)
    place = rest.line.split().index("@")
    return Moment(at, days), Phrase(rest.text, rest.words[:place] + rest.words[place + 1:])


def _later(line: str) -> Optional[Span]:
    """Первое «через» просьбы."""
    return next((span for span in spans(line) if span.link == "через"), None)


def _clock(match: re.Match) -> Optional[tuple]:
    """Час и минута по словам; таких не бывает — ``None``."""
    said = match.groupdict()
    if said.get("whole"):
        return (12 if said["whole"] == "полдень" else 0), 0
    if said.get("next"):  # «половина восьмого», «пять минут восьмого»
        share = said["past"].split()[0]
        hour, minute = int(said["next"]) - 1, round(60 * float(share)) if "." in share else int(share)
        hour = hour or 12
    else:
        hour = 1 if said["hour"] == "час" else int(said["hour"])
        minute = int(said.get("minute") or 0)
        if said.get("less"):  # «без четверти восемь»
            less = round(60 * float(said["less"])) if "." in said["less"] else int(said["less"])
            hour, minute = (hour - 1) or 12, 60 - less
    return (hour, minute) if hour <= 24 and 0 <= minute < 60 else None


def _hours(hour: int, part: str, match: re.Match) -> tuple:
    """Какой это час суток. Неясно, утра или вечера, — оба."""
    said = match.groupdict()
    if not 0 < hour < 13 or said.get("whole") or (said.get("hour") or "").startswith("0"):  # «07:00» пишут об утре
        return (hour % 24,)
    if not part:
        return hour % 12, hour % 12 + 12
    if hour == 12:
        return (12 if part[0] in "уд" else 0,)
    late = part[0] == "в" or part[0] == "д" and hour < 8 or part[0] == "н" and hour > 6
    return (hour + 12 * late,)


def _first(now: datetime, hours: tuple, minute: int, day: Optional[date], days: str, waking: bool) -> datetime:
    """Ближайший такой час. Час неясен — берём тот, о котором так говорят, а не просто ближайший."""
    today, unclear = now.date(), len(hours) > 1
    if unclear and (days or day and day != today or waking and not hours[0]):
        # «завтра в семь» — утра, «завтра в три» — дня, «разбуди в двенадцать» — в полдень
        hours = hours[:1] if (4 if waking else 7) <= hours[0] < 12 else hours[1:]
    dates = [day] if day else [near for near in (today + timedelta(days=ahead) for ahead in range(8))
                               if not days or str(near.weekday()) in days]
    options = [datetime.combine(near, time(hour, minute)) for near in dates for hour in hours]
    ahead = [option for option in options if option > now]
    if not ahead:  # «сегодня в два ночи» — это уже завтрашний день; остальное сегодня прошло
        return options[-1] + timedelta(days=hours[-1] < 4)
    soon = ahead[0]
    if waking and unclear and not (day or days) and soon.hour > 15 and soon - now > timedelta(hours=3):
        return ahead[1]  # в полдень «разбуди в семь» — о завтрашнем утре, а в пять вечера — о сне до семи
    return soon


def _beside(line: str, match: re.Match) -> bool:
    """Слова о дне стоят рядом со временем или начинают просьбу."""
    return not match.start() or line.startswith(" @", match.end()) or line.endswith("@ ", 0, match.start())


_WEEK = "по вт ср че пя су во".split()


def _weekday(word: str) -> int:
    return _WEEK.index(word[:2])


def _repeats(found: re.Match) -> str:
    """По каким дням недели: «с понедельника по пятницу» — «01234»."""
    if found["since"]:
        since, till = _weekday(found["since"]), _weekday(found["till"])
        return "".join(sorted(str(day % 7) for day in range(since, till + 1 + 7 * (till < since))))
    if found["weekly"]:
        named = [word for word in found["weekly"].split() if len(word) > 3 and not word.startswith("кажд")]
        return "".join(sorted({str(_weekday(word)) for word in named}))
    return "01234" if found["work"] else "56" if found["rest"] else _DAILY


def _part_in(words: str) -> str:
    """Часть дня внутри слов о дне: «каждое утро», «завтра», «вечером»."""
    part = re.search(r"\b(?:утр|вечер|ноч)\w*|\bднем\b", words)
    return part[0] if part else ""


def _dated(number: int, month: Optional[str], today: date) -> Optional[date]:
    """Ближайшее такое число, а месяца не назвали — какого придётся; тридцатого февраля не бывает — ``None``."""
    for ahead in range(24):
        years, place = divmod(today.month - 1 + ahead, 12)
        if month in (None, _MONTHS[place]):
            with contextlib.suppress(ValueError):
                day = date(today.year + years, place + 1, number)
                if day >= today:
                    return day
    return None


# ------------------------------------------------------------------ обратно в слова

_ON_DAY = "в понедельник|во вторник|в среду|в четверг|в пятницу|в субботу|в воскресенье".split("|")
_ON_DAYS = "понедельникам вторникам средам четвергам пятницам субботам воскресеньям".split()
_WEEKDAYS = "понедельник вторник среда четверг пятница суббота воскресенье".split()
_NUMBER_OF = ("первое второе третье четвёртое пятое шестое седьмое восьмое девятое десятое одиннадцатое двенадцатое "
              "тринадцатое четырнадцатое пятнадцатое шестнадцатое семнадцатое восемнадцатое девятнадцатое "
              "двадцатое").split()


#: Единица срока: сколько в ней секунд; «на минуту», «ещё минута», «две минуты», «пять минут».
_FORMS = ((WEEK, "неделю", "неделя", "недели", "недель"), (DAY, "день", "день", "дня", "дней"),
          (HOUR, "час", "час", "часа", "часов"), (MINUTE, "минуту", "минута", "минуты", "минут"),
          (1, "секунду", "секунда", "секунды", "секунд"))


def span_words(seconds: int, left: bool = False) -> str:
    """Срок словами: «десять минут», «полтора часа», «два часа одну минуту». ``left`` — осталось: «одна минута»."""
    if seconds in (HOUR // 2, 3 * HOUR // 2):
        return "полчаса" if seconds < HOUR else "полтора часа"
    said: list = []
    for size, on, alone, few, many in _FORMS:
        number, seconds = divmod(seconds, size)
        she, one = on != alone, alone if left else on
        if number == 1 and not (she and said):  # «через час», а не «через один час»
            said.append(one)
        elif number:
            count = spelled(number, ("одна" if left else "одну") if she else "один", "две" if she else "два")
            said.append(f"{count} {plural(number, one, few, many)}")
    return " ".join(said)


def hour_words(hour: int, minute: int) -> str:
    """«семь утра», «семь тридцать утра», «час дня», «полночь»."""
    if not minute and not hour % 12:
        return "полдень" if hour else "полночь"
    part = "ночи" if hour < 4 else "утра" if hour < 12 else "дня" if hour < 17 else "вечера"
    hour = hour % 12 or 12
    said = "час" if hour == 1 else spelled(hour)
    if minute:
        said += f" ноль {spelled(minute)}" if minute < 10 else f" {spelled(minute)}"
    elif 1 < hour < 5:  # «в три дня» слышится как три дня
        said += " часа"
    return f"{said} {part}"


def moment_words(moment: Moment, now: datetime) -> str:
    """«завтра в семь утра», «по будням в семь тридцать утра», «через полчаса»."""
    if moment.after and moment.after < DAY:
        return f"через {span_words(moment.after)}"
    at, today = moment.at, now.date()
    # два часа ночи после этого вечера — ещё «сегодня в два ночи»: «завтра» поняли бы как следующую ночь
    night = at.hour < 4 <= now.hour and 0 < (at.date() - today).days < 3
    return f"{days_words(moment.days) or day_words(at.date() - timedelta(days=night), today)} в " + hour_words(
        at.hour, at.minute)


def day_words(day: date, today: date) -> str:
    """«сегодня», «завтра», «в среду», «двадцать пятого декабря»."""
    ahead = (day - today).days
    if 0 <= ahead < 3:
        return ("сегодня", "завтра", "послезавтра")[ahead]
    if 0 < ahead < 7:
        return _ON_DAY[day.weekday()]
    ordinal = _ORDER[day.day - 1] if day.day < 21 else "тридцатого" if day.day == 30 else (
        f"{TENS[day.day // 10 - 2]} {_ORDER[day.day % 10 - 1]}")
    return f"{ordinal} {_MONTHS[day.month - 1]}"


def date_words(day: date) -> str:
    """«суббота, двадцать шестое декабря»."""
    number = _NUMBER_OF[day.day - 1] if day.day < 21 else "тридцатое" if day.day == 30 else (
        f"{TENS[day.day // 10 - 2]} {_NUMBER_OF[day.day % 10 - 1]}")
    return f"{_WEEKDAYS[day.weekday()]}, {number} {_MONTHS[day.month - 1]}"


def days_words(days: str) -> str:
    """«каждый день», «по будням», «по средам и пятницам»; один раз — пусто."""
    whole = {"": "", _DAILY: "каждый день", "01234": "по будням", "56": "по выходным"}.get(days)
    if whole is not None:
        return whole
    names = [_ON_DAYS[int(day)] for day in days]
    return "по " + " и ".join([", ".join(names[:-1])] * bool(names[:-1]) + names[-1:])
