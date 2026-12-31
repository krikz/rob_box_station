"""Лампа под то, что вокруг: раз в несколько минут колонка сама придумывает новую картинку и молча её рисует.

Идёт передача — о том, что в ней говорят или поют прямо сейчас: последние секунды собственного звука уходят в
распознавание. Музыка с телефона — по названию песни. Не играет ничего — о чём говорили рядом, а тихо — о времени года и
суток. Попросили о чём-то одном («меняй новогодние картинки») — только о нём.

Просьбы («обновляй лампу раз в пять минут», «рисуй то, что играет», «больше не меняй») разбирает ``station_lamp_ask``,
рисует ``station_light``, здесь — что вокруг, что нарисовать и когда."""

from __future__ import annotations

import audioop
import collections
import os
import threading
import time
from datetime import datetime
from typing import Callable, Optional

import station_deepseek
from station_lamp import LampError
from station_media import BOOK, NOISE, PODCAST, RADIO, SONG, TALE
from station_player import RATE
from station_stand import PARTS_OF_DAY
from station_when import HOUR, MINUTE, date_words, span_words
from station_words import quoted

#: Перезапустилась сама, обновившись, — рисует дальше: раз в сколько минут просили и о чём. Выключили из розетки — забыла.
AGAIN = "RBX_FOLLOW_AGAIN"
#: Раз в сколько минут, если не сказали, — под то, что вокруг, и на одну тему; и реже какого срока — уже не «обновляй».
USUAL_MIN, THEME_MIN, MOST_MIN = 5, 3, 720
#: Столько тихо и никто с колонкой не говорит — рисовать не для кого.
IDLE_S = 3 * HOUR
#: Лампа занята рисунком, который попросил человек, — подождать; не отвечает столько раз подряд — её нет.
BUSY_S, LOST_TIMES = 30.0, 3
#: Сколько прошлых картинок не повторять.
REMEMBER = 24
#: Сколько последних кусков звука по 0,1 с хранить и меньше скольких распознавать незачем; частота распознавания.
BLOCKS, FEW, STT_RATE = 250, 50, 16000
#: Сколько знаков услышанного показать модели, сколько прошлых кусков той же передачи и сколько фраз, сказанных рядом.
SAID_MOST, EARLIER, TALK = 700, 2, 5
_KINDS = {RADIO: "радио", PODCAST: "подкаст", BOOK: "книга", TALE: "сказка", SONG: "песня", NOISE: "шум"}

RULES = """Ты придумываешь картинки для лампы: светящейся трубки 32×16 точек. Она стоит рядом с человеком и сама меняет
картинку под то, что он слушает или о чём говорит. Тебе присылают, что сейчас вокруг. Ответь одной строкой: что
нарисовать, по-русски, до восьми слов, без кавычек и пояснений.

Выбери одно главное: героя, предмет или место, о котором речь прямо сейчас, — и дай ему дело: кит пускает фонтан в
океане, повар подбрасывает блин, рыцарь скачет к замку. Мелочей и надписей на лампе не видно.
Важнее всего то, что слышно сейчас, потом — название передачи или песни, потом — разговор рядом; время года и суток —
только если больше ничего нет.
«Просили» — рисуй только об этом, но тему бери широко: новогодние картинки — это сказочные герои, звери, игрушки, угощение,
каток, салют, город в огнях, зимний лес. Каждый раз другой герой, другое дело и другое место.
Песня — её герой или место, а слов в ней нет — огни, волны или эквалайзер в её настроении.
Речь отвлечённая — вещь, по которой её узнают: о деньгах — копилка, о спорте — мяч, о программах — робот за ноутбуком.
Банка, министерства, процента и графика не нарисовать: назови зверя, человека, предмет или место.
Слова записаны на слух, с ослышками: странное слово среди понятных пропусти.
Войну, смерть, болезнь, беду, политику и политиков не рисуй: возьми погоду, природу или спокойный вид.
Не повторяй того, что уже нарисовано: ни героя, ни места."""


