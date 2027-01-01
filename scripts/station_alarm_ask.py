"""Просьба о таймере, будильнике или напоминании словами: то, что понятно без модели (ADR-0148).

Остальное решает модель: у неё есть тул. Поэтому каждое слово здесь должно быть понятно, а своими словами можно
сказать только, о чём напомнить и для чего таймер."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Callable, NamedTuple, Optional

from station_when import HOUR, MINUTE, Moment, Phrase, Span, moment, spans
from station_words import ORDERS, same, words_of


class Order(NamedTuple):
    """Что сделать: поставить ``timer``, ``alarm`` или ``reminder``, исполнить в срок просьбу ``text`` — ``deed``,
    ``cancel`` или ``list``, а звонящему — ``stop`` или ``snooze``. ``kind`` — что снять или назвать (пусто — всё),
    ``every`` — снять все такие, ``dawn`` — будить ещё и светом, ``song`` — и песней: её ключ у певца или :data:`ANY`,
    ``button`` — замолчит он только от кнопки, ``glass`` — таймер ещё и показать на лампе песочными часами. ``undo`` —
    снять то, что поставили только что."""

    do: str
    when: Optional[Moment] = None
    text: str = ""
    kind: str = ""
    every: bool = False
    dawn: bool = False
    song: str = ""
    button: bool = False
    glass: bool = False


NOUNS = {"timer": r"таймер\w*", "alarm": r"будильник\w*", "reminder": r"напоминани\w+|напоминалк\w+",
         "deed": r"запланирован\w*|расписани\w*"}
_NOUN = "|".join(NOUNS.values())
_SET = ("поставь(?:те)?|поставить|заведи(?:те)?|завести|включи(?:те)?|запусти(?:те)?|установи(?:те)?|сделай(?:те)?"
        "|засеки(?:те)?|создай(?:те)?|добавь(?:те)?|переверни(?:те)?|нужен|нужно|хочу")
_WAKE = "разбуди(?:те|шь)?|разбудить|буди(?:те)?|подними(?:те)?"
_REMIND = "напомни(?:те|шь)?|напомнить|напоминай(?:те)?|напоминать"
_OFF = ("отмени(?:те|ть)?|выключи(?:те|ть)?|отключи(?:те|ть)?|убери(?:те)?|убрать|удали(?:те|ть)?|сними(?:те)?|снять"
        "|сбрось(?:те)?|сбросить|останови(?:те|ть)?|сотри(?:те)?")
_FILL = ("а|и|ну|ка|же|да|бы|мне|меня|нам|нас|мой|мою|моего|пожалуйста|давай|можешь|можете|сможешь|теперь|тогда|лучше"
         "|сейчас|вот|это|этот|время|тоже")


def _only(line: str, *kinds: str) -> bool:
    """Все слова — из этих."""
    return all(re.fullmatch("|".join(kinds), word) for word in line.split())


def _has(line: str, words: str) -> Optional[re.Match]:
    return re.search(rf"(?<!\S)(?:{words})(?!\S)", line)


# ------------------------------------------------------------------ поставить

#: Просят погасить лампу: таймер у неё свой.
_LAMP = re.compile(r"\b(?:ламп|светильник)|(?<!\S)(?:сна|сон)(?!\S)")
_LABEL = re.compile(r"(?<!\S)(?:для|под|на) \S.*")


def _timer(phrase: Phrase, now: datetime) -> Optional[Order]:
    """«поставь таймер на десять минут», «таймер для пиццы на четверть часа», «засеки пять минут»."""
    span = next(spans(phrase.line), None) or _hours_and_minutes(phrase.line)
    if not span or not _has(phrase.line, rf"{NOUNS['timer']}|засеки(?:те)?"):
        return None
    rest = phrase.cut(span.start, span.end)
    label = _LABEL.search(rest.line)
    known = rest.line[:label.start()] if label else rest.line
    if not _only(known, _SET, NOUNS["timer"], _FILL) or label and re.search(r"\d|(?: \S+){4}", label[0]):
        return None
    when = Moment(now + timedelta(seconds=span.seconds), after=span.seconds)
    return Order("timer", when, rest.cut(0, len(known) - 1).spoken() if label and known else "")


#: Таймер, который видно: «песочные часы на пять минут», «таймер на пять минут и покажи на лампе».
_GLASS = re.compile(r"(?<!\S)песочн\w+ час(?:ы|ов|ам|ах|ами)(?!\S)")
_SHOW = re.compile(r"(?<!\S)(?:и )?(?:покажи|показывай|выведи|выводи)(?:те)? (?:его )?на ламп[еу](?!\S)")
_THERE = re.compile(r"(?<!\S)на ламп[еу](?!\S)")


def _shown(phrase: Phrase, now: datetime) -> Optional[Order]:
    """Таймер, который покажут на лампе песочными часами, — поставить или снять. Не сказано, на сколько, — просьба не
    сюда, а лампе: такая картинка у неё есть."""
    glass, show = _GLASS.search(phrase.line), _SHOW.search(phrase.line)
    if not (glass or show):
        return None
    phrase = phrase.cut(*glass.span(), put="таймер") if glass else phrase.cut(*show.span())
    where = _THERE.search(phrase.line)
    phrase = phrase.cut(*where.span()) if where else phrase
    order = _timer(phrase, now)
    return order._replace(glass=True) if order else _cancel(phrase, now) if glass else None


def _hours_and_minutes(line: str) -> Optional[Span]:
    """«на час двадцать» распознавание пишет и так: «на 1:20»."""
    said = re.search(r"(?<!\S)на ([1-3]) ([0-5]\d)(?!\S)", line)
    return said and Span(HOUR * int(said[1]) + MINUTE * int(said[2]), "на", *said.span())


#: Слова спросонья такому будильнику не указ: «строгий», «выключайся только кнопкой», «звони, пока не нажму кнопку».
_FALL_SILENT = r"(?:выключ|отключ|остан|замолк|замолч|умолк|переста|сним)\w*"
_BUTTON = (r"строг(?:ий|ого|им)"
           rf"|(?:(?:и|а|чтобы?|чтоб|ты|он|его|тебя|можно|было|{_FALL_SILENT}) )*"
           r"только (?:(?:с|по|на|от) )?кнопк(?:ой|и|е|у)"
           rf"|(?:(?:и|звони|звонить|буди|не {_FALL_SILENT}) )*пока (?:я )?не нажму (?:на )?кнопку")
_DAWN = r"(?:и )?(?:(?:со? )?(?:рассветом|светом|лампой)|(?:включи|зажги)(?:те)? (?:лампу|свет))(?: на лампе)?"
#: Любая песня: какой будить, не сказали.
ANY = "*"
#: «Песней», «хором» — и слова рядом с ними, которые песни не называют.
_SONG = r"песн(?:ей|ею|ю|и|я)|песенк(?:ой|у|и|а)|хор(?:ом|а)?"
_SOME_SONG = rf"{_SONG}|с|со|под|как(?:ой|ую|ая)|нибудь|угодно|хочешь|люб(?:ой|ую|ая)"


def song_named(words: list) -> str:
    """Как назвали песню, которой будить: «песней калинкой» — «калинкой», просто «песней» — пусто."""
    return " ".join(word for word in words if not re.fullmatch(_SOME_SONG, word))


def _alarm(phrase: Phrase, now: datetime, song: Callable[[str], str]) -> Optional[Order]:
    """«разбуди меня завтра в семь», «будильник по будням на полвосьмого», «подними меня через час с рассветом»,
    «разбуди в семь калинкой»."""
    if not _has(phrase.line, f"{NOUNS['alarm']}|{_WAKE}"):
        return None
    button = _has(phrase.line, _BUTTON)
    phrase = phrase.cut(*button.span()) if button else phrase
    dawn = _has(phrase.line, _DAWN)
    when, rest = moment(phrase.cut(*dawn.span()) if dawn else phrase, now, waking=True)
    if not when:
        return None
    known = "|".join((_SET, _WAKE, NOUNS["alarm"], _FILL))
    words = [word.said for word in rest.words if not re.fullmatch(known, word.said)]
    named = song_named(words)
    tune = song(named) if named else ANY if _has(rest.line, _SONG) else ""
    return Order("alarm", when, dawn=bool(dawn), song=tune, button=bool(button)) if tune or not words else None


_ABOUT_WHAT = re.compile(rf"(?<!\S)(?:(?:{_SET}) )?(?:{_REMIND}|{NOUNS['reminder']})(?: (?:{_FILL}))*(?!\S)")
#: Просят не напомнить, а вспомнить: «напомни, как зовут кошку». И «я», «моей маме» — переиначит только модель.
_QUESTION = "как|какой|какая|какое|какие|какого|кто|кого|кому|где|куда|откуда|когда|почему|зачем|сколько|чей|чья|чем|ли"
_OF_MINE = r"я|мной|мы|чтобы?|(?:мо|наш|сво)(?:й|я|е|а|и|ю|у|его|ей|ему|ем|им|их|ими)?"


def _reminder(phrase: Phrase, now: datetime) -> Optional[Order]:
    """«напомни через час выключить духовку», «завтра в девять напомни про врача», «напомни в шесть, что пора»."""
    asked_for = _ABOUT_WHAT.search(phrase.line)
    if not asked_for:
        return None
    began = phrase.words[phrase.line.count(" ", 0, asked_for.start())].start
    body = phrase.cut(*asked_for.span())
    said = re.search(r"(?<!\S)что(?!\S)", body.line)  # «напомни в шесть, что завтра экзамен»: когда — только до «что»
    place = body.line.count(" ", 0, said.start()) if said else len(body.words)
    when, rest = moment(Phrase(phrase.text, body.words[:place]), now, free=True)
    text = Phrase(phrase.text, [*_trimmed(rest.words), *_trimmed(body.words[place + 1:])])
    ahead = any(word.end <= began for word in text.words)  # «Катя просила напомнить» — не нам
    doubt = _has(text.line, _OF_MINE) or re.match(rf"(?:\w+ )?(?:{_QUESTION})\b", text.line)
    return Order("reminder", when, text.spoken()) if when and not ahead and not doubt else None


#: С чего начинают срок: предлог, день или число — «тридцать первого в девять». «Громкость на семь» — не о времени.
_WHEN = (r"в|во|к|ко|через|без|ровно|сегодня|завтра|послезавтра|утром|днем|вечером|ночью|кажд\w+|ежедневно|по|со?"
         r"|час(?:а|ов|иков)|#?\d+")


def _deed(phrase: Phrase, now: datetime, can: Callable[[str, str], bool]) -> Optional[Order]:
    """«Через час пропылесось», «в 23:55 включи Первый канал», «по будням в десять убери на кухне»."""
    when, rest = moment(phrase, now, free=True)
    first = next((word.said for word in phrase.words if word not in rest.words), "")
    text = rest.spoken()
    if not when or not re.fullmatch(_WHEN, first) or not can(text, phrase.text):
        return None
    return Order("deed", when, text[:1].lower() + text[1:])


def _trimmed(words: list) -> list:
    """Без вежливых слов в начале."""
    while words and re.fullmatch(_FILL, words[0].said):
        words = words[1:]
    return words


# ------------------------------------------------------------------ снять и спросить

_NOT = re.compile(r"(?<!\S)не (?:надо |нужно )?(?:меня |нас |мне |нам )?"
                  r"(?:буди(?:те)?|будить|напоминай(?:те)?|напоминать)")
_ALL = "все|всех|вообще"
#: Само по себе — не о делах по часам: «как дела», «что за дела». Рядом с «запланировано» — о них.
_DEEDS = r"дел(?:о|а|у|ам|ами|ах)?|задач\w*|план\w*"
#: Какой из будильников: «по будням», «на завтра», «в субботу».
_SOME_DAY = (r"по|на|в|во|сегодня|завтра|послезавтра|кажд\w+|ежедневн\w+|день|дни|дням|будн\w+|рабоч\w+|выходн\w+"
             r"|понедельник\w*|вторник\w*|сред[ауы]\w?|четверг\w*|пятниц\w+|суббот\w+|воскресень\w+")


def _kinds(line: str) -> list:
    return [kind for kind, noun in NOUNS.items() if _has(line, noun)]


def _cancel(phrase: Phrase, now: datetime) -> Optional[Order]:
    """«отмени таймер», «убери будильник на семь», «удали все напоминания», «не буди меня»."""
    stop = _NOT.search(phrase.line)
    kinds = ["alarm" if "буди" in stop[0] else "reminder"] if stop else _kinds(phrase.line)
    if not kinds and _has(phrase.line, "дел[оа]"):  # «отмени все дела» — так подсказывает сама колонка
        kinds = ["deed"]
    if not kinds or not (stop or _has(phrase.line, _OFF)):
        return None
    if stop:
        phrase = phrase.cut(*stop.span())
    every = bool(_has(phrase.line, _ALL)) or len(kinds) > 1
    kind = kinds[0] if len(kinds) == 1 else ""
    plain = f"{_OFF}|{_NOUN}|{_ALL}|{_FILL}" + rf"|{_DEEDS}" * (kind == "deed")
    words = [word for word in phrase.words if not re.fullmatch(plain, word.said)]
    rest = Phrase(phrase.text, words)
    if not words:
        return Order("cancel", kind=kind, every=every)
    span = next(spans(rest.line), None) if kind == "timer" else None
    when = None
    if span:
        when, rest = Moment(now, after=span.seconds), rest.cut(span.start, span.end)
    elif kind in ("alarm", "reminder", "deed"):
        when, rest = moment(rest, now, waking=kind == "alarm", free=True)
    known = (kind in ("reminder", "deed") or kind == "timer" and re.match("(?:для|на|про) ", rest.line)
             or kind == "alarm" and _only(rest.line, _SOME_DAY))
    return Order("cancel", when, rest.spoken(), kind, every) if known or not rest.words else None


#: Сразу после «поставил»: «отмени», «ой, не надо», «нет, передумал». Что именно, понятно и так. А «выключи» — это
#: скорее лампе или радио.
_UNDO = re.compile(r"(?:(?:нет|ой|а|и|ну|лучше|я|стоп|это|уже) )*"
                   r"(?:отмени(?:те|ть)?|отмена|сними|удали|убери|передумал[аи]?|не надо|не нужно|не стоит)"
                   r"(?: (?:его|ее|это|эту?|этот|последн\w+|не надо|не нужно|передумал[аи]?|спасибо))*")


def undone(text: str) -> bool:
    """Человек берёт слова назад."""
    return bool(_UNDO.fullmatch(Phrase(text).line.replace(" пожалуйста", "")))


_ASK = ("какой|какая|какое|какие|что|чем|есть|сколько|когда|покажи(?:те)?|перечисли(?:те)?|назови(?:те)?"
        "|расскажи(?:те)?|скажи(?:те)?|прочитай(?:те)?|проверь(?:те)?|список")
_ASK_REST = (r"ли|или|во|на|в|о|об|с|у|про|до|за|ты|тебя|мои|моих|все|всех|еще|там|сегодня|завтра|стоит|стоят"
             r"|(?:завед|поставл|установл|включ)ен\w*|работа\w+|сработает|прозвенит|зазвонит|звонит|должен|должна"
             r"|времени|осталось|остался|конца|ближайший|следующий|следующее|разбудишь|напомнишь|напомнить")


def _list(phrase: Phrase) -> Optional[Order]:
    """«сколько осталось», «какие будильники стоят», «во сколько ты меня разбудишь», «о чём ты мне напомнишь»."""
    line = phrase.line
    kinds = _kinds(line)
    beside = (_DEEDS, "по") if "deed" in kinds else ()
    if not _has(line, _ASK) or not _only(line, _ASK, _ASK_REST, _NOUN, _FILL, *beside):
        return None
    if not kinds:
        said = _has(line, "разбудишь|напомнишь|напомнить|осталось")
        kinds = [{"р": "alarm", "н": "reminder", "о": "timer"}[said[0][0]]] if said else []
    return Order("list", kind=kinds[0] if len(kinds) == 1 else "") if kinds else None


def asked(text: str, now: datetime, song: Callable[[str], str] = lambda named: "",
          can: Callable[[str, str], bool] = lambda deed, whole: False) -> Optional[Order]:
    """Фраза без имени колонки → просьба или ``None``: решит модель. ``song`` — найти песню, которую назвали: ключ или
    пусто. ``can`` — исполнит ли какое-нибудь устройство просьбу, из которой вынули срок: она и вся фраза."""
    phrase = Phrase(text)
    phrase = Phrase(text, [word for word in phrase.words if word.said != "пожалуйста"])
    shown = _shown(phrase, now)
    if shown or _LAMP.search(phrase.line) and _has(phrase.line, NOUNS["timer"]):
        return shown
    return (_cancel(phrase, now) or _list(phrase) or _timer(phrase, now) or _reminder(phrase, now)
            or _alarm(phrase, now, song) or _deed(phrase, now, can))


# ------------------------------------------------------------------ пока звонит

_ENOUGH = (r"стоп|хватит|выключи\w*|выключай\w*|отключи\w*|тихо|тише|замолчи|замолкни|молчи|заткнись|перестань|прекрати"
           r"|достаточно|отбой|отмена|отмени|убери|сбрось|останови\w*|отстань|не буди")
_HEARD = ("все|ладно|понял|поняла|понятно|спасибо|слышу|слышим|встаю|встаем|встал|встала|встали|проснулся|проснулась"
          "|проснулись|ок|окей|хорошо|готово|сделал|сделала|принято|иду|бегу|доброе|утро|снял|сняла|сняли|снимаю")
_AWAKE = "не сплю|не спим"
#: «Типо я проснулся» (1.01): что бы ни стояло рядом, а коротко так говорят звонку.
_UP = "проснулся|проснулась|проснулись|встал|встала|встали|встаю|встаем"
_SLEEP = "поспать|посплю|поспим|полежать|полежу|полежим|подремать"
_PUT_OFF = f"{_SLEEP}|еще|отложи|отложить|позже|попозже|потом|рано|спать|сплю|спим|не сейчас|подожди|погоди"
_LATER = f"{_PUT_OFF}|чуть|чуток|чуточку|немного|немножко|через|хочу|не"
#: Так просят только того, кто звонит: в чужом разговоре и по телевизору такого не скажут.
_PLEAD = f"{_SLEEP}|дай|отложи|отложить|разбуди|разбудишь|буди|подними"
#: На столько откладываем, если не сказали, на сколько. «Разбуди в девять» — тоже отложить, а дольше стольких часов —
#: уже новый будильник.
SNOOZE, SNOOZE_MOST = 10 * MINUTE, 3 * HOUR


def hushed(text: str, now: datetime, named: bool = False, what: str = "") -> Optional[Order]:
    """Ответ звонку: «стоп», «спасибо, встаю», «ещё пять минут». Имени колонки в нём можно не говорить. ``what`` — о чём
    звонок: заговорили о том же — услышали.

    А скажут — облако спросонья запишет на его месте другое слово: 28.12 «Тебе дай поспать ещё полчаса» осталось без
    ответа, и будильник пришлось останавливать кнопкой. Просьбу отложить слушаем и без первого слова. Имя услышано
    (``named``) — слову за ним веры тоже нет: 1.01 «Игорёк, дай ещё 10 минут» стало «Игорь удай…», и вместо будильника
    модель завела таймер."""
    phrase = Phrase(text)
    order = _reply(phrase, now, what)
    if order or len(phrase.words) < 3 or not _has(phrase.line, f"{_PLEAD}|еще" if named else _PLEAD):
        return order
    order = _reply(Phrase(text, phrase.words[1:]), now, what)
    return order if order and order.do == "snooze" else None


def _reply(phrase: Phrase, now: datetime, what: str) -> Optional[Order]:
    said = phrase.line.split()
    same_thing = [word for word in said if any(len(one) > 3 and same(word, one) for one in words_of(what))]
    about = "|".join([_NOUN, _FILL, _REMIND, _WAKE, r"звон\w+|я|мы|уже|дай|тебя|ага|угу|можно|мам\w*|пап\w*", *same_thing])
    count, (when, rest) = len(phrase.words), _until(phrase, now)
    if _has(phrase.line, _AWAKE) or count < 5 and _has(phrase.line, _UP) and not _has(phrase.line, "не|еще|он|она|они|кто"):
        return Order("stop")
    if _only(rest, _LATER, about, "на") and (when or _has(rest, _PUT_OFF)):
        return Order("snooze", when or Moment(now + timedelta(seconds=SNOOZE), after=SNOOZE))
    if _has(phrase.line, _ENOUGH) and count < 7 or _has(phrase.line, _HEARD) and _only(phrase.line, _HEARD, about):
        return Order("stop")
    if same_thing and count < 5 and not _has(phrase.line, "не|нет|еще|он|она|они") and not ORDERS & set(said):
        return Order("stop")  # 1.01 на «снять макарошки» ответили «снял макарошки», а облако написало «знаешь макарошки»
    return None


def _until(phrase: Phrase, now: datetime) -> tuple:
    """До какого срока просят отложить — «ещё полчаса», «разбуди в полдевятого», — и что в просьбе осталось."""
    span = next(spans(phrase.line), None)
    if span:
        return Moment(now + timedelta(seconds=span.seconds), after=span.seconds), phrase.cut(span.start, span.end).line
    when, rest = moment(phrase, now) if _has(phrase.line, _WAKE) else (None, phrase)
    near = when and not when.days and timedelta() < when.at - now <= timedelta(seconds=SNOOZE_MOST)
    return (when, rest.line) if near else (None, phrase.line)
