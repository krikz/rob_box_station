"""Что шумит в машине: разбор полуминутной записи (:mod:`station_rattle`) — и что об этом сказать.

Чей шум, выдаёт то, за чем он ходит. Считает программа ``assets/rattle/rattle`` (исходник — ``tools/rattle``): на колонке
нет numpy, а полминуты звука — триста спектров. Здесь только решение и слова, и набор их закрытый: в дороге без интернета
звучит лишь озвученное заранее.

Мотор от колёс отличим, только если менялась передача: на одной обороты и скорость ходят вместе. В поездке Шифу 30.12 так и
было: из полуминутных кусков на ходу пять из шести — на одной передаче. Тогда колонка не гадает, а просит переключиться и
спросить ещё раз. Прошлую запись она помнит и сверяет: остался звук при той же скорости прежним — колёса."""
from __future__ import annotations

import json
import math
import os
import subprocess
import time
from pathlib import Path
from typing import NamedTuple, Optional

PROGRAM, LONGEST_S = "assets/rattle/rattle", 25.0
#: Тон лишний, если в среднем громче соседей по частоте на столько, дБ, и слышен такую долю записи. Тише шума своей
#: критической полосы на ``DROWNED_DB`` — ухо его не услышит, и говорить не о чем.
TONE_DB, TONE_SHARE, DROWNED_DB = 5.0, 0.4, -4.0
#: Стук: колёса сами не стучат, а мотор — да, через оборот: цилиндры не одинаковые. Свист тормозов: насколько заметен и
#: сколько его может остаться, когда не тормозят.
WHEEL_DB, PULLEY_DB, VALVES_DB, BRAKE_DB, BRAKE_LEFT = 3.5, 5.5, 11.0, 8.5, 3.0
#: До этого порядка целый — гармоника самого мотора, а не то, что на нём висит; половинные слышны ниже.
OWN_ORDER, OWN_HALVES, OWN_NEAR = 24.0, 14.0, 0.07
#: Прошлую запись сверяем, если она не старше, с; звук тот же, если порядок разошёлся не больше, доля.
LATELY_S, SAME = 1800.0, 0.02

ENGINE = ("Лишний звук ходит за оборотами, а не за скоростью: это мотор или то, что на ремне — ролик, генератор, помпа. Стоя "
          "погазуй: пойдёт вверх.")
WHEELS = ("Лишний звук ходит за скоростью, а не за оборотами: это колёса, подшипник или резина. На пустой дороге качни рулём: "
          "меняется — подшипник.")
EITHER = "Лишний звук слышу, но на одной передаче мотор от колёс не отличить. Включи другую на той же скорости и спроси ещё раз."
STEADY = ("Есть ровный звук, и ему всё равно, как мы едем: не мотор и не колёса. Выключи печку, потом зарядку: что замолчит, "
          "то и шумело.")
IDLE = "Лишний звук слышу, но обороты стояли на месте. Погазуй и спроси ещё раз: пойдёт за ними — это мотор."
CRUISE = "Лишний звук слышу, но ехали ровно. Сбавь скорость, переключись и спроси ещё раз."
BLIND = "Лишний звук меняется вместе с мотором. Мотор или колёса — без адаптера не скажу: подключи меня к машине."
BRAKES = "Свистит, только когда тормозишь: это колодки. Посмотри, много ли осталось."
WHEEL_ONCE = ("Стучит раз за оборот колеса. Остановись, где безопасно, и посмотри: болты, камень в протекторе, шишка на "
              "резине.")
WHEEL_MANY = "Стучит несколько раз за оборот колеса. Громче в повороте под газом — шрус, при торможении — диск."
VALVES = "Похоже, стучат клапаны: раз за два оборота мотора. Проверь уровень масла."
PULLEY = "Стучит раз за оборот мотора: шкив, ремень или маховик. Заглуши и посмотри, цел ли ремень."
RADIO = "Слышу музыку, и за ней ничего не разобрать. Выключи радио и спроси ещё раз."
CLEAN = "Лишнего не разобрал: слышу мотор и дорогу. Зашумит сильнее — спроси ещё раз."
#: Всё, что она говорит: озвучить заранее.
SAYS = (ENGINE, WHEELS, EITHER, STEADY, IDLE, CRUISE, BLIND, BRAKES, WHEEL_ONCE, WHEEL_MANY, VALVES, PULLEY, RADIO, CLEAN)
#: За чем ходит: буквы программы — словами, для подписи под записью.
_WALKS = {"e": "мотор", "w": "колёса", "f": "ни за чем"}


