"""Лицо в рамке Игортрет: сценки к радости и к беде.

Контракт: GOODWORKRINKZ/igortret, docs/face-tool.md. Сценка — один запрос ``POST /api/face`` до двенадцати шагов: все
кадры рисует сама рамка и сама возвращает лицо на место. Наряд и облик она оставляет — их возвращает последний шаг."""
from __future__ import annotations

import random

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
    """Наряд, когда надели ещё и это. Шляпа и корона занимают одно место."""
    keep = [item for item in now if not (item in _ON_THE_HEAD and _ON_THE_HEAD & set(put_on))]
    return [item for item in WARDROBE if item in keep or item in put_on]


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
