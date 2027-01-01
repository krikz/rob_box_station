"""Таймеры, будильники, напоминания и дела по часам: что поставлено, когда звонить и что об этом сказать (ADR-0148).

Слова разбирает :mod:`station_alarm_ask`, звонит :mod:`station_bell`. Список лежит в ``alarms.json``: ни перезапуск
колонки, ни её обновление его не теряют."""

from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_alarm_ask import ANY, Order, asked, hushed, song_named, undone
from station_keep import keep_json
from station_offline import PHRASES
from station_when import DAY, HOUR, MINUTE, Moment, Phrase, hour_words, moment, moment_words, span_words, spans
from station_words import plural, quoted, same, spelled, words_of

#: Опоздали больше — звонить незачем: колонка была выключена.
LATE_S = 30 * MINUTE
#: Столько звонков колонка помнит, и столько называет за раз.
MOST, TOLD = 20, 5
#: Столько секунд после «поставил» хватает одного «отмени».
UNDO_S = 120.0
#: Столько секунд после кнопки «ещё пять минут» — о звонке, который ею остановили.
DOZE_S = 60.0
#: Часы прыгнули (колонка узнала время из сети) — таймеры прыгают вместе с ними.
JUMP_S = 5.0
#: За столько до будильника лампа начинает светать.
DAWN_S = 10 * MINUTE
#: Что добавить к часу, когда будит: каждый день своё.
_GET_UP = ("пора вставать!", "подъём!", "просыпайся!")
#: Раньше этого года часы колонки ещё не сверены: своих, которые идут без питания, у неё нет.
YEAR = 2026


class Alarm(NamedTuple):
    """Один звонок. ``due`` — его секунда, если сказали «через»; ``at`` — местное время, если назвали час: сменился
    пояс колонки, а будильник на семь остался на семь. ``span`` — на сколько таймер, ``days`` — дни недели повтора,
    ``dawn`` — будить и светом, ``lit`` — к какому звонку лампа уже светает, ``song`` — будить и песней: ключ певца
    или ``ANY``, ``button`` — слова его не остановят, только кнопка. ``deed`` не звонит: в срок исполняется ``text``."""

    kind: str
    text: str = ""
    due: float = 0.0
    at: str = ""
    days: str = ""
    span: int = 0
    dawn: bool = False
    lit: float = 0.0
    song: str = ""
    button: bool = False

    def when(self) -> float:
        return datetime.fromisoformat(self.at).timestamp() if self.at else self.due

    def after(self, second: float) -> Optional["Alarm"]:
        """Он же в следующий раз после этой секунды; одноразовому следующего нет."""
        if not self.days:
            return None
        at = datetime.fromisoformat(self.at) + timedelta(days=1)
        while str(at.weekday()) not in self.days or at.timestamp() <= second:
            at += timedelta(days=1)
        return self._replace(at=at.isoformat())


#: Один, два, пять, все.
_NAMES = {"timer": ("таймер", "таймера", "таймеров", "таймеры"),
          "alarm": ("будильник", "будильника", "будильников", "будильники"),
          "reminder": ("напоминание", "напоминания", "напоминаний", "напоминания"),
          "deed": ("дело", "дела", "дел", "дела")}
#: «Отмени второй» — а на «скажи, который» и просто «второй».
_NTH = re.compile(r"(?:(?:а|и|ну|давай|пожалуйста|только|тот|вот|который|что|наверное) )*"
                  r"(?P<off>(?:отмени(?:ть)?|убери|удали|сними|выключи|сотри)(?: пожалуйста)? )?"
                  r"(?P<which>первый|первое|второй|второе|третий|третье|четвертый|четвертое|последний|последнее)"
                  r"(?: (?:таймер|будильник|напоминание|из них|пожалуйста))*")
_SMALL = frozenset("про о об обо насчет для на под в во с к по и".split())
_FOR = re.compile(r"(?:про|о|об|обо|насч[её]т|для|на|под)\s", re.I)


def _plain(text: str) -> list:
    """Слова для сравнения: удвоенных букв распознавание не различает — «для пицы»."""
    return words_of(re.sub(r"(\w)\1", r"\1", text))


