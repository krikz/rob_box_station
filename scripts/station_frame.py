"""Второй экран колонки: явно адресованные Игортрету слова, картина по просьбе или возврат лица, просьбы к самому лицу,
а к радости и к беде в доме — открытка и сценка.

Картину пишет :mod:`station_artist`, с полминуты; пока её нет, на рамке — фигурка из набора лампы, если такая там есть.
А просят о движении — «как Дед Мороз пляшет» — это танец: ставит его :mod:`station_moves`, показывает
:mod:`station_wall`.

Контракт: GOODWORKRINKZ/igortret, README (96e8372). Колонка посылает RGB, а не программу для исполнения на плате.
POST означает «команда принята»; только последующий GET может подтвердить, что именно её кадр передан на панели.
"""
from __future__ import annotations

import base64
import contextlib
import ipaddress
import json
import random
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Late
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_face
import station_face_ask
import station_fields
import station_lux as lux
import station_scene as scene
import station_wall
from station_artist import Artist, Painting
from station_dots import epx
from station_keep import keep_json
from station_lamp import JSON, Lamp, LampError, address_by_name, lan_transport
from station_lamp_ask import Order, asked as lamp_order
from station_moves import Choreographer, Staged
from station_words import quoted, words_of

FRAME_TOOL, NAME = "frame", "igortret.local"
#: Без этих слов модели тул не показывают. Рамку назвали — или говорят о самом лице.
FRAME_WORDS = tuple("рамк рамочк игортрет лицо лица лицом гримас рожиц улыб подмиг кивни нахмур надень одень сними "
                    "шляп корон очки очков бабочк превратись".split())
SIDE, TEXT_MAX, BODY_MAX = 32, 120, 6144
#: Картина 64×64 в JSON не помещается: её шлют файлом. Прошивка постарше такого не умеет — ей вдвое мельче.
PICTURE, _EDGE = "/api/display/picture?width=64&height=64&seconds={}", "igorek-picture"
SHOW_S = 600
#: Танец — номер, а не картина: столько он идёт, с. Кадры он шлёт всё это время. И каким снимать его для лампы.
DANCE_S, _LAMP = 180, {"tall": 16, "rim": False}
#: Новый год рамка встречает сама, по своим часам: последняя минута, салют и ещё пять. Танец и картина ему помешали бы:
#: столько до полуночи и после колонка за них не берётся. Танец, начатый раньше, к отсчёту кончится.
_EVE_S, _PARTY_S = 360, 300
#: Открытка к случаю: рисунок и слово («УРА!», «Я РЯДОМ») придумывает сама рамка по номеру.
CARD_S, CARDS = 10, {"joy": "victory", "trouble": "support"}
# Через переход между картинками; только чтение, POST никогда не повторяется.
POLL_S = (0.2, 0.3, 0.5, 0.8, 1.2)
_DEEDS = ("text", "draw", "face")
_TEXT_SIGNS = "«°·»–—‘’“”„…№←↑→↓☺♥"
_LOST = ("Рамка не отозвалась в моей сети Wi-Fi.", "Не нашёл Игортрет в домашней сети.")
_UNSEEN = ("Не могу подтвердить, что рамка это показала.", "Подтверждения с экрана не получил.")
_NO_HERO = ("Такой фигурки для рамки у меня пока нет.", "Этого героя в наборе рамки пока нет.")
_CANNOT = ("Такого моё лицо не умеет.", "Этому я своё лицо ещё не научил.")
#: Картину пишут с полминуты: так и сказать. Не вышла — тоже.
_PAINTING = ("Рисую картину для рамки, с полминуты.", "Беру краски. Картина для рамки — это полминуты.")
_FAILED = ("Картина не получилась. Попроси другими словами.", "Нарисовать это для рамки не вышло.")
_ITS_NIGHT = ("На рамке сейчас встречают Новый год. Попроси, когда отпразднуем.",
              "Рамка встречает Новый год, не буду ей мешать. Нарисую потом, только напомни.")
_DONE = {"draw": ("На рамке — {}.", "На рамке рисунок: {}."),
         "text": ("Надпись на рамке.", "Вывел надпись на рамку."),
         "face": ("Лицо снова в рамке.", "Вернул лицо на рамку.")}
#: Столько ждёт тул модели: он держит всю колонку. Дольше — итог колонка скажет сама, когда рамка ответит.
PATIENCE_S = 2.0


