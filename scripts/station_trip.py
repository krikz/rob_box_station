"""Поездка: сколько проехали и сожгли, где горючее уходит зря и о чём пора сказать самой. Чистый счёт: показания
приносит :mod:`station_car`, слова — в :mod:`station_car_told`."""

from __future__ import annotations

from collections import deque
from statistics import median
from typing import Optional

#: Горючее из ``fuel_kind`` (SAE J1979), которое по воздуху не посчитать: дизель берёт его сколько хочет.
DIESEL = 4
#: Воздуха на грамм бензина, г; литр бензина, г; воздух: Дж/(г·К) — газовая постоянная сухого.
AIR_PER_FUEL, LITRE_G, AIR_R = 14.7, 745.0, 0.28705
#: Нет датчика расхода воздуха — считаем по давлению во впуске: столько его держит выхлоп, что остался в цилиндре, кПа,
#: и настолько стенки греют свежий воздух, °C. Числа — по живой поездке 30.12, 213 км: сошлось с нагрузкой, которую
#: считает сама машина. Доля цилиндра, одна на все случаи, завышала расход на четверть: на малом газу его наполняет меньше.
EXHAUST_KPA, WARMED_C = 15.0, 12.0
#: Двигатель работает, если оборотов больше этого; едет, если больше стольких км/ч; холодный — ниже стольких градусов.
RUNS_RPM, GOES_KMH, COLD_C = 300.0, 2.0, 60.0
#: Раньше этого средний расход ничего не значит, км.
FAIR_KM = 2.0
#: Поездка, по которой судят о привычном расходе, — не короче, км; и сколько последних помнить.
LONG_KM, REMEMBERED = 10.0, 10


def burning(seen: dict, volume: float = 0.0) -> Optional[float]:
    """Расход, л/ч. Сказала сама машина — её словам и верим; иначе считаем по воздуху, а нет и его датчика — по давлению
    во впуске и объёму двигателя (``volume``, л). Не из чего — ``None``."""
    if seen.get("burn") is not None:
        return seen["burn"]
    if seen.get("fuel_kind") == DIESEL:
        return None
    air = seen.get("air")
    if air is None and volume and None not in (seen.get(name) for name in ("rpm", "pressure", "intake")):
        fresh = max(seen["pressure"] - EXHAUST_KPA, 0.0)
        air = seen["rpm"] / 120 * volume * fresh / (AIR_R * (seen["intake"] + WARMED_C + 273.15))
    return None if air is None else air * 3600 / (AIR_PER_FUEL * LITRE_G)


class Trip:
    """Поездка с той минуты, как машина ответила."""

    #: Быстро — это сколько км/ч; высокие обороты; рывок — на столько км/ч за две секунды, вперёд и назад.
    FAST_KMH, REVS_RPM, JERK_KMH, BRAKE_KMH = 115.0, 3000.0, 15.0, -18.0
    #: Оборотов на каждый км/ч больше — есть передача повыше. На высшей их около тридцати: 30.12 на пятой, 105 км/ч, было
    #: 3230, а «переключайся раньше» было некуда.
    TOP_GEAR = 36.0
    #: «Сейчас» — это последние столько секунд, и за них проехали хоть столько, км: на светофоре литров на сто нет.
    LATELY_S, LATELY_KM = 60.0, 0.3

    def __init__(self) -> None:
        self.km = self.litres = self.counted_km = 0.0
        self.seconds = self.idle_s = self.cold_s = self.revs_s = self.moving_s = self.fast_km = 0.0
        self.jerks = self.brakes = 0
        self._speeds: deque = deque()  # (секунда поездки, км/ч) за последние две секунды
        self._burnt: deque = deque()  # (секунда поездки, литры, км) за последнюю минуту

    def feed(self, passed: float, seen: dict, volume: float = 0.0) -> None:
        """Ещё ``passed`` секунд с такими показаниями. Без скорости и оборотов считать нечего."""
        speed, rpm = seen.get("speed"), seen.get("rpm")
        if speed is None or rpm is None or rpm < RUNS_RPM or passed <= 0:
            self._speeds.clear()
            return
        self.seconds += passed
        road = speed * passed / 3600
        self.km += road
        burn = burning(seen, volume)
        if burn is not None:
            self.litres += burn * passed / 3600
            self.counted_km += road
            self._burnt.append((self.seconds, burn * passed / 3600, road))
        self.cold_s += passed if (seen.get("coolant") or COLD_C) < COLD_C else 0.0
        if speed < GOES_KMH:
            self.idle_s += passed
        else:
            self.moving_s += passed
            self.revs_s += passed if rpm > max(self.REVS_RPM, self.TOP_GEAR * speed) else 0.0
            self.fast_km += road if speed > self.FAST_KMH else 0.0
        while self._burnt and self.seconds - self._burnt[0][0] > self.LATELY_S:
            self._burnt.popleft()
        while self._speeds and self.seconds - self._speeds[0][0] > 2.5:
            self._speeds.popleft()
        gained = speed - self._speeds[0][1] if self._speeds else 0.0
        self._speeds.append((self.seconds, speed))
        if gained >= self.JERK_KMH or gained <= self.BRAKE_KMH:
            self.jerks, self.brakes = self.jerks + (gained > 0), self.brakes + (gained < 0)
            self._speeds.clear()  # один рывок — один счёт

    @property
    def average(self) -> Optional[float]:
        """Средний расход, л на 100 км; рано судить или не из чего считать — ``None``."""
        return self.litres / self.counted_km * 100 if self.counted_km >= FAIR_KM and self.litres else None

    @property
    def lately(self) -> Optional[float]:
        """То же за последнюю минуту; стоим или считать не из чего — ``None``."""
        km = sum(road for _, _, road in self._burnt)
        return sum(litres for _, litres, _ in self._burnt) / km * 100 if km >= self.LATELY_KM else None

    def habits(self) -> list:
        """На что уходит лишнее, главное — первым: ``idle``, ``fast``, ``revs``, ``jerks``, ``brakes``, ``cold``."""
        if self.km < FAIR_KM and self.idle_s < 300:
            return []
        long = max(self.km, 5.0) / 10
        weights = {
            "idle": self.idle_s / max(self.seconds, 1) / 0.25 if self.idle_s > 180 else 0.0,
            "fast": self.fast_km / max(self.km, 1) / 0.3,
            "revs": self.revs_s / max(self.moving_s, 1) / 0.15,
            "jerks": self.jerks / long / 3,
            "brakes": self.brakes / long / 3,
            "cold": self.cold_s / max(self.seconds, 1) / 0.5,
        }
        return [name for name, weight in sorted(weights.items(), key=lambda one: -one[1]) if weight >= 1]


