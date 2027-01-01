"""Лицо в рамке Игортрет: сценки к радости и к беде и жизнь вместе с колонкой — слушает, думает, говорит.

Контракт: GOODWORKRINKZ/igortret, docs/face-tool.md. Сценка — один запрос ``POST /api/face`` до двенадцати шагов: все
кадры рисует сама рамка и сама возвращает лицо на место. Наряд и облик она оставляет — их возвращает последний шаг."""
from __future__ import annotations

import random
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

#: Всё, что рамка умеет надеть, — в том порядке, в каком она об этом отвечает.
WARDROBE = ("hat", "crown", "glasses", "bowtie")
_ON_THE_HEAD = frozenset(("hat", "crown"))
_OTHER = {"mask": "boy", "boy": "mask"}

#: Шаги рамки как есть, кроме двух: ``wear`` — что надеть сверх нынешнего, ``morph`` — облик, которого сейчас нет.
_JOY = (
    ({"mood": "surprised", "size": 1.15, "over": 0.5, "hold": 0.5},
     {"wear": ("crown",), "mood": "happy", "size": 0.85, "at": (0, 0.2), "gesture": "nod", "over": 1.1, "hold": 0.3},
     {"mood": "laughing", "gesture": "jump", "over": 0.9, "hold": 0.2},
     {"gesture": "jump", "over": 0.9, "hold": 0.2},
     {"mood": "tender", "gesture": "wink", "over": 1, "hold": 2.5}),
    ({"mood": "happy", "at": (-0.5, 0.1), "look": (0.8, 0), "size": 0.7, "over": 0.7, "hold": 0},
     {"at": (0.5, -0.1), "over": 0.8, "hold": 0},
     {"at": (-0.45, -0.15), "look": (-0.8, 0), "over": 0.8, "hold": 0},
     {"at": (0, 0), "look": (0, 0), "size": 1.2, "mood": "laughing", "gesture": "jump", "over": 0.9, "hold": 0.2},
     {"gesture": "jump", "over": 0.9, "hold": 0.8},
     {"mood": "happy", "gesture": "nod", "over": 1.2, "hold": 1.5}),
    ({"wear": ("hat", "bowtie"), "mood": "winking", "size": 0.8, "at": (0, 0.1), "gesture": "peek", "over": 1.4,
      "hold": 0.4},
     {"mood": "surprised", "size": 0.95, "at": (0, 0.15), "over": 0.4, "hold": 0.6},
     {"mood": "laughing", "gesture": "jump", "size": 0.8, "over": 1, "hold": 0.2},
     {"mood": "happy", "gesture": "nod", "over": 1.2, "hold": 2}),
    ({"mood": "happy", "gesture": "jump", "over": 0.9, "hold": 0.1},
     {"morph": "", "mood": "laughing", "over": 2, "hold": 0.3},
     {"gesture": "jump", "over": 0.9, "hold": 0.2},
     {"mood": "tender", "gesture": "wink", "over": 1, "hold": 2}),
    ({"wear": ("glasses",), "mood": "thinking", "look": (0.5, -0.4), "over": 0.8, "hold": 0.8},
     {"mood": "surprised", "look": (0, 0), "size": 1.2, "over": 0.4, "hold": 0.6},
     {"mood": "laughing", "gesture": "nod", "size": 1, "over": 1.3, "hold": 0.3},
     {"mood": "happy", "gesture": "wink", "over": 1, "hold": 2}),
)
#: Без шуток и подмигиваний: выслушать, подойти поближе, кивнуть.
_TROUBLE = (
    ({"mood": "sad", "look": (0, 0.4), "over": 1, "hold": 1.2},
     {"mood": "tender", "look": (0, 0), "size": 1.2, "over": 1.6, "hold": 1.4},
     {"gesture": "nod", "over": 1.8, "hold": 0.6},
     {"gesture": "nod", "over": 1.8, "hold": 2}),
    ({"mood": "listening", "at": (-0.2, 0.1), "size": 0.95, "over": 1.2, "hold": 1.8},
     {"mood": "tender", "at": (0, 0), "size": 1.25, "over": 1.8, "hold": 1.6},
     {"gesture": "nod", "over": 2, "hold": 2}),
    ({"mood": "listening", "at": (0.6, 0.2), "size": 0.7, "look": (-0.7, 0), "over": 1.2, "hold": 0.8},
     {"mood": "tender", "at": (0.25, 0.1), "size": 0.9, "over": 1.4, "hold": 0.5},
     {"at": (0, 0), "size": 1.2, "look": (0, 0), "over": 1.4, "hold": 2},
     {"gesture": "nod", "over": 1.8, "hold": 1.5}),
)
SCENES = {"joy": _JOY, "trouble": _TROUBLE}


def dressed(now, put_on) -> list:
    """Наряд, когда надели ещё и это. Шляпа и корона занимают одно место: надели обе — останется корона."""
    new = set(put_on) - ({"hat"} if "crown" in put_on else set())
    keep = [item for item in now if not (item in _ON_THE_HEAD and _ON_THE_HEAD & new)]
    return [item for item in WARDROBE if item in keep or item in new]


