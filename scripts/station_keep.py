"""Запись файла, которая переживает обрыв питания: на диске останется прежний файл или новый, но не пустой.

29.12.2026 колонка перезагрузилась через полминуты после записи — и ``player.json``, ``diary.json`` и ``spent.json``
стали по ноль байт. «Записать рядом и переименовать» мало: переименование флешка (UBIFS) запоминает сразу, а само
содержимое Linux держит в памяти до тридцати секунд. Поэтому сначала дождаться, пока оно ляжет (``fsync``: на колонке —
3 мс, большой файл — 12), и только потом переименовать."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Union


def keep(path: Path, data: Union[str, bytes], mode: int = 0o644) -> None:
    """Записать файл целиком. ``mode`` — кому его читать: личное и ключи — ``0o600``. Не вышло — ``OSError``, прежний
    файл цел, рядом ничего не осталось."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    spare = path.with_name(f"{path.name}.new")
    spare.unlink(missing_ok=True)  # остаток оборванной записи: права у него могут быть чужие
    try:
        with open(os.open(spare, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), mode), "wb") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        os.replace(spare, path)
    finally:
        spare.unlink(missing_ok=True)


def keep_json(path: Path, value: object, mode: int = 0o644) -> None:
    """То же для книжки в JSON."""
    keep(path, json.dumps(value, ensure_ascii=False), mode)


def settle() -> None:
    """Дождаться, пока на флешку ляжет всё записанное: когда файлов много и писали их не через :func:`keep`."""
    getattr(os, "sync", lambda: None)()  # на Windows, где бегут тесты, его нет
