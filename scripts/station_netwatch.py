"""Wi-Fi есть, а интернета нет: колонка чинит связь сама и пишет в журнал, что помогло.

27.12 хозяин увёз колонку и раздал с телефона сеть с тем же именем, что дома. Колонка узнала имя, села в раздачу, где
интернета не было, и «зависала»: имя слышит, а ответить не может. Рядом при этом была сеть роутера, которую она тоже
знала. Поэтому первым делом — перейти в другую знакомую сеть, а уже потом шаги, которые заменяют перезагрузку, от
безобидного к грубому. А пока интернета нет, хост видит это по ``Guard.lost`` и облаков не ждёт.
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from typing import Callable, NamedTuple

import station_net
from station_setup import WIFI_BUSY, remember_networks, scan_ssids, wpa_name

#: Как часто проверяем; столько без связи подряд — обрыв: у домашней сети бывают заминки и короче. Столько ждём толку от
#: шага, и через столько пробуем всё сначала, если не помогло ничего.
CHECK_S, LOST_S, HELPS_S, REST_S = 20.0, 60.0, 40.0, 900.0
#: Столько секунд не отвечает ни одно облако — интернета нет: всё, что его ждёт, обрываем (``station_net.hang_up``).
CUT_S = 6.0
#: Остановили Tailscale, а он, скорее всего, ни при чём: в машине интернет возвращается сам, и совпасть с этим шагом ему
#: легко. Столько связь держится — запускаем снова. Пропала в первые же ``GUILTY_S`` после запуска — похоже, виноват он:
#: ждём дольше, а повторилось — ещё дольше. Но не навсегда: по нему к колонке приходят письма.
WAITS_S, GUILTY_S = (180.0, 3600.0, 4 * 3600.0), 180.0
TAILSCALE = "/etc/init.d/S99ztailscale"
WPA = "wpa_cli -i wlan0"


class Step(NamedTuple):
    """Шаг починки: как назвать в журнале, что сделать и когда он уместен (команда вышла с нулём)."""

    name: str
    command: str
    when: str = "true"


class _Taken(Exception):
    """За сеть взялся человек: бросить всё как есть, дальше — он."""


STOP_TAILSCALE = Step("остановить Tailscale", f"{TAILSCALE} stop", "pidof tailscaled")
STEPS = (
    Step("подключиться к Wi-Fi заново", f"{WPA} reassociate"),
    Step("взять адрес заново", "dhcpcd -n wlan0", "pidof dhcpcd"),
    STOP_TAILSCALE,
    Step("выключить и включить Wi-Fi",
         f"ifconfig wlan0 down; sleep 3; ifconfig wlan0 up; sleep 2; {WPA} reassociate; dhcpcd -n wlan0"),
)
#: Что видно в момент обрыва. Имён сетей и адресов здесь нет: журнал уходит с жалобой в открытый GitHub.
_FACTS = r"""
yes() { "$@" > /dev/null 2>&1 && echo да || echo нет; }
gate=$(ip route | awk '/default/ {print $3; exit}')
echo "Wi-Fi $(wpa_cli -i wlan0 status | sed -n 's/^wpa_state=//p')"
echo "адрес есть: $(yes sh -c 'ip -4 addr show wlan0 | grep -q inet')"
echo "роутер отвечает: $(yes ping -c 2 -W 2 "$gate")"
echo "77.88.8.8 отвечает: $(yes ping -c 2 -W 2 77.88.8.8)"
command -v nslookup > /dev/null && echo "имена находятся: $(yes nslookup ya.ru)"
echo "памяти свободно, МБ: $(free -m | awk 'NR==2 {print $7}')"
echo "Tailscale работает: $(yes pidof tailscaled)"
"""


def _shell(command: str) -> tuple:
    """Код и вывод; дольше полуминуты не ждём."""
    try:
        done = subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"{type(exc).__name__}"
    return done.returncode, done.stdout


class Guard:
    """Сторож связи в своём потоке (:meth:`run`). ``busy`` — сеть сейчас меняет человек: не мешать.

    ``lost`` — интернета нет: последняя проверка, не старше ``CHECK_S``."""

    def __init__(self, log: Callable[[str], None], online: Callable[[], bool] = station_net.online,
                 shell: Callable[[str], tuple] = _shell, nap: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, busy: Callable[[], bool] = WIFI_BUSY.is_set,
                 cut: Callable[[], int] = station_net.hang_up) -> None:
        self._log, self._online, self._shell = log, online, shell
        self._nap, self._clock, self._busy, self._cut = nap, clock, busy, cut
        self.lost, self._silent_since = False, None
        self._hurry = threading.Event()
        self._tailscale_at = 0.0  # когда запустить его снова; 0 — не останавливали
        self._tailscale_since = float("-inf")  # когда запустили снова
        self._blamed = 0  # сколько раз подряд интернет пропадал сразу после этого

    def run(self) -> None:
        while True:
            try:
                self.turn()
            except Exception as exc:  # noqa: BLE001 — сторож не должен умереть первым
                self._log(f"🌐 сторож связи: {type(exc).__name__}: {exc}")
                self._nap(CHECK_S)

    def turn(self) -> None:
        """Проверить, починить, подождать."""
        try:
            if self._comes_back(LOST_S):
                self._return_tailscale()
            elif self._joined():  # ни к чему не подключена — новое место: сеть вписывают с телефона
                self._mend()
        except _Taken:
            pass
        until = self._clock() + CHECK_S
        while self._clock() < until and not self._hurry.is_set():
            self._nap(1.0)
        self._hurry.clear()

    def look(self) -> None:
        """Облако подозрительно молчит: проверить сейчас, а не когда подойдёт срок."""
        self._hurry.set()

    def _looked(self) -> bool:
        """Есть ли интернет. Нет его дольше :data:`CUT_S` — оборвать всё, что ждёт облако: пусть скажет об этом, а не
        молчит до минуты."""
        began = self._clock()
        there = self._online()
        if there:
            self._silent_since = None
        elif self._silent_since is None:
            self._silent_since = began
        gone = self._silent_since is not None and self._clock() - self._silent_since >= CUT_S
        if gone and not station_net.PACE.lost:
            station_net.PACE.lost = True
            self._log(f"🌐 интернет пропал, оборвано ожиданий: {self._cut()}")
        elif there and station_net.PACE.lost:
            station_net.PACE.lost = False
            self._log("🌐 интернет снова есть")
        return there

    def _mend(self) -> None:
        self._log(f"🌐 интернета нет уже {LOST_S:.0f} с — {self.facts()}")
        guilty = self._clock() - LOST_S - self._tailscale_since < GUILTY_S
        self._blamed = self._blamed + 1 if guilty else 0
        if not (self._moves() or self._steps()):
            self._log("🌐 своими силами не вышло — жду")
            if self._comes_back(REST_S):
                self._log("🌐 интернет вернулся сам")
        if self._tailscale_at:
            self._rest_tailscale()

    def _rest_tailscale(self) -> None:
        """Tailscale остановлен: когда запустить его снова, если связь продержится."""
        self._tailscale_at = self._clock() + WAITS_S[min(self._blamed, len(WAITS_S) - 1)]

    def facts(self) -> str:
        return re.sub(r"\s*\n\s*", ", ", self._shell(_FACTS)[1].strip())

    def _joined(self) -> bool:
        return "wpa_state=COMPLETED" in self._shell(f"{WPA} status")[1]

    # ---------------------------------------------------------------- другая сеть

    def _moves(self) -> bool:
        """Перейти в другую знакомую сеть, которую слышно; с интернетом — остаться в ней и впредь выбирать её."""
        for number in self._others():
            self._do(f"{WPA} select_network {number}")
            found = self._comes_back(HELPS_S)
            if found:
                self._prefer(number)
            self._do(f"{WPA} enable_network all")
            if found:
                self._do(f"{WPA} save_config")
                remember_networks(self._log)
                self._log("🌐 интернет вернулся, помогло: перейти в другую знакомую сеть")
                return True
            self._log("🌐 в другой знакомой сети его тоже нет")
        return False

    def _others(self) -> list:
        """Номера записанных сетей, которые сейчас слышно, кроме нынешней; сильные — первыми."""
        saved = [(line.split("\t") + ["", "", ""])[:4] for line in self._listed("list_networks")]
        now = {wpa_name(name) for _, name, _, flags in saved if "CURRENT" in flags}
        self._shell(f"{WPA} scan; sleep 5")
        around = scan_ssids(self._shell(f"{WPA} scan_results")[1])
        known = {wpa_name(name): number for number, name, _, _ in saved if number.isdigit()}
        return [known[name] for name in around if name in known and name not in now]

    def _listed(self, what: str) -> list:
        return self._shell(f"{WPA} {what}")[1].splitlines()[1:]

    def _prefer(self, number: str) -> None:
        levels = [self._shell(f"{WPA} get_network {line.split()[0]} priority")[1].strip()
                  for line in self._listed("list_networks") if line[:1].isdigit()]
        top = max((int(level) for level in levels if level.lstrip("-").isdigit()), default=0)
        self._do(f"{WPA} set_network {number} priority {top + 1}")

    # ---------------------------------------------------------------- то же, что даёт перезагрузка

    def _steps(self) -> bool:
        for step in STEPS:
            if self._shell(step.when)[0]:
                continue
            self._do(step.command)
            if step is STOP_TAILSCALE:
                self._rest_tailscale()
            if self._comes_back(HELPS_S):
                self._log(f"🌐 интернет вернулся, помогло: {step.name}")
                return True
            self._log(f"🌐 не помогло: {step.name}")
        return False

    def _do(self, command: str) -> None:
        if self._busy():
            raise _Taken
        self._shell(command)

    def _comes_back(self, within: float) -> bool:
        """Есть ли интернет, а нет — вернётся ли за ``within`` с."""
        until = self._clock() + within
        while True:
            self.lost = not self._looked()
            if not self.lost or self._clock() >= until:
                return not self.lost
            if self._busy():
                raise _Taken
            self._nap(5.0)

    def _return_tailscale(self) -> None:
        if self._tailscale_at and self._clock() >= self._tailscale_at:
            self._tailscale_at, self._tailscale_since = 0.0, self._clock()
            self._shell(f"{TAILSCALE} start")
            self._log("🌐 связь держится — снова запускаю Tailscale")
