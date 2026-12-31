"""Первая настройка колонки (ADR-0167 Ш6): Wi-Fi по Bluetooth (Improv Wi-Fi) и страница настроек в локальной сети.

* **Improv Wi-Fi по BLE** (https://www.improv-wifi.com/ble/): GATT-сервис через BlueZ D-Bus (``bluetoothd -E``,
  ``dbus-next``). С телефона на Android — Chrome, страница improv-wifi.com, кнопка «Connect». Колонка просит
  подтверждения любой кнопкой колонки (состояние «нужна авторизация»), потом принимает имя сети и пароль.
* **Смена сети без риска потерять колонку** (:func:`connect_wifi`): новая сеть добавляется к сохранённым. Не
  подключилась за ``WIFI_WAIT_S`` — колонка сама вернётся в прежнюю. А новой рядом и нет — запомнит: сеть нового
  места вписывают ещё из дома.
* **Страница настроек** ``http://<колонка>:8080/``: вейк, голос, громкость, яркость кольца, часовой пояс, ключи
  LLM/TTS (видны только последние 4 знака), промпт (персона + дополнение колонки, свои копии — ``Prompts``; основа —
  в ядре), смена сети Wi-Fi (тем же безопасным ``connect_wifi``). Сохранение — только в окно после
  нажатия любой кнопки колонки (как Improv): чужой в сети не сменит.

Чистые функции (разбор пакетов Improv, проверка настроек, форма) — без D-Bus, их гоняет ``tests/test_station_setup.py``.
"""
import asyncio  # без ``from __future__ import annotations``: dbus-next читает сигнатуры D-Bus из аннотаций
import contextlib
import html
import ipaddress
import json
import os
import re
import threading
import urllib.parse
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

import station_keys
import station_midnight
from station_clock import steady
from station_keep import keep

IMPROV_SERVICE = "00467768-6228-2272-4663-277478268000"
CHAR_STATE = "00467768-6228-2272-4663-277478268001"
CHAR_ERROR = "00467768-6228-2272-4663-277478268002"
CHAR_RPC = "00467768-6228-2272-4663-277478268003"
CHAR_RESULT = "00467768-6228-2272-4663-277478268004"
CHAR_CAPS = "00467768-6228-2272-4663-277478268005"
#: Состояния и ошибки Improv (спецификация BLE).
AUTH_REQUIRED, AUTHORIZED, PROVISIONING, PROVISIONED = 1, 2, 3, 4
ERR_NONE, ERR_INVALID, ERR_UNKNOWN_CMD, ERR_CONNECT, ERR_NOT_AUTHORIZED, ERR_UNKNOWN = 0, 1, 2, 3, 4, 0xFF
CMD_WIFI, CMD_IDENTIFY = 1, 2
CAP_IDENTIFY = 0x01
#: Окно после нажатия любой кнопки колонки, когда можно настраивать: страницу — и Improv, где имя сети и пароль ещё
#: набирают на телефоне (27.12 минуты не хватило: форма пропала вместе с набранным).
AUTH_S, IMPROV_S = 60.0, 180.0
WIFI_WAIT_S = 30.0
#: Чем кончилась смена сети: подключилась, не вышло, такой сети рядом нет — запомнила.
JOINED, REFUSED, LATER = "joined", "refused", "later"
#: Сеть меняют прямо сейчас — сторожу связи (``station_netwatch``) не вмешиваться.
WIFI_BUSY = threading.Event()
HTTP_PORT = int(os.environ.get("RBX_HTTP_PORT", "8080"))
#: Через столько секунд страница, на которой чего-то ждут, заглядывает снова.
AGAIN_S = 4
#: Ключи, которые правятся со страницы (имена из ``scripts/dialogue/.env`` колонки). Токена обновлений здесь нет
#: намеренно: репозиторий публичный, обновления читаются анонимно, а лишнее поле только сбивало — 08.11 отозванный
#: токен из него ронял обновления в 401 (issue #11). Если репозиторий когда-нибудь закроют, GITHUB_TOKEN вписывается в
#: ``.env`` руками. ``MINIMAX_GROUP_ID`` и ``JEV_API_KEY`` колонке не нужны: голос идёт и без первого, второго она не
#: зовёт.
KEY_NAMES = station_keys.NAMES
#: Лог хоста для страницы ``/log`` (#17): текущий прогон и прошлый (``.1`` — до перезапуска).
LOG_PATH = Path(os.environ.get("RBX_LOG", "/tmp/station.log"))
#: Строки, по которым видно, что колонка делала (как в жалобах): остальное — по ``?all=1``.
LOG_MARKERS = ("🎤", "ход ", "STT", "🔊", "🔔", "🔑", "⚠", "🔘", "⬆", "📮", "📦", "⚙", "📶", "🌐", "💡", "🧹", "⏰", "📞",
               "🎬", "🎆", "✉", "Traceback", "Error", "ошибк", "упал", "слушаю", "версия", "🧭", "⏱", "🔎", "ядро:")
#: Стиль кольца (``station_host.Ring``): свои разноцветные эффекты или родные анимации Алисы (одним цветом).
RING_STYLES = {"color": "разноцветное", "alice": "как у Алисы"}
#: Часовой пояс для выбора на странице: строка POSIX для ``RBX_TZ`` → город. Базы поясов на колонке нет, имя вроде
#: ``Europe/Moscow`` она не поймёт. Знак в строке обратный: ``MSK-3`` — это UTC+3.
TIMEZONES = {"MSK-3": "Москва (UTC+3)", "EET-2": "Калининград (UTC+2)", "SAMT-4": "Самара (UTC+4)",
             "YEKT-5": "Екатеринбург (UTC+5)", "OMST-6": "Омск (UTC+6)", "KRAT-7": "Новосибирск, Красноярск (UTC+7)",
             "IRKT-8": "Иркутск (UTC+8)", "YAKT-9": "Якутск (UTC+9)", "VLAT-10": "Владивосток (UTC+10)",
             "MAGT-11": "Магадан (UTC+11)", "PETT-12": "Камчатка (UTC+12)",
             "CET-1CEST,M3.5.0,M10.5.0/3": "Белград, Берлин (UTC+1, летом +2)", "UTC0": "по Гринвичу (UTC+0)"}
#: Знаков в названии города.
PLACE_CHARS = 40
#: Голоса для выбора на странице (id → имя). Остальные даёт ядро (``station_stand.voices``): имена те же, что вслух.
VOICES = {"": "по умолчанию"}
#: Вейк-слово — буквы, цифры, дефис и пробел. Скобка или кавычка (опечатка в поле) — слово, которого STT никогда не
#: выдаст; до 07.12 оно ещё и ломало профиль ядра на следующем старте.
_WAKE_WORD_RE = re.compile(r"[\w\- ]+")


# ---------------------------------------------------------------- Improv: пакеты


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def parse_rpc(buf: bytes) -> Optional[Tuple[int, bytes]]:
    """Пакет RPC ``[команда, длина, данные…, контрольная сумма]`` → (команда, данные); ``None`` — пакет ещё не весь
    (BLE режет длинную запись). Битая сумма — ``ValueError``."""
    if len(buf) < 2 or len(buf) < buf[1] + 3:
        return None
    size = buf[1]
    packet = buf[: size + 3]
    if checksum(packet[:-1]) != packet[-1]:
        raise ValueError("контрольная сумма")
    return packet[0], bytes(packet[2: 2 + size])


def parse_wifi(data: bytes) -> Tuple[str, str]:
    """Данные команды 1: ``[длина имени, имя, длина пароля, пароль]`` (UTF-8)."""
    n = data[0]
    ssid = data[1: 1 + n]
    m = data[1 + n]
    password = data[2 + n: 2 + n + m]
    if len(ssid) != n or len(password) != m or not ssid:
        raise ValueError("длины полей")
    return ssid.decode("utf-8"), password.decode("utf-8")


def build_result(command: int, strings: List[str]) -> bytes:
    """Ответ RPC: ``[команда, длина, (длина строки, строка)…, сумма]``."""
    body = b"".join(bytes([len(s.encode())]) + s.encode() for s in strings)
    packet = bytes([command, len(body)]) + body
    return packet + bytes([checksum(packet)])


# ---------------------------------------------------------------- Wi-Fi через wpa_cli