class Tone(NamedTuple):
    """Тон: за чем ходит (``e`` мотор, ``w`` колёса, ``f`` ни за чем; несколько букв — не различить), заметность, насколько
    громче шума рядом, доля времени, частота — и порядки: сколько раз на оборот мотора и колеса."""

    follows: str
    height: float
    loud: float
    share: float
    low: float
    hz: float
    high: float
    engine: float
    wheel: float


class Told(NamedTuple):
    """Ответ программы: откуда обороты (``адаптер``, ``слух``, ``нет``), тоны, стуки ``(чей, раз на оборот, заметность)`` и
    свист тормозов ``(Гц, заметность, сколько остаётся без тормоза)``."""

    source: str
    tones: list
    knocks: list
    brake: Optional[tuple]


def parse(answer: str) -> Told:
    """Строки программы — ``tools/rattle/rattle.c``."""
    source, tones, knocks, brake = "нет", [], [], None
    for line in answer.splitlines():
        name, *rest = line.split() or [""]
        if name == "engine":
            source = rest[0]
        elif name == "tone":
            tones.append(Tone(rest[0].strip("-"), *map(float, rest[1:])))
        elif name == "knock":
            knocks.append((rest[0], float(rest[1]), float(rest[2])))
        elif name == "brake":
            brake = tuple(map(float, rest))
    return Told(source, tones, knocks, brake)


def _extra(tone: Tone) -> bool:
    """Лишний ли: заметен, слышен — и подолгу, — и не гармоника самого мотора."""
    step = 0.5 if tone.engine <= OWN_HALVES else 1.0
    own = "e" in tone.follows and tone.engine <= OWN_ORDER and abs(tone.engine / step - round(tone.engine / step)) * step < OWN_NEAR
    return tone.height >= TONE_DB and tone.loud >= DROWNED_DB and tone.share >= TONE_SHARE and not own


def _settled(tone: Tone, before: Optional[dict]) -> Tone:
    """Мотор от колёс не отличить — сверить с прошлой записью: на другой передаче прежним остаётся только один порядок."""
    if tone.follows != "ew" or not before:
        return tone
    engine, wheel = (now > 0 and was > 0 and abs(math.log(now / was)) < SAME
                     for now, was in ((tone.engine, before.get("engine", 0)), (tone.wheel, before.get("wheel", 0))))
    return tone._replace(follows="e" if engine else "w") if engine != wheel else tone


def _knock(told: Told) -> Optional[tuple]:
    """Самый заметный стук — если он лишний. Стук мотора на иной передаче похож и на колёса: судим по тому, где он сильнее."""
    best = max(told.knocks, key=lambda one: one[2], default=None)
    if best is None or best[2] < (WHEEL_DB if best[0] == "w" else PULLEY_DB if best[1] >= 1 else VALVES_DB):
        return None
    return best


def _sings(tones: list) -> bool:
    """Играет ли радио: ровных тонов хоть три, и они не кратны самому низкому. Вентилятор и зарядка гудят одним тоном — с
    гармониками."""
    steady = sorted(tone.hz for tone in tones if "f" in tone.follows and tone.height >= TONE_DB)
    return sum(abs(hz / steady[0] - round(hz / steady[0])) > 0.04 for hz in steady) >= 2


