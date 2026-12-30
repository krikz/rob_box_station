"""Громкость словами: «поставь 80», «давай на всю», «плавно прибавляй, за минуту» — решает код (ADR-0148).

30.12 на «ну давай до 80» и «давай на всю теперь» модель дважды сказала «поднимаю» и ничего не сделала: ядро даёт ей тул
громкости, только когда громкость названа словом, а во второй фразе разговора её уже не называют. «Громче» и «тише» без
числа по-прежнему решает ядро."""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, NamedTuple, Optional

from station_when import MINUTE, Phrase, span_words, spans
from station_words import VALUES, numeral, words_of

#: Чьим делом это видит модель в разговоре.
VOLUME_TOOL = "set_volume"
#: Столько после слов о громкости «до 80», «на всю» и «ещё» — о ней.
NEAR_S = 180.0
#: Плавно — это за сколько, когда не сказано; дольше часа — не громкость, а оговорка.
SMOOTH_S, LONGEST_S = MINUTE, 60 * MINUTE
#: «Прибавь» и «ещё» — на столько процентов, как кнопка.
STEP = 13
#: Докуда вести плавно, когда не сказано: сперва не до предела.
_UPWARDS, _DOWNWARDS = (80, 100), (20, 0)

_SENSE = re.compile("|".join(f"(?P<{sense}>{words})" for sense, words in {
    "sound": r"громкост\w+|звук\w{0,2}",
    "louder": r"(?:по)?громче",
    "quieter": r"(?:по)?тише",
    "up": r"(?:прибав|добав)(?:ь|ьте|ляй|ляйте|ить)|увелич(?:ь|ьте|ивай|ивайте|ить)|подн(?:ими|имите|имай|имайте|ять)|"
          r"повы(?:сь|сьте|шай|шайте|сить)|(?:по)?больше",
    "down": r"убав(?:ь|ьте|ляй|ляйте|ить)|уменьш(?:и|ите|ай|айте|ить)|сни(?:зь|зьте|жай|жайте|зить)|"
            r"опус(?:ти|тите|кай|кайте|тить)|(?:по)?меньше",
    "smooth": r"плавн(?:о|енько|ее)|постепенно|потихоньку|помаленьку|понемногу|медленно",
    "most": r"всю|полную|максимум|максимал\w+|упора|предела",
    "half": r"половин\w+|(?:на|в)половину|в?полгромкости",
    "least": r"минимум|минимальн\w+",
    "again": "еще",
    "enough": "хватит|достаточно|довольно|хорош|оставь(?:те)?",
    "what": r"музык\w+|радио|песн\w+|мелоди\w+|голос\w*",
}.items()))
_FILLERS = frozenset(
    "а и ну ка же да ты на до по в во за у с со мне нам это эту его ее так там тут теперь сейчас уже все пожалуйста "
    "можешь можете можно нужно надо давай давайте сделай сделайте сделать делай делайте поставь поставьте поставить "
    "ставь установи установите выставь верни вруби врубай выкрути выкручивай чуть чуточку немного немножко лучше "
    "тогда потом пусть пускай будет супер класс отлично хорошо ладно окей ок молодец спасибо катушку процент процента "
    "процентов колонку колонки колонка себя свою свой".split())
#: «На протяжении минуты», «в течение часа»: без числа срок так не называют, а здесь это «за минуту».
_OVER = re.compile(r"(?:на протяжении|в течени[еи])(?: целой| целого)?(?: (?P<one>минуты|секунды|часа)(?!\w))?")
_ONE = {"минуты": "минуту", "секунды": "секунду", "часа": "час"}
#: Замолчать просят её саму или радио — это не к громкости, но и прибавлять уже незачем.
_HUSH = frozenset("стоп стой замолчи помолчи тихо выключи останови остановись пауза".split())


class Wish(NamedTuple):
    """Какой громкости быть, в процентах, и за сколько секунд к ней прийти; 0 — сразу. ``percent`` −1 — оставить, какая
    есть."""

    percent: int
    seconds: int = 0


class Said(NamedTuple):
    """Разобранная фраза: смыслы, числа и за сколько просят; ``open`` — в ней есть и другое."""

    senses: frozenset
    numbers: tuple
    seconds: int
    about: str  # слово перед числом: «прибавь на 10» — на столько, «до 10» — до этого
    open: bool


def _lasting(text: str) -> tuple:
    """За сколько просят и остальные слова: «плавно, за полторы минуты» → 90 и «плавно за». «Через минуту» и «на
    минуту» — не за сколько, а когда: ``None``."""
    line = _OVER.sub(lambda over: f"за {_ONE.get(over['one'] or '', '')}".strip(),
                     text.lower().replace("ё", "е").replace("пол громкости", "полгромкости"))
    phrase = Phrase(line)
    span = next(spans(phrase.line), None)
    if not span:
        return 0, line
    return (None, line) if span.link else (span.seconds, phrase.cut(span.start, span.end).spoken())


