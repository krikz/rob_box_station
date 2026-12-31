"""Передачи: какие они у этой машины, какая включена и пора ли сменить. Чистый счёт: показания приносит
:mod:`station_car`, слова — в :mod:`station_car_told`.

Шифу 31.12: «Игоряна можно просить, чтобы он говорил, когда переключать передачи» — и следом: «коробка может быть
разная».

О передаче машина не говорит, но её видно: сколько оборотов приходится на каждый километр в час, у передачи всегда одно.
На записях 30.12 (213 км, пять передач) это пять прямых линий, и на них 98 % пути. Линии колонка находит сама, пока
едет, и помнит от поездки к поездке. Ручная коробка выдаёт себя и сцеплением: машина катится, а обороты холостые. Нет
линий или нет сцепления — передачи меняет автомат, и советовать нечего.

Советует, только если просили, и редко: на тех же записях, а это три с половиной часа, — девять раз. Молчит на разгоне,
на сцеплении и на спуске: там обороты высокие нарочно, двигатель притормаживает."""

from __future__ import annotations

from collections import deque
from math import exp, log
from typing import Optional

from station_trip import COLD_C, DIESEL, RUNS_RPM

#: Ниже этого передачу не видно: скорость машина округляет до километра, а на холостых сцепление может быть и выжато.
SLOW_KMH, IDLE_RPM = 8.0, 1000.0
#: Клетка счёта: линии считаем по логарифму, чтобы на всех передачах ошибка весила одинаково.
_CELL = 0.01
#: Соседние показания на одной линии — разница не больше; линия — это столько клеток в обе стороны, а следующая — не
#: ближе: у соседних передач обороты расходятся хотя бы на шестую часть.
_STEADY, _WIDE, _APART = 0.03, 5, 9
#: Линия — если по ней проехали столько секунд и такую долю пути: меньше — случайность.
_LINE_S, _LINE_PART = 8.0, 0.004
#: О коробке пора судить: столько секунд дороги; на линиях не меньше такой доли; сцепление видели столько секунд.
ENOUGH_S, ON_LINES, CLUTCH_S = 300.0, 0.8, 15.0
#: Столько дороги без сцепления и столько остановок — значит, его там нет.
_NO_CLUTCH_S, _STOPS = 1200.0, 5
#: Сцепление судим не раньше стольких показаний под полным газом; вразброс — это столько разных клеток.
_PULLED, _SCATTER = 20, 8
#: Помним не больше стольких секунд: сменили шины или коробку — новые линии перевесят.
_KEPT_S = 4 * 3600.0


