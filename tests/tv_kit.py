"""Приставка на Android понарошку: настоящий протокол ADB по TCP, подпись проверяет открытым ключом. Что на экране и что
играет — в её полях."""

import base64
import contextlib
import re
import secrets
import socket
import struct
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_adb import _SHA1, message  # noqa: E402
from station_tv import _AWAKE, _BOOT, _CABLE, _FRONT, _PINNED, _WHO  # noqa: E402

FOUND = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node resource-id="com.vk.vkvideo:id/search" text="{query}" bounds="[84,16][1890,68]" />
<node resource-id="com.vk.vkvideo:id/video_item_list_root" bounds="[0,216][1920,516]"><node text="Кот Басик"
bounds="[516,240][1840,276]" /></node><node resource-id="com.vk.vkvideo:id/video_item_list_root"
bounds="[0,526][1920,826]" /></hierarchy>"""


class Box(threading.Thread):
    """``trusts`` — ключи, которые она пускает, ``allows`` — разрешат ли с пульта новый, ``results`` — сколько раз поиск
    покажет пустой экран, прежде чем найдёт (``None`` — не найдёт), ``ads`` — сколько раз плеер ответит рекламой."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.trusts, self.allows, self.met = set(), True, []
        self.awake, self.level, self.muted, self.done = True, 9, False, []
        self.who = "DQ08\nSN-1\n33\n"  # модель, серийный номер, версия Android
        self.sessions = ""
        self.packages = ["com.vk.vkvideo", "com.google.android.youtube.tv", "ru.ivi.client", "com.android.settings"]
        self.results, self.ads, self.query, self.video = 1, 2, "", False
        self.links, self.tube, self.uptime = 0, "", 100  # через сколько взглядов видео по ссылке заиграет
        self.at = 0  # и на какой оно секунде
        self.pinned = ""  # кто висит маленьким окном поверх остального
        self.front = "com.google.android.apps.tv.launcherx"  # чьё окно на экране
        self.lit = True  # горит ли сам телевизор: погашенный пультом пропадает с кабеля
        #: ``ready`` — загрузилась ли, ``free`` — отладочный ли у неё Android.
        self.ready, self.boot, self.free, self.root = "1", "boot-1", "1", False
        self._ear = socket.create_server(("127.0.0.1", 0))
        self.port = self._ear.getsockname()[1]
        self.start()

    def run(self) -> None:
        while True:
            try:
                link, _who = self._ear.accept()
            except OSError:  # закрыли
                return
            threading.Thread(target=self._talk, args=(link,), daemon=True).start()

    def close(self) -> None:
        """Выключить: на Linux закрытое ухо, которое кого-то ждёт, ещё одного впустит — сперва перестать слушать."""
        with contextlib.suppress(OSError):
            self._ear.shutdown(socket.SHUT_RDWR)
        self._ear.close()

    # ---------------------------------------------------------------- вход

    def _talk(self, link: socket.socket) -> None:
        with link:
            try:
                if self._enter(link):
                    while True:
                        command, theirs, _zero, data = self._read(link)
                        if command == b"OPEN":
                            self._run(link, theirs, data.rstrip(b"\0").decode("utf-8"))
            except (OSError, struct.error):
                return

    def _enter(self, link) -> bool:
        assert self._read(link)[0] == b"CNXN"
        token = secrets.token_bytes(20)
        link.sendall(message(b"AUTH", 1, 0, token))
        while True:
            _command, kind, _zero, data = self._read(link)
            if kind == 3:  # знакомится: открытый ключ
                key = base64.b64decode(data.rstrip(b"\0").split()[0])
                self.met.append(int.from_bytes(key[8:264], "little"))
                if not self.allows:
                    return False
                self.trusts.add(self.met[-1])
            elif not any(self._signed(data, token, n) for n in self.trusts):
                link.sendall(message(b"AUTH", 1, 0, token))
                continue
            link.sendall(message(b"CNXN", 0x01000001, 4096, b"device::ro.product.model=DQ08;features=cmd\0"))
            return True

    @staticmethod
    def _signed(signature: bytes, token: bytes, n: int) -> bool:
        body = pow(int.from_bytes(signature, "big"), 65537, n).to_bytes(256, "big")
        return body.endswith(b"\0" + _SHA1 + token) and body.startswith(b"\0\1\xff\xff")

    @staticmethod
    def _read(link) -> tuple:
        head = b""
        while len(head) < 24:
            head += (piece := link.recv(24 - len(head)))
            if not piece:
                raise OSError("ушёл")
        command, first, second, size, total, _mirror = struct.unpack("<6I", head)
        data = b""
        while len(data) < size:
            data += link.recv(size - len(data))
        assert sum(data) % (1 << 32) == total
        return command.to_bytes(4, "little"), first, second, data

    # ---------------------------------------------------------------- команды

    def _run(self, link, theirs: int, service: str) -> None:
        link.sendall(message(b"OKAY", 7, theirs))
        if service in ("root:", "unroot:"):  # adbd перезапускается
            self.done.append(service)
            self.root = service == "root:"
            raise OSError("перезапуск")
        out = self._shell(service.partition(":")[2]).encode("utf-8")
        for at in range(0, len(out), 1000):  # длинное — кусками, и каждого ждёт «принято»
            link.sendall(message(b"WRTE", 7, theirs, out[at:at + 1000]))
            assert self._read(link)[0] == b"OKAY"
        link.sendall(message(b"CLSE", 7, theirs))

    def _shell(self, command: str) -> str:
        known = {_WHO: self.who, "getprop ro.product.model": "DQ08\n", "wm size": "Physical size: 1920x1080\n",
                 "cut -d' ' -f1 /proc/uptime": f"{self.uptime}.50\n", 
                 _BOOT: f"{self.ready}\n{self.free}\n{self.boot}\n",
                 "dumpsys power | grep mWakefulness=": f"  mWakefulness={'Awake' if self.awake else 'Asleep'}\n",
                 "pm list packages": "".join(f"package:{name}\n" for name in self.packages),
                 _FRONT: f"  mCurrentFocus=Window{{73c24ab u0 {self.front}/.MainActivity}}\n",
                 _CABLE: f"HDMI-A-1:85:{'connected' if self.lit else 'disconnected'}\n",
                 _PINNED: f"  * Task{{1 #2 type=standard A=10069:{self.pinned} U=0 mode=pinned sz=1}}\n" * bool(
                     self.pinned),
                 "cmd media_session volume --stream 3 --get":
                     f"[V] will get volume\n[V] volume is {0 if self.muted else self.level} in range [0..15]\n"}
        if command in known:
            return known[command]
        if command.startswith("dumpsys media_session"):
            return self._player()
        if command.startswith("uiautomator dump"):
            return self._screen()
        self.done.append(command)
        if command == _AWAKE:
            return "" if self.root else "sh: can't create /sys/power/wake_lock: Permission denied\n"
        if command == "input keyevent KEYCODE_VOLUME_MUTE":
            self.muted = not self.muted
        elif command.endswith(("KEYCODE_WAKEUP", "KEYCODE_SLEEP")):
            self.awake = command.endswith("KEYCODE_WAKEUP")
        elif "volume --stream 3 --set" in command:
            self.level, self.muted = int(command.split()[-1]), False
        elif command.endswith("KEYCODE_HOME"):
            self.front = "com.google.android.apps.tv.launcherx"
        elif command.startswith("am force-stop"):
            self.pinned = "" if command.split()[-1] == self.pinned else self.pinned
        elif command.startswith("cmd package resolve-activity"):
            self.done.pop()
            name = command.split()[-1]
            return "No activity found\n" if "LEANBACK" in command and name == "ru.ivi.client" else (
                f"priority=0 isDefault=false\n{name}/.Main\n")
        elif command.startswith("am start -S"):
            if "com.vk.vkvideo" not in self.packages:
                return "Error: Activity not started, unable to resolve Intent\n"
            self.query, self.video = re.search(r"q=([^']*)'", command).group(1), False
        elif command.startswith("input tap") and self.query:
            self.video = True
        elif "youtube.com/watch" in command:
            self.tube = self.front = command.split()[-1]
        elif "lhd://" in command:
            self.front = command.split()[-1]
        return ""

    def _screen(self) -> str:
        if self.results is None:
            return "ERROR: could not get idle state.\n"
        self.results -= 1
        return FOUND.format(query=self.query) if self.results < 0 else "<?xml version='1.0'?><hierarchy/>"

    def _player(self) -> str:
        if self.tube and self.links is not None:  # сперва ещё видно то, что играло до ссылки
            self.links -= 1
            return session(self.tube, 3, since=self.uptime + (2 if self.links < 0 else -60), at=self.at)
        if not self.video:
            return self.sessions
        self.ads -= 1
        return session("com.vk.vkvideo", 3, 334 if self.ads < 0 else 6, "Кот Басик, Мультики, null")


def session(app: str, state: int, actions: int = 334, about: str = "", since: int = 0, at: int = 0) -> str:
    """Плеер, как его показывает ``dumpsys media_session``. ``at`` — на какой он секунде, ``since`` — когда по часам
    приставки это было."""
    metadata = f"size=5, description={about}" if about else "null"
    return (f"  MEDIA {app}/x (userId=0)\n      package={app}\n      active=true\n      state=PlaybackState "
            f"{{state={state}, position={at * 1000}, buffered position=0, updated={since * 1000}, "
            f"actions={actions}, custom actions=[], error=null}}\n"
            f"      metadata: {metadata}\n")
