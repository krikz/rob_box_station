"""Облака готовы к вопросу: соединения открываются, пока человек договаривает, и не рвутся между репликами.

Вопрос колонке — три облака подряд: распознавание, модель, голос. Новое соединение с каждым — имя, TCP, TLS — стоит
0,13–0,18 с (замер 26.12 на колонке), а библиотеки рвут его через пять секунд тишины: платил каждый вопрос.
Адрес облака помнится (:class:`Names`): перестал роутер отвечать на имена — разговор не кончается. А умерло соединение
посреди вопроса — это видно через две секунды (:func:`mind_dead_lines`), а чаще оно умирает ещё до вопроса, под
грузом (:class:`Ready`). В машине связь живая, но медленная: :data:`PACE` это знает, и ждём дольше, а шлём меньше.
"""
from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import contextlib
import errno
import ipaddress
import os
import re
import secrets
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Iterable

from station_words import plural

#: Столько соединение живёт без дела, с. Сами облака не рвут его и дольше: Яндекс — где-то между 100 и 150 с,
#: DeepSeek и MiniMax держали все 150 (замер 26.12).
KEEP_S = 100.0
#: Столько ждём, по какому адресу облако сейчас, если прежний адрес известен, с. Обычно ответ — за 0,02 с.
ASK_S = 1.5
#: Столько отправленному можно оставаться без подтверждения, мс: обычно оно приходит за 50. Дольше — там уже никого.
#: На медленной связи — во столько раз дольше, чем облако берёт трубку, но не больше :data:`PATIENT_MS`.
DEAD_MS, TIMES, PATIENT_MS = 1500, 20, 10_000
#: Соединение, которое прошло под грузом, дома не замирало ни разу — его ждём дольше, мс.
PROVEN_MS = 5000
#: Дома облако берёт трубку за 0,03–0,06 с, а в машине 30.12 — за 0,2–1,5. Обычно дольше ``SLOW_S`` — связь медленная. И
#: если за две минуты дважды взяло дольше ``JERK_S`` — тоже: в машине она то хороша, то нет.
SLOW_S, JERK_S, JERKS = 0.15, 0.45, 2
#: Фраза не дошла ни до одного облака, а трубку они берут быстро — связь узкая: столько секунд считаем её медленной.
NARROW_S = 300.0
#: Столько ждём облако, когда смотрим, есть ли интернет, с.
ONLINE_S = 2.0
#: Груз, который новое соединение проносит, пока человек договаривает. Замирает оно на четырнадцатом килобайте или
#: никогда: 29.12 из 210 проверенных умерло 21 — все под грузом, а из 189 выживших потом, на вопросе в 85 КБ, — ни одно.
#: Столько лишнего в заголовках HEAD берут все облака колонки и соединения не закрывают.
_LOAD = {f"X-Load-{part}": "0" * 7000 for part in range(3)}
#: Имена ``*.ts.net`` знает сам Tailscale (MagicDNS), а роутер и резолвер колонки — нет: 28.12 адрес DuckSidian был ей
#: неизвестен, хотя туннель работал.
TAILNET_DNS, TAILNET = ("100.100.100.100", 53), ".ts.net"