class Gears:
    """Коробка этой машины. ``notes`` — что о ней помнит книжка."""

    def __init__(self, notes: Optional[dict] = None) -> None:
        notes = notes or {}
        #: Клетка → секунды; всего в пути, из них на сцеплении; сколько раз останавливались.
        self._cells = {int(cell): float(seconds) for cell, seconds in notes.get("cells") or ()}
        self._all, self._clutch = float(notes.get("all", 0.0)), float(notes.get("clutch", 0.0))
        self._stops = int(notes.get("stops", 0))
        #: Просили подсказывать передачи: значит, меняет их человек, ждать, пока он выжмет сцепление, незачем.
        self.asked = False
        self._before: Optional[float] = None
        self._went = False
        self._lines: Optional[list] = None
        #: Где были обороты под полным газом: на линиях — сцепление держит, вразброс мимо них — проскальзывает.
        self._pulls: deque = deque(maxlen=120)

    def notes(self) -> dict:
        """Книжке: линии с весом. Мелочь между ними не хранится — это переключения."""
        part = min(1.0, _KEPT_S / self._all) if self._all else 1.0
        cells = [[round(log(line) / _CELL), round(seconds * part, 1)] for line, seconds in self._found()]
        return {"cells": cells, "all": round(self._all * part, 1), "clutch": round(self._clutch * part, 1),
                "stops": self._stops} if cells else {}

    def feed(self, passed: float, seen: dict) -> None:
        """Ещё ``passed`` секунд с такими показаниями."""
        speed, rpm = seen.get("speed"), seen.get("rpm")
        if speed is None or rpm is None or passed <= 0 or rpm < RUNS_RPM:
            self._before = None
            return
        if speed < 1:
            self._stops += self._went
            self._went = False
        self._went = self._went or speed > 20
        if speed > 25 and rpm < IDLE_RPM:
            self._clutch += passed
        if speed < SLOW_KMH or rpm < IDLE_RPM:
            self._before = None
            return
        place = log(rpm / speed)
        if (seen.get("load") or 0) >= Coach.PULLS:  # здесь линий не учим: газ в пол, и сцепление может проскальзывать
            self._before = None
            if speed >= 40:
                self._pulls.append(place)
            return
        self._all += passed
        if self._before is not None and abs(place - self._before) < _STEADY:
            cell = round(place / _CELL)
            self._cells[cell] = self._cells.get(cell, 0.0) + passed
            self._lines = None
        self._before = place

    def _found(self) -> list:
        """Линии: обороты на км/ч и сколько секунд по ним проехали, с низшей передачи к высшей."""
        left, whole, found = dict(self._cells), sum(self._cells.values()), []
        while left:
            best = max(left, key=lambda cell: sum(left.get(cell + shift, 0.0) for shift in range(-2, 3)))
            near = {cell: seconds for cell, seconds in left.items() if abs(cell - best) <= _WIDE}
            weight = sum(near.values())
            if weight < max(_LINE_S, _LINE_PART * whole):
                break
            centre = sum(cell * seconds for cell, seconds in near.items()) / weight
            found.append((exp(centre * _CELL), weight))
            left = {cell: seconds for cell, seconds in left.items() if abs(cell - centre) > _APART}
        return sorted(found, reverse=True)

    @property
    def lines(self) -> list:
        """Обороты на каждый км/ч, с низшей передачи к высшей. Какую ещё не включали, той нет."""
        if self._lines is None:
            self._lines = [line for line, _ in self._found()]
        return self._lines

    @property
    def kind(self) -> str:
        """``hand`` — передачи меняет человек, ``self`` — коробка сама, пусто — ещё не видно."""
        on_lines = sum(seconds for _, seconds in self._found())
        if self._all >= ENOUGH_S and on_lines < ON_LINES * self._all:
            return "self"
        if self._all >= _NO_CLUTCH_S and self._stops >= _STOPS and self._clutch < CLUTCH_S / 3:
            return "self"
        return "hand" if len(self.lines) > 1 and (self._clutch >= CLUTCH_S or self.asked) else ""

    def now(self, speed: float, rpm: float) -> Optional[int]:
        """Какая линия сейчас, с нуля; на сцеплении и посреди переключения — ``None``."""
        if speed < SLOW_KMH or rpm < IDLE_RPM or not self.lines:
            return None
        place = log(rpm / speed)
        best = min(range(len(self.lines)), key=lambda one: abs(place - log(self.lines[one])))
        return best if abs(place - log(self.lines[best])) < 0.035 + 0.5 / speed else None

    def facts(self, seen: dict) -> dict:
        """Для модели: сколько передач видно, какая сейчас и держит ли сцепление."""
        if not self.kind:
            return {}
        names = {"hand": "changed by the driver", "self": "changes gears itself"}
        if self.kind == "self":
            return {"kind": names[self.kind]}
        now = self.now(seen.get("speed") or 0, seen.get("rpm") or 0)
        higher = None if now is None else len(self.lines) - 1 - now
        return {"kind": names[self.kind], "gears_seen_so_far": len(self.lines),
                **({} if higher is None else {"higher_gears_left": higher}),
                **({"clutch": "slips" if self.slips() else "holds"} if len(self._pulls) >= _PULLED else {})}

    def slips(self) -> bool:
        """Пробуксовывает ли сцепление: газ в пол, а обороты убегают от скорости. У автомата так и задумано. Передача,
        которой колонка ещё не знает, — тоже мимо линий, но она ложится кучно, а не вразброс."""
        off = [place for place in self._pulls if all(abs(place - log(line)) > 0.045 for line in self.lines)]
        return (self._clutch >= CLUTCH_S and self.kind == "hand" and len(self._pulls) >= _PULLED
                and len(off) > 0.3 * len(self._pulls) and len({round(place / _CELL) for place in off}) >= _SCATTER)


