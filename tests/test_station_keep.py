"""Файлы колонки после обрыва питания: прежний или новый, но не пустой."""

import json
import os
import re
from pathlib import Path

import pytest
import station_keep
from station_keep import keep, keep_json

SCRIPTS = Path(station_keep.__file__).parent


def test_the_content_is_on_the_disk_before_the_name(tmp_path, monkeypatch):
    """Переименовали раньше, чем содержимое легло на флешку, — обрыв питания оставит пустой файл (29.12.2026)."""
    path, order = tmp_path / "player.json", []
    path.write_text("прежний", encoding="utf-8")
    fsync, replace = os.fsync, os.replace

    def synced(number):
        fsync(number)
        order.append(("fsync", os.fstat(number).st_size, path.read_text(encoding="utf-8")))

    def replaced(old, new):
        order.append(("replace", Path(old).stat().st_size, Path(new).name))
        replace(old, new)

    monkeypatch.setattr(station_keep.os, "fsync", synced)
    monkeypatch.setattr(station_keep.os, "replace", replaced)
    keep(path, "новый")
    size = len("новый".encode("utf-8"))
    assert order == [("fsync", size, "прежний"), ("replace", size, "player.json")]
    assert path.read_text(encoding="utf-8") == "новый" and os.listdir(tmp_path) == ["player.json"]


def test_a_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "alarms.json"
    keep_json(path, ["семь утра"])

    def full(number):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(station_keep.os, "fsync", full)
    with pytest.raises(OSError):
        keep_json(path, [])
    assert json.loads(path.read_text(encoding="utf-8")) == ["семь утра"] and os.listdir(tmp_path) == ["alarms.json"]


def test_a_torn_write_of_the_past_does_not_get_in_the_way(tmp_path):
    (tmp_path / "tv.json.new").write_text("оборвано", encoding="utf-8")
    keep(tmp_path / "tv.json", b"{}", 0o600)
    assert os.listdir(tmp_path) == ["tv.json"]


@pytest.mark.skipif(os.name == "nt", reason="права файлов — Linux")
def test_keys_are_for_the_owner_only(tmp_path):
    keep(tmp_path / ".env", "KEY=1\n", 0o600)
    keep(tmp_path / "lists.json", "{}")
    assert [(tmp_path / name).stat().st_mode & 0o777 for name in (".env", "lists.json")] == [0o600, 0o644]


def test_nobody_renames_a_file_that_may_be_empty():
    """«Записать рядом и переименовать» без ``fsync`` — ровно та ошибка. Книжки пишет только :mod:`station_keep`, а
    код обновления — :mod:`station_update` со своим ``fsync``."""
    renames = re.compile(r"\b(?:spare|fresh|tmp)\.replace\(|\bos\.replace\(")
    found = {path.name for path in SCRIPTS.glob("*.py") if renames.search(path.read_text(encoding="utf-8"))}
    assert found == {"station_keep.py", "station_update.py"}
    assert "os.fsync(" in (SCRIPTS / "station_update.py").read_text(encoding="utf-8")