def judge(told: Told, before: Optional[dict] = None) -> tuple:
    """Что сказать — одна фраза из ``SAYS`` — и о чём помнить до следующей записи."""
    if _sings(told.tones) and not _knock(told):  # частый стук тоже виден многими тонами
        return RADIO, {}
    if told.brake and told.brake[1] >= BRAKE_DB and told.brake[2] < BRAKE_LEFT:
        return BRAKES, {}
    knock, tones = _knock(told), [tone for tone in told.tones if _extra(tone)]
    if knock and (not tones or knock[2] >= 0.6 * tones[0].height or len(tones) > 2):  # частый стук виден и тонами
        whose, order, _ = knock
        if whose == "w":
            return (WHEEL_ONCE if order == 1 else WHEEL_MANY), {}
        return (PULLEY if order >= 1 else VALVES), {}
    if not tones:
        return CLEAN, {}
    tone = _settled(tones[0], before)
    remember = {"engine": tone.engine, "wheel": tone.wheel}
    if told.source != "адаптер" and "e" in tone.follows:
        return (IDLE if "f" in tone.follows else BLIND), remember
    return {"e": ENGINE, "w": WHEELS, "ew": EITHER, "f": STEADY, "ef": IDLE}.get(tone.follows, CRUISE), remember


def details(told: Told) -> str:
    """То же числами — под записью: мастеру и нам."""
    words = []
    for tone in [one for one in told.tones if _extra(one)][:2]:
        walks = " или ".join(_WALKS[letter] for letter in tone.follows) or "не понять за чем"
        orders = [f"{order:.1f} на оборот {whose}" for order, whose in ((tone.engine, "мотора"), (tone.wheel, "колеса")) if order]
        band = f"{tone.low:.0f}–{tone.high:.0f} Гц" if tone.high > 1.02 * tone.low else f"{tone.hz:.0f} Гц"
        words.append(f"тон {band}, ходит: {walks} ({', '.join(orders)})" if orders else f"тон {band}, ходит: {walks}")
    knock = _knock(told)
    if knock:
        words.append(f"стук {knock[1]:g} на оборот {'колеса' if knock[0] == 'w' else 'мотора'}")
    if told.brake and told.brake[1] >= BRAKE_DB and told.brake[2] < BRAKE_LEFT:
        words.append(f"свист на тормозах {told.brake[0]:.0f} Гц")
    return "; ".join(words)


def heard(sound: bytes, rows: list, base: Path, log=lambda line: None, path: Optional[Path] = None) -> tuple:
    """Что сказать о записи и что приписать под ней. ``sound`` — s16, 16 кГц, моно; ``rows`` — ``[[секунда, об/мин, км/ч], …]``,
    чего машина не сказала — ``None``. ``path`` — где запись лежит: услышанное допишется рядом, следующая с ним сверится.
    Программы нет или не справилась — пусто."""
    program = base / PROGRAM
    lines = [" ".join("nan" if value is None else f"{value:.6g}" for value in row[:3]) for row in rows]
    ask = "\n".join([f"rows {len(lines)}", *lines, ""]).encode("ascii") + sound
    began = time.monotonic()
    try:
        if not os.access(program, os.X_OK):
            program.chmod(0o755)  # обновление кладёт файлы без права запуска
        answer = subprocess.run([str(program)], input=ask, capture_output=True, timeout=LONGEST_S, check=True).stdout
        told = parse(answer.decode("utf-8"))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        log(f"🔧 разбор шума не вышел: {exc}")
        return "", ""
    line, remember = judge(told, _before(path) if path else None)
    found = answer.decode("utf-8").splitlines()[:-1]
    log(f"🔧 разбор шума за {time.monotonic() - began:.1f} с: {' | '.join(found)}")
    if path:
        _note(path, {"found": found, "told": line, "tone": remember})
    return line, details(told)


def _before(path: Path) -> Optional[dict]:
    """Тон из прошлой записи, если она недавняя."""
    for other in sorted(path.parent.glob("*.json"), reverse=True):
        if other.stem >= path.stem:
            continue
        try:
            if path.stat().st_mtime - other.stat().st_mtime > LATELY_S:
                return None
            return json.loads(other.read_text(encoding="utf-8")).get("heard", {}).get("tone") or None
        except (OSError, ValueError, AttributeError):
            return None
    return None


def _note(path: Path, found: dict) -> None:
    """Дописать услышанное в ``.json`` записи. Не вышло — не беда."""
    beside = path.with_suffix(".json")
    try:
        body = json.loads(beside.read_text(encoding="utf-8"))
        beside.write_text(json.dumps({**body, "heard": found}, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass
