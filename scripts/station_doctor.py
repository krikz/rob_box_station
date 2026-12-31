"""Диагноз по датчикам: чего лампа «чек» ещё не показывает, а числа уже видят. Копит показания по дороге и сравнивает с
тем, как бывает у исправной машины. Это подозрения, а не приговор: слова об этом — в :mod:`station_car_told`.

Пороги — из общей практики диагностов, по живым машинам их ещё поправлять: поправка к топливу здорового двигателя
держится в пределах десяти процентов, ошибку сам он запишет только после двадцати; прогретый на холостых крутится на
600–950 оборотах; термостат держит в дороге не ниже 80 °C; датчик после катализатора почти не колеблется, а отработал
катализатор — повторяет передний (30.12, живая P0420: размах 0,22 В против 0,28, связь 0,91)."""

from __future__ import annotations

from collections import deque
from statistics import mean, median, pstdev

#: Прогрет, °C; стоит и едет, км/ч; столько показаний хватит, чтобы судить, и столько помнить.
WARM_C, STANDS_KMH, ROAD_KMH, ENOUGH, KEPT = 70.0, 2.0, 40.0, 25, 300
#: Поправка к топливу, %: беда — и ещё норма. Холостые обороты — и насколько они обычно гуляют: половина показаний дальше.
TRIM, TRIM_FINE, IDLE_RPM, ROUGH_RPM = 12.0, 8.0, 1100.0, 40.0
#: Столько в дороге двигатель обязан прогреться, с, и вот до скольких градусов. Столько стоит — холостые уже ровные, с.
HEATS_S, HOT_C, SETTLES_S = 900.0, 74.0, 5.0
#: Датчик после катализатора: колеблется сильнее, В, и вместе с передним — катализатор отработал; слабее — справляется.
SWINGS_V, TOGETHER, CALM_V = 0.15, 0.6, 0.1
#: Нагрузка, %, при которой датчики кислорода сравнивают: накатом топлива нет вовсе, а в пол его льют с запасом.
PULLS = (18.0, 75.0)
#: Машина жалуется на катализатор.
_CATALYST = {"P0420", "P0430"}


def _together(one: list, other: list) -> float:
    """Насколько два ряда ходят вместе: 1 — повторяют друг друга, 0 — каждый сам по себе."""
    middle, centre = mean(one), mean(other)
    both = sum((a - middle) * (b - centre) for a, b in zip(one, other))
    apart = (sum((a - middle) ** 2 for a in one) * sum((b - centre) ** 2 for b in other)) ** 0.5
    return both / apart if apart else 0.0


class Doctor:
    """Одна поездка глазами диагноста."""

    def __init__(self) -> None:
        self._road_s = self._stands_s = 0.0
        self._notes: dict = {}

    def look(self, passed: float, seen: dict, fresh: set) -> None:
        """Ещё один взгляд на приборы, через ``passed`` секунд после прошлого. ``fresh`` — что спросили сейчас: прочее в
        ``seen`` — прежнее, и второй раз его не считаем."""
        speed, rpm, coolant = (seen.get(name) for name in ("speed", "rpm", "coolant"))
        if None in (speed, rpm, coolant) or rpm < 300:
            self._stands_s = 0.0
            return
        self._stands_s = self._stands_s + passed if speed < STANDS_KMH else 0.0
        self._road_s += passed if speed > 30 else 0.0
        if self._road_s > HEATS_S and speed > 30 and "coolant" in fresh:
            self._note("coolant", coolant)
        if coolant < WARM_C:
            return
        idles, goes = self._stands_s > SETTLES_S, speed > ROAD_KMH
        for bank in ("", "_2"):
            trims = [seen.get(f"{name}_trim{bank}") for name in ("short", "long")]
            if None not in trims and f"long_trim{bank}" in fresh and (idles or goes):
                self._note(f"trim_{'idle' if idles else 'road'}{bank}", sum(trims))
        if idles:
            self._note("idle_rpm", rpm)
        pair = seen.get("before_cat"), seen.get("after_cat")
        if goes and "after_cat" in fresh and None not in pair and PULLS[0] < (seen.get("load") or 0) < PULLS[1]:
            self._note("oxygen", pair)

    def _note(self, name: str, value) -> None:
        self._notes.setdefault(name, deque(maxlen=KEPT)).append(value)

    def _known(self, name: str) -> list:
        """Показания, если их уже хватает, чтобы судить."""
        notes = self._notes.get(name, ())
        return list(notes) if len(notes) >= ENOUGH else []

    def ready(self) -> bool:
        """Есть ли о чём судить: хватает показаний прогретого двигателя в дороге или на холостых."""
        return any(map(self._known, ("trim_road", "trim_idle", "idle_rpm", "coolant")))

    def signs(self, codes: list = ()) -> list:
        """Подозрения, важные — первыми: ``lean``, ``leak``, ``rich``, ``thermostat``, ``idle_high``, ``idle_rough``.
        Есть среди ошибок (``codes``) катализатор — ещё и он ли это: ``worn`` или ``copes``."""
        found = [self._catalyst()] if _CATALYST & set(codes) and self._catalyst() else []
        road, idle = ([mean(notes) for bank in ("", "_2") if (notes := self._known(f"trim_{where}{bank}"))]
                      for where in ("road", "idle"))
        if max(road, default=0.0) > TRIM:
            found.append("lean")
        elif max(idle, default=0.0) > TRIM:  # в дороге подсос теряется в большом потоке, на холостых он весь на виду
            found.append("leak" if road and max(road) < TRIM_FINE else "lean")
        if min([*road, *idle], default=0.0) < -TRIM:
            found.append("rich")
        warm, turns = self._known("coolant"), self._known("idle_rpm")
        if warm and median(warm) < HOT_C:
            found.append("thermostat")
        if turns:
            middle = median(turns)
            # не разброс: газ при трогании — показание-другое на остановку. 30.12 держал ровно 750, а она сказала «плавают»
            wander = median(abs(one - middle) for one in turns)
            found += ["idle_high"] * (middle > IDLE_RPM) or ["idle_rough"] * (wander > ROUGH_RPM)
        return found

    def _catalyst(self) -> str:
        """``worn`` — отработал он сам, ``copes`` — сейчас справляется, пусто — не видно."""
        pairs = self._known("oxygen")
        if not pairs:
            return ""
        before, after = map(list, zip(*pairs))
        if pstdev(after) > SWINGS_V and _together(before, after) > TOGETHER:
            return "worn"
        return "copes" if pstdev(after) < CALM_V < pstdev(before) else ""

    def numbers(self) -> dict:
        """На чём подозрения держатся: для модели."""
        told: dict = {}
        for name, notes in self._notes.items():
            if name != "oxygen":
                told[name] = round(mean(notes), 1)
        pairs = self._notes.get("oxygen", ())
        if len(pairs) > 1:
            before, after = map(list, zip(*pairs))
            told["oxygen_swing_before_and_after_catalyst"] = [round(pstdev(before), 2), round(pstdev(after), 2)]
        return told