class Around:
    """Что вокруг колонки — строками для модели."""

    def __init__(self, player, words: Optional[Callable[[bytes], str]], phone: Callable[[], str],
                 talk: Callable[[], list], log: Callable[[str], None],
                 now: Callable[[], datetime] = datetime.now) -> None:
        """``words`` — распознать звук (s16le моно 16 кГц), ``phone`` — что играет на телефоне, ``talk`` — о чём
        говорили рядом в последние минуты."""
        self._player, self._words, self._phone, self._talk = player, words, phone, talk
        self._log, self._now = log, now
        self._show = None
        self._earlier: collections.deque = collections.deque(maxlen=EARLIER)

    def listen(self, on: bool) -> None:
        """Хранить последние секунды звука — только пока просят рисовать под него."""
        if self._player:
            self._player.tap = collections.deque(maxlen=BLOCKS) if on else None
        self._earlier.clear()

    def seen(self, theme: str = "") -> tuple:
        """Строки и есть ли вокруг живое: что-то играет или рядом говорят. ``theme`` — о чём просили рисовать: тогда
        слушать незачем."""
        now = self._now()
        today = f"Сейчас {date_words(now.date())}, {PARTS_OF_DAY[now.hour // 6]}."
        if theme:
            return [today, f"Просили: «{theme}»."], bool(self._player and self._player.playing or self._talk())
        alive = [*self._playing(), *self._on_phone(), *self._talked()]
        return [today, *alive], bool(alive)

    def _playing(self) -> list:
        player = self._player
        if not player or not player.playing or player.show is None:
            return []
        show, song = player.show, player.song
        if show != self._show:
            self._show = show
            self._earlier.clear()
        name = song if show.kind == RADIO else player.item.title
        lines = [f"Играет {_KINDS[show.kind]} «{show.title}»" + (f": «{name}»." if name else ".")]
        said = self._heard()
        if said:
            lines.append(f"Слышно сейчас: «{said}»")
            if self._earlier:
                lines.append("Слышно было раньше: " + " ".join(f"«{one}»" for one in self._earlier))
            self._earlier.append(said)
        return lines

    def _heard(self) -> str:
        """О чём говорит сама колонка. Не распозналось — хватит названий."""
        blocks = list(self._player.tap or ())
        if self._words is None or len(blocks) < FEW:
            return ""
        sound = audioop.ratecv(b"".join(blocks), 2, 1, RATE, STT_RATE, None)[0]
        return self._asked(self._words, sound)[-SAID_MOST:]

    def _on_phone(self) -> list:
        track = self._asked(self._phone)
        return [f"С телефона играет «{track}»."] if track else []

    def _talked(self) -> list:
        said = self._talk()[-TALK:]
        return ["Рядом говорили: " + " ".join(f"«{one}»" for one in said)] if said else []

    def _asked(self, source: Callable[..., str], *args) -> str:
        """Облако или телефон не ответили — рисуем по остальному."""
        try:
            return source(*args).strip()
        except Exception as exc:  # noqa: BLE001 — у распознавания и BlueZ их десяток
            self._log(f"💡 не узнала, что играет: {type(exc).__name__}: {exc}")
            return ""


