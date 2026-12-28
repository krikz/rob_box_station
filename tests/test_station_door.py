"""Порт отладки (``station_door``): из домашней сети — закрыт, с самой колонки и из Tailscale — нет."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_door  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="скрипт — для sh колонки")

#: Поддельный iptables помнит правила файлом: одно правило — одна строка, как их пишет ``iptables -S``.
IPTABLES = """#!/bin/sh
rules="$(dirname "$0")/rules"
touch "$rules"
[ -f "$(dirname "$0")/broken" ] && { echo "нет такого модуля" >&2; exit 1; }
do="$1"; chain="$2"; shift 2
case "$do" in
  -N) grep -qx -- "-N $chain" "$rules" && exit 1; echo "-N $chain" >> "$rules" ;;
  -F) grep -vE -- "^-A $chain " "$rules" > "$rules.new"; mv "$rules.new" "$rules" ;;
  -A) echo "-A $chain $*" >> "$rules" ;;
  -I) { echo "-A $chain $*"; cat "$rules"; } > "$rules.new"; mv "$rules.new" "$rules" ;;
  -C) grep -qxF -- "-A $chain $*" "$rules" ;;
  -D) grep -qxF -- "-A $chain $*" "$rules" || exit 1
      grep -vxF -- "-A $chain $*" "$rules" > "$rules.new"; mv "$rules.new" "$rules" ;;
esac
"""
LISTENS = "   1: 00000000:08AE 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 5116\n"
TALKS = "   2: 7701A8C0:08AE 0201A8C0:C350 01 00000000:00000000 00:00000000 00000000     0        0 7001\n"
DOOR = "-A INPUT -p tcp --dport 5555 -j RBX_ADB"
SHUT = [DOOR, "-N RBX_ADB", "-A RBX_ADB -i lo -j ACCEPT", "-A RBX_ADB -i tailscale0 -j ACCEPT", "-A RBX_ADB -j DROP"]


@pytest.fixture
def station(tmp_path, monkeypatch):
    """Колонка после рута: adbd есть, ssh слушает, правил ещё нет."""
    class Station:
        log: list = []

        def tool(self, name, text="#!/bin/sh\n"):
            (tmp_path / name).write_text(text, encoding="utf-8")
            (tmp_path / name).chmod(0o755)

        def rules(self):
            return (tmp_path / "rules").read_text(encoding="utf-8").splitlines() if (tmp_path / "rules").exists() else []

        def start(self):
            self.log = []
            station_door.shut(self.log.append, str(tmp_path))
            return self.log

    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.delenv("RBX_ADB", raising=False)
    (tmp_path / "tcp").write_text(LISTENS, encoding="utf-8")
    (tmp_path / "tcp6").write_text("", encoding="utf-8")
    station = Station()
    station.tool("adbd")
    station.tool("iptables", IPTABLES)
    station.folder = tmp_path
    return station


def test_neighbours_are_kept_out(station):
    """Дверь — первым правилом цепочки: что бы ни решали дальше, решено здесь. Перезапуск её не множит."""
    for _ in range(3):
        assert station.start() == ["🚪 порт отладки из домашней сети закрыт: вход на колонку — по ssh"]
        assert sorted(station.rules()) == sorted(SHUT) and station.rules()[-1].endswith("-j DROP")


@pytest.mark.parametrize("table", ["", TALKS])
def test_the_last_way_in_is_not_shut(station, table):
    """ssh не слушает — вход на колонку остался один."""
    (station.folder / "tcp").write_text(table, encoding="utf-8")
    assert station.start() == ["⚠ порт отладки из домашней сети не закрыт: ssh не поднят"] and station.rules() == []


def test_owner_may_keep_it_open(station, monkeypatch):
    station.start()
    monkeypatch.setenv("RBX_ADB", "open")
    assert "RBX_ADB=open" in station.start()[0] and DOOR not in station.rules()
    monkeypatch.delenv("RBX_ADB")
    station.start()
    assert DOOR in station.rules()


def test_trouble_is_told_and_nothing_more(station):
    (station.folder / "broken").touch()
    assert station.start() == ["⚠ порт отладки из домашней сети не закрыт: нет такого модуля"]


def test_nothing_to_shut_without_adbd(station):
    (station.folder / "adbd").unlink()
    assert station.start() == [] and station.rules() == []
