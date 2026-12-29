"""Книжка колонки: анекдоты, загадки. Записи — через пустую строку, первая строка каждой — «@» и темы, по которым её
просят. Рассказанное колонка помнит и повторяет, только когда кончится всё."""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_words import same, words_of


class Entry(NamedTuple):
    text: str
    about: tuple  # темы и слова из неё самой
    key: str


def load(path: Path) -> list:
    """Все записи книжки."""
    entries = []
    for block in path.read_text(encoding="utf-8").split("\n\n"):
        about, _, text = block.strip().partition("\n")
        if about.startswith("@") and text:
            words = dict.fromkeys(words_of(f"{about} {text}"))
            entries.append(Entry(text, tuple(words), hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]))
    return entries


class Book:
    """Книжка из ``assets`` и память о рассказанном — ``<имя>.json`` рядом с настройками."""

    def __init__(self, base: Path, name: str, log: Callable[[str], None]) -> None:
        self._log, self._path = log, base / f"{name}.json"
        try:
            self.entries = load(base / "assets" / f"{name}.txt")
        except OSError as exc:  # выпуск постарше: выкручивается модель
            log(f"📖 книжки {name} нет: {exc}")
            self.entries = []
        try:
            told = json.loads(self._path.read_text(encoding="utf-8"))
            self._told = [str(key) for key in told] if isinstance(told, list) else []
        except (OSError, ValueError):
            self._told = []

    def pick(self, topic: str = "") -> Optional[Entry]:
        """Любая на эту тему, которой ещё не было; были все — самая давняя. Нет такой темы — ``None``."""
        words = words_of(topic)
        fits = [entry for entry in self.entries if all(any(same(word, one) for one in entry.about) for word in words)]
        fresh = [entry for entry in fits if entry.key not in self._told]
        chosen = random.choice(fresh) if fresh else min(
            fits, key=lambda entry: self._told.index(entry.key), default=None)
        if chosen:
            self._remember(chosen)
        return chosen

    def _remember(self, entry: Entry) -> None:
        self._told = [key for key in self._told if key != entry.key] + [entry.key]
        spare = self._path.with_suffix(".tmp")
        try:
            spare.write_text(json.dumps(self._told[-len(self.entries):]), encoding="utf-8")
            spare.replace(self._path)
        except OSError as exc:  # не записалось — повторится после перезапуска
            self._log(f"📖 {self._path.name} не записан: {exc}")