class Coach:
    """Когда сменить передачу. :meth:`notice` — показания → о чём сказать: ``up``, ``down``, ``cold``, ``roll``."""

    #: Нагрузка, %: под газом; почти полный газ; полный — тяжело и на малых оборотах.
    GOES, AFTER, PULLS = 25.0, 80.0, 78.0
    #: Обороты: выше — пора повыше, если после этого останется не меньше; ниже — под полным газом тяжело; ниже этих
    #: двигатель дёргается и без него. Второй ряд — дизель: он тянет с самого низа.
    TURNS = {False: (2600.0, 1800.0, 1700.0, 1200.0), True: (2200.0, 1400.0, 1400.0, 1000.0)}
    #: Столько ехать ровно, прежде чем советовать «повыше» и «пониже», с; за это время скорость гуляет не больше, км/ч.
    HELD_S, HEAVY_S, EVEN_KMH = 8.0, 4.0, 6.0
    #: Совет не послушали — водителю виднее: об этой передаче молчим, с. Между любыми двумя — не меньше.
    AGREED_S, PAUSE_S = 600.0, 30.0
    #: Холодный двигатель не крутят выше; катиться под гору без передачи — быстрее стольких км/ч и столько секунд.
    COLD_RPM, ROLL_KMH, ROLL_S = 3000.0, 40.0, 8.0

    def __init__(self, gears: Gears) -> None:
        self._gears = gears
        #: Показания подряд на одной передаче: когда, скорость, обороты, нагрузка; какая она.
        self._held: deque = deque()
        self._gear: Optional[int] = None
        self._rolls: deque = deque()
        self._quiet: dict = {}
        self._said = float("-inf")
        self._told: set = set()

    def notice(self, now: float, seen: dict) -> list:
        speed, rpm = seen.get("speed"), seen.get("rpm")
        if speed is None or rpm is None or rpm < RUNS_RPM or self._held and now - self._held[-1][0] > 5:
            self._held.clear()
            self._rolls.clear()
        if speed is None or rpm is None or rpm < RUNS_RPM or self._gears.kind != "hand":
            return []
        gear = self._gears.now(speed, rpm)
        if gear is None or gear != self._gear:
            self._held.clear()
        self._gear = gear
        self._held.append((now, speed, rpm, seen.get("load") or 0.0))
        while now - self._held[0][0] > self.HELD_S + 4:
            self._held.popleft()
        name = self._once(now, seen) or self._change(now, gear, seen.get("fuel_kind") == DIESEL)
        if not name or now - self._said < self.PAUSE_S:
            return []
        self._said = now
        if name in ("up", "down"):
            self._quiet[gear] = now + self.AGREED_S
        else:
            self._told.add(name)
        return [name]

    def _change(self, now: float, gear: Optional[int], diesel: bool) -> str:
        """Пора ли сменить передачу."""
        if gear is None or now < self._quiet.get(gear, float("-inf")):
            return ""
        high, enough, low, jerks = self.TURNS[diesel]
        lines, last = self._gears.lines, [look for look in self._held if now - look[0] <= self.HEAVY_S + 0.5]
        if gear and now - last[0][0] >= self.HEAVY_S - 1:
            gained = last[-1][1] - last[0][1]
            if gained <= 3 and all(load >= self.PULLS and rpm <= low for _, _, rpm, load in last):
                return "down"
            if all(load >= 40 and rpm <= jerks for _, _, rpm, load in last):
                return "down"
        if gear + 1 == len(lines) or now - self._held[0][0] < self.HELD_S:
            return ""
        step, speeds = lines[gear + 1] / lines[gear], [look[1] for look in self._held]
        even = max(speeds) - min(speeds) <= self.EVEN_KMH
        fits = all(rpm >= high and rpm * step >= enough and self.GOES <= load <= self.AFTER * step
                   for _, _, rpm, load in self._held)
        return "up" if even and fits else ""

    def _once(self, now: float, seen: dict) -> str:
        """О чём говорят раз за поездку: холодный двигатель крутят, под гору катятся без передачи."""
        speed, rpm, coolant = seen["speed"], seen["rpm"], seen.get("coolant")
        if "cold" not in self._told and coolant is not None and coolant < COLD_C and len(self._held) > 2 and all(
                look[2] >= self.COLD_RPM for look in list(self._held)[-3:]):
            return "cold"
        if speed < self.ROLL_KMH or rpm >= IDLE_RPM:
            self._rolls.clear()
            return ""
        self._rolls.append((now, speed))
        rolls = now - self._rolls[0][0] >= self.ROLL_S and speed >= self._rolls[0][1] - 2
        return "roll" if rolls and "roll" not in self._told else ""
