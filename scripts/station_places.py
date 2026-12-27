"""Места, которые пылесос знает по имени: комнаты и точки с плана (:mod:`station_floor`).

Показывают их на странице «Пылесос», а просят голосом: «пропылесось на кухне», «пылесос, подъедь к дивану»."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import NamedTuple, Optional

from station_floor import Floor, unpacked
from station_words import alike, words_of

#: Сторона места, если её не выбрали, и какой она бывает, мм.
SIDE, SIDES = 1500, (1000, 1500, 2000, 3000)
#: Длиннее имени не бывает, больше мест не держим.
NAME_MOST, MOST = 30, 40
#: Стоят перед именем и ничего в нём не меняют: «у дивана» и «к дивану» — одно место.
_BEFORE = frozenset("на в во у к ко под за около возле рядом с со перед между из от до по".split())


class Place(NamedTuple):
    """Место: комната по номеру на плане или квадрат со стороной ``side`` вокруг точки."""

    name: str
    room: int = 0
    x: int = 0
    y: int = 0
    side: int = SIDE

    def square(self, side: int = 0) -> list:
        """Углы квадрата: нижний левый и верхний правый."""
        half = (side or self.side) // 2
        return [self.x - half, self.y - half, self.x + half, self.y + half]


def _named(text: str) -> list:
    return [word for word in words_of(text) if word not in _BEFORE]


class Places:
    """План и места на нём, в ``vacuum_map.json``. План сменился — точки остаются: ноль у него тот же, у базы."""

    def __init__(self, path: Path) -> None:
        self._path, self.floor, self.rows = path, None, []
        try:
            book = json.loads(path.read_text(encoding="utf-8"))
            self.floor = unpacked(book["floor"])
            self.rows = [Place(**row) for row in book["places"]]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def learn(self, floor: Floor) -> None:
        """Новый план. Комнаты, названные в приложении, приходят уже с именами."""
        self.floor = floor.cropped()
        for number, name in self.floor.names.items():
            if not any(row.room == number for row in self.rows) and not self.find(name):
                self.rows.append(Place(name[:NAME_MOST], number, *self.floor.rooms().get(number, (0, 0))))
        self._keep()

    def add(self, name: str, room: int = 0, x: int = 0, y: int = 0, side: int = SIDE) -> Place:
        """Назвать комнату или точку. Прежнее имя комнаты и прежнее место с этим именем уходят."""
        name = " ".join(name.split())
        if not _named(name) or len(name) > NAME_MOST:
            raise ValueError(f"имя — слово или несколько, до {NAME_MOST} букв")
        if room and self.floor:
            x, y = self.floor.rooms().get(room, (x, y))
        rows = [row for row in self.rows
                if not (room and row.room == room) and not alike(_named(row.name), _named(name))]
        if len(rows) >= MOST:
            raise ValueError(f"мест уже {MOST}, сначала убери лишние")
        place = Place(name, room, int(x), int(y), side if side in SIDES else SIDE)
        self.rows = [*rows, place]
        self._keep()
        return place

    def drop(self, name: str) -> None:
        self.rows = [row for row in self.rows if row.name != name]
        self._keep()

    def forget(self) -> None:
        """Пылесос сменился: ни план, ни места к новому не подходят."""
        self.floor, self.rows = None, []
        self._path.unlink(missing_ok=True)

    def _keep(self) -> None:
        book = {"floor": self.floor and self.floor.packed(), "places": [row._asdict() for row in self.rows]}
        fresh = self._path.with_suffix(".new")
        fresh.write_text(json.dumps(book, ensure_ascii=False), encoding="utf-8")
        os.replace(fresh, self._path)

    # ---------------------------------------------------------------- слова

    def find(self, text: str) -> Optional[Place]:
        """Место по имени в любом падеже: «кухню», «к дивану»."""
        said = _named(text)
        return next((row for row in self.rows if alike(_named(row.name), said)), None)

    def heard(self, text: str) -> tuple:
        """Названное место и просьба без него: «пропылесось на кухне» → кухня, «пропылесось». Имя длиннее — вернее."""
        words = _named(text)
        for row in sorted(self.rows, key=lambda row: -len(_named(row.name))):
            size = len(_named(row.name))
            for at in range(len(words) - size + 1):
                if alike(_named(row.name), words[at:at + size]):
                    return row, " ".join(words[:at] + words[at + size:])
        return None, text

    def told(self) -> str:
        """Все места одной строкой."""
        return ", ".join(row.name for row in self.rows)
