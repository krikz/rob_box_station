"""Звонок: мелодия и слова, потом тишина — послушать, не скажет ли человек «стоп», — и так, пока не услышат.

Поверх звонка колонка слышит только своё имя и «стоп» (:mod:`station_over`), и не всякий раз. Поэтому звонит кругами,
а заговорил человек посреди паузы — ждёт, что он скажет. Что звонит и до каких пор, знает :mod:`station_alarm`; всё
нужное для звонка лежит на колонке: мелодию считает код, слова озвучены заранее."""

from __future__ import annotations

import asyncio
import hashlib
import math
import time
from array import array
from pathlib import Path
from typing import Awaitable, Callable, NamedTuple, Optional

from station_alarm import Alarms
from station_offline import RATE, OfflinePhrases
from station_words import quoted

#: Как часто смотрим на часы.
TICK_S = 0.5
#: Человек заговорил в паузу — новый круг ждёт его слов и ответа на них, но не дольше: телевизор не умолкает.
PATIENCE_S = 8.0
#: Слова скольких ближайших звонков озвучены заранее и как часто проверяем, что все на месте.
SPOKEN, CHECK_S = 8, 60.0
#: Столько звонит будильник, который замолкает только от кнопки: его ставят те, кто выключает звонок во сне.
STRICT_S = 1800.0


class Manner(NamedTuple):
    """Как звонит: ноты (когда, частота), громкость по кругам (последняя — до конца), пауза и сколько звонит, с;
    с какого круга и через сколько кругов повторяет слова."""

    notes: tuple
    gains: tuple
    pause: float
    lasts: float
    says: tuple


#: Чем раньше в списке, тем важнее: звонят вместе — мелодия у них первая.
MANNERS = {
    # будит издалека: негромко, без слов, потом громче
    "alarm": Manner(((0.0, 784), (0.25, 1047), (0.5, 1319), (0.75, 1568), (1.0, 2093)),
                    (0.1, 0.2, 0.4, 0.7, 1.0), 4.0, 600.0, (1, 2)),
    "timer": Manner(((0.0, 1047), (0.12, 1319), (0.24, 1568), (0.36, 2093)), (0.5, 1.0), 4.0, 180.0, (0, 3)),
    "reminder": Manner(((0.0, 1319), (0.35, 1047)), (0.4,), 10.0, 60.0, (0, 1)),
}
#: Призвуки металлической пластинки: во сколько раз выше ноты, какой доли громкости, за сколько секунд стихают в e раз.
_OVERTONES = ((1.0, 1.0, 0.25), (2.76, 0.4, 0.12), (5.4, 0.15, 0.05))
#: Сколько звенит последняя нота. Дольше нельзя: пока звенит, колонка плохо слышит «стоп».
_TAIL_S, _PEAK = 0.9, 28000


def chime(notes: tuple) -> bytes:
    """Мелодия на металлофоне, s16le: каждая нота — несколько затухающих колебаний."""
    size = int(RATE * (notes[-1][0] + _TAIL_S))
    out = array("d", bytes(8 * size))
    for start, pitch in notes:
        for ratio, share, fade in _OVERTONES:
            turn, shrink = 2 * math.pi * pitch * ratio / RATE, math.exp(-1 / (fade * RATE))
            now, last = share * math.sin(turn), 0.0
            ahead, back = 2 * shrink * math.cos(turn), -shrink * shrink
            first = int(start * RATE)
            for place in range(first, min(size, first + int(5 * fade * RATE))):
                out[place] += now
                now, last = ahead * now + back * last, now
    quiet = RATE // 20
    for place in range(quiet):  # остаток звона гаснет, а не обрывается щелчком
        out[size - 1 - place] *= place / quiet
    loudest = max(map(abs, out))
    return array("h", (int(_PEAK * value / loudest) for value in out)).tobytes()