class Pace:
    """Быстрая ли сейчас связь — по тому, за сколько облако брало трубку в последних проверках (:func:`online`).

    30.12 в машине: пакет туда и обратно шёл от 0,2 до 1,5 с, и срок в полторы секунды, который спасал дома, рвал живые
    соединения — шесть просьб подряд услышали «распознавание не отвечает»."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._took: collections.deque = collections.deque(maxlen=12)  # две минуты: раз в двадцать секунд — по два
        self._clock, self._narrow_until = clock, float("-inf")
        self.tell: Callable[[str], None] = lambda line: None  # журнал
        #: Интернета нет — говорит сторож (``station_netwatch``). Кто смотрит, не появился ли, — у того ``watcher.on``.
        self.lost, self.watcher = False, threading.local()
        #: Облако молчит подозрительно долго: пусть сторож посмотрит сейчас, а не через двадцать секунд.
        self.hurry: Callable[[], None] = lambda: None

    def note(self, seconds: float) -> None:
        was = self.slow
        self._took.append(seconds)
        if self.slow != was:
            self.tell("🌐 связь " + ("снова быстрая" if was else f"{self._why()} — жду дольше, шлю меньше"))

    def _why(self) -> str:
        """Чем она медленная: облако всегда берёт трубку долго — или обычно быстро, но то и дело замирает."""
        if self.usual > SLOW_S:
            return f"медленная: облако берёт трубку за {self.usual:.1f} с"
        jerks = [took for took in list(self._took) if took > JERK_S]
        return (f"рывками: обычно облако берёт трубку за {self.usual:.2f} с, а за две минуты "
                f"{len(jerks)} {plural(len(jerks), 'раз', 'раза', 'раз')} — до {max(jerks):.1f} с")

    def strained(self) -> None:
        """Фраза не прошла, хотя интернет есть: связь узкая. 30.12 трубку брали быстро, а фразы пропадали три подряд."""
        if not self.slow:
            self.tell("🌐 связь узкая: фраза не прошла — шлю меньше")
        self._narrow_until = self._clock() + NARROW_S

    @property
    def usual(self) -> float:
        took = sorted(list(self._took)[-4:])
        return took[len(took) // 2] if took else 0.0

    @property
    def slow(self) -> bool:
        jerks = sum(took > JERK_S for took in list(self._took))
        return self.usual > SLOW_S or jerks >= JERKS or self._clock() < self._narrow_until

    @property
    def gone(self) -> bool:
        """Интернета нет: в облака и не стучаться. Проверяющему — можно."""
        return self.lost and not getattr(self.watcher, "on", False)

    def patience_ms(self) -> int:
        """Сколько отправленному оставаться без подтверждения, прежде чем соединение считать мёртвым."""
        return min(PATIENT_MS, max(PROVEN_MS if self.slow else DEAD_MS, round(TIMES * self.usual * 1000)))

    def wait(self, seconds: float) -> float:
        """Столько ждать, прежде чем спросить ещё кого-то: на медленной связи второй вопрос только мешает первому."""
        return seconds * 3 if self.slow else seconds


#: Связь этого процесса.
PACE = Pace()
#: Модель молчит столько, с, — то же спросить ещё раз; столько — спросить другую. Обычно первое слово — через полторы секунды.
AGAIN_S, SILENT_S = 4.0, 10.0


def silent_s() -> float:
    """Сколько терпеть молчание модели. 31.12 её сервер взял трубку и молчал — колонка ждала минуту."""
    return PACE.wait(SILENT_S)


async def till_again() -> None:
    """Вернуться, когда молчащую модель пора спросить ещё раз. В машине второй такой же вопрос, 85 КБ, задержит первый."""
    await asyncio.sleep(AGAIN_S)
    if longer := PACE.wait(AGAIN_S) - AGAIN_S:
        PACE.hurry()  # сеть на месте? Нет её — вопрос оборвут, и ждать не придётся
        await asyncio.sleep(longer)


def tailnet_address(name: str, within: float = 1.0) -> str:
    """Адрес имени ``*.ts.net`` у Tailscale — вопрос A по UDP — или пусто."""
    ask = struct.pack("!6H", number := secrets.randbelow(65536), 0x0100, 1, 0, 0, 0) + b"".join(
        bytes([len(part)]) + part for part in name.encode("idna").rstrip(b".").split(b".")) + b"\0\0\1\0\1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
            link.settimeout(within)
            link.sendto(ask, TAILNET_DNS)
            told = link.recv(1500)
        if struct.unpack("!H", told[:2])[0] != number or told[3] & 0x0F:
            return ""
        at = len(ask)  # вопрос в ответе повторён слово в слово
        for _ in range(struct.unpack("!H", told[6:8])[0]):
            while told[at] and told[at] < 0xC0:  # имя записи: метками или ссылкой назад
                at += told[at] + 1
            at += 2 if told[at] >= 0xC0 else 1
            kind, _, _, size = struct.unpack("!2HIH", told[at:at + 10])
            if kind == 1 and size == 4:
                return ".".join(map(str, told[at + 10:at + 14]))
            at += 10 + size
    except (OSError, IndexError, struct.error, UnicodeError):  # Tailscale не ответил — имени нет, как и было
        pass
    return ""


def with_tailnet(ask: Callable) -> Callable:
    """``socket.getaddrinfo``, которому неизвестное имя ``*.ts.net`` скажет Tailscale."""
    def asked(host, port, family=0, type=0, proto=0, flags=0) -> list:  # noqa: A002  (имена — как у socket)
        try:
            return ask(host, port, family, type, proto, flags)
        except socket.gaierror:
            name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")
            address = tailnet_address(name) if name.endswith(TAILNET) and family in (0, socket.AF_INET) else ""
            if not address:
                raise
            where = int(port) if str(port or 0).isdigit() else socket.getservbyname(str(port))
            return [(socket.AF_INET, type or socket.SOCK_STREAM, proto, "", (address, where))]

    return asked


def _far(host) -> bool:
    """Имя из интернета, а не адрес и не сосед по дому."""
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")
    return "." in name and not re.fullmatch(r"[\d.]+", name) and not name.endswith((".local", ".lan", ".home", TAILNET))


class Names:
    """Адреса по именам: молчат или отвечают отказом — годится прежний адрес.

    26.12 в 19:17–19:22 роутер то и дело не отвечал, где ``api.minimax.io``: каждый такой вопрос ждал десять секунд,
    колонка сдалась на 45-й и сказала «нет интернета». Сами облака всё это время работали."""

    def __init__(self, ask: Callable, log: Callable[[str], None]) -> None:
        """``ask`` — настоящий ``socket.getaddrinfo``."""
        self._ask, self._log = ask, log
        self._known: dict = {}
        self._asking: dict = {}  # о ком спросили и ещё ждём: второй раз о том же не спрашиваем
        self._silent: set = set()  # о ком не отвечают

    def __call__(self, host, port, family=0, type=0, proto=0, flags=0) -> list:  # noqa: A002  (имена — как у socket)
        what = (host, port, family, type, proto, flags)
        if what not in self._known:
            if PACE.gone and _far(host):  # спросить не у кого, а ждать — шесть секунд
                raise socket.gaierror(socket.EAI_AGAIN, "интернета нет")
            self._known[what] = self._ask(*what)
        elif what not in self._asking and not PACE.gone:
            asked = self._asking[what] = threading.Event()
            threading.Thread(target=self._refresh, args=(what, asked), daemon=True).start()
            if not PACE.slow and not asked.wait(ASK_S):  # на медленной связи прежний адрес годится сразу
                self._note(host, silent=True)
        return self._known[what]

    def _refresh(self, what: tuple, asked: threading.Event) -> None:
        try:
            self._known[what] = self._ask(*what)
            self._note(what[0], silent=False)
        except OSError:
            self._note(what[0], silent=True)
        finally:
            self._asking.pop(what, None)
            asked.set()

    def _note(self, host, silent: bool) -> None:
        """В журнал — когда об имени перестали отвечать и когда ответили снова, а не о каждом вопросе."""
        if silent != (host in self._silent):
            (self._silent.add if silent else self._silent.discard)(host)
            name = host.decode() if isinstance(host, bytes) else host  # httpx спрашивает байтами
            self._log(f"🌐 {name}: " + ("адрес не говорят — беру прежний" if silent else "адрес снова говорят"))


def remember_names(log: Callable[[str], None]) -> None:
    """Всё, что открывает соединения в этом процессе, узнаёт адреса через :class:`Names`. Звать до первого из них.

    Вопрос об имени в домашней сети теряется, а glibc повторяет его через пять секунд: первый запрос к каталогу радио
    ждал 10,6 с (27.12). Повторять каждую секунду — из 56 новых имён ни одно не заняло больше секунды."""
    os.environ.setdefault("RES_OPTIONS", "timeout:1 attempts:6")
    if not isinstance(socket.getaddrinfo, Names):
        socket.getaddrinfo = Names(with_tailnet(socket.getaddrinfo), log)


#: Соединения с облаками, которые сейчас открыты: номер → с кем. Состояние TCP «позвал и жду».
_LINES: dict = {}
_SYN_SENT = 2


def _cloud(address) -> bool:
    """Это не телевизор и не лампа, а сервер в интернете."""
    try:
        return ipaddress.ip_address(address[0]).is_global
    except ValueError:
        return False


def hang_up() -> int:
    """Интернет пропал: всё, что ждёт облако, узнаёт об этом сейчас. Сколько соединений оборвано.

    30.12 в машине колонка «зависла»: связь пропала посреди дела, и ход до минуты молча ждал ответа."""
    cut = 0
    for number, address in list(_LINES.items()):
        _LINES.pop(number, None)
        with contextlib.suppress(OSError), _same_line(number) as line:
            opening = line.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 1)[0] == _SYN_SENT
            if opening or line.getpeername()[:2] == address:  # номер мог достаться и другому
                line.shutdown(socket.SHUT_RDWR)
                cut += 1
    return cut


def _same_line(number: int) -> socket.socket:
    """Соединение с этим номером ещё раз. Номер мог достаться и трубе к динамику: забытая копия её конца 30.12 не дала
    ни ему, ни проигрывателю узнать, что звук кончился, — радио смолкло и больше не заиграло."""
    copy = os.dup(number)
    try:
        return socket.socket(fileno=copy)
    except OSError:
        os.close(copy)
        raise


def mind_dead_lines() -> None:
    """Соединение умерло посреди вопроса — ошибка через две секунды, а не через минуту. Звать до первого из них.

    29.12 из дома каждое пятое новое соединение с ``api.minimax.io``, а в другой час — ни одно, замирало, приняв ровно
    13 950 байт: дальше ни подтверждений, ни ответа. Вопрос модели и звук фразы длиннее. Linux сдался бы минут через
    пятнадцать, библиотеки ждали от 15 с до минуты, и столько же молчала колонка. Новое соединение тут же работает, и
    библиотеки открывают его сами — нужно только сказать им об ошибке."""
    plain = socket.socket.connect

    def connect(line: socket.socket, address) -> None:
        if line.type == socket.SOCK_STREAM and line.family in (socket.AF_INET, socket.AF_INET6):
            line.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, PACE.patience_ms())
            if _cloud(address):
                if PACE.gone:
                    raise OSError(errno.ENETUNREACH, "интернета нет")
                _LINES[line.fileno()] = tuple(address[:2])
        plain(line, address)

    if sys.platform == "linux" and "connect" not in vars(socket.socket):
        socket.socket.connect = connect


def remember_speed(forgets: Path = Path("/proc/sys/net/ipv4/tcp_slow_start_after_idle")) -> None:
    """Соединение помолчало — и Linux забывает, сколько оно уже несло за раз: вопрос модели в 50 КБ снова идёт заходами —
    четырнадцать килобайт, двадцать восемь, остальное — и после каждого ждёт ответа с той стороны. Пусть помнит. Проба 2.01,
    дорога туда и обратно 100 мс, три секунды тишины: ответ через 0,4 с, а не забыл бы — через 0,2. В машине дорога и вдвое
    длиннее, а вопросов модели на одну просьбу бывает два."""
    with contextlib.suppress(OSError):  # в пробе, не на колонке, настройки ядра только для чтения
        forgets.write_text("0\n", encoding="ascii")


def _pick_up(cloud: tuple, within: float) -> None:
    """Облако взяло трубку — запомнить, за сколько; время на имя сюда не входит. Не взяло — исключение."""
    trouble: OSError = OSError(f"{cloud[0]}: адреса нет")
    PACE.watcher.on = True  # поток свой, на одну проверку
    for family, kind, proto, _, address in socket.getaddrinfo(*cloud, type=socket.SOCK_STREAM):
        with socket.socket(family, kind, proto) as line:
            line.settimeout(within)
            began = time.monotonic()
            try:
                line.connect(address)
                return PACE.note(time.monotonic() - began)
            except OSError as exc:
                trouble = exc
                if isinstance(exc, TimeoutError):  # отказ приходит сразу и о скорости не говорит
                    PACE.note(time.monotonic() - began)
    raise trouble


def online(clouds: Iterable[tuple] = (("stt.api.cloud.yandex.net", 443), ("api.deepseek.com", 443)),
           within: float = 0.0) -> bool:
    """Есть ли интернет: хоть одно облако берёт трубку. Об именах роутер отвечает и без интернета — из памяти.

    ``within`` — сколько ждать; 0 — :data:`ONLINE_S`, а на медленной связи дольше."""
    within = within or PACE.wait(ONLINE_S)

    def reached(cloud: tuple) -> bool:
        try:
            _pick_up(cloud, within)
            return True
        except OSError:
            return False

    pool = concurrent.futures.ThreadPoolExecutor(thread_name_prefix="online")
    try:
        calls = [pool.submit(reached, cloud) for cloud in clouds]
        return any(call.result() for call in concurrent.futures.as_completed(calls, within))
    except concurrent.futures.TimeoutError:
        return False
    finally:
        pool.shutdown(wait=False)


def steady(kind: str, timeout):
    """``httpx.Client`` или ``httpx.AsyncClient``, который не рвёт соединение между репликами."""
    import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

    return getattr(httpx, kind)(timeout=timeout, limits=httpx.Limits(keepalive_expiry=KEEP_S))


def steady_brains() -> list:
    """Модель ядра: соединение не рвётся, терпение — по связи (:func:`silent_s`, :func:`till_again`), и перед вопросом никто не
    спрашивает у DeepSeek остаток на счёте.

    Спрашивало ядро (``HealthAwareFallbackLLM``): раз в пять минут, до самого запроса и по новому соединению —
    0,55–1,66 с. Колонку спрашивают реже, так что ждал почти каждый вопрос. Кончатся деньги — DeepSeek ответит 402, и
    ядро само уйдёт к запасному; проверка заранее экономила ему один отказ.

    Звать до сборки стенда. Ответ — список: при сборке в него ляжет соединение основной модели, для :class:`Ready`."""
    import station_deepseek  # noqa: PLC0415
    import station_early  # noqa: PLC0415
    from rob_box_harness.core import assembly  # noqa: PLC0415

    assembly._default_balance_checkers = lambda spec: {}  # noqa: SLF001
    lines, build = [], assembly.build_provider

    def noticed(name):
        provider = station_deepseek.brain(name) or build(name)
        provider._first_chunk_timeout_s, provider._ask_again = silent_s, till_again  # noqa: SLF001
        station_early.overhear(provider)
        client = getattr(getattr(provider, "_inner", provider), "_client", None)
        if client is not None:
            client._client = steady("AsyncClient", client.timeout)  # noqa: SLF001
            if not lines:
                lines.append((client._client, client.base_url))  # noqa: SLF001
        return provider

    assembly.build_provider = noticed
    return lines


class Ready:
    """Прозвучало имя — открыть соединения и проверить их грузом: к концу фразы они уже есть, и те, что не замрут."""

    def __init__(self, lines: Iterable[tuple]) -> None:
        """``lines`` — (клиент ``httpx``, адрес): куда сейчас пойдёт вопрос."""
        self.lines, self.at, self.tasks = list(lines), -KEEP_S, ()

    def open(self) -> None:
        """По лёгкому запросу в каждое облако. Открывали недавно — соединения ещё живы."""
        now = time.monotonic()
        if now - self.at >= KEEP_S / 2:
            self.at = now
            self.tasks = [asyncio.ensure_future(self._greet(client, url)) for client, url in self.lines]

    @staticmethod
    async def _greet(client, url: str) -> None:
        load = {} if PACE.slow else _LOAD  # на медленной связи груз сам займёт дорогу, по которой пойдёт вопрос
        for _ in range(2):  # умерло под грузом — на вопрос хватит и второго
            with contextlib.suppress(Exception):  # сети нет: об этом скажет сам вопрос
                if asyncio.iscoroutinefunction(client.head):
                    answer = await client.head(url, headers=load)
                else:
                    answer = await asyncio.to_thread(client.head, url, headers=load)
                _trust(answer)
                return


def _trust(answer) -> None:
    """Соединение проверено: заминка в пару секунд его больше не рвёт."""
    with contextlib.suppress(Exception):  # не Linux или библиотека соединения не показывает — срок прежний
        line = answer.extensions["network_stream"].get_extra_info("socket")
        line.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, max(PROVEN_MS, PACE.patience_ms()))