def understood(text: str) -> Optional[Said]:
    """Фраза о громкости по смыслам или ``None``: срок в ней — не про громкость."""
    seconds, rest = _lasting(text)
    if seconds is None:
        return None
    words = words_of(rest)
    numbers = tuple(int(word) if word.isdigit() else VALUES[word] for word in words if word.isdigit() or word in VALUES)
    others = [word for word in words if not (word.isdigit() or word in VALUES)]
    found = [_SENSE.fullmatch(word) for word in others if word not in _FILLERS]
    senses = {match.lastgroup for match in found if match}
    if any(word.endswith("полгромкости") for word in others):
        senses.add("sound")
    before = [one for one, other in zip(words, words[1:]) if other.isdigit() or other in VALUES]
    return Said(frozenset(senses), numbers, seconds, before[0] if before else "", not all(found))


def _number(numbers: tuple) -> Optional[int]:
    """«Восемьдесят пять» — одно число, «с 50 до 80» и «300» — не громкость."""
    if len(numbers) == 2 and not numbers[0] % 10 and 0 < numbers[1] < 10 < numbers[0] < 100:
        numbers = (sum(numbers),)
    return numbers[0] if len(numbers) == 1 and numbers[0] <= 100 else None


class Loud:
    """Громкость колонки по словам. ``percent`` — какая сейчас; ``put(проценты, запомнить ли)`` — поставить."""

    def __init__(self, percent: Callable[[], int], put: Callable[[int, bool], object], log: Callable[[str], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._percent, self._put, self._log, self._clock = percent, put, log, clock
        self._at, self._way = float("-inf"), 1
        self._stop: Optional[threading.Event] = None

    def moving(self) -> bool:
        """Меняет ли громкость плавно прямо сейчас."""
        return bool(self._stop and not self._stop.is_set())

    def asked(self, text: str, aside: bool = False) -> Optional[Wish]:
        """Фраза без имени колонки → какой громкости быть, или ``None``: решит ядро. ``aside`` — «на всю» и «до 80»
        сейчас скорее о другом: о лампе или телевизоре."""
        if self.moving() and _HUSH & set(words_of(text)):
            self.leave()
            return None
        said = understood(text)
        named = bool(said and said.senses & {"sound", "louder", "quieter"})
        near = not aside and self._clock() - self._at < NEAR_S
        if not said or not named and (said.open or "what" in said.senses or not near):  # «радио 100» — это станция
            self._at = float("-inf")  # заговорили о другом — «ещё» уже не о громкости
            return None
        self._at = self._clock()
        self._way = -1 if said.senses & {"quieter", "down"} else 1 if said.senses & {"louder", "up"} else self._way
        return None if said.open else self._wish(said, named)

    def _wish(self, said: Said, named: bool) -> Optional[Wish]:
        senses, now = said.senses, self._percent()
        if "enough" in senses:
            return Wish(-1) if self.moving() else None
        moved = senses & {"up", "louder", "down", "quieter"}
        smooth = said.seconds or ("smooth" in senses) * SMOOTH_S
        level = 100 if "most" in senses else 50 if "half" in senses else 0 if "least" in senses else None
        if said.numbers:
            level = _number(said.numbers)
            if level is None:
                return None
            if moved and said.about == "на" and 0 <= now + self._way * level <= 100:
                level = now + self._way * level
        elif level is None and moved and smooth:
            first, last = _UPWARDS if self._way > 0 else _DOWNWARDS
            level = first if (first - now) * self._way > 10 else last
        elif level is None and not named and (moved or "again" in senses):  # «ещё», «прибавь»: ядро не поймёт, о чём
            level = max(0, min(100, now + self._way * STEP))
        return Wish(level, min(int(smooth), LONGEST_S)) if level is not None else None

    def do(self, wish: Wish) -> str:
        """Исполнить и сказать, что вышло."""
        self.leave()
        now = self._percent()
        if wish.percent < 0:
            self._put(now, True)
            return f"Оставляю {numeral(now)}."
        self._way = 1 if wish.percent > now else -1 if wish.percent < now else self._way
        if wish.percent == now:
            return f"Громкость и так {numeral(now)}."
        if not wish.seconds:
            self._put(wish.percent, True)
            return "Громкость на всю." if wish.percent == 100 else f"Громкость {numeral(wish.percent)}."
        self._stop = threading.Event()
        threading.Thread(target=self._lead, args=(now, wish, self._stop), name="loud", daemon=True).start()
        return (f"{'Прибавляю' if wish.percent > now else 'Убавляю'} плавно: за {span_words(wish.seconds)} будет "
                f"{numeral(wish.percent)}.")

    def leave(self) -> None:
        """Больше не вести: громкость остаётся, какой стала."""
        if self._stop:
            self._stop.set()

    def _lead(self, start: int, wish: Wish, stop: threading.Event) -> None:
        """Вести громкость к просимой. Её тронули — кнопкой, словом или со страницы — дальше не ведём."""
        began, last = self._clock(), start
        pause = max(0.5, wish.seconds / abs(wish.percent - start))
        while not stop.wait(pause):
            if self._percent() != last:
                self._log(f"🔈 громкость сменили на {self._percent()} %: дальше не веду")
                break
            share = min(1.0, (self._clock() - began) / wish.seconds)
            now = round(start + (wish.percent - start) * share)
            if now != last or share >= 1:
                self._put(now, share >= 1)
                last = self._percent()
            if share >= 1:
                self._log(f"🔈 громкость плавно: {start} → {wish.percent} % за {wish.seconds} с")
                break
        stop.set()