# Меняем только явно названное место назначения, не само слово внутри надписи или предмет рисунка.
_PLACE = re.compile(r"\b(?:в|на)\s+(?:(?:наш[уе]й?|эт[уо]й?)\s+)?"
                    r"(?:рам(?:к|очк)[еу]|игортрет(?:е)?|экран(?:е)?\s+(?:рамки|игортрета))\b", re.I)
_QUOTED = re.compile(r'''«[^»]*(?:»|$)|“[^”]*(?:”|$)|"[^"]*(?:"|$)''')
_ELSEWHERE = re.compile(r"\b(?:на|в)\s+(?:ламп|телевизор|телефон|монитор|ноутбук)\w*\b", re.I)
#: Слова в кавычках — дословно: «напиши на рамке „разбуди меня в семь“». Без кавычек «меня» — уже о разговоре.
_WRITES = re.compile(r"\b(?:на)?пиш\w*|\bнапечат\w*|\bвывед\w*|\bвывод\w*", re.I)
_EXACT = re.compile(r'''\W*(?:(?:слов[ао]|текст|надпись|фразу)\W+)?[«“"](?P<words>[^»”"]+)[»”"]\W*''', re.I)
_FACE = re.compile(r"(?:(?:пожалуйста|теперь|снова|обратно|а) )*(?:покажи|верни) (?:свое |мое |снова )?лицо"
                   r"(?: (?:обратно|пожалуйста|снова))*")


def _destination(text: str):
    unquoted = _QUOTED.sub(lambda match: " " * len(match[0]), text)
    return None if _ELSEWHERE.search(unquoted) else _PLACE.search(unquoted)


def addressed(text: str) -> bool:
    """Нужна именно рамка, а не лампа или экран телевизора."""
    return _destination(text) is not None


def asked(text: str) -> Optional[Order]:
    destination = _destination(text)
    if destination is None:
        return None
    before, after = text[:destination.start()], text[destination.end():]
    if _FACE.fullmatch(" ".join(words_of(before + " " + after))):
        return Order("face")
    exact = _EXACT.fullmatch(after) if _WRITES.search(before) else None
    if exact:
        return Order("text", exact["words"].strip())
    order = lamp_order(before + " на лампе " + after)
    return order if order and order.do in ("draw", "text") and not order.guess else None


def _printable(sign: str) -> bool:
    return (" " <= sign <= "~" or "А" <= sign <= "я" or sign in "ёЁ" + _TEXT_SIGNS or sign.isspace())


def picture(figure: lux.Figure) -> dict:
    """Сглаженный портрет из фигурки художника лампы. Рамка сама увеличивает RGB целым числом раз и центрирует его."""
    drawing = lux.bright_eyed(lux.fitting(figure, SIDE - 1, SIDE))
    rows = drawing.rows
    if 2 * max(len(rows), len(rows[0])) <= SIDE:
        rows = epx(rows)
    high, wide = len(rows), len(rows[0])
    if not (0 < wide <= SIDE and 0 < high <= SIDE and all(len(row) == wide for row in rows)):
        raise ValueError("размер фигурки не подходит рамке")
    palette = {chr(65 + i): bytes(rgb) for i, rgb in enumerate(drawing.colours)}
    palette.update({".": bytes(3), "x": bytes(3), "o": bytes(3), "w": bytes((225, 225, 235))})
    pixels = b"".join(palette[dot] for row in rows for dot in row)
    return {"width": wide, "height": high, "rgb": base64.b64encode(pixels).decode("ascii")}