class Follow:
    """Кто меняет картинки. Просьба — :meth:`every`, рисует свой поток."""

    def __init__(self, light, around: Around, think: Callable[[str], str], log: Callable[[str], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._light, self._around, self._think, self._log, self._clock = light, around, think, log, clock
        self._period = self._due = self._alive = 0.0
        self._first, self._lost, self._theme = False, 0, ""
        self._drawn: collections.deque = collections.deque(maxlen=REMEMBER)
        self._wake, self._thread = threading.Event(), None

    @property
    def on(self) -> bool:
        return self._period > 0

    @property
    def told(self) -> str:
        """Что она делает сама — модели разговора: по описанию тула видно, что умеет, а не что делает сейчас."""
        last = f", the last one — «{self._drawn[-1]}»" if self._drawn else ""
        about = f"as asked: «{self._theme}»" if self._theme else "after what plays and what is said nearby"
        return (f"every {round(self._period / MINUTE)} min you yourself draw a new picture on the lamp, {about}{last}; "
                "«больше не меняй» stops it") if self.on else ""

    def every(self, minutes: Optional[int] = None, theme: str = "") -> str:
        """Раз в столько минут, первую — сразу; 0 — больше не менять. ``theme`` — только об этом: «новогодние картинки».
        Что сказать человеку."""
        usual = THEME_MIN if theme else USUAL_MIN
        was, minutes = self.on, usual if minutes is None else min(minutes, MOST_MIN)
        self._period, self._first, self._lost, self._theme = minutes * MINUTE, True, 0, theme
        self._due = self._alive = self._clock()
        os.environ[AGAIN] = f"{minutes} {theme}".strip()
        self._around.listen(minutes > 0 and not theme)
        if minutes and self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        self._wake.set()
        if not minutes:
            return "Хорошо, картинку больше не меняю." if was else "Я её сам и не меняю."
        if theme:
            return f"Хорошо: {theme}, новая — раз в {span_words(minutes * MINUTE)}. Первую рисую сейчас."
        return f"Хорошо, раз в {span_words(minutes * MINUTE)} буду рисовать под то, что слышу. Первую рисую сейчас."

    def _run(self) -> None:
        while True:
            self._wake.wait(self.turn())
            self._wake.clear()

    def turn(self) -> Optional[float]:
        """Пора — нарисовать. Ответ — сколько ещё ждать; ``None`` — пока не попросят."""
        if self._left() == 0:
            self._due = self._clock() + self._period
            try:
                self._draw()
                self._lost = 0
            except LampError as exc:
                self._log(f"💡 лампа не отвечает: {exc}")
                self._lost += 1
                if self._lost >= LOST_TIMES:
                    self._end("лампы нет в сети")
            except Exception as exc:  # noqa: BLE001 — у провайдера модели их десяток: сеть, ключ, лимит
                self._log(f"💡 сама не придумала: {type(exc).__name__}: {exc}")
        return self._left()

    def _left(self) -> Optional[float]:
        return max(0.0, self._due - self._clock()) if self.on else None

    def _draw(self) -> None:
        lines, alive = self._around.seen(self._theme)
        if alive:
            self._alive = self._clock()
        elif self._clock() - self._alive > IDLE_S:
            self._end("давно тихо")
            return
        if self._drawn:
            lines.append("Уже нарисовано: " + "; ".join(self._drawn) + ".")
        what = " ".join(self._think("\n".join(lines)).split()).strip(" .«»\"")
        if not (what and self.on):  # пока думала, могли и передумать
            return
        why = self._light.paint(what, wake=self._first)
        if why == "busy":
            self._due = self._clock() + BUSY_S
        elif why == "off":
            self._end("лампу погасили")
        elif not why:
            self._first = False
            self._drawn.append(what)
            self._log(f"💡 нарисовала сама: {quoted(what)}")

    def _end(self, why: str) -> None:
        self.every(0)
        self._log(f"💡 больше не рисую сама: {why}")


def open_follow(light, around: Around, log: Callable[[str], None]) -> Optional[Follow]:
    """``None`` — придумывать картинки некому: нет ключа ни MiniMax, ни DeepSeek."""
    think = station_deepseek.asker(RULES, timeout=20, temperature=1.0, max_tokens=100)
    follow = Follow(light, around, think, log) if think else None
    minutes, _, theme = (os.environ.get(AGAIN) or "0").partition(" ")
    if follow and int(minutes):
        follow.every(int(minutes), theme)
    return follow