def usually(before: list) -> Optional[float]:
    """Привычный расход — по прошлым поездкам."""
    return median(before) if before else None


def compared(average: float, before: list) -> str:
    """Больше ли это обычного (``before`` — расход прошлых поездок): ``more``, ``less``, ``same``; пусто — не с чем
    сравнить."""
    if len(before) < 3:
        return ""
    usual = median(before)
    return "more" if average > usual * 1.15 else "less" if average < usual * 0.9 else "same"


class Guard:
    """О чём сказать, не дожидаясь вопроса. Об одном и том же — не чаще, чем нужно: за рулём болтовня мешает."""

    #: Горячо и перегрев, °C: у новых машин и 112 — обычное дело.
    HOT_C, OVER_C = 115.0, 122.0
    #: Напряжение при работающем двигателе: заряжает, не заряжает, совсем беда, перезаряжает. «Умный» генератор новых
    #: машин держит от 12,2 до 15,5 В и отдыхает подолгу, пока аккумулятор полон: тревожиться — если ниже этого и без
    #: зарядки столько секунд подряд.
    CHARGES_V, WEAK_V, DEAD_V, STRONG_V, IDLE_S = 13.0, 12.2, 11.9, 15.8, 600.0
    #: Топлива мало и совсем мало, %.
    LOW, EMPTY = 12.0, 6.0
    #: Столько без остановки, с; остановка — это столько стоя, с.
    REST_S, STOP_S = 2 * 3600.0, 600.0

    def __init__(self) -> None:
        self._told: dict = {}  # о чём сказали → когда
        self._counts: dict = {}
        self._fuel: deque = deque(maxlen=5)
        self._runs_since = self._goes_since = self._stands_since = None
        self._charged = float("-inf")  # когда генератор заряжал в последний раз
        self._rested = 1

    def _lasts(self, name: str, true: bool, times: int) -> bool:
        """Так ли это уже ``times`` раз подряд: один раз датчику не верим."""
        self._counts[name] = self._counts.get(name, 0) + 1 if true else 0
        return self._counts[name] >= times

    def _say(self, now: float, name: str, again_s: float = float("inf")) -> list:
        if now - self._told.get(name, float("-inf")) < again_s:
            return []
        self._told[name] = now
        return [name]

    def notice(self, now: float, seen: dict) -> list:
        """Показания → о чём сказать: ``over``, ``hot``, ``weak``, ``strong``, ``empty``, ``low``, ``rest``."""
        running = (seen.get("rpm") or 0) >= RUNS_RPM
        self._runs_since = (now if self._runs_since is None else self._runs_since) if running else None
        said = []
        coolant = seen.get("coolant")
        if coolant is not None:
            if self._lasts("over", coolant >= self.OVER_C, 2):
                said += self._say(now, "over", 120)
            elif self._lasts("hot", coolant >= self.HOT_C, 2):
                said += self._say(now, "hot", 600)
        volts, settled = seen.get("volts"), running and now - self._runs_since > 120
        if volts is not None and settled:  # сразу после пуска напряжение ещё гуляет
            self._charged = now if volts >= self.CHARGES_V else max(self._charged, self._runs_since)
            weak = volts < self.DEAD_V or volts < self.WEAK_V and now - self._charged > self.IDLE_S
            said += self._say(now, "weak", 3600) if self._lasts("weak", weak, 3) else []
            said += self._say(now, "strong", 3600) if self._lasts("strong", volts > self.STRONG_V, 3) else []
        if seen.get("fuel") is not None:
            self._fuel.append(seen["fuel"])
            left = median(self._fuel)  # в поворотах топливо плещется
            if len(self._fuel) == self._fuel.maxlen and left < self.LOW:
                said += self._say(now, "empty" if left < self.EMPTY else "low")
        return said + self._rest(now, seen.get("speed"))

    def _rest(self, now: float, speed: Optional[float]) -> list:
        """Два часа без остановки — и дальше раз в час."""
        if speed is None:
            return []
        if speed < GOES_KMH:
            self._stands_since = now if self._stands_since is None else self._stands_since
            if now - self._stands_since >= self.STOP_S:
                self._goes_since, self._rested = None, 1
            return []
        self._stands_since = None
        self._goes_since = now if self._goes_since is None else self._goes_since
        if now - self._goes_since < self.REST_S + (self._rested - 1) * 3600:
            return []
        self._rested += 1
        return [f"rest{self._rested}"]