def halved(rgb: bytes) -> dict:
    """Картина 64×64 вдвое мельче — для прошивки, которая берёт её только так."""
    side, dots = 2 * SIDE, bytearray()
    for top in range(0, side, 2):
        for left in range(0, side, 2):
            spots = [3 * (side * y + x) for y in (top, top + 1) for x in (left, left + 1)]
            dots += bytes(sum(rgb[spot + part] for spot in spots) // 4 for part in range(3))
    return {"width": SIDE, "height": SIDE, "rgb": base64.b64encode(dots).decode("ascii")}


class Answer(NamedTuple):
    status: str
    say: str


class _NoCinema(RuntimeError):
    """Рамка кадров из сети не берёт: прошивка постарше. Танца не будет — будет картина."""


class Wall(Lamp):
    """Рамка по её HTTP-API: движок у неё ламповый, а лицо и открытки — свои."""

    def show(self, **request) -> dict:
        return self._send("POST", "/api/display", request)

    def hang(self, rgb: bytes, seconds: int) -> dict:
        """Картина 64×64 точки."""
        about = (f'--{_EDGE}\r\nContent-Disposition: form-data; name="picture"; filename="picture.rgb"\r\n'
                 "Content-Type: application/octet-stream\r\n\r\n")
        status, raw = self._ask("POST", PICTURE.format(seconds), about.encode() + rgb + f"\r\n--{_EDGE}--\r\n".encode(),
                                f"multipart/form-data; boundary={_EDGE}")
        return self.show(picture=halved(rgb), seconds=seconds) if status == 404 else self._done(status, raw)

    def face(self, **request) -> dict:
        return self._send("POST", "/api/face", request)

    def feel(self, mood: str, seconds: int) -> None:
        """Настроение без ``show``: ни картинку, ни надпись оно не перебьёт."""
        self.face(mood=mood, **{"for": seconds})


def _is_frame(seen: dict) -> bool:
    return (seen.get("product") == "igortret" and isinstance(seen.get("guest"), dict)
            and (seen.get("canvasWidth"), seen.get("canvasHeight")) == (64, 64))


def _ip(host) -> str:
    try:
        return str(ipaddress.IPv4Address(host)) if isinstance(host, str) else ""
    except ValueError:
        return ""


class Frame:
    """Рамка дома. Её адрес — в ``frame.json``. Соседей по сети не перебирает: прежний адрес или имя
    ``igortret.local``, и прежде чем что-то прислать — проверить, что отвечает именно рамка."""

    def __init__(self, base: Path, log, own_ip, artist: Optional[Artist] = None,
                 director: Optional[Callable[[str], str]] = None, choreographer: Optional[Choreographer] = None, *,
                 transport=lan_transport, resolve=address_by_name, pause=time.sleep, run=subprocess.Popen,
                 clock=time.time):
        """``director`` — режиссёр лампы: он понимает, что просят движение, и заказывает его ``choreographer``."""
        self._artist, self._director, self._choreographer = artist, director, choreographer
        #: Танец, который идёт на рамке сейчас: отдельная программа.
        self._run, self._show = run, None
        #: Номер просьбы: пока картину пишут, могли попросить другое.
        self._ticket = 0
        self._path, self._figures = base / "frame.json", base / "assets" / "lamp" / "figures.txt"
        self._own_ip, self._transport, self._resolve, self._pause = own_ip, transport, resolve, pause
        self._clock = clock
        self._lock, self._log, self._hand = threading.Lock(), log, ThreadPoolExecutor(1)
        #: Сказать человеку то, что выяснилось уже после ответа. Динамик подставляет свою очередь.
        self.tell = log
        self._scene, self._posed_until = -1, 0.0  # прошлая сценка; до какого времени держать лицо, о котором просили
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            book = {}
        self.host = _ip(book.get("host")) if isinstance(book, dict) else ""

    def known(self) -> bool:
        """Хотя бы раз видели ответ именно этой модели. Это не гарантия, что она сейчас в сети."""
        return bool(self.host)

    def asked(self, text: str) -> Optional[Order]:
        """Просьба к рамке: её назвали или, раз она в доме есть, обратились к самому лицу — «надень корону»."""
        return asked(text) or (station_face_ask.asked(text) if self.known() or addressed(text) else None)

    def answer(self, order: Order) -> Answer:
        """То же для тула модели: рамка думает дольше — итог колонка скажет сама, когда он будет."""
        job = self._hand.submit(self.do, order)
        try:
            return job.result(PATIENCE_S)
        except Late:
            job.add_done_callback(lambda done: self.tell(done.result().say))
            return Answer("pending", "Проверяю рамку, подтверждения пока нет.")

    def _candidates(self):
        if self.host:
            yield self.host
        own = _ip(self._own_ip())
        if own and (named := _ip(self._resolve(own, NAME))) and named != self.host:
            yield named

    def posing(self) -> bool:
        """«Улыбнись» — и лицо улыбается, сколько просили, хотя колонка при этом слушает и говорит."""
        return time.monotonic() < self._posed_until

    def glance(self, host: str = "") -> tuple:
        """Рамка по этому адресу, а без него по прежнему, и её состояние; не она или молчит — ``(None, {})``."""
        device = Wall(f"http://{host or self.host}", self._transport, timeout=1.5)
        try:
            seen = device.status()
        except LampError:
            return None, {}
        return (device, seen) if _is_frame(seen) else (None, {})

    def _reach(self) -> tuple:
        """Рамка и её состояние; нет её в сети — ``(None, {})``."""
        # Адрес мог перейти лампе. Даже после разрешения имени до первого POST обязательно проверить продукт.
        for host in self._candidates():
            device, seen = self.glance(host)
            if not device:
                continue
            if host != self.host:
                self.host = host
                try:
                    keep_json(self._path, {"host": host})
                except OSError:
                    self._log("🖼 адрес рамки запомнил только до перезапуска")
            return device, seen
        return None, {}

    def moment(self, feeling: str, awake: bool) -> None:
        """К радости или к беде (:mod:`station_mood`): открытка, а за ней лицо играет сценку. Уступает всему, что на
        экране выбрал человек. Ждёт рамку — звать из своего потока."""
        try:
            with self._lock:
                device, seen = self._reach()
                if not device or not station_face.free(seen, awake):
                    self._log("🖼 к случаю не показал: " + ("рамка занята или погашена" if device else "рамки нет"))
                    return
                card = {"theme": CARDS[feeling], "seed": random.getrandbits(31)}
                ours = device.show(scene=card, seconds=CARD_S)["revision"]
            self._pause(CARD_S - 1)  # открытка ещё на экране: из неё лицо и проступит
            with self._lock:
                seen = device.status()
                guest = seen["guest"]
                if guest["revision"] != ours or guest["playing"] or not station_face.lit(seen, True):
                    return  # за это время рамку заняли
                self._scene, acts = station_face.scene(feeling, guest["wear"], guest["morph"], self._scene)
                device.face(show=True, acts=acts)
            self._log(f"🖼 к случаю: {feeling}, сценка {self._scene + 1}")
        except Exception as exc:  # noqa: BLE001 — рамка и сеть: слова уже прозвучали и без неё
            self._log(f"🖼 к случаю не вышло: {type(exc).__name__}: {exc}")

    def do(self, order: Order) -> Answer:
        """Показать и сказать, что вышло на самом деле. Ждёт рамку — звать не из цикла событий."""
        self._ticket += 1
        self._curtain()
        try:
            if order.do == "draw" and self._its_night():
                said = Answer("rejected", random.choice(_ITS_NIGHT))
            elif order.do == "draw" and order.what.strip() and (self._artist or self._choreographer):
                said = self._commission(order.what.strip(), self._ticket)
            else:
                said = self._pose(order) if order.do in station_face_ask.DEEDS else self._do(order)
        except Exception as exc:  # noqa: BLE001 — человек ждёт ответа, чем бы рамка ни удивила
            if isinstance(exc, LampError) and exc.kind == "rejected":
                said = Answer("rejected", "Рамка не приняла команду.")
            else:  # ответ мог пропасть и после принятия
                self._log(f"🖼 {order.do}: {type(exc).__name__}")
                said = Answer("unconfirmed", random.choice(_UNSEEN))
        self._log(f"🖼 {order.do}: {said.status}")
        return said

    def _its_night(self) -> bool:
        """Новый год вот-вот наступит или наступил только что."""
        now = self._clock()
        return -_EVE_S <= now - station_fields.new_year(now)[0] < _PARTY_S

    def _commission(self, what: str, ticket: int) -> Answer:
        """Заказать картину. Человек узнаёт, сколько ждать, а пока на рамке — фигурка с таким именем, если она есть."""
        with self._lock:
            device, seen = self._reach()
            if not device:
                return Answer("offline", random.choice(_LOST))
            ours = seen["guest"].get("revision")
            figure = lux.figure_called(self._figures, what) if self._figures.is_file() else None
            if figure := figure or self._artist and self._artist.known(what):
                with contextlib.suppress(LampError, ValueError, KeyError, IndexError):
                    ours = device.show(picture=picture(figure), seconds=SHOW_S)["revision"]
        threading.Thread(target=self._hang, args=(what, ticket, ours), daemon=True).start()
        return Answer("pending", random.choice(_PAINTING))

    def _hang(self, what: str, ticket: int, ours) -> None:
        """Дождаться танца или картины и показать — если за это время рамку не попросили о другом и сами на ней ничего
        не выбрали. Свой поток."""
        try:
            said = self._danced(what, ticket, ours)
            if not said and ticket == self._ticket:
                said = self._painted(what, ticket, ours) if self._artist else self._do(Order("draw", what)).say
        except Exception as exc:  # noqa: BLE001 — рамку могли и выключить, пока картину писали
            self._log(f"🖼 картину не повесил: {type(exc).__name__}: {exc}")
            said = random.choice(_UNSEEN)
        if ticket == self._ticket:
            self._log(f"🖼 картина: {quoted(said)}")
            self.tell(said)

    def _painted(self, what: str, ticket: int, ours) -> str:
        painting = self._artist.paint(what)
        if ticket != self._ticket:
            return ""
        return self._hung(painting, ours) if painting else random.choice(_FAILED)

    def _danced(self, what: str, ticket: int, ours) -> str:
        """Просят о движении — поставить его и станцевать; что сказать человеку. Не о движении или не вышло — пусто:
        пусть пишут картину. Первый вариант виден, пока его смотрят со стороны и правят."""
        sheet = self._movement(what)
        order = scene.ordered(sheet)
        if not order:
            return ""
        played, troubles = [], []

        def show(staged: Staged) -> None:
            if staged.act in played or troubles:  # поправлять было нечего, или не пустили уже с наброском
                return
            trouble = self._perform(staged.act, sheet, ticket, None if played else ours)
            played.append(staged.act)
            troubles.extend([trouble] if trouble else [])

        staged = self._choreographer.known(order, _LAMP) or self._choreographer.stage(order, what, _LAMP, draft=show)
        if not staged:  # не вышло или не показать даже наброска
            return ""
        try:
            show(staged)
        except _NoCinema as exc:
            self._log(f"🖼 танца не будет: {exc}")
            return ""
        done = random.choice(_DONE["draw"]).format(lux.titled(str(sheet.get("name") or what)))
        return troubles[0] if troubles else done

    def _movement(self, what: str) -> dict:
        """Лист режиссёра, если есть кому ставить движение. Модель молчит — тогда это картина."""
        if not self._director or not self._choreographer:
            return {}
        try:
            return scene.read(self._director(scene.order_for(what)))
        except Exception as exc:  # noqa: BLE001 — у провайдера модели их десяток: сеть, ключ, лимит
            self._log(f"🖼 движения не понял: {type(exc).__name__}: {exc}")
            return {}

    def _perform(self, act: dict, sheet: dict, ticket: int, ours) -> str:
        """Начать танец. Пусто — идёт, иначе — почему нет. ``ours`` — что должно быть на рамке до него; без этого он
        сменяет набросок, и тот уходит, только когда пошли новые кадры."""
        with self._lock:
            device, seen = self._reach()
            if not device:
                return random.choice(_LOST)
            free = seen["guest"].get("revision") == ours if ours is not None else (
                self._show is not None and self._show.poll() is None)
            if not free:
                return "На рамке уже выбрали другое. Танцевать не буду."
            order = {"act": act, "host": self.host, "seconds": DANCE_S,
                     **{key: str(sheet.get(key) or "") for key in ("place", "weather")}}
        show = self._run(["nice", "-n", "10", sys.executable, "-X", "utf8", station_wall.__file__],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        show.stdin.write(json.dumps(order).encode())
        show.stdin.close()
        if not show.stdout.readline():  # программа упала; почему, она написала в журнал
            return random.choice(_FAILED)
        with self._lock:
            if ticket != self._ticket:
                show.terminate()
                return random.choice(_FAILED)
            before, self._show = self._show, show
        if before:
            before.kill()  # без прощания: лицо между двумя танцами не мелькнёт
        elif not self._streams(device):
            self._curtain()
            raise _NoCinema("рамка не берёт кадры из сети")
        return ""

    def _streams(self, device: Lamp) -> bool:
        """Рамка подтвердила, что показывает кадры из сети."""
        for delay in POLL_S:
            self._pause(delay)
            with contextlib.suppress(LampError):
                if device.status().get("streaming"):
                    return True
        return False

    def _curtain(self) -> None:
        """Рамку попросили о другом: танец окончен, и лицо возвращается сразу."""
        with self._lock:
            show, self._show = self._show, None
        if show and show.poll() is None:
            show.terminate()

    def _hung(self, painting: Painting, ours) -> str:
        with self._lock:
            device, seen = self._reach()
            if not device:
                return random.choice(_LOST)
            if seen["guest"].get("revision") != ours:
                return "На рамке уже выбрали другое. Картину не вешаю."
            return self._present(device, "draw", lambda: device.hang(painting.rgb, SHOW_S), painting.name).say

    def _pose(self, order: Order) -> Answer:
        """Наряд, облик, выражение и жест рамка принимает сразу, но лицу, может быть, ещё выйти из темноты."""
        with self._lock:
            device, seen = self._reach()
            if not device:
                return Answer("offline", random.choice(_LOST))
            deed = station_face_ask.deed(order, seen["guest"].get("wear") or [])
            if not deed:
                return Answer("invalid", random.choice(_CANNOT))
            device.face(show=True, **deed.request)
            self._posed_until = time.monotonic() + deed.request.get("for", 0)
            for delay in POLL_S:
                self._pause(delay)
                guest = device.status()["guest"]
                if guest.get("here") is True and all(guest.get(name) == value for name, value in deed.seen.items()):
                    return Answer("done", deed.say)
        return Answer("unconfirmed", random.choice(_UNSEEN))

    def _do(self, order: Order) -> Answer:
        kind, what = order.do, order.what.strip()
        title = ""
        if kind == "text":
            if not what or len(what) > TEXT_MAX or not all(map(_printable, what)):
                return Answer("invalid", "Не вывел надпись: нужно до 120 знаков, которые есть в шрифте рамки.")
            request = {"text": what, "seconds": SHOW_S}
        elif kind == "draw":
            figure = lux.figure_called(self._figures, what) if what and self._figures.is_file() else None
            if not figure:
                return Answer("not_found", random.choice(_NO_HERO))
            title = figure.names[0]
            try:
                request = {"picture": picture(figure), "seconds": SHOW_S}
            except (ValueError, KeyError, IndexError) as exc:
                self._log(f"🖼 фигурку «{title}» на рамку не переложить: {exc}")
                return Answer("invalid", random.choice(_NO_HERO))
        elif kind == "face" and not what:
            request = {"face": True}
        else:
            return Answer("invalid", "Могу написать слова, показать фигурку или вернуть лицо на рамку.")
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > BODY_MAX:
            return Answer("invalid", "Запрос не помещается в рамку.")
        with self._lock:
            device, _ = self._reach()
            if not device:
                return Answer("offline", random.choice(_LOST))
            return self._present(device, kind, lambda: device._call("POST", "/api/display", body, JSON),  # noqa: SLF001
                                 title)

    def _present(self, device: Lamp, kind: str, send: Callable[[], dict], title: str) -> Answer:
        """Послать и дождаться, пока рамка подтвердит, что это на экране."""
        revision = send().get("revision")
        if type(revision) is not int or not 0 < revision <= 0xFFFFFFFF:
            return Answer("unconfirmed", random.choice(_UNSEEN))
        expected = {"draw": "picture", "text": "text", "face": "face"}[kind]
        for delay in POLL_S:
            self._pause(delay)
            try:
                seen = device._call("GET", "/api/display")  # noqa: SLF001
            except LampError:
                continue
            current, shown = seen.get("revision"), seen.get("presented")
            if type(current) is not int:
                continue
            if current != revision:
                return Answer("replaced", "На рамке уже выбрали другое. Оставляю его.")
            if (type(shown) is int and shown == revision and seen.get("onScreen") is True
                    and seen.get("showing") == expected):
                return Answer("done", random.choice(_DONE[kind]).format(title))
        return Answer("unconfirmed", random.choice(_UNSEEN))


_TEXT = (
    "Only for an explicit request about the wall frame Igortret — your own face lives in it — not about the lamp or "
    "TV. Show text, a picture of anything at all — an artist paints it in half a minute — or the face again; dress the "
    "face, change who it is or its expression, make it move. Let the code report the outcome.")
_WHAT = ("text: the exact words. draw: what to paint, in Russian and in the person's own words, a whole scene is fine. "
         "face: omit. wear: everything that stays on, "
         "omit to take all off. ") + " ".join(f"{do}: {', '.join(of)}." for do, of in station_face_ask.DEEDS.items())


def tool_row() -> tuple:
    return FRAME_TOOL, _TEXT, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": [*_DEEDS, *station_face_ask.DEEDS]},
        "what": {"type": "string", "description": _WHAT},
    }}, "action.local", "say"


def install_tool(stand, frame: Frame) -> None:
    """Обработчик тула: что вышло, говорит сама колонка (``say``), а модель видит ``status``."""

    def display(args: dict) -> tuple:
        do = str(args.get("do") or "")
        if do not in (*_DEEDS, *station_face_ask.DEEDS):
            return False, {"status": "rejected", "detail": f"рамка не умеет «{do}»"}
        result = frame.answer(Order(do, str(args.get("what") or "")))
        return result.status == "done", {"status": result.status, "say": result.say, "detail": result.say}

    setattr(stand.tools, f"_t_{FRAME_TOOL}", display)