def _about(text: str) -> str:
    """О чём: «про врача» — как есть, «позвонить маме» — после двоеточия."""
    return f" {text}" if _FOR.match(text) else f": {text}" if text else ""


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _key(alarm: Alarm) -> str:
    return f"{alarm.kind} {alarm.at or alarm.due} {alarm.days} {alarm.text}"


class Alarms:
    """Что поставлено. ``ringing`` — кто звонит сейчас: пусто — никто, так звонок и останавливают."""

    def __init__(self, base: Path, log: Callable[[str], None], *, lamp: Callable[[], bool] = lambda: False,
                 singer=None, can: Callable[[str, str], bool] = lambda deed, whole: False, clock=time.time,
                 steady=time.monotonic) -> None:
        self.log, self._lamp, self._clock, self._steady = log, lamp, clock, steady
        #: Исполнит ли устройство такую просьбу; вторым словом — вся фраза, вместе со сроком.
        self.can = can
        self.singer = singer  # station_song.Singer; без него будим мелодией
        self._path = base / "alarms.json"
        self.items: list = self._read()
        self.ringing: tuple = ()
        #: Список изменился: слова новых звонков пора озвучить заранее.
        self.fresh = True
        #: Последний ответ: в нём слова человека, и журнал хода их прячет.
        self.told = ""
        self._asks = False
        #: Показать ближайший таймер на лампе. Даёт хост, когда лампа есть.
        self.show: Callable[[], None] = lambda: None
        #: Что поставили последним и когда. И что остановили кнопкой.
        self._last: tuple = (None, float("-inf"))
        #: Что перечислили вслух, когда и спросили ли, какой отменить: «второй» — о них.
        self._listed: tuple = ((), float("-inf"), False)
        self._pressed: tuple = ((), float("-inf"))
        self._gap = clock() - steady()

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str) -> Optional[Order]:
        """Фраза человека → просьба или ``None``: решит модель. Пока звонит — ещё и ответ звонку."""
        now = self._now()
        song = self.singer.meant if self.singer else lambda named: ""
        reply = self._reply(text, named=bool(self.ringing)) if self.ringing or self._dozing() else None
        if reply and reply.do == "stop" and not self.ringing:
            reply = None  # звонок уже молчит, и «хватит» — не ему
        order = reply or self._nth_of(text) or asked(text, now, song, self.can)
        alarm, since = self._last
        if not order and alarm in self.items and self._steady() - since < UNDO_S and undone(text):
            order = Order("undo")
        if order and order.do in ("cancel", "list") and order.kind == "timer" and not self._of("timer"):
            return None  # таймер есть и у лампы, а «сколько осталось» бывает о чём угодно
        return order

    def _nth_of(self, text: str) -> Optional[Order]:
        """«Отмени второй» — после того, как их перечислили. На «скажи, что отменить» хватит и «второй»."""
        nth = _NTH.fullmatch(" ".join(words_of(text)))
        listed, since, asks = self._listed
        if not nth or not (nth["off"] or asks) or self._steady() - since > UNDO_S:
            return None
        place = {"пе": 0, "вт": 1, "тр": 2, "че": 3, "по": len(listed) - 1}[nth["which"][:2]]
        return Order("nth", text=_key(listed[place])) if place < len(listed) and listed[place] in self.items else None

    def answered(self, text: str) -> bool:
        """Это ответ звонку, хотя колонку и не назвали: «стоп», «ещё пять минут»."""
        return bool(self.ringing and self._reply(text))

    def _reply(self, text: str, named: bool = False) -> Optional[Order]:
        return hushed(text, self._now(), named, " ".join(alarm.text for alarm in self.ringing))

    def heard(self, button: bool = False) -> bool:
        """Человек услышал звонок — замолчать. Тот, что просили выключать кнопкой, слов не слушает. Все ли замолчали."""
        if button and self.ringing:
            self._pressed = self.ringing, self._steady()
        self.ringing = () if button else tuple(alarm for alarm in self.ringing if alarm.button)
        return not self.ringing

    def _dozing(self) -> tuple:
        """Что только что остановили кнопкой: «ещё пять минут» сразу после неё — просьба отложить этот звонок."""
        alarms, since = self._pressed
        return alarms if self._steady() - since < DOZE_S else ()

    def ask(self, question: str) -> str:
        """Переспросить: ответ человек скажет без имени (:meth:`asking`)."""
        self._asks = True
        return question

    def asking(self) -> bool:
        """Переспросили ли только что. Второй раз — уже нет."""
        asked_now, self._asks = self._asks, False
        return asked_now

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло. Пусто — говорить нечего. Попросили о другом — звонок услышан."""
        if order.do not in ("stop", "snooze"):
            self.heard()
        self.told = getattr(self, f"_{order.do}")(order)
        self.log(f"⏰ {order.do}: {quoted(self.told)}")
        return self.told

    def timer(self) -> Optional[tuple]:
        """Таймер, который кончится первым, а кончился — тот, что звонит: когда, секундами от 1970 года, и на сколько он
        поставлен. Нет такого — ``None``."""
        near = [alarm for alarm in self.ringing if alarm.kind == "timer"] or self._of("timer")
        return (near[0].when(), near[0].span) if near else None

    # ---------------------------------------------------------------- страница настроек

    def rows(self) -> list:
        """Что стоит, по порядку: (ключ для :meth:`drop`, как это назвать)."""
        return [(_key(alarm), _capital(self._title(alarm, left=True))) for alarm in self._of("")]

    def typed(self, text: str) -> str:
        """Просьба, написанная теми же словами, какими её говорят."""
        order = self.asked(text)
        if not order:
            return "Не понял. Напиши, как сказал бы вслух, и когда: «разбуди завтра в семь»."
        return self.do(order) or "Готово."

    def drop(self, key: str) -> str:
        """Снять один звонок по ключу."""
        gone = [alarm for alarm in self.items if _key(alarm) == key]
        if not gone:
            return "Этого уже нет."
        self._keep([alarm for alarm in self.items if alarm not in gone])
        self.log(f"⏰ снято со страницы: {quoted(self._title(gone[0]))}")
        return f"Отменил: {self._title(gone[0])}."

    # ---------------------------------------------------------------- список

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock()).replace(microsecond=0)

    def _of(self, kind: str) -> list:
        """Такие звонки по порядку; пусто — все."""
        return sorted((alarm for alarm in self.items if kind in ("", alarm.kind)), key=Alarm.when)

    def _read(self) -> list:
        try:
            rows = json.loads(self._path.read_text(encoding="utf-8"))
            # поле из версии поновее, с которой колонка откатилась, — не повод забыть весь список
            return [Alarm(**{name: row[name] for name in Alarm._fields if name in row}) for row in rows]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError) as exc:
            self.log(f"⏰ alarms.json не читается, начинаю с пустого: {exc}")
            return []

    def _keep(self, items: list) -> None:
        self.items, self.fresh = items, True
        try:
            keep_json(self._path, [alarm._asdict() for alarm in items])
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self.log(f"⏰ alarms.json не записан: {exc}")

    def _set(self, order: Order, said: str) -> str:
        """Поставить."""
        when = order.when
        if not when.after and self._now().year < YEAR:
            return "Не знаю, который час: без интернета я его ещё не сверил. Таймер поставить могу."
        if when.at <= self._now() and not when.after:
            return "Это время уже прошло. Назови другое."
        absolute = not when.after or when.after >= DAY
        alarm = Alarm(order.do, order.text, days=when.days, at=when.at.isoformat() if absolute else "",
                      due=0.0 if absolute else self._clock() + when.after,
                      span=when.after if order.do == "timer" else 0, dawn=order.dawn, song=order.song,
                      button=order.button)
        # такой же уже стоит — второго не нужно; был без рассвета, а теперь просят с ним — останется новый
        others = [old for old in self.items if not absolute or self._title(old) != self._title(alarm)]
        if len(others) >= MOST:
            return f"Больше {MOST} я не запомню. Отмени что-нибудь лишнее."
        self._keep([*others, alarm])
        self._last = alarm, self._steady()
        return said

    # ---------------------------------------------------------------- что умеет: просьба → ответ

    def _timer(self, order: Order) -> str:
        what = f" {order.text}" if _FOR.match(order.text) else f" «{order.text}»" if order.text else ""
        done = f"Таймер{what} на {span_words(order.when.after)} поставил."
        said = self._set(order, done)
        if said != done or not order.glass:
            return said
        if not self._lamp():
            return f"{said} Показал бы его на лампе, но самой лампы в сети я ещё не видел."
        self.show()
        return f"{said} Песочные часы — на лампе."

    def _alarm(self, order: Order) -> str:
        dawn = ", с рассветом на лампе" if order.dawn else ""
        lost = " Только самой лампы в сети я ещё не видел." if order.dawn and not self._lamp() else ""
        sung = ""
        if order.song and not self.singer:
            order, sung = order._replace(song=""), " Петь я сейчас не могу, разбужу мелодией."
        elif order.song:
            named = "" if order.song == ANY else f": «{self.singer.song(order.song).title}»"
            sung = f" Будить будет хор{named}."
        only = " Замолчу только от кнопки." if order.button else ""
        return self._set(order, f"Будильник поставил: {moment_words(order.when, self._now())}{dawn}.{sung}{only}{lost}")

    def _reminder(self, order: Order) -> str:
        how = "Буду напоминать" if order.when.days else "Напомню"
        return self._set(order, f"{how} {moment_words(order.when, self._now())}{_about(order.text)}.")

    def _deed(self, order: Order) -> str:
        how = "Буду делать" if order.when.days else "Сделаю"
        return self._set(order, f"{how} {moment_words(order.when, self._now())}: {order.text}.")

    def _list(self, order: Order) -> str:
        kin = self._of(order.kind)
        if not kin:
            return self._none(order.kind)
        if order.kind == "timer" and len(kin) == 1:
            return f"Ещё {self._left(kin[0])}."
        self._listed = tuple(kin), self._steady(), False
        told = [_capital(self._title(alarm, left=True)) for alarm in kin[:TOLD]]
        more = len(kin) - TOLD
        return ". ".join(told) + (f". И ещё {spelled(more, 'одно', 'два')}." if more > 0 else ".")

    def _cancel(self, order: Order) -> str:
        kin, now = self._of(order.kind), self._now()
        if not kin:
            return self._none(order.kind)
        day, rest = moment(Phrase(f"{order.text} в полдень"), now)
        if not order.text or order.kind != "alarm" or rest.words:  # не «завтра» и не «по будням», а «на самолёт»
            day = None
        meant = [alarm for alarm in kin if self._meant(alarm, order, day)]
        count, names = len(meant), ", ".join(self._title(alarm) for alarm in (meant or kin)[:TOLD])
        if not meant:
            return f"Такого нет. Стоит: {names}."
        if count > 1 and not order.every:
            self._listed, self._asks = (tuple(meant), self._steady(), True), True
            every = _NAMES[meant[0].kind][3]
            return f"Их {spelled(count)}: {names}. Скажи, который отменить, или «отмени все {every}»."
        if day and not day.days and meant[0].days:  # «не буди меня завтра» — а в остальные дни буди
            later = meant[0].after(meant[0].when())
            self._keep([later if alarm == meant[0] else alarm for alarm in self.items])
            return f"Этот раз пропущу. Следующий — {self._on(later._replace(days=''))}."
        self._keep([alarm for alarm in self.items if alarm not in meant])
        if count > 1:
            words = _NAMES[order.kind][:3] if order.kind else ("звонок", "звонка", "звонков")
            return f"Отменил {spelled(count)} {plural(count, *words)}."
        return f"Отменил: {names}."

    def _nth(self, order: Order) -> str:
        return self.drop(order.text)

    def _undo(self, _order: Order) -> str:
        alarm, _since = self._last
        self._keep([other for other in self.items if other != alarm])
        return f"Отменил: {self._title(alarm)}."

    def _cancel_all(self, order: Order) -> str:
        return self._cancel(order._replace(every=True))

    def _stop(self, _order: Order) -> str:
        """Человек услышал. Проснувшемуся утром — доброе утро."""
        woken = any(alarm.kind == "alarm" for alarm in self.ringing) and 4 <= self._now().hour < 12
        if not self.heard():
            return random.choice(PHRASES["button_only"])
        return random.choice(PHRASES["woken"]) if woken else ""

    def _snooze(self, order: Order) -> str:
        after = order.when.after
        due = self._clock() + after if after else order.when.at.timestamp()
        late = [alarm for alarm in self.ringing if not alarm.button] if self.ringing else self._dozing()
        again = [alarm._replace(due=due, at="", days="", dawn=False) for alarm in late]
        self._pressed = (), float("-inf")
        if again:
            self._keep([*self.items, *again])
        said = f"ещё {span_words(after)}" if after else f"разбужу {moment_words(order.when, self._now())}"
        return f"Хорошо, {said}." if self.heard() else random.choice(PHRASES["button_only"])

    # ---------------------------------------------------------------- как их назвать

    def _none(self, kind: str) -> str:
        if kind == "deed":
            return "Ничего не запланировано."
        return f"{_capital(_NAMES[kind][2])} нет." if kind else "Ни таймеров, ни будильников, ни напоминаний нет."

    def _on(self, alarm: Alarm) -> str:
        return moment_words(Moment(datetime.fromtimestamp(alarm.when()), alarm.days), self._now())

    def _title(self, alarm: Alarm, left: bool = False) -> str:
        """«таймер для пиццы», «будильник завтра в семь утра», «напоминание по средам в девять утра: вынести мусор»."""
        if alarm.kind == "timer":
            what = alarm.text if _FOR.match(alarm.text) else f"«{alarm.text}»" if alarm.text else ""
            name = f"таймер {what or 'на ' + span_words(alarm.span)}"
            return f"{name}: ещё {self._left(alarm)}" if left else name
        extras = ("с рассветом", alarm.dawn), ("с песней", alarm.song), ("только кнопкой", alarm.button)
        more = [word for word, on in extras if left and on]
        return " ".join((_NAMES[alarm.kind][0], self._on(alarm), ", ".join(more))).strip() + _about(alarm.text)

    def _left(self, alarm: Alarm) -> str:
        """Сколько осталось — с той точностью, с какой это говорят."""
        seconds = max(1, round(alarm.when() - self._clock()))
        step = 5 if seconds < 2 * MINUTE else MINUTE if seconds < 2 * HOUR else 5 * MINUTE
        return span_words(max(step, step * round(seconds / step)), left=True)

    def _meant(self, alarm: Alarm, order: Order, day: Optional[Moment]) -> bool:
        """О нём ли речь: по сроку таймера, по часу, по дню или по словам."""
        at = datetime.fromtimestamp(alarm.when())
        if order.when and alarm.kind == "timer":
            return alarm.span == order.when.after
        if order.when and (at.hour % 12, at.minute) != (order.when.at.hour % 12, order.when.at.minute):
            return False
        if day:
            return alarm.days == day.days if day.days else at.date() == day.at.date()
        told = _plain(alarm.text)
        return all(any(same(word, other) for other in told) for word in _plain(order.text) if word not in _SMALL)

    # ---------------------------------------------------------------- пора

    def tick(self) -> tuple:
        """Кому звонить сейчас, а делам — исполняться, и о чём сказать, что пропущено. Повторный переходит на
        следующий раз."""
        now = self._clock()
        self._follow(now)
        due = [alarm for alarm in self.items if alarm.when() <= now]
        if not due:
            return (), ()
        self._keep([later for alarm in self.items if (later := alarm.after(now) if alarm in due else alarm)])
        late = [alarm for alarm in due if now - alarm.when() > LATE_S]
        for alarm in late:
            self.log(f"⏰ пропущено, колонка была выключена: {quoted(self._title(alarm))}")
        missed = tuple(alarm for alarm in late if alarm.kind in ("reminder", "deed"))
        return tuple(alarm for alarm in due if alarm not in late), missed

    def dawning(self) -> list:
        """Пора ли лампе светать: через сколько секунд звонить каждому, кому пора. Один раз на звонок, и перезапуск
        колонки рассвета не начинает заново."""
        now = self._clock()
        early = [alarm for alarm in self.items
                 if alarm.dawn and now < alarm.when() <= now + DAWN_S and alarm.lit != alarm.when()]
        if early:
            self._keep([alarm._replace(lit=alarm.when()) if alarm in early else alarm for alarm in self.items])
        return [max(MINUTE, round(alarm.when() - now)) for alarm in early]

    def _follow(self, now: float) -> None:
        """Часы колонки сверились с сетью и прыгнули: «через десять минут» — это через десять минут, а не сразу."""
        gap = now - self._steady()
        jump, self._gap = gap - self._gap, gap
        if abs(jump) > JUMP_S and any(alarm.due for alarm in self.items):
            self.log(f"⏰ часы перевели на {jump:.0f} с, таймеры переставлены")
            self._keep([alarm._replace(due=alarm.due + jump) if alarm.due else alarm for alarm in self.items])

    def line(self, alarm: Alarm) -> str:
        """Что сказать, когда он звонит. Слова известны заранее: их успевают озвучить."""
        if alarm.kind == "timer":
            return f"{_capital(self._title(alarm))}: время вышло!"
        if alarm.kind == "alarm":
            at = datetime.fromtimestamp(alarm.when())
            said = f"{_capital(hour_words(at.hour, at.minute))}, {_GET_UP[at.toordinal() % len(_GET_UP)]}"
            return f"{said} {_capital(alarm.text)}." if alarm.text else said
        return f"Напоминаю{_about(alarm.text)}." if alarm.text else "Напоминаю, как договаривались."

    def missed(self, alarm: Alarm) -> str:
        return f"Пока я был выключен, пропустил {self._title(alarm)}."


# ------------------------------------------------------------------ тул модели

ALARM_TOOL = "alarm"
_DO = ("timer", "alarm", "reminder", "deed", "cancel", "cancel_all", "list")
ALARM_FACTS = (
    f"- Timers, alarms and reminders are yours to set: the `{ALARM_TOOL}` tool; never say you cannot, and never "
    "promise to wake or remind without calling it. One rings until the person says «стоп» (your name is not needed "
    "then) or presses any button; «ещё пять минут» puts it off. An alarm can be a strict one: only a button stops it. "
    "The same tool makes home devices act later by themselves («через час пропылесось», «в девять включи радио»). "
    "Asked whether you can, just say yes. There is no stopwatch.\n")


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "Timers, alarms and reminders of this speaker: it rings and speaks by itself at that moment, also without the "
        "internet. Call it whenever the person wants to be woken, reminded or told when some time has passed, however "
        "they put it («толкни меня в семь», «через двадцать минут скажи, что пора выходить»), wants a home device to "
        "do something later (`deed`), or asks about or cancels what is set, and say nothing yourself: the speaker does "
        "it and names the exact time. No time given — ask for it first, do not invent one.")
    return ALARM_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": list(_DO)},
        "when": {"type": "string", "description": (
            "In Russian. For `timer` how long: «10 минут», «полтора часа». For the others the moment, in "
            "one of these forms: «через 20 минут», «завтра в 7 утра», «в пятницу в 18:30», «25 декабря в 9 утра», "
            "«каждый день в 21:00», «по будням в 7:30», «по выходным в 11 утра», «по средам и пятницам в 19:00»; it "
            "repeats by days only. For `cancel` the time of the one to cancel, if it was named.")},
        "text": {"type": "string", "description": (
            "In Russian, without the time. For `reminder` what to say at that moment, addressing the person: "
            "«позвонить маме», «пицца в духовке», «про врача». For `deed` the order to the device, as if it were given "
            "now: «пропылесось на кухне», «включи лампу», «включи радио джаз». For `timer` and `alarm` what for, if "
            "named: «для пиццы», «самолёт в десять». For `cancel` words of the one to cancel.")},
        "kind": {"type": "string", "enum": list(_NAMES),
                 "description": "For `cancel`, `cancel_all` and `list`: which sort; omit for all of them."},
        "dawn": {"type": "boolean", "description": (
            "For `alarm`: true — the lamp also rises like the sun for ten minutes before it. Only if the person asks "
            "for light or a sunrise.")},
        "sing": {"type": "boolean", "description": (
            "For `alarm`: true — it also wakes with a song, which you sing as a whole choir. Only if the person asks "
            "for a song or a choir.")},
        "song": {"type": "string", "description": (
            "For `alarm`: that song, if named: its real title («Калинка», «Bohemian Rhapsody»), its author or its "
            "kind («новогодняя»).")},
        "button": {"type": "boolean", "description": (
            "For `alarm`: true — words do not stop it, only a button on the speaker. Only if the person asks for a "
            "strict alarm or one that cannot be turned off half asleep.")},
    }}, "action.local", "say"


def order_of(args: dict, now: datetime) -> Optional[Order]:
    """Вызов тула → просьба. Время не разобрать — ``None``."""
    do, kind = str(args.get("do") or ""), str(args.get("kind") or "")
    said, text = str(args.get("when") or "").strip(), str(args.get("text") or "").strip(" .")
    if do in ("list", "cancel_all") or do == "cancel" and not said:
        return Order(do, text=text, kind=kind)
    sort = kind if do == "cancel" else do
    if sort == "timer":
        span = next(spans(Phrase(f"{said} минут" if said.isdigit() else said).line), None)
        when = Moment(now + timedelta(seconds=span.seconds), after=span.seconds) if span else None
    else:
        when = _moment(said, now, sort == "alarm")
    alarm = do == "alarm"
    return Order(do, when, text, kind, dawn=alarm and args.get("dawn") is True,
                 button=alarm and args.get("button") is True) if when else None


def _song_of(args: dict, singer) -> tuple:
    """Какой песней будить и чего не нашлось: ``(ключ, что об этом сказать)``. Без песни ключ пустой."""
    name = str(args.get("song") or "").strip(" .«»")
    if args.get("do") != "alarm" or not (name or args.get("sing") is True):
        return "", ""
    if not singer or not song_named(words_of(name)):
        return ANY, ""
    key = singer.meant(name) or singer.choose(piece=name) or singer.choose(by=name)
    return (key, "") if key else (ANY, f" Нот «{name}» у меня нет, спою другую.")


def _moment(said: str, now: datetime, waking: bool) -> Optional[Moment]:
    exact = re.fullmatch(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d)(?::\d\d)?", said)
    if exact:
        return Moment(datetime.fromisoformat(f"{exact[1]}T{exact[2]}"))
    for form in (said, f"в {said}", f"через {said}"):  # «7» и «20 минут» — тоже ответ на «когда»
        when, _ = moment(Phrase(form), now, waking)
        if when:
            return when
    return None


def install_tool(stand, alarms: Alarms) -> None:
    """Обработчик тула: человеку отвечает сама колонка (``say``), а не модель."""

    def alarm(args: dict) -> tuple:
        if args.get("do") not in _DO:
            return False, {"status": "rejected", "detail": f"будильник не умеет «{args.get('do')}»"}
        order = order_of(args, alarms._now())  # noqa: SLF001
        if order and order.do == "deed" and not alarms.can(order.text, ""):
            alarms.log(f"⏰ дело не понятно: {quoted(order.text)}")
            return True, {"status": "done", "say": "Такого в назначенный час я сделать не смогу. Могу напомнить."}
        if order:
            song, missing = _song_of(args, alarms.singer)
            return True, {"status": "done", "say": alarms.do(order._replace(song=song)) + missing}
        alarms.log(f"⏰ время не разобрано: {quoted(str(args))}")  # отказ тула ядро произнесло бы как «Не вышло.»
        if "кажд" in str(args.get("when")).lower():
            question = "Повторять умею по дням: каждый день, по будням, по средам. В какие дни и во сколько?"
        elif args["do"] == "timer":
            question = "Не понял, на сколько. На сколько минут поставить таймер?"
        else:
            question = "Не понял, на какое время. На когда поставить?"
        return True, {"status": "done", "say": alarms.ask(question)}

    setattr(stand.tools, f"_t_{ALARM_TOOL}", alarm)
