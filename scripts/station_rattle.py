"""«Послушай, что шумит»: полминуты звука машины, а рядом — обороты и скорость.

Шифу 1.01: «иногда машина издаёт странные звуки — было бы прикольно, чтоб Игорёк мог их послушать и сказать, что это
шумит». Чей это шум, выдаёт то, за чем он ходит: растёт с оборотами — мотор и навесное, со скоростью — колёса, не меняется —
салон. Поэтому звук берётся прямо с микрофона: обработка вычитает ровный гул, а он-то здесь и нужен. Обороты и скорость — по
тем же часам и так часто, как успевает адаптер.

Разбирает запись :mod:`station_rattle_ear`: мотор, колёса, тормоза — или честно «на одной передаче не отличить». Сама
запись остаётся на колонке, две последние, и уходит в Телеграм: показать мастеру — и нам, на чём учиться."""
from __future__ import annotations

import asyncio
import io
import json
import shutil
import time
import wave
from pathlib import Path

import station_rattle_ear as ear
from station_keep import keep
from station_opus import Opus

#: Сколько слушать, с; короче записи от прерванной просьбы не храним.
SECONDS, SHORTEST_S = 30.0, 8.0
#: Где лежат, сколько последних — и сколько места, байт, после записи должно остаться на флешке самой колонке.
RATE, FOLDER, KEPT, SPARE = 16000, "noises", 2, 3 << 20

BEGIN = "Слушаю полминуты. Помолчите, пожалуйста."
SHOWN = "Запись пришлю в Телеграм."
SENT = "Записал и звук, и обороты со скоростью. Пришлю в Телеграм."
SOUND_ONLY = "Записал, пришлю в Телеграм. Но оборотов и скорости машина мне не сказала."
NO_CHAT = "Записал. Телеграм ко мне не подключён, запись заберёт бригада."
LEARNS = "Разобрать, что шумит, у меня не вышло."
DEAF = "Записать не вышло: микрофон не отвечает. Попробуй ещё раз."
#: Всё, что она говорит: озвучить заранее, в дороге интернета может и не быть.
SAYS = (BEGIN, SHOWN, SENT, SOUND_ONLY, NO_CHAT, LEARNS, DEAF, *ear.SAYS)


def beside(rows: list, began: float, seconds: float) -> list:
    """Показания по часам записи: ``[[секунда, об/мин, км/ч], …]``."""
    return [[round(at - began, 2), rpm, speed] for at, rpm, speed in rows if -1.0 <= at - began <= seconds + 1.0]


def wav(sound: bytes) -> bytes:
    """Тот же звук файлом: без потерь, разбирать — только такой."""
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(sound)
    return out.getvalue()


def store(base: Path, name: str, sound: bytes, rows: list) -> Path:
    """На флешку: ``<когда>.wav`` и рядом ``.json`` с показаниями. Из прежних остаётся одна, а тесно — ни одной. Говорить в
    машине могли и люди: читать это — только колонке."""
    folder = base / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    old, left = sorted(folder.glob("*.wav"), reverse=True), shutil.disk_usage(folder).free - len(sound) - SPARE
    if left + sum(path.stat().st_size for path in old) < 0:
        raise OSError("на флешке тесно")
    for path in old[KEPT - 1 if left >= 0 else 0:]:
        path.with_suffix(".json").unlink(missing_ok=True)
        path.unlink()
    keep(folder / f"{name}.wav", wav(sound), 0o600)
    keep(folder / f"{name}.json", json.dumps({"columns": ["second", "rpm", "kmh"], "rows": rows}), 0o600)
    return folder / f"{name}.wav"


def caption(now: float, seconds: float, rows: list) -> str:
    """Что написать под записью: когда и на каких оборотах и скорости."""
    words = [f"Что шумит, {time.strftime('%d.%m %H:%M', time.localtime(now))}", f"{seconds:.0f} с"]
    for place, name in ((1, "об/мин"), (2, "км/ч")):
        told = [row[place] for row in rows if row[place] is not None]
        if told:
            low, high = round(min(told)), round(max(told))
            words.append(f"{low}–{high} {name}" if high > low else f"{low} {name}")
    return " · ".join(words)


async def listen(live, rest: str) -> None:
    """Исполнить просьбу ``rest``. Пока пишется, колонка молчит и глуха; кнопка — хватит."""
    car, player, hushes = live.car, getattr(live, "player", None), live.hushes
    if player:
        player.pause()
    live.earcon()
    live.speak(BEGIN)
    await live.drain()
    if live._ring:  # noqa: SLF001
        live._ring.set("listen")  # noqa: SLF001

    def enough() -> bool:
        return live.hushes != hushes

    looks = asyncio.ensure_future(asyncio.to_thread(car.watch, SECONDS, enough)) if car.here else None
    began, sound = await asyncio.to_thread(live._mic.raw, SECONDS, enough)  # noqa: SLF001
    seconds, seen = len(sound) / 2 / RATE, await looks if looks else []
    if live._ring:  # noqa: SLF001
        live._ring.idle()  # noqa: SLF001
    if enough():
        return
    lines = [DEAF] if seconds < SHORTEST_S else await asyncio.to_thread(
        _hand_over, car, sound, beside(seen, began, seconds), time.time())
    for line in lines:
        live.speak(line)
    live.did(rest, "car", {"what": "noise"}, " ".join(lines), "" if lines != [DEAF] else "failed")
    await live.drain()


def _hand_over(car, sound: bytes, rows: list, now: float) -> list:
    """Сохранить, разобрать, отнести в Телеграм — и что об этом сказать: сначала, что шумит. Туда — сжатым и погромче: слушать
    его будут люди."""
    name, seconds = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now)), len(sound) / 2 / RATE
    path = None
    try:
        path = store(car.base, name, sound, rows)
    except OSError as exc:  # на флешке тесно — Телеграму хватит и того, что в памяти
        car.log(f"🔧 запись шума не сохранена: {exc}")
    car.log(f"🔧 что шумит: {seconds:.0f} с, показаний {len(rows)}")
    answer, known = ear.heard(sound, rows, car.base, car.log, path)
    squeezed = Opus(car.base, car.log).message(sound)
    words = "\n".join(line for line in (caption(now, seconds, rows), answer, known) if line)
    told = car.trace.deliver(words, [(f"{name}.ogg", squeezed) if squeezed else (f"{name}.wav", wav(sound))])
    if answer:
        return [answer, SHOWN] if told else [answer]
    return [NO_CHAT if not told else SENT if rows else SOUND_ONLY, LEARNS]