async def wpa(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec("wpa_cli", "-i", "wlan0", *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    return out.decode("utf-8", "replace").strip()


def wpa_name(text: str) -> str:
    r"""Имя сети как есть. ``wpa_cli`` печатает русские буквы кодами: «Дом» у него — ``\xd0\x94\xd0\xbe\xd0\xbc``.
    До 27.12 колонка сравнивала их с самим именем, не узнавала сеть, к которой подключилась, и удаляла её."""
    plain = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"e": b"\x1b"}
    return re.sub(rb"\\(?:x([0-9a-fA-F]{2})|(.))",
                  lambda code: bytes.fromhex(code[1].decode()) if code[1] else plain.get(code[2], code[2]),
                  text.encode("utf-8")).decode("utf-8", "replace")


def wpa_status(text: str) -> Dict[str, str]:
    status = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return {**status, "ssid": wpa_name(status.get("ssid", ""))}


def psk_value(password: str) -> str:
    """Пароль для ``set_network psk``: WPA — 8–63 знака в кавычках; кавычку внутри wpa_cli не передать."""
    if not 8 <= len(password) <= 63 or '"' in password:
        raise ValueError("пароль WPA — 8–63 знака без кавычек")
    return f'"{password}"'


async def _address_in(ssid: str) -> str:
    """Адрес колонки в этой сети; ещё не подключилась — пусто."""
    status = wpa_status(await wpa("status"))
    there = status["ssid"] == ssid and status.get("wpa_state") == "COMPLETED"
    return status.get("ip_address", "") if there else ""


async def connect_wifi(ssid: str, password: str, log: Callable[[str], None]) -> Tuple[str, str]:
    """Подключиться к сети, не теряя прежнюю: чем кончилось и адрес. ``REFUSED`` — сеть рядом, но не пустила: пароль
    не тот, забываем её; ``LATER`` — рядом её нет: помним, подключится сама, когда окажется там."""
    ip = await _address_in(ssid)
    if ip:
        log(f"📶 уже в сети «{ssid}»")
        return JOINED, ip
    prios, before = [], []  # before — та же сеть, записанная раньше: теперь пароль у неё новый
    for line in (await wpa("list_networks")).splitlines()[1:]:
        nid, name = (line.split("\t") + [""])[:2]
        if nid.isdigit():
            value = await wpa("get_network", nid, "priority")
            prios.append(int(value) if value.lstrip("-").isdigit() else 0)
            before += [nid] if wpa_name(name) == ssid else []
    nid = await wpa("add_network")
    steps = [("ssid", ssid.encode("utf-8").hex()), ("priority", str(max(prios, default=0) + 1)),
             ("scan_ssid", "1")]  # скрытую сеть иначе не найти
    steps += [("psk", psk_value(password))] if password else [("key_mgmt", "NONE")]
    for name, value in steps:
        if await wpa("set_network", nid, name, value) != "OK":
            await wpa("remove_network", nid)
            raise ValueError(f"wpa_cli не принял {name}")
    log(f"📶 подключаюсь к «{ssid}» (сеть {nid})")
    ip, near, deadline = "", False, steady() + WIFI_WAIT_S
    WIFI_BUSY.set()
    await wpa("select_network", nid)  # прочие пока молчат: иначе колонка могла остаться в прежней, и новую не искать
    try:
        while not ip and steady() < deadline:
            await asyncio.sleep(2)
            near = near or ssid in scan_ssids(await wpa("scan_results"))
            ip = await _address_in(ssid)
    finally:
        await wpa("enable_network", "all")  # до сохранения: в файл прочие уйдут включёнными
        WIFI_BUSY.clear()
    for useless in [nid] if near and not ip else before:
        await wpa("remove_network", useless)
    await wpa("save_config")
    remember_networks(log)
    if ip:
        log(f"📶 в сети «{ssid}», IP {ip}, сохранено")
        return JOINED, ip
    await wpa("reassociate")
    log(f"📶 «{ssid}» не подключилась за {WIFI_WAIT_S:.0f} с, возвращаюсь в прежнюю; "
        + ("сеть рядом есть — забываю её" if near else "рядом её нет — запомнила на будущее"))
    return (REFUSED if near else LATER), ""


#: Сети, которые записал человек, — своя копия. Сам файл правит и родная Алиса: те двадцать секунд, что она живёт
#: после каждого включения, она удаляет из него сети, которых не слышит (27.12, её журнал: «Removing network from
#: configured (bssid is not found in scan)»), — и колонка забывала сеть, в которой только что работала.
WPA_CONF, NETWORKS = Path("/data/wpa_supplicant.conf"), Path("/data/opt/rbx/networks.conf")


def networks_in(conf: Path) -> Dict[str, List[str]]:
    """Имя сети → строки её записи, кроме точки доступа (``bssid``): к ней сеть привязывает Алиса."""
    try:
        text = conf.read_text(encoding="utf-8")
    except OSError:
        return {}
    found = {}
    for record in re.findall(r"^network=\{\n(.*?)^\}", text, re.S | re.M):
        lines = [line.strip() for line in record.splitlines()]
        name = next((line for line in lines if line.startswith("ssid=")), "")
        found[name] = [line for line in lines if "=" in line and not line.startswith("bssid")]
    return found


def remember_networks(log: Callable[[str], None]) -> None:
    """Обновить копию — после каждого ``save_config``. Внутри пароли: читать её может только хозяин файла."""
    try:
        keep(NETWORKS, WPA_CONF.read_bytes(), 0o600)
    except OSError as exc:
        log(f"📶 сети не запомнила: {type(exc).__name__}: {exc}")


async def bring_networks_back(log: Callable[[str], None]) -> None:
    """Вернуть сети, которые при включении стёрла Алиса. Звать, когда её уже заглушили."""
    kept, now = networks_in(NETWORKS), networks_in(WPA_CONF)
    lost = [lines for name, lines in kept.items() if name not in now]
    for lines in lost:
        nid = await wpa("add_network")
        for line in lines:
            await wpa("set_network", nid, *line.split("=", 1))
        await wpa("enable_network", nid)
    if lost:
        await wpa("save_config")
        log(f"📶 вернула сети, которые при включении стёрла Алиса: {len(lost)}")
    if lost or kept.keys() != now.keys():
        remember_networks(log)


# ---------------------------------------------------------------- Авторизация кнопкой


class Auth:
    """Окно настройки после нажатия любой кнопки колонки: Improv и страница пишут только в него."""

    def __init__(self) -> None:
        self.pressed = 0.0
        self.listeners: List[Callable[[], None]] = []

    def grant(self) -> None:
        self.pressed = steady()
        for fn in self.listeners:
            fn()

    def ok(self, within: float = AUTH_S) -> bool:
        return steady() < self.pressed + within


# ---------------------------------------------------------------- Настройки


def load_settings(path: Path) -> Dict[str, str]:
    try:
        return {str(k): str(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        return {}


def home_place(settings: Mapping[str, str]) -> str:
    """Где колонка — для погоды: город со страницы, а не вписан — первый город её часового пояса."""
    zone = TIMEZONES.get(settings.get("RBX_TZ", ""), "Москва")
    return settings.get("RBX_PLACE", "").strip() or re.split(r" \(|,", zone)[0]


def check_settings(form: Dict[str, str], voices: Dict[str, str] = VOICES) -> Dict[str, str]:
    """Поля формы → настройки (``RBX_*``); неверное значение — ``ValueError`` с понятной причиной."""
    out: Dict[str, str] = {}
    wake = [w.strip().lower() for w in form.get("wake", "").split(",") if w.strip()]
    if not wake or any(len(w) < 3 or len(w) > 20 for w in wake):
        raise ValueError("вейк: слова через запятую, каждое 3–20 букв")
    odd = [w for w in wake if not _WAKE_WORD_RE.fullmatch(w)]
    if odd:
        raise ValueError(f"вейк: в слове «{odd[0]}» лишние знаки — только буквы, цифры, дефис и пробел")
    out["RBX_WAKE"] = ",".join(wake)
    for key, name, lo, hi in (("volume", "RBX_VOLUME", 60, 255), ("led", "RBX_LED", 0, 255)):
        value = form.get(key, "").strip()
        if not value.isdigit() or not lo <= int(value) <= hi:
            raise ValueError(f"{key}: число {lo}–{hi}")
        out[name] = value
    voice = form.get("voice", "")
    if voice not in voices:
        raise ValueError("голос: нет в списке")
    out["RBX_VOICE"] = out["RBX_USUAL_VOICE"] = voice  # к нему и вернут словами «обычный голос»
    style = form.get("ring", "color") or "color"
    if style not in RING_STYLES:
        raise ValueError("кольцо: нет такого стиля")
    out["RBX_RING_STYLE"] = style
    zone = form.get("tz", "")
    if zone:  # пусто — страница открыта до обновления или пояс вписан в settings.json руками: не трогаем
        if zone not in TIMEZONES:
            raise ValueError("часовой пояс: нет в списке")
        out["RBX_TZ"] = zone
    if "place" in form:  # страница открыта до обновления — города в ней нет
        out["RBX_PLACE"] = " ".join(form["place"].split())[:PLACE_CHARS]
    if "midnight" in form:
        if form["midnight"] not in station_midnight.MODES:
            raise ValueError("Новый год: нет такого варианта")
        out[station_midnight.SETTING] = form["midnight"]
    return out


def read_env(path: Path) -> Dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))


def check_keys(form: Dict[str, str]) -> Dict[str, str]:
    """Ключи из формы, которые надо записать: только имена из ``KEY_NAMES`` и непустые значения.

    Перенос строки или другой управляющий знак в значении — ``ValueError``. Значение пишется в ``.env`` одной
    строкой, и до 07.12 запрос с ``%0A`` внутри ключа дописывал туда вторую, чужую переменную — её потом читал хост.
    """
    changes = {k: v.strip() for k, v in form.items() if k in KEY_NAMES and v.strip()}
    for name, value in changes.items():
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError(f"{name}: в значении перенос строки или управляющий знак")
    return changes


def update_env(path: Path, changes: Dict[str, str]) -> List[str]:
    """Заменить или дописать ключи в ``.env`` (права 0600 сохраняются); пустое значение — ключ не трогать.
    Значение с переносом строки — ``ValueError`` (:func:`check_keys`), файл не меняется."""
    changes = check_keys(changes)
    if not changes:
        return []
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen = set()
    for i, line in enumerate(lines):
        name = line.split("=", 1)[0]
        if name in changes:
            lines[i] = f"{name}={changes[name]}"
            seen.add(name)
    lines += [f"{k}={v}" for k, v in changes.items() if k not in seen]
    keep(path, "\n".join(lines) + "\n", 0o600)
    return sorted(changes)


def mask(value: str) -> str:
    return "не задан" if not value else f"…{value[-4:]}"


#: Персона колонки по умолчанию (factory): два блока через пустую строку — кто ты (identity) и характер (character),
#: формат ``rob_box_dialog.prompts.parse_persona``. install.sh кладёт её копию в ``BASE/prompts/persona.txt`` (её и
#: правят на странице настроек); константа — запасной источник, если своя копия удалена.
DEFAULT_PERSONA = """You are Игорёк — a friendly smart speaker companion.

- Friendly and brief, call yourself «Игорёк». Emotions — `expression`.
- Roleplay: «стань [персонаж]» / «ты [персонаж]» — speak AS the character from the first word and hold the role
  until told «выход из роли» / «ты снова Игорёк».
"""

#: Что из основы ядра колонке не подходит. Предложение о лице — «Emotions — `expression`.»: лица у неё нет
#: (``station_host.drop_face``). И длина анекдота: чтобы набрать четыре куска, модель договаривала после развязки —
#: «Упор упал. Штирлиц посмотрел на него и слегка удивился…» (27.12).
NOT_OURS = re.compile(r"(?<=\.) [^.]*`expression`\)?\.|joke ≥ \d+ segments, ")

#: Владельцы тулов колонки (порты ``rob_box_dialog.owners``): только то, что колонка честно исполняет (хендлеры в
#: ``install_station_tools``). Движение, лицо и камера у колонки нет — их портов нет в срезе, модель этих тулов не
#: видит вовсе (ADR-0160 §8 К3; честнее отказа вызовом — 07.11 колонка отвечала «никого в кадре», ADR-0167 §2.4).
PROFILE_OWNERS = ("speech", "memory", "clock", "web", "battery")


class Prompts:
    """Промпт колонки: персона (своя или заводская) и дополнение. Основа — в ядре (``rob_box_dialog.prompts``), у неё
    есть место для персоны (два блока: кто ты, характер), а дополнение и факты устройства дописывает в конец
    ``system_patch``."""

    PERSONA, EXTRA = "persona.txt", "station_extra.txt"
    MAX_CHARS = 20000

    def __init__(self, own_dir: Path, default_persona: str = DEFAULT_PERSONA):
        self.own_dir, self.default_persona = own_dir, default_persona

    def _read(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def persona(self) -> str:
        own = self.own_dir / self.PERSONA
        return self._read(own) if own.is_file() else self.default_persona

    def is_own(self) -> bool:
        """Персона правлена человеком. Файл с заводским текстом — не «своя»: его кладёт ``install.sh``, и до 07.12
        лог и страница писали «персона своя» на колонке, где её никто не трогал."""
        own = self.own_dir / self.PERSONA
        return own.is_file() and self._read(own).strip() != self.default_persona.strip()

    def extra(self) -> str:
        return self._read(self.own_dir / self.EXTRA)

    def system_patch(self, facts: str = "") -> Callable[[str], str]:
        """Правка системного промпта ядра: без того, что не для колонки, потом её дополнение и факты устройства."""

        def patch(system: str) -> str:
            text = NOT_OURS.sub("", system).rstrip()
            if self.extra().strip():
                text += "\n\n# STATION (колонка «Игорёк»)\n" + self.extra().strip()
            if facts.strip():
                text += "\n\n# DEVICE FACTS (built by code at start, true)\n" + facts.strip()
            return text + "\n"

        return patch

    def save(self, persona: str, extra: str, reset: bool) -> str:
        """Записать персону (совпала с заводской или ``reset`` — своя копия удаляется) и дополнение; итог словами."""
        persona, extra = persona.replace("\r\n", "\n"), extra.replace("\r\n", "\n")
        if len(persona) > self.MAX_CHARS or len(extra) > self.MAX_CHARS:
            raise ValueError(f"промпт длиннее {self.MAX_CHARS} знаков")
        if not reset and not persona.strip():
            raise ValueError("персона пустая — отметь «вернуть персону колонки», если нужна заводская")
        self.own_dir.mkdir(parents=True, exist_ok=True)
        own = self.own_dir / self.PERSONA
        if reset or persona.strip() == self.default_persona.strip():
            own.unlink(missing_ok=True)
            kind = "персона — заводская"
        else:
            keep(own, persona)
            kind = "персона — своя"
        keep(self.own_dir / self.EXTRA, extra)
        return f"{kind}, дополнение {len(extra.strip())} знаков"


def scan_ssids(text: str) -> List[str]:
    """``wpa_cli scan_results`` → имена сетей по силе сигнала, без повторов и скрытых."""
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 5 and parts[4].strip() and parts[2].lstrip("-").isdigit():
            rows.append((int(parts[2]), wpa_name(parts[4])))
    seen: List[str] = []
    for _level, ssid in sorted(rows, reverse=True):
        if ssid not in seen:
            seen.append(ssid)
    return seen


#: Вид остальных страниц — тот же, что у главной (``assets/page/index.html``).
STYLE = """:root{--bg:#16120f;--card:#221c18;--line:#3a3029;--text:#f3ebe3;--dim:#a99a8c;--warm:#ffa552;--ink:#2a1804}
@media(prefers-color-scheme:light){:root{--bg:#f4efe8;--card:#fffdfa;--line:#e4dacd;--text:#2a221b;--dim:#7d6f61;
--warm:#e87f1e;--ink:#fff}}
body{font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;margin:0 auto;max-width:600px;
padding:16px 14px 40px;background:var(--bg);color:var(--text)}a{color:var(--warm)}h1{font-size:24px;margin:8px 0}
h2{font-size:19px;margin:28px 0 8px}h3{font-size:16px;margin:20px 0 4px}small{color:var(--dim)}
label{display:block;margin:14px 0}input,select,textarea,button{font:inherit;color:inherit;border-radius:14px;
border:1px solid var(--line);background:var(--card);padding:10px 14px;box-sizing:border-box;min-height:44px}
input,select,textarea{display:block;width:100%;margin-top:4px}
textarea{font:13px/1.4 ui-monospace,monospace;min-height:10em}
button{cursor:pointer}form>button[type=submit]{background:var(--warm);border-color:var(--warm);color:var(--ink);
font-weight:600;padding:10px 22px}
.note{background:var(--card);border:1px solid var(--warm);border-radius:14px;padding:12px 14px}
ul{padding:0;list-style:none}li{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;
border-bottom:1px solid var(--line)}.check{display:flex;gap:10px;align-items:center}
.check input{width:22px;min-height:22px;margin:0}"""


def render_page(settings: Dict[str, str], env: Dict[str, str], note: str = "", prompts: Optional[Prompts] = None,
                wifi: Optional[Dict[str, object]] = None, voices: Dict[str, str] = VOICES) -> str:
    def field(label: str, name: str, value: str, kind: str = "text") -> str:
        return f'<label>{label}<input name="{name}" type="{kind}" value="{html.escape(value)}"></label>'

    named = "".join(f'<option value="{html.escape(k)}"{" selected" if k == settings.get("RBX_VOICE", "") else ""}>'
                    f"{html.escape(v)}</option>" for k, v in voices.items())
    rings = "".join(f'<option value="{k}"{" selected" if k == (settings.get("RBX_RING_STYLE") or "color") else ""}>'
                    f"{html.escape(v)}</option>" for k, v in RING_STYLES.items())
    zone = settings.get("RBX_TZ") or next(iter(TIMEZONES))
    zones = "" if zone in TIMEZONES else f'<option value="" selected>{html.escape(zone)}, вписан руками</option>'
    zones += "".join(f'<option value="{html.escape(k)}"{" selected" if k == zone else ""}>{html.escape(v)}</option>'
                     for k, v in TIMEZONES.items())
    party = settings.get(station_midnight.SETTING) or station_midnight.OFF
    parties = "".join(f'<option value="{k}"{" selected" if k == party else ""}>{html.escape(v)}</option>'
                      for k, v in station_midnight.MODES.items())
    keys = "<h3>Ключи</h3>" + "".join(
        f'<p><b>{cloud.name}</b> — {cloud.gives} <a href="{cloud.where}" target="_blank" rel="noopener">Где взять</a></p>'
        + "".join(f'<label>{title} <small>сейчас {html.escape(mask(env.get(k, "")))}</small><input name="{k}" '
                  f'type="password" placeholder="{"пусто — не менять" if env.get(k) else "вставь сюда"}" autocomplete="off"></label>'
                  for k, title in cloud.fields)
        for cloud in station_keys.CLOUDS)
    msg = f'<p class="note">{html.escape(note)}</p>' if note else ""
    prompt_form = ""
    if prompts is not None:
        whose = "своя (правлена здесь)" if prompts.is_own() else "заводская колонки"
        prompt_form = f"""<h2>Промпт</h2><form method="post" action="/prompt">
<label>Дополнение для колонки <small>дописывается в конец системного промпта: правила и факты колонки</small>
<textarea name="extra" rows="8">{html.escape(prompts.extra())}</textarea></label>
<label>Персона колонки <small>сейчас {whose}; два блока через пустую строку: кто ты (identity) и характер (character).
Основу промпта (правила хода) даёт ядро и не правится здесь</small>
<textarea name="persona" rows="8">{html.escape(prompts.persona())}</textarea></label>
<label class="check"><input type="checkbox" name="reset" value="1">вернуть персону колонки</label>
<button type="submit">Сохранить промпт</button> <small>колонка перезапустится (~10 с)</small></form>"""
    wifi_form = ""
    if wifi is not None:
        nets = "".join(f'<option value="{html.escape(s)}">' for s in wifi.get("nets", []))
        last = f"<p><small>последняя попытка: {html.escape(str(wifi['last']))}</small></p>" if wifi.get("last") else ""
        wifi_form = f"""<h2>Wi-Fi</h2><p>Сейчас: <b>{html.escape(str(wifi.get("ssid") or "нет сети"))}</b>
<small>{html.escape(str(wifi.get("ip") or ""))}</small></p>{last}<form method="post" action="/wifi">
<label>Сеть<input name="ssid" list="nets" autocomplete="off"><datalist id="nets">{nets}</datalist></label>
<label>Пароль<input name="password" type="password" autocomplete="off"></label>
<button type="submit">Подключить</button> <small>старая сеть не забывается: не вышло за 30 с — колонка вернётся в
неё; кольцо мигнёт зелёным (вышло) или красным (нет)</small></form>"""
    fresh = not any(env.get(name) for name in ("MINIMAX_API_KEY", "YANDEX_API_KEY"))  # слышать ей пока нечем
    top = ("<h1>Привет! Я Игорёк</h1><p>Я уже в сети, но слышать, думать и говорить мне помогают облака, а к ним нужен "
           "ключ. Хватит одного, MiniMax. Впиши его, нажми на мне любую кнопку и за минуту — «Сохранить» внизу.</p>"
           if fresh else
           '<p><a href="/">← к Игорьку</a></p><h1>Настройки</h1><p>Чтобы сохранить: нажми любую кнопку на колонке, потом '
           "кнопку на странице (на это минута).</p>")
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Настройки Игорька</title>
<style>{STYLE}</style></head><body>{top}{msg}
<form method="post" action="/save">{keys if fresh else ""}<h3>Основное</h3>
{field("Вейк-слова (через запятую)", "wake", settings.get("RBX_WAKE", ""))}
<label>Голос<select name="voice">{named}</select></label>
{field("Громкость (60–255)", "volume", settings.get("RBX_VOLUME", "230"), "number")}
{field("Яркость кольца (0–255)", "led", settings.get("RBX_LED", "255"), "number")}
<label>Кольцо<select name="ring">{rings}</select></label>
<label>Часовой пояс<select name="tz">{zones}</select></label>
<label>Город <small>для погоды; пусто — {html.escape(home_place({**settings, "RBX_PLACE": ""}))}</small>
<input name="place" maxlength="{PLACE_CHARS}" value="{html.escape(settings.get("RBX_PLACE", ""))}"></label>
<label>В новогоднюю полночь<select name="midnight">{parties}</select></label>
{"" if fresh else keys}
<button type="submit">Сохранить</button></form>{prompt_form}{wifi_form}</body></html>"""


def log_tail(path: Path, everything: bool = False, limit: int = 400) -> List[str]:
    """Хвост лога хоста (прошлый прогон, потом текущий), секреты замаскированы; без ``everything`` — значимые строки."""
    import station_report  # noqa: PLC0415  (маска секретов — одна на жалобы и страницу)

    lines: List[str] = []
    for p in (path.with_name(path.name + ".1"), path):
        try:
            lines += p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    if not everything:
        lines = [line for line in lines if any(k in line for k in LOG_MARKERS)]
    return [station_report.mask_secrets(line) for line in lines[-limit:]]


# ---------------------------------------------------------------- «Завести баг» (#30)


#: Служебные строки черновика issue: маркеры страницы плюс те, по которым видна причина
#: (``🧭 ⏱ 🔎 ядро:``). Страница их по умолчанию прячет, а в баге они нужны (карточка #30).
BUG_MARKERS = LOG_MARKERS + ("🧭", "⏱", "🔎", "ядро:")
#: Сколько строк лога и символов тела issue (issue не должен быть свалкой).
BUG_MAX_LINES, BUG_MAX_CHARS = 200, 12000
#: Удержание кнопки колонки, после которого заводится баг. Короткое нажатие — как было.
#: ``RBX_BUG_HOLD_S`` — только настройка порога (секунды); дефолт 20. Меньше секунды не берём:
#: иначе случайное касание публикует issue.
BUG_HOLD_S = max(1.0, float(os.environ.get("RBX_BUG_HOLD_S", "20")))
#: Реплика человека: текст в кавычках «» (STT) или цитата голоса. В публичный issue не уходит.
_SPEECH_RE = re.compile(r"[«\"][^»\"\n]{2,}[»\"]")
_CHAT_ID_RE = re.compile(r"(?i)\b(chat_id|user_id|speaker_id)\b\s*[=:]\s*\S+")
#: Дамп окна запроса LLM: ``[N] user: '<system_context>…реплика'``. Содержимое — речь человека,
#: в одинарных кавычках, которые общий регекс не ловит. Префикс до ``[N]`` допустим: строка лога несёт время
#: и маркер (``18:49:30 🔎 [1] user: '…'``), и без него дамп уходил в issue как служебная строка.
#: Режем до конца строки, не любые одинарные кавычки: ``ход 4.01 с: ['…']`` — фраза колонки, её портить нельзя.
#: ``[N] assistant:`` не трогаем — там колонка.
_USER_DUMP_RE = re.compile(r"^(.*\[\d+\] user: )'.*'$")
#: Ответ модели простым текстом: ``LLM RESPONSE: content='Код домофона — …' finish=stop``. Ответ полями команды идёт в
#: двойных кавычках, и его режет общий регекс.
_ANSWER_DUMP_RE = re.compile(r"(LLM RESPONSE: content=)(['\"]).+?\2(?= finish=)")
_SPEECH_MASK = "«…»"


def mask_speech(text: str) -> str:
    """Убрать реплики и идентификаторы человека: кавычки «» → «…», chat_id/user_id — спрятать значение.

    Строка дампа ``[N] user: '…'`` заменяется целиком на ``[N] user: '<…>'``: внутри речь человека,
    включая пометку ``[говорит: …]``. Одинарные кавычки в остальных строках не трогаем.
    """
    text = _CHAT_ID_RE.sub(lambda m: f"{m.group(1)}=***", text)
    dumped = _USER_DUMP_RE.sub(lambda m: f"{m.group(1)}'<…>'", text)
    if dumped != text:
        return dumped
    return _SPEECH_RE.sub(_SPEECH_MASK, _ANSWER_DUMP_RE.sub(r"\1'<…>'", text))


def read_version(base: Path) -> str:
    """Версия ядра из ``VERSION`` в ``/data/opt/rbx``; нет файла — честно «без версии»."""
    try:
        return (base / "VERSION").read_text(encoding="utf-8-sig").strip() or "без версии"
    except OSError:
        return "без версии"


def station_version(repo: Optional[Path] = None) -> str:
    """Версия станции: ``git describe``; git нет или это не репозиторий — «неизвестно»."""
    import subprocess  # noqa: PLC0415

    try:
        out = subprocess.run(["git", "-C", str(repo or Path(__file__).resolve().parent.parent),
                              "describe", "--tags", "--always", "--dirty"],
                             capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "неизвестно"
    return out.stdout.strip() or "неизвестно"


def bug_lines(path: Path, everything: bool, limit: int = BUG_MAX_LINES) -> List[str]:
    """Строки черновика: оба файла лога, секреты и реплики скрыты; без ``everything`` — служебные."""
    import station_report  # noqa: PLC0415

    lines: List[str] = []
    for p in (path.with_name(path.name + ".1"), path):
        try:
            lines += p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    if not everything:
        lines = [line for line in lines if any(k in line for k in BUG_MARKERS)]
    masked = [mask_speech(station_report.mask_secrets(line.rstrip())) for line in lines[-limit:]]
    return masked


def bug_hold_reached(held_s: float, threshold_s: float = BUG_HOLD_S) -> bool:
    """Удержание заводит баг ровно с порога: 19 с при пороге 20 — нет, 20 с — да. Короче порога — нет."""
    return held_s >= threshold_s


def bug_draft(path: Path, base: Path, everything: bool = False, reason: str = "",
              repo: Optional[Path] = None, source: str = "page", by_hand: bool = False) -> Tuple[str, str]:
    """(заголовок, тело) черновика issue: ровно то, что уйдёт после подтверждения.

    ``source="hold"`` — то же тело, но заведено удержанием кнопки колонки, а не кликом на странице.
    Фильтр строк и маскировка те же: реплики и дамп ``[N] user:`` в issue не попадают. ``by_hand`` — отправит сам
    человек, ссылкой: лога в ней столько, сколько GitHub проносит (:func:`station_report.fitted`).
    """
    import station_report  # noqa: PLC0415

    head = " ".join(reason.split()) or ("удержание кнопки" if source == "hold" else "со страницы лога")
    if len(head) > 60:
        head = head[:60].rsplit(" ", 1)[0].rstrip(" ,.;:—-") or head[:60]
    title = f"Колонка: {head}"
    lines = bug_lines(path, everything)
    excerpt = "\n".join(lines) or "лог пуст"
    if len(excerpt) > BUG_MAX_CHARS:
        excerpt = "…\n" + excerpt[-BUG_MAX_CHARS:]
    kind = "все строки (после маскировки)" if everything else "только служебные строки"
    if source == "hold":
        how = (f"Заведено удержанием кнопки колонки {BUG_HOLD_S:.0f} с "
               "(тот же сценарий, что кнопка «Завести баг» на странице лога).")
    else:
        how = "Заведено кнопкой «Завести баг» со страницы лога колонки."
    body = "\n".join([
        how, "",
        f"- версия ядра: `{read_version(base)}`",
        f"- версия станции: `{station_version(repo)}`",
        f"- лог: {kind}, хвост, время — по часам хоста", "",
    ])
    if by_hand:
        return title, station_report.fitted(title, body, lines)
    return title, body + f"\n```\n{excerpt}\n```\n"


def file_bug_from_hold(path: Path, base: Path, token: str, post: Optional[Callable] = None,
                       repo: Optional[Path] = None) -> Tuple[str, str]:
    """Удержание кнопки: тот же ``file_bug``, тело — хвост лога на этот момент, после той же маскировки.

    Предпросмотра нет: кнопку держат на колонке, страницу никто не смотрит. Что уйдёт в issue, решает код
    (служебные строки, реплики и дамп ``[N] user:`` вырезаны), а не человек на странице.
    """
    title, body = bug_draft(path, base, everything=False, source="hold", repo=repo)
    return file_bug(token, title, body, post)


def file_bug(token: str, title: str, body: str, post: Optional[Callable] = None) -> Tuple[str, str]:
    """Создать issue → (сообщение человеку, ссылка или ""). Ошибку не глотает: говорит, что не вышло и почему."""
    import station_report  # noqa: PLC0415

    token = (token or "").strip()
    if not token:
        return "не смог завести баг: нет токена GitHub. Нажми «Завести баг» коротко — там всё готово, отправишь сам", ""
    title, body = station_report.mask_secrets(mask_speech(title)), station_report.mask_secrets(mask_speech(body))
    send = post or station_report._post
    try:
        status, answer = send(f"https://api.github.com/repos/{station_report.REPO}/issues", token,
                              {"title": title, "body": body})
    except Exception as exc:  # noqa: BLE001 — сеть не роняет страницу, ошибку показываем
        return f"не смог завести баг: гитхаб не ответил ({type(exc).__name__}: {exc})", ""
    if status not in (200, 201) or not answer.get("number"):
        return f"не смог завести баг: гитхаб ответил {status}", ""
    url = str(answer.get("html_url") or "")
    return f"Завёл баг: issue номер {answer['number']}", url


def render_log(path: Path, everything: bool = False) -> str:
    """Страница ``/log`` (#17): свежее — сверху, обновление каждые 10 с.

    Ссылка «Завести баг» коротким нажатием открывает предпросмотр, как раньше. Удержание не короче
    ``BUG_HOLD_S`` само заводит карточку (``POST /bug/hold``) и показывает полоску — без отдельной страницы.
    """
    lines = log_tail(path, everything)
    body = html.escape("\n".join(reversed(lines))) or "лог пуст"
    other = ('<a href="/log">только значимое</a>' if everything else '<a href="/log?all=1">все строки</a>')
    hold = f"{BUG_HOLD_S:.0f}"
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="10">
<title>Лог колонки</title><style>{STYLE}pre{{white-space:pre-wrap;word-break:break-word;font:12px ui-monospace,
monospace}}body{{max-width:900px}}
#holdbar{{display:none;height:6px;background:#ddd;border-radius:3px;margin:6px 0;max-width:220px}}
#holdbar>i{{display:block;height:100%;width:0;background:#c45c26;border-radius:3px}}
@media(prefers-color-scheme:dark){{#holdbar{{background:#333}}}}</style></head><body><h1>Лог колонки</h1>
<p><a href="/">← к Игорьку</a> · {other}
· <a href="/bug" id="bugbtn">Завести баг</a>
· <small>свежее сверху, страница обновляется каждые 10 с; ключи скрыты.
Удержание ссылки {hold} с заводит баг само, с хвостом лога.</small></p>
<div id="holdbar"><i id="holdfill"></i></div><p id="holdnote" hidden></p><pre>{body}</pre>
<script>
(function(){{
  var btn=document.getElementById("bugbtn"), bar=document.getElementById("holdbar"),
      fill=document.getElementById("holdfill"), note=document.getElementById("holdnote");
  var hold={hold}*1000, t0=0, timer=null, fired=false;
  function tick(){{
    var k=Math.min(1,(Date.now()-t0)/hold);
    fill.style.width=(k*100)+"%";
    if(k>=1 && !fired){{ fired=true; clearInterval(timer); note.hidden=false;
      note.textContent="держу "+({hold})+" с — завожу баг, прикладываю хвост лога…";
      fetch("/bug/hold",{{method:"POST"}}).then(function(r){{return r.text();}}).then(function(t){{
        note.textContent=t;}}).catch(function(){{ note.textContent="не смог завести баг: страница не ответила"; }});
    }}
  }}
  function down(e){{ if(e.button && e.button!==0) return; fired=false; t0=Date.now();
    bar.style.display="block"; fill.style.width="0"; clearInterval(timer); timer=setInterval(tick,100); }}
  function up(){{ clearInterval(timer); if(!fired){{ bar.style.display="none"; }} }}
  btn.addEventListener("mousedown", down);
  btn.addEventListener("touchstart", function(e){{ e.preventDefault(); down(e); }}, {{passive:false}});
  ["mouseup","mouseleave","touchend","touchcancel"].forEach(function(n){{ btn.addEventListener(n, up); }});
}})();
</script></body></html>"""


def render_bug(title: str, body: str, everything: bool, note: str = "", url: str = "", by_hand: bool = False) -> str:
    """Предпросмотр бага (#30): ровно тот текст, который уйдёт в issue. Сама страница ничего не публикует —
    публикация только кнопкой «Завести» (POST). ``note`` — честный итог: номер и ссылка либо почему не вышло.
    ``by_hand`` — токена нет: кнопка открывает GitHub с этим же текстом."""
    import station_report  # noqa: PLC0415

    link = f'<p><a href="{html.escape(url)}">{html.escape(url)}</a></p>' if url else ""
    banner = f'<p class="note"><b>{html.escape(note)}</b></p>{link}' if note else ""
    checked = " checked" if everything else ""
    form, all_, button, what = (
        '<form method="post" action="/bug">', f'<input type="hidden" name="all" value="{int(everything)}">', "Завести",
        f"создаст issue в {station_report.REPO}")
    if by_hand:
        form, all_, button, what = (
            f'<form method="get" action="https://github.com/{station_report.REPO}/issues/new" target="_blank">', "",
            "Открыть на GitHub", "сам отправить не могу: войди там и отправь. Увидят это все")
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Завести баг</title>
<style>{STYLE}textarea{{font:12px ui-monospace,monospace}}body{{max-width:900px}}</style></head><body>
<h1>Завести баг</h1><p><a href="/log">← лог</a> · <small>ниже ровно то, что уйдёт в issue; само ничего не публикуется.
Реплики и ключи вырезаны.</small></p>{banner}
<form method="get" action="/bug"><label class="check"><input type="checkbox" name="all" value="1"{checked}
onchange="this.form.submit()">полный лог (после маскировки)</label></form>
{form}<label>Заголовок<input name="title" value="{html.escape(title)}"></label>
<label>Текст issue<textarea name="body" rows="18">{html.escape(body)}</textarea></label>{all_}
<button type="submit">{button}</button> <small>{what}</small></form></body></html>"""


# ---------------------------------------------------------------- HTTP


def render_sheet(title: str, body: str, again: str = "") -> str:
    """Отдельная страница. ``again`` — куда заглянуть через несколько секунд: там чего-то ждут."""
    refresh = f'<meta http-equiv="refresh" content="{AGAIN_S};url={again}">' if again else ""
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">{refresh}
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{STYLE}</style>
</head><body>{body}</body></html>"""


def foreign_origin(headers: Optional[Dict[str, str]]) -> bool:
    """Запрос пришёл со страницы ДРУГОГО сайта: браузер ставит ``Origin``, и он не совпал с ``Host`` колонки.

    Без ``Origin`` (не браузер, или своя страница в браузере, который его не шлёт) — не чужой: дальше решают окно
    кнопки и пауза. Так отсекается страница в браузере человека из той же сети, которая молча шлёт ``POST`` колонке.
    """
    origin = (headers or {}).get("origin", "").strip()
    if not origin:
        return False
    host = (headers or {}).get("host", "").strip().lower()
    return origin == "null" or not host or urllib.parse.urlsplit(origin).netloc.lower() != host


def trusted(peer: str) -> bool:
    """Свой: сама колонка или машина бригады в Tailscale (100.64.0.0/10). Домашняя сеть — нет."""
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return address.is_loopback or address in ipaddress.ip_network("100.64.0.0/10")


def form_of(body: bytes) -> Dict[str, str]:
    """Поля присланной формы."""
    return {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True).items()}


#: Что отдаём и какие адреса — у главной страницы.
HTML, JSON = "text/html; charset=utf-8", "application/json; charset=utf-8"
MAIN = {"GET": ("/", "/picture", "/state", "/lamp/frame"), "POST": ("/do", "/say")}


class SettingsServer:
    """Страница настроек: ``GET /`` — формы; ``POST /save`` (основное), ``/prompt`` (промпт), ``/wifi`` (сеть).
    Запись настроек — только в окно после нажатия любой кнопки колонки (``Auth``). «Завести баг» (``/bug``,
    ``/bug/hold``, issue #30) кнопки не требует, но ничего не публикует чаще паузы жалоб (``station_report.GAP_S``).
    Главная страница (``/``, ``/picture``, ``/state``, ``/do``, ``/say`` — :class:`station_page.Page`) и память
    (``/memory``) её не требуют тоже: это просьбы, которые в той же комнате сказали бы вслух, а снять звонок хотят и из
    другой.
    Любой ``POST`` с чужой страницы (:func:`foreign_origin`) — отказ."""

    BODY_MAX = 262144  # промпт кириллицей в urlencoded раздувается ×6

    def __init__(self, settings_path: Path, env_path: Path, auth: Auth,
                 on_saved: Callable[[Dict[str, str], List[str]], Optional[bool]], log,
                 prompts: Optional[Prompts] = None,
                 on_prompt: Optional[Callable[[], None]] = None,
                 on_wifi: Optional[Callable[[str], None]] = None,
                 base: Optional[Path] = None, log_path: Optional[Path] = None,
                 token: Optional[Callable[[], str]] = None, page=None, memory=None, vacuum=None, tv=None, mail=None,
                 telegram=None, voices: Optional[Dict[str, str]] = None) -> None:
        self.settings_path, self.env_path, self.auth = settings_path, env_path, auth
        self.page, self.memory, self.mail = page, memory, mail
        #: Страницы, на которых подключают устройства: адрес → заголовок и сама страница.
        self.devices = {path: (title, sheet) for path, title, sheet in (
            ("/vacuum", "Пылесос", vacuum), ("/tv", "Телевизор", tv), ("/telegram", "Телеграм", telegram)) if sheet}
        self.voices = {**VOICES, **(voices or {})}
        self.on_saved, self.log = on_saved, log
        self.prompts, self.on_prompt, self.on_wifi = prompts, on_prompt, on_wifi
        self.wifi_last = ""
        #: Куда смотреть за версией ядра и логом для кнопки «Завести баг» (#30); по умолчанию — живая колонка.
        self.base = base or Path(os.environ.get("RBX_BASE", "/data/opt/rbx"))
        self.log_path = log_path or LOG_PATH
        self.token = token or self._issue_token
        self._bug_at = 0.0  # когда со страницы последний раз завели баг — для паузы
        self.opened = float("-inf")  # когда настройки последний раз открывали

    def _issue_token(self) -> str:
        """Токен для issue: окружение, иначе ``.env`` (права 600). На страницу и в репозиторий не попадает."""
        token = os.environ.get("GH_ISSUE_TOKEN", "").strip()
        return token or read_env(self.env_path).get("GH_ISSUE_TOKEN", "").strip()

    async def start(self) -> None:
        await asyncio.start_server(self._client, "0.0.0.0", HTTP_PORT)
        self.log(f"⚙ страница настроек: порт {HTTP_PORT}")
        if HTTP_PORT == 8080:  # у пробы рядом с рабочей колонкой порт свой, и этот ей не нужен
            with contextlib.suppress(OSError):  # и без порта: такой адрес колонка диктует вслух
                await asyncio.start_server(self._client, "0.0.0.0", 80)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            lines = head.decode("latin-1").split("\r\n")
            method, target = lines[0].split(" ")[:2]
            headers = {k.lower(): v.strip() for k, v in (h.split(":", 1) for h in lines[1:] if ":" in h)}
            headers["peer"] = str((writer.get_extra_info("peername") or ("",))[0])  # кто пришёл — не с его слов
            body = b""
            size = int(headers.get("content-length", "0") or 0)
            if 0 < size <= self.BODY_MAX:
                body = await asyncio.wait_for(reader.readexactly(size), 20)
            status, page, *kind = await self._handle(method, target, body, headers)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError,
                ValueError):
            status, page, kind = "400 Bad Request", "bad request", []
        data = page if isinstance(page, bytes) else page.encode("utf-8")
        writer.write(f"HTTP/1.0 {status}\r\nContent-Type: {kind[0] if kind else HTML}\r\n"
                     f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode() + data)
        with contextlib.suppress(ConnectionError):  # не дождались и закрыли страницу: в машине связь рвётся
            await writer.drain()
        writer.close()

    async def _wifi_info(self) -> Dict[str, object]:
        status = wpa_status(await wpa("status"))
        nets = scan_ssids(await wpa("scan_results"))
        asyncio.ensure_future(wpa("scan"))  # к следующему открытию страницы список свежее
        return {"ssid": status.get("ssid", ""), "ip": status.get("ip_address", ""), "nets": nets,
                "last": self.wifi_last}

    def _settings(self) -> Dict[str, str]:
        names = ("RBX_WAKE", "RBX_VOLUME", "RBX_LED", "RBX_VOICE", "RBX_RING_STYLE", "RBX_TZ", "RBX_PLACE",
                 station_midnight.SETTING)
        return {**{name: os.environ.get(name, "") for name in names}, **load_settings(self.settings_path)}

    def _voices(self) -> Dict[str, str]:
        """Голоса для выбора. Тот, которым колонка говорит, есть всегда: без него «Сохранить» меняло бы и голос."""
        now = self._settings().get("RBX_VOICE", "")
        return self.voices if now in self.voices else {**self.voices, now: now}

    async def _page(self, note: str = "") -> str:
        return render_page(self._settings(), read_env(self.env_path), note, self.prompts, await self._wifi_info(),
                           self._voices())

    def _links(self) -> List[List[str]]:
        """Другие страницы — внизу главной."""
        return [["/settings", "Настройки"], *([["/memory", "Память дома"]] if self.memory else []),
                *([path, title] for path, (title, _sheet) in self.devices.items()), ["/log", "Журнал"]]

    async def _main(self, method: str, path: str, body: bytes) -> tuple:
        """Главная страница: сама она, что показать, что нажали и что написали."""
        if method == "GET":
            if path == "/":
                return "200 OK", self.page.html()
            if path == "/picture":
                return "200 OK", self.page.html("picture")
            if path == "/lamp/frame":
                return "200 OK", await asyncio.to_thread(self.page.frame), "application/octet-stream"
            seen = {**await asyncio.to_thread(self.page.state), "links": self._links()}
            return "200 OK", json.dumps(seen, ensure_ascii=False), JSON
        try:
            wish = json.loads(body)
            said = await (self.page.do(wish) if path == "/do" else
                          self.page.say(str(wish.get("text", "")), bool(wish.get("aloud"))))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            return "400 Bad Request", str(exc) or "не понял, что нажали"
        except asyncio.TimeoutError:
            return "504 Gateway Timeout", "думает слишком долго, спроси ещё раз"
        seen = {**await asyncio.to_thread(self.page.state), "links": self._links()}
        return "200 OK", json.dumps({"said": said, "state": seen}, ensure_ascii=False), JSON

    async def _handle(self, method: str, target: str, body: bytes,
                      headers: Optional[Dict[str, str]] = None) -> tuple:
        """Статус, страница и её тип, если это не HTML."""
        if method == "POST" and foreign_origin(headers):
            self.log(f"⚙ POST {target.split('?')[0]} с чужой страницы ({(headers or {}).get('origin', '')}) — отказ")
            return "403 Forbidden", "Запрос с чужой страницы отклонён."
        path = target.split("?")[0]
        if self.page and path in MAIN.get(method, ()):
            return await self._main(method, path, body)
        if method == "GET" and path in ("/", "/settings"):
            self.opened = steady()
            return "200 OK", await self._page()
        if method == "GET" and target.split("?")[0] == "/log":
            query = urllib.parse.parse_qs(target.partition("?")[2])
            # в потоке: страница обновляется каждые 10 с и читает оба файла лога целиком, а цикл событий держит
            # кольцо, очередь речи и кнопки
            return "200 OK", await asyncio.to_thread(render_log, self.log_path, query.get("all") == ["1"])
        if target.split("?")[0] == "/bug":
            return await self._bug(method, target, body)
        if target.split("?")[0] == "/bug/hold":
            return await self._bug_hold(method)
        if self.memory and target == "/memory":
            return "200 OK", self._memory(form_of(body) if method == "POST" else {})
        if self.mail and path == "/mail":
            return self._mail(method, target, body, (headers or {}).get("peer", ""))
        if target in self.devices:
            return "200 OK", await self._device(target, form_of(body) if method == "POST" else {},
                                                trusted((headers or {}).get("peer", "")))
        if method != "POST" or target not in ("/save", "/prompt", "/wifi"):
            return "404 Not Found", "not found"
        form = form_of(body)
        if not self.auth.ok():
            return "403 Forbidden", await self._page("Не сохранено: нажми любую кнопку на колонке и повтори.")
        try:
            wrong = await asyncio.to_thread(self._wrong_keys, form) if target == "/save" else []
            if wrong:
                raise ValueError("; ".join(wrong))
            note = {"/save": self._save, "/prompt": self._prompt, "/wifi": self._wifi}[target](form)
        except ValueError as exc:
            return "400 Bad Request", await self._page(f"Не сохранено: {exc}")
        return "200 OK", await self._page(note)

    def _memory(self, form: Dict[str, str]) -> str:
        return render_sheet("Память дома", self.memory.page(form))

    def _mail(self, method: str, target: str, body: bytes, peer: str) -> tuple:
        """Почта бригады (:class:`station_mail.Mail`): ``GET /mail?after=номер`` — письма из дома, ``POST`` — письмо в
        дом, ``{"from": …, "text": …, "urgent": …, "again": минут, "to": кому в чат}``. Только с самой колонки и по
        Tailscale: письма — личное."""
        if not trusted(peer):
            return "403 Forbidden", "Почта — только для бригады."
        try:
            if method == "GET":
                after = urllib.parse.parse_qs(target.partition("?")[2]).get("after", ["0"])[0]
                said = self.mail.box(int(after))
            else:
                wish = json.loads(body)
                said = self.mail.arrive(str(wish["from"]), str(wish["text"]), bool(wish.get("urgent")),
                                        int(wish.get("again") or 0), str(wish.get("to") or ""))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            return "400 Bad Request", f"письмо не разобрать: {exc}"
        return "200 OK", json.dumps(said, ensure_ascii=False), JSON

    async def _device(self, path: str, form: Dict[str, str], ours: bool) -> str:
        """Ждут сети — в потоке: цикл событий держит кольцо, очередь речи и кнопки. ``ours`` — пришли по Tailscale: там
        только свои, и кнопку на колонке, до которой, может, сотня километров, нажимать не нужно."""
        title, sheet = self.devices[path]
        await asyncio.to_thread(sheet.press, form, ours or self.auth.ok())
        return render_sheet(title, sheet.body(), path if sheet.waits() else "")

    def _bug_pause(self) -> str:
        """Фраза отказа, если со страницы только что завели баг: пауза та же, что между голосовыми жалобами.
        Без неё любой в сети заводил issue в публичном репозитории токеном колонки сколько угодно раз подряд."""
        import station_report  # noqa: PLC0415

        left = station_report.GAP_S - (steady() - self._bug_at)
        return f"Только что завёл баг, подожди {int(left) + 1} с." if left > 0 else ""

    async def _bug(self, method: str, target: str, raw: bytes) -> Tuple[str, str]:
        """``GET /bug`` — предпросмотр (ничего не публикует); ``POST /bug`` — создать issue и показать итог.
        Лог и сеть — в потоке: GitHub отвечает секунды, а цикл событий держит кольцо, очередь речи и кнопки."""
        if method == "GET":
            query = urllib.parse.parse_qs(target.partition("?")[2])
            everything = query.get("all") == ["1"]
            by_hand = not self.token()
            title, body = await asyncio.to_thread(bug_draft, self.log_path, self.base, everything, by_hand=by_hand)
            return "200 OK", render_bug(title, body, everything, by_hand=by_hand)
        if method != "POST":
            return "404 Not Found", "not found"
        form = form_of(raw)
        title, body = form.get("title", "").strip(), form.get("body", "")
        everything = form.get("all") == "1"
        if not title or not body.strip():
            return "400 Bad Request", render_bug(title, body, everything, "Не заведено: пустой заголовок или текст.")
        pause = self._bug_pause()
        if pause:
            return "429 Too Many Requests", render_bug(title, body, everything, f"Не заведено: {pause}")
        note, url = await asyncio.to_thread(file_bug, self.token(), title, body)
        if note.startswith("Завёл"):
            self._bug_at = steady()
        self.log(f"📮 {note}" + (f" {url}" if url else ""))
        return "200 OK", render_bug(title, body, everything, note, url)

    async def _bug_hold(self, method: str) -> Tuple[str, str]:
        """Удержание ссылки «Завести баг»: тот же ``file_bug``, хвост лога на этот момент. Короткого пути нет —
        страница шлёт POST только когда полоска дошла до порога."""
        if method != "POST":
            return "404 Not Found", "not found"
        pause = self._bug_pause()
        if pause:
            return "429 Too Many Requests", f"Не заведено: {pause}"
        note, url = await asyncio.to_thread(file_bug_from_hold, self.log_path, self.base, self.token())
        if note.startswith("Завёл"):
            self._bug_at = steady()
        self.log(f"📮 удержание: {note}" + (f" {url}" if url else ""))
        text = note + (f" {url}" if url else "")
        return ("200 OK" if note.startswith("Завёл") else "502 Bad Gateway"), text

    def _wrong_keys(self, form: Dict[str, str]) -> List[str]:
        """Вписанные ключи — сперва облакам: с негодным колонка перезапустилась бы и замолчала."""
        new = check_keys(form)
        return station_keys.refused(new, read_env(self.env_path)) if new else []

    def _save(self, form: Dict[str, str]) -> str:
        new = check_settings(form, self._voices())
        check_keys(form)  # до записи: негодный ключ не должен оставить настройки сохранёнными наполовину
        # Дополняем файл, а не заменяем: в нём живут и настройки, которых нет в форме (RBX_STT_HEDGE_S,
        # RBX_WINDOW_TOKENS, ROBBOX_LLM_PROVIDERS…), — до 07.12 «Сохранить» их молча стирало.
        merged = {**load_settings(self.settings_path), **new}
        keep(self.settings_path, json.dumps(merged, ensure_ascii=False, indent=1))
        keys = update_env(self.env_path, form)
        self.log(f"⚙ настройки сохранены со страницы; ключи: {', '.join(keys) or 'без изменений'}")
        restarts = self.on_saved(new, keys)
        return "Сохранено." + (" Перезапускаюсь: обнови страницу через полминуты." if restarts else "")

    def _prompt(self, form: Dict[str, str]) -> str:
        if self.prompts is None:
            raise ValueError("промпт здесь не настраивается")
        done = self.prompts.save(form.get("persona", ""), form.get("extra", ""), form.get("reset") == "1")
        self.log(f"⚙ промпт сохранён со страницы: {done}")
        if self.on_prompt:
            self.on_prompt()
        return f"Промпт сохранён ({done}). Колонка перезапускается — обнови страницу через 15 с."

    def _wifi(self, form: Dict[str, str]) -> str:
        ssid, password = form.get("ssid", "").strip(), form.get("password", "")
        if not ssid:
            raise ValueError("не указана сеть")
        if password:
            psk_value(password)  # проверка до подключения
        asyncio.ensure_future(self._connect(ssid, password))
        return f"Подключаюсь к «{ssid}». Если выйдет — страница будет по новому адресу (его скажет лог и роутер)."

    async def _connect(self, ssid: str, password: str) -> None:
        try:
            outcome, ip = await connect_wifi(ssid, password, self.log)
        except ValueError as exc:
            self.log(f"📶 {exc}")
            outcome, ip = REFUSED, ""
        self.wifi_last = f"«{ssid}»: " + {
            JOINED: f"подключилась, {ip}", REFUSED: "не вышло, осталась в прежней сети",
            LATER: "рядом такой сети нет. Запомнила: окажется рядом — подключусь"}[outcome]
        if self.on_wifi:
            self.on_wifi(outcome)


# ---------------------------------------------------------------- Improv по BLE (BlueZ D-Bus)


class Improv:
    """GATT-сервис Improv Wi-Fi + LE-реклама. ``identify`` — щелчок и мигание кольцом, ``on_wifi`` — чем кончилась
    смена сети; подключилась — хост перезапустится, и состояние начнётся заново: сеть можно сменить ещё раз."""

    APP, ADV = "/rbx/improv", "/rbx/improv/adv0"

    def __init__(self, auth: Auth, identify: Callable[[], None], log,
                 on_wifi: Callable[[str], None] = lambda outcome: None) -> None:
        self.auth, self.identify, self.log, self.on_wifi = auth, identify, log, on_wifi
        self.state = AUTH_REQUIRED
        self.error = ERR_NONE
        self.result = b""
        self._buf = b""
        self._chars: Dict[str, object] = {}
        auth.listeners.append(self._on_grant)

    # --- состояние

    def _set(self, uuid: str, value: bytes) -> None:
        char = self._chars.get(uuid)
        if char is not None:
            char.set(value)

    def _set_state(self, state: int) -> None:
        self.state = state
        self._set(CHAR_STATE, bytes([state]))

    def _set_error(self, error: int) -> None:
        self.error = error
        self._set(CHAR_ERROR, bytes([error]))

    def seen(self) -> None:
        """Телефон подключился и подписался на состояние."""
        self.log("📶 Improv: телефон на связи" + (", жду кнопку" if self.state == AUTH_REQUIRED else ""))

    def _on_grant(self) -> None:
        if self.state == AUTH_REQUIRED:
            self._set_state(AUTHORIZED)
        if self.state == AUTHORIZED:  # каждое нажатие отсчитывает окно заново
            asyncio.get_running_loop().call_later(IMPROV_S + 1, self._expire)

    def _expire(self) -> None:
        if self.state == AUTHORIZED and not self.auth.ok(IMPROV_S):
            self._set_state(AUTH_REQUIRED)

    # --- RPC

    def on_write(self, data: bytes, offset: int) -> None:
        self._buf = (b"" if offset == 0 else self._buf) + bytes(data)  # длинную запись BlueZ отдаёт кусками
        try:
            rpc = parse_rpc(self._buf)
        except ValueError:
            self._buf = b""
            self._set_error(ERR_INVALID)
            return
        if rpc is None:
            return
        self._buf = b""
        asyncio.ensure_future(self._run(*rpc))

    async def _run(self, command: int, data: bytes) -> None:
        self._set_error(ERR_NONE)
        if command == CMD_IDENTIFY:
            self.identify()
            return
        if command != CMD_WIFI:
            self._set_error(ERR_UNKNOWN_CMD)
            return
        if self.state != AUTHORIZED or not self.auth.ok(IMPROV_S):
            self.log(f"📶 Improv: сеть прислали без кнопки (состояние {self.state}) — отказ")
            self._set_error(ERR_NOT_AUTHORIZED)
            return
        try:
            ssid, password = parse_wifi(data)
        except (ValueError, IndexError, UnicodeDecodeError):
            self._set_error(ERR_INVALID)
            return
        self._set_state(PROVISIONING)
        try:
            outcome, ip = await connect_wifi(ssid, password, self.log)
        except ValueError as exc:
            self.log(f"📶 Improv: {exc}")
            outcome, ip = REFUSED, ""
        if outcome == JOINED:
            self.result = build_result(CMD_WIFI, [f"http://{ip}:{HTTP_PORT}/"])
            self._set(CHAR_RESULT, self.result)
            self._set_state(PROVISIONED)
        else:  # поправить пароль можно сразу: окно — заново
            self.state = AUTH_REQUIRED
            self.auth.grant()
            self._set_error(ERR_CONNECT)
        self.on_wifi(outcome)

    # --- BlueZ

    async def start(self) -> None:
        from dbus_next import BusType, Variant  # noqa: PLC0415
        from dbus_next.aio import MessageBus  # noqa: PLC0415

        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        ifaces = _gatt_interfaces(self, Variant)
        for path, iface in ifaces["objects"]:
            bus.export(path, iface)
        bus.export(self.APP, ifaces["manager"])
        bus.export(self.ADV, ifaces["advert"])
        intro = await bus.introspect("org.bluez", "/org/bluez/hci0")
        hci = bus.get_proxy_object("org.bluez", "/org/bluez/hci0", intro)
        await hci.get_interface("org.bluez.GattManager1").call_register_application(self.APP, {})
        self._adverts = hci.get_interface("org.bluez.LEAdvertisingManager1")
        await self._adverts.call_register_advertisement(self.ADV, {})
        self._bus = bus
        self.log("📶 Improv Wi-Fi по Bluetooth: сервис и реклама зарегистрированы")

    async def advertise(self) -> None:
        """Объявиться заново. 27.12: после отключения телефона BlueZ считал, что реклама идёт, а в эфире её не было —
        пять поисков с соседнего компьютера колонку не нашли."""
        for step in (lambda: self._adverts.call_unregister_advertisement(self.ADV),
                     lambda: self._adverts.call_register_advertisement(self.ADV, {})):
            try:
                await step()
            except Exception as exc:  # noqa: BLE001 — снять могли и без нас, а не объявиться — не беда для разговора
                self.log(f"📶 Improv: {type(exc).__name__}: {exc}")


def _gatt_interfaces(improv: Improv, Variant) -> dict:
    """Объекты D-Bus для BlueZ: сервис, пять характеристик, ObjectManager приложения, реклама."""
    from dbus_next.service import PropertyAccess, ServiceInterface, dbus_property, method  # noqa: PLC0415

    service_path = Improv.APP + "/service0"

    class Service(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.bluez.GattService1")

        @dbus_property(access=PropertyAccess.READ)
        def UUID(self) -> "s":  # noqa: N802,F821,F722
            return IMPROV_SERVICE

        @dbus_property(access=PropertyAccess.READ)
        def Primary(self) -> "b":  # noqa: N802,F821,F722
            return True

    class Char(ServiceInterface):
        def __init__(self, index: int, uuid: str, flags: List[str], value: bytes) -> None:
            super().__init__("org.bluez.GattCharacteristic1")
            self.path, self.uuid, self.flags, self.value = f"{service_path}/char{index}", uuid, flags, value

        def set(self, value: bytes) -> None:
            self.value = value
            self.emit_properties_changed({"Value": value})

        @dbus_property(access=PropertyAccess.READ)
        def UUID(self) -> "s":  # noqa: N802,F821,F722
            return self.uuid

        @dbus_property(access=PropertyAccess.READ)
        def Service(self) -> "o":  # noqa: N802,F821,F722
            return service_path

        @dbus_property(access=PropertyAccess.READ)
        def Flags(self) -> "as":  # noqa: N802,F821,F722
            return self.flags

        @dbus_property(access=PropertyAccess.READ)
        def Value(self) -> "ay":  # noqa: N802,F821,F722
            return self.value

        @method()
        def ReadValue(self, options: "a{sv}") -> "ay":  # noqa: N802,F821,F722
            return self.value

        @method()
        def WriteValue(self, value: "ay", options: "a{sv}"):  # noqa: N802,F821,F722
            offset = options.get("offset")
            if self.uuid == CHAR_RPC:
                improv.on_write(bytes(value), int(offset.value) if offset is not None else 0)

        @method()
        def StartNotify(self):  # noqa: N802
            if self.uuid == CHAR_STATE:
                improv.seen()

        @method()
        def StopNotify(self):  # noqa: N802
            return

    chars = [Char(0, CHAR_STATE, ["read", "notify"], bytes([improv.state])),
             Char(1, CHAR_ERROR, ["read", "notify"], bytes([improv.error])),
             Char(2, CHAR_RPC, ["write"], b""),
             Char(3, CHAR_RESULT, ["read", "notify"], b""),
             Char(4, CHAR_CAPS, ["read"], bytes([CAP_IDENTIFY]))]
    improv._chars = {c.uuid: c for c in chars}
    service = Service()

    class Manager(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.freedesktop.DBus.ObjectManager")

        @method()
        def GetManagedObjects(self) -> "a{oa{sa{sv}}}":  # noqa: N802,F821,F722
            out = {service_path: {"org.bluez.GattService1": {
                "UUID": Variant("s", IMPROV_SERVICE), "Primary": Variant("b", True)}}}
            for c in chars:
                out[c.path] = {"org.bluez.GattCharacteristic1": {
                    "UUID": Variant("s", c.uuid), "Service": Variant("o", service_path),
                    "Flags": Variant("as", c.flags), "Value": Variant("ay", c.value)}}
            return out

    class Advert(ServiceInterface):
        def __init__(self) -> None:
            super().__init__("org.bluez.LEAdvertisement1")

        @dbus_property(access=PropertyAccess.READ)
        def Type(self) -> "s":  # noqa: N802,F821,F722
            return "peripheral"

        @dbus_property(access=PropertyAccess.READ)
        def ServiceUUIDs(self) -> "as":  # noqa: N802,F821,F722
            return [IMPROV_SERVICE]

        @dbus_property(access=PropertyAccess.READ)
        def LocalName(self) -> "s":  # noqa: N802,F821,F722
            return "Igorek"

        @method()
        def Release(self):  # noqa: N802
            return

    return {"objects": [(service_path, service)] + [(c.path, c) for c in chars],
            "manager": Manager(), "advert": Advert()}
