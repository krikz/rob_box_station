"""Комплект колонки, где вместо программы пения CHIMERA — подмена: тестам нужен певец, а не настоящий голос."""

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ON_LINUX = pytest.mark.skipif(os.name == "nt", reason="подмена — скрипт sh, а запускает её nice")
#: Без заказа — код 2, как у настоящей; заказ и слова команды кладёт рядом с собой.
PROGRAM = """#!/bin/sh
[ $# -eq 0 ] && exit 2
echo "$@" > "$0.args"
cat > "$0.order"
echo '{"seconds": SECONDS}' >&2
printf sound
"""


def kit(base: Path, seconds: float = 3.0) -> Path:
    """Разложить комплект в ``base``. Возвращает файл подмены."""
    shutil.copytree(ROOT / "assets", base / "assets")
    program_file = base / "assets" / "chimera" / "chimera-live"
    put_program(program_file, PROGRAM.replace("SECONDS", str(seconds)).encode("utf-8"))
    program_file.chmod(0o644)  # как кладёт обновлятор
    return program_file


def put_program(program_file: Path, data: bytes) -> None:
    """Другие байты программы — и манифест, который им верит."""
    program_file.write_bytes(data)
    manifest = program_file.parents[1] / "chimera.json"
    profile = json.loads(manifest.read_text(encoding="utf-8"))
    profile["program"]["sha256"] = hashlib.sha256(data).hexdigest()
    manifest.write_text(json.dumps(profile), encoding="utf-8")