def scene(feeling: str, wear, morph: str, but: int = -1) -> tuple:
    """Номер сценки и её шаги для рамки: случайная, но не та же, что в прошлый раз (``but``)."""
    scenes = SCENES[feeling]
    number = random.choice([n for n in range(len(scenes)) if n != but])
    acts, back = [], {}
    for act in scenes[number]:
        act = {key: list(value) if isinstance(value, tuple) else value for key, value in act.items()}
        if "wear" in act:
            act["wear"], back["wear"] = dressed(wear, act["wear"]), list(wear)
        if "morph" in act:
            act["morph"], back["morph"] = _OTHER.get(morph, "boy"), morph
        acts.append(act)
    return number, [*acts, {**back, "over": 1.6}] if back else acts


# ------------------------------------------------------------------ вместе с колонкой

#: Кольцо колонки → настроение и сколько секунд его держать: пропадёт колонка на полуслове — лицо успокоится само.
MIEN = {"listen": ("listening", 30), "think": ("thinking", 60), "connect": ("thinking", 60), "call": ("listening", 600),
        "speak": ("calm", 0), "error": ("sad", 6), "muted": ("asleep", 0), "nap": ("asleep", 0),
        "off": ("calm", 0)}
#: Рамка не отозвалась — столько секунд её не трогаем.
AWAY_S = 60.0
#: Громкость голоса рамка ждёт по UDP: «say 0.42», доля от самого громкого. Самое громкое забываем за десяток секунд:
#: громкость колонки меняют. Замер 26.12 в сыром канале: комната — 13–45, пауза между словами — до 60, голос — 150–600.
VOICE_PORT, PAUSE, _FADE, _LOUD = 4050, 60.0, 0.997, 200.0


def lit(seen: dict, awake: bool) -> bool:
    """Экран горит, и на нём сама рамка, а не эффект, который выбрал человек. Лицо, ушедшее из тёмной комнаты, ночью не
    зовём: рядом спят."""
    guest, power = seen["guest"], seen.get("power") or {}
    # Поток пикселей виден поверх лица и открыток, не меняя onScreen и номера команды.
    # Если рамка не подтвердила, что потока нет, фоновая реакция не занимает экран.
    return (seen.get("streaming") is False and power.get("on") is not False and guest.get("onScreen") is True
            and not guest.get("checking") and (awake or guest.get("here") is True))


def free(seen: dict, awake: bool) -> bool:
    """На экране лицо, и ничем не занято: надпись, картинку и чужую сценку выбрал человек."""
    guest = seen["guest"]
    return lit(seen, awake) and guest.get("showing") == "face" and not guest.get("playing")


class Together:
    """Лицо слушает, думает и говорит вместе с колонкой. Настроение — по её кольцу, губы — по громкости её голоса в её
    же микрофоне: он слышит её тогда же, когда и люди."""

    def __init__(self, frame, awake: Callable[[], bool], *, clock=time.monotonic, lips=None) -> None:
        self._frame, self._awake, self._clock = frame, awake, clock
        self._lips = lips or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._hand, self._turn = ThreadPoolExecutor(1), threading.Lock()
        self._state: Optional[str] = None  # что лицо ещё не показало
        self._listener, self._loudest, self._away_until = "", _LOUD, 0.0

    def notice(self, state: str) -> None:
        """Кольцо сменило состояние. Зовут из цикла событий: рамку не ждём, а из нескольких подряд важно последнее."""
        if state not in MIEN or not self._frame.known():
            return
        with self._turn:
            idle, self._state = self._state is None, state
        if idle:
            self._hand.submit(self._follow)

    def _follow(self) -> None:
        shown = None
        while True:
            with self._turn:
                if self._state == shown:
                    self._state = None
                    return
                shown = self._state
            try:
                self._listener = self._show(shown) if self._clock() >= self._away_until else ""
            except Exception:  # noqa: BLE001 — сеть, рамка: говорить можно и без неё
                self._listener, self._away_until = "", self._clock() + AWAY_S

    def _show(self, state: str) -> str:
        """Показать; вернуть, кому слать губы: говорить можно и посреди сценки."""
        device, seen = self._frame.glance()
        if not device:
            self._away_until = self._clock() + AWAY_S
            return ""
        awake = self._awake()
        if free(seen, awake) and (state == "muted" or not self._frame.posing()):
            mood, seconds = MIEN[state]
            device.feel(mood, seconds)
        return self._frame.host if state == "speak" and lit(seen, awake) else ""

    @property
    def speaks(self) -> bool:
        """Говорит ли лицо сейчас и ждёт ли громкости (:meth:`voice`)."""
        return bool(self._listener)

    def voice(self, loud: float) -> None:
        """Громкость голоса в очередном кадре микрофона: рамка сама приоткроет рот и сама закроет."""
        self._loudest = max(loud, self._loudest * _FADE, _LOUD)
        share = loud / self._loudest if loud > PAUSE else 0.0
        try:
            self._lips.sendto(f"say {share:.2f}".encode(), (self._listener, VOICE_PORT))
        except OSError:
            pass  # сеть моргнула: рот закроется сам
