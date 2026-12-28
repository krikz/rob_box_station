"""Порт отладки колонки — не для соседей по вайфаю.

Root берут через adb, и adbd так и остаётся слушать сеть: любой в домашнем вайфае получал оболочку root без ключа, а с ней —
ключи от облаков, память дома и пылесос (нашли 28.12). Вход на колонку после рута — ssh с ключом, поэтому к adbd пускаем
только из Tailscale и с неё самой. По кабелю он работает как раньше.

Правила живут до перезагрузки: ставит их хост, при каждом запуске.
"""
from __future__ import annotations

import os
import subprocess
from typing import Callable

#: Последнее слово — чем кончилось; на устройстве без adbd — ничего. Не поднят ssh (порт 2222 — ``08AE``, ``0A`` — слушает) —
#: не закрываем: иначе на колонку не войти вовсе.
_SHUT = """
command -v adbd > /dev/null || exit 0
grep -qE ':08AE 0+:0000 0A' "$1/tcp" "$1/tcp6" || { echo "ssh не поднят"; exit 0; }
iptables -N RBX_ADB 2> /dev/null
iptables -F RBX_ADB && iptables -A RBX_ADB -i lo -j ACCEPT && iptables -A RBX_ADB -i tailscale0 -j ACCEPT &&
iptables -A RBX_ADB -j DROP || exit 1
iptables -C INPUT -p tcp --dport 5555 -j RBX_ADB 2> /dev/null || iptables -I INPUT -p tcp --dport 5555 -j RBX_ADB || exit 1
echo закрыт
"""
_OPEN = """
command -v adbd > /dev/null || exit 0
while iptables -D INPUT -p tcp --dport 5555 -j RBX_ADB 2> /dev/null; do :; done
echo "так велит RBX_ADB=open"
"""


def shut(log: Callable[[str], None], net: str = "/proc/net") -> None:
    """Закрыть порт отладки из домашней сети. ``RBX_ADB=open`` — оставить: adb по вайфаю бывает нужен и хозяину."""
    script = _OPEN if os.environ.get("RBX_ADB", "").strip().lower() == "open" else _SHUT
    try:
        done = subprocess.run(["sh", "-c", script, "sh", net], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log(f"⚠ порт отладки не закрыт: {type(exc).__name__}")
        return
    said = done.stdout.strip()
    if said == "закрыт":
        log("🚪 порт отладки из домашней сети закрыт: вход на колонку — по ssh")
    elif said or done.returncode:
        log(f"⚠ порт отладки из домашней сети не закрыт: {said or done.stderr.strip()[-120:] or done.returncode}")
