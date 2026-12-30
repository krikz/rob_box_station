"""Сторож связи: что он пробует, когда интернет пропал, и что пишет в журнал."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_netwatch as watch  # noqa: E402

HOTSPOT, ROUTER = "ROS2", "Дача"


class _Home:
    """Дом и ``sh``. ``good`` — сети с интернетом, ``around`` — какие слышно, ``saved`` — какие записаны, ``at`` — где
    колонка сейчас. ``cure`` — какая команда возвращает интернет и без перехода, ``breaks`` — когда он пропадает,
    ``back`` — когда вернётся сам, ``taken`` — когда за сеть возьмётся человек, ``running`` — что запущено."""

    def __init__(self, cure: str = "", good: tuple = (), around: tuple = (HOTSPOT,), saved: tuple = (HOTSPOT,),
                 breaks: float = 30.0, back: float = 1e9, taken: float = 1e9,
                 running: tuple = ("tailscaled", "dhcpcd")) -> None:
        self.cure, self.good, self.around, self.saved = cure, good, around, saved
        self.breaks, self.back, self.taken, self.running = breaks, back, taken, set(running)
        self.now, self.at, self.cured, self.joined = 0.0, HOTSPOT, False, True
        self.levels = dict.fromkeys(saved, "2")
        self.log, self.did, self.asked, self.lost, self.cuts = [], [], [], [], []
        self.guard = watch.Guard(self._note, self.online, self.shell, self.nap, lambda: self.now,
                                 lambda: self.now >= self.taken,
                                 lambda: self.cuts.append((self.now, watch.station_net.PACE.lost)) or 3)

    def _note(self, line: str) -> None:
        """Починка — в ``log``; сам обрыв и возвращение видны по ``cuts`` и ``PACE.lost``."""
        if not line.startswith(("🌐 интернет пропал", "🌐 интернет снова")):
            self.log.append(line)

    def online(self) -> bool:
        return self.now < self.breaks or self.now >= self.back or self.cured or self.at in self.good

    def nap(self, seconds: float) -> None:
        self.lost += [self.now] if self.guard.lost else []
        self.now += seconds

    @staticmethod
    def _coded(name: str) -> str:
        return "".join(chr(byte) if 32 <= byte < 127 else f"\\x{byte:02x}" for byte in name.encode("utf-8"))

    def shell(self, command: str) -> tuple:
        if command.startswith("pidof"):
            return int(command.split()[1] not in self.running), ""
        if "echo" in command:
            return 0, "Wi-Fi COMPLETED\nроутер отвечает: да\n"
        if command.startswith(watch.WPA) and "reassociate" not in command:
            return 0, self.wpa(*command.split(";")[0].split()[3:])
        if command != "true":
            self.did.append(command)
            self.running -= {"tailscaled"} if "stop" in command else set()
            self.running |= {"tailscaled"} if "start" in command else set()
        self.cured = self.cured or bool(self.cure) and self.cure in command
        return 0, ""

    def wpa(self, do: str, *rest) -> str:
        self.asked.append(do)
        self.now += 5.0 if do == "scan" else 0.0
        if do == "status":
            return "wpa_state=" + ("COMPLETED" if self.joined else "SCANNING")
        if do == "list_networks":
            return "\n".join(["network id / ssid / bssid / flags", *(
                f"{number}\t{self._coded(name)}\tany\t{'[CURRENT]' if name == self.at else ''}"
                for number, name in enumerate(self.saved))])
        if do == "scan_results":
            return "\n".join(["bssid / frequency / signal level / flags / ssid", *(
                f"aa\t2412\t{-50 - number}\t[WPA2]\t{self._coded(name)}" for number, name in enumerate(self.around))])
        if do == "select_network":
            self.at = self.saved[int(rest[0])]
        if do == "get_network":
            return self.levels[self.saved[int(rest[0])]]
        if do == "set_network":
            self.levels[self.saved[int(rest[0])]] = rest[2]
        return "OK"

    def live(self, until: float) -> "_Home":
        while self.now < until:
            self.guard.turn()
        return self


@pytest.fixture(autouse=True)
def remembered(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(watch, "remember_networks", calls.append)
    monkeypatch.setattr(watch.station_net, "PACE", watch.station_net.Pace())
    return calls


def test_everybody_who_waits_for_a_cloud_is_told_at_once():
    """30.12, машина: связь пропала посреди дела, и колонка до минуты молча ждала — «завис»."""
    home = _Home(back=80.0)
    home.live(39)
    assert not home.cuts
    home.live(130)
    assert home.cuts == [(50, True)]  # первая неудача — в 40, через десять секунд ясно; новых соединений уже не начинают
    assert not watch.station_net.PACE.lost


def test_short_hiccup_cuts_nothing():
    home = _Home(breaks=39.0, back=42.0).live(200)
    assert not home.cuts and 40 in home.lost


def test_guard_looks_at_once_when_asked():
    """Облако молчит подозрительно долго: ждать двадцать секунд до проверки незачем."""
    home = _Home(breaks=1e9)
    home.guard.look()
    home.guard.turn()
    assert home.now == 0.0
    home.guard.turn()
    assert home.now == watch.CHECK_S


def test_short_hiccup_is_let_alone_but_the_host_knows_of_it():
    home = _Home(back=70.0).live(200)
    assert not home.did and not home.log and home.lost == [40, 45, 50, 55, 60, 65]


def test_leaves_the_hotspot_without_internet_for_the_router_it_knows(remembered):
    """27.12: колонка сидела в раздаче телефона с домашним именем сети, а рядом была сеть роутера."""
    home = _Home(good=(ROUTER,), around=(HOTSPOT, "Чужая", ROUTER), saved=(HOTSPOT, ROUTER)).live(400)
    assert home.at == ROUTER and home.levels == {HOTSPOT: "2", ROUTER: "3"}  # и после обрыва выберет её
    assert len(remembered) == 1  # и после перезагрузки
    assert home.log == ["🌐 интернета нет уже 60 с — Wi-Fi COMPLETED, роутер отвечает: да",
                        "🌐 интернет вернулся, помогло: перейти в другую знакомую сеть"] and not home.did


def test_same_from_the_very_start():
    assert _Home(good=(ROUTER,), around=(ROUTER,), saved=(HOTSPOT, ROUTER), breaks=0.0).live(300).at == ROUTER


def test_other_network_is_no_better_so_it_mends_this_one():
    home = _Home("reassociate", around=(ROUTER, HOTSPOT), saved=(HOTSPOT, ROUTER)).live(400)
    assert home.log[1] == "🌐 в другой знакомой сети его тоже нет"
    assert home.log[-1].endswith("подключиться к Wi-Fi заново")
    assert home.levels == {HOTSPOT: "2", ROUTER: "2"}


@pytest.mark.parametrize("cure, tried, name", [
    ("reassociate", 1, "подключиться к Wi-Fi заново"), ("dhcpcd -n wlan0", 2, "взять адрес заново"),
    ("S99ztailscale stop", 3, "остановить Tailscale"), ("ifconfig wlan0 up", 4, "выключить и включить Wi-Fi")])
def test_goes_from_the_harmless_to_the_rough_and_tells_what_has_helped(cure, tried, name):
    home = _Home(cure).live(300)
    assert len(home.did) == tried and home.log[-1] == f"🌐 интернет вернулся, помогло: {name}"
    assert len([line for line in home.log if "не помогло" in line]) == tried - 1


def test_what_is_not_there_is_not_touched():
    did = _Home(running=()).live(400).did
    assert len(did) == 2 and not any("tailscale" in command or command == "dhcpcd -n wlan0" for command in did)


def test_nothing_helps_so_it_waits_and_tries_again():
    home = _Home().live(400)
    assert len(home.did) == 4 and home.log[-1] == "🌐 своими силами не вышло — жду"
    home.live(1500)
    assert len(home.did) == 7  # Tailscale уже стоит
    assert _Home(back=600.0).live(700).log[-1] == "🌐 интернет вернулся сам"


def _starts(home: _Home) -> list:
    """Когда Tailscale запускали снова."""
    moments, plain = [], home.guard._shell

    def shell(command: str) -> tuple:
        if command.endswith("ztailscale start"):
            moments.append(home.now)
        return plain(command)

    home.guard._shell = shell
    return moments


def test_tailscale_comes_back_when_the_net_holds():
    """30.12 в машине интернет возвращался сам, а Tailscale после этого молчал час: письма и журнал не доходили."""
    home = _Home("S99ztailscale stop")
    starts = _starts(home)
    home.live(1000)
    assert "tailscaled" in home.running and home.log[-1].endswith("снова запускаю Tailscale")
    assert len(starts) == 1 and starts[0] < 420
    home.cured, home.breaks = False, home.now  # ещё один обрыв, через десять минут: снова ни при чём
    home.live(home.now + 700)
    assert "tailscaled" in home.running and len(starts) == 2


def test_tailscale_that_breaks_the_net_waits_longer_and_longer(monkeypatch):
    home = _Home()
    monkeypatch.setattr(home, "online", lambda: "tailscaled" not in home.running)
    home.guard._online, starts = home.online, _starts(home)
    home.live(10 * 3600)
    waits = [round((later - sooner) / 3600) for sooner, later in zip(starts, starts[1:])]
    assert waits[:2] == [1, 4] and len(starts) == 4


def test_tailscale_waits_for_the_net_not_for_the_clock():
    """Интернета не было двадцать минут: три минуты считаются с того, как он вернулся."""
    home = _Home(back=1300.0)
    starts = _starts(home)
    home.live(3000)
    assert len(starts) == 1 and starts[0] >= 1300 + watch.WAITS_S[0]


@pytest.mark.parametrize("joined, taken", [(False, 1e9), (True, 0.0)])
def test_person_who_sets_the_network_up_is_not_disturbed(joined, taken):
    """Ни к чему не подключена — новое место, сеть вписывают с телефона; или меняют её прямо сейчас."""
    home = _Home(breaks=0.0, taken=taken)
    home.joined = joined
    home.live(2000)
    assert not home.did and not home.log and home.at == HOTSPOT


@pytest.mark.parametrize("saved, taken, at, steps", [
    ((HOTSPOT, ROUTER), 103.0, HOTSPOT, 0), ((HOTSPOT, ROUTER), 115.0, ROUTER, 0), ((HOTSPOT,), 115.0, HOTSPOT, 1)])
def test_person_takes_over_while_it_mends(saved, taken, at, steps):
    """Чинит — минуты: следующий её шаг оборвал бы подключение, которое человек начал с телефона."""
    home = _Home(around=(HOTSPOT, ROUTER), saved=saved, taken=taken).live(3000)
    assert home.at == at and len(home.did) == steps
    assert "enable_network" not in home.asked and len(home.log) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="нужен sh")
def test_facts_are_a_real_script():
    """Имён сетей и адресов в них нет: журнал уходит с жалобой в открытый GitHub."""
    told = watch.Guard(print).facts()
    assert "77.88.8.8 отвечает:" in told and "роутер отвечает:" in told and "\n" not in told
    for step in watch.STEPS:
        assert subprocess.run(["sh", "-n", "-c", step.command], check=False).returncode == 0