def _louder(pcm: bytes, gain: float) -> bytes:
    import audioop  # noqa: PLC0415  (в 3.12 ещё есть, как и в station_host)

    return audioop.mul(pcm, 2, gain)


def _key(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]


class Bell:
    """Звонит по списку ``alarms`` через динамик ``live``. ``synth`` — озвучить слова, ``heard`` — человек говорит или
    его слова ещё разбираются, ``calling`` — идёт разговор по телефону, ``loud`` — звонок начался или кончился,
    ``dawn`` — пусть лампа светает столько секунд (ждёт сети, поэтому в своём потоке), ``sing`` — начать песню,
    которая будит: ключ и громкость → название и песня, ``deed`` — исполнить просьбу, чей час настал."""

    def __init__(self, alarms: Alarms, live, folder: Path, log: Callable[[str], None], *,
                 synth: Callable[[str, str], Awaitable[bytes]], heard: Callable[[], bool] = lambda: False,
                 calling: Callable[[], bool] = lambda: False, loud: Callable[[bool], None] = lambda on: None,
                 dawn: Callable[[int], object] = lambda seconds: None,
                 sing: Optional[Callable[[str, float], tuple]] = None,
                 deed: Optional[Callable[[str], Awaitable[None]]] = None,
                 clock: Callable[[], float] = time.monotonic, pause=asyncio.sleep) -> None:
        self._alarms, self._live, self._log = alarms, live, log
        self._synth, self._heard, self._calling, self._loud, self._dawn = synth, heard, calling, loud, dawn
        self._sing, self._deed, self._deeds = sing, deed, set()
        self._clock, self._pause = clock, pause
        self._spoken = OfflinePhrases(folder, log, {})
        self._chimes: dict = {}
        self._making: Optional[asyncio.Future] = None
        self._rising: Optional[asyncio.Future] = None
        self._check_at = 0.0

    async def run(self) -> None:
        """Смотреть на часы, пока жив хост."""
        while True:
            try:
                await self.look()
            except Exception as exc:  # noqa: BLE001 — сбой одного звонка не отменяет остальных
                self._log(f"⏰ звонок упал: {type(exc).__name__}: {exc}")
                self._alarms.ringing = ()
            await self._pause(TICK_S)

    async def look(self) -> None:
        """Пора — звонить; разговор по телефону звонком не перебиваем."""
        self._make_ready()
        for seconds in self._alarms.dawning():
            self._rising = asyncio.ensure_future(asyncio.to_thread(self._dawn, seconds))
        if self._calling():
            return
        due, missed = self._due()
        for alarm in missed:
            self._live.speak(self._alarms.missed(alarm))
        if due:
            await self._ring(due)

    def _due(self) -> tuple:
        """Кому звонить и что пропущено. Дела не звонят: их исполняют рядом, и звонку они не мешают."""
        due, missed = self._alarms.tick()
        for alarm in due:
            if alarm.kind == "deed" and self._deed:
                self._log(f"⏰ пора: {quoted(alarm.text)}")
                task = asyncio.ensure_future(self._do(alarm.text))
                self._deeds.add(task)
                task.add_done_callback(self._deeds.discard)
        return tuple(alarm for alarm in due if alarm.kind != "deed"), missed

    async def _do(self, text: str) -> None:
        try:
            await self._deed(text)
        except Exception as exc:  # noqa: BLE001 — сбой одного дела не отменяет остальных
            self._log(f"⏰ дело не вышло: {type(exc).__name__}: {exc}")

    # ---------------------------------------------------------------- заранее

    def _make_ready(self) -> None:
        """Список изменился или пора проверить — озвучить слова в фоне."""
        if (self._alarms.fresh or self._clock() >= self._check_at) and (not self._making or self._making.done()):
            self._alarms.fresh, self._check_at = False, self._clock() + CHECK_S
            self._making = asyncio.ensure_future(self._prepare())

    async def _prepare(self) -> None:
        rings = [alarm for alarm in self._alarms.items if alarm.kind != "deed"]
        nearest = [*self._alarms.ringing, *sorted(rings, key=lambda alarm: alarm.when())[:SPOKEN]]
        self._spoken.phrases = {_key(line): [line] for line in map(self._alarms.line, nearest)}
        if nearest:
            await self._melodies()
        await self._spoken.refresh(self._synth, self._live.voice() or "")
        self._spoken.prune()

    async def _melodies(self) -> dict:
        """Мелодии звонков: на колонке их счёт занимает секунды, поэтому один раз и в своём потоке."""
        if not self._chimes:
            self._chimes = await asyncio.to_thread(lambda: {kind: chime(way.notes) for kind, way in MANNERS.items()})
        return self._chimes

    # ---------------------------------------------------------------- пора

    async def _ring(self, due: tuple) -> None:
        self._log(f"⏰ звоню: {quoted(' '.join(map(self._alarms.line, due)))}")
        if self._live.performing():  # песню можно спеть ещё раз, а пиццу спасти — только сейчас
            self._live.stop()
        self._alarms.ringing, began, turn = due, self._clock(), 0
        chimes = await self._melodies()
        self._loud(True)
        try:
            while self._alarms.ringing:
                kind = next(kind for kind in MANNERS if any(alarm.kind == kind for alarm in self._alarms.ringing))
                manner = MANNERS[kind]
                strict = any(alarm.button for alarm in self._alarms.ringing)
                if self._calling() or self._clock() - began > (STRICT_S if strict else manner.lasts):
                    self._log("⏰ никто не ответил, замолкаю")
                    break
                if strict and turn:
                    self._loud(True)  # «громкость ноль» спросонья его тоже не остановит
                gain = manner.gains[min(turn, len(manner.gains) - 1)]
                first, every = manner.says
                says = turn >= first and (turn - first) % every == 0
                self._live.sound(_louder(chimes[kind], gain) + (self._words() if says else b""), "звонок")
                if says:
                    await self._song(gain)
                await self._live.played()
                await self._listen(manner.pause)
                turn += 1
                more, _missed = self._due()  # пока звонил один, подошёл другой
                if more:
                    self._alarms.ringing, began, turn = self._alarms.ringing + more, self._clock(), 0
        finally:
            self._alarms.ringing = ()
            self._loud(False)

    async def _song(self, gain: float) -> None:
        """Просили будить песней — вот она, следом за словами. Не вышло спеть — будит мелодия."""
        asked = next((alarm.song for alarm in self._alarms.ringing if alarm.song), "")
        if not (asked and self._sing):
            return
        try:
            title, render = await asyncio.to_thread(self._sing, asked, gain)
        except Exception as exc:  # noqa: BLE001 — что бы ни случилось с песней, человека надо разбудить
            self._log(f"⏰ песни не будет: {type(exc).__name__}: {exc}")
            return
        if not self._alarms.ringing:  # «стоп» сказали раньше первой ноты
            render.stop()
            return
        self._log(f"⏰ бужу песней: {title}")
        self._live.hold(title, render)
        await self._live.drain()

    def _words(self) -> bytes:
        """Слова всех, кто звонит. Не озвучены (сети не было) — общие слова колонки."""
        said = [self._spoken.pcm(_key(self._alarms.line(alarm))) or self._live.offline.pcm(f"rings_{alarm.kind}") or b""
                for alarm in self._alarms.ringing]
        gap = bytes(2 * int(0.3 * RATE))
        return b"".join(gap + pcm for pcm in said if pcm)

    async def _listen(self, seconds: float) -> None:
        """Пауза между кругами. Человек говорит — ждём, что скажет."""
        self._live.listen(True)
        enough = self._clock() + seconds
        while self._alarms.ringing and self._clock() < enough + PATIENCE_S * self._heard():
            await self._pause(0.1)
        self._live.listen(False)
