"""Лампа дома: просьба словами или от модели → что сделать с лампой → что ответить человеку (ADR-0148).

Слова разбирает :mod:`station_lamp_ask`, картинками ведает :mod:`station_lux`, сетью — :mod:`station_lamp`."""

from __future__ import annotations

import json
import math
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterator, Optional

import station_deepseek
import station_lux as lux
import station_scene as scene
from station_lamp import BRIGHTNESS_MAX, DARK, SLEEP_MAX_MIN, Lamp, LampError, find_lamp, is_lamp, lan_transport
from station_lamp_ask import Order, amends, asked
from station_offline import PHRASES
from station_when import MINUTE, span_words
from station_words import alike, plural, quoted, words_of

#: Ступени «ярче» и «темнее»: на глаз соседние отличаются одинаково.
STEPS = (1, 2, 4, 8, 16, 32, 48, 64, BRIGHTNESS_MAX)
#: Столько секунд после разговора о лампе «выключи» и «другой» — о ней.
NEAR_S = 120.0
#: Лампа в той же комнате отвечает за десятые доли секунды. Дольше — она выключена или сменила адрес.
KNOWN_S = 1.5
#: Столько ждёт тул модели: он держит всю колонку, а искать лампу по сети — секунды.
PATIENCE_S = 1.2
#: Через столько после запуска картинки смотрим, что получилось на диодах.
LOOK_S = 0.4
#: О новой картинке ответ лампы о себе узнаёт за секунду. Столько верим книге, а не ему.
SETTLE_S = 2.0
#: Сколько раз модель берётся за один рисунок.
TRIES = 3
#: Столько секунд картинку ещё можно поправить: «добавь луну», «пусть прыгает выше».
FRESH_S = 600.0
#: «Сделай её красной» — о картинке, если последним делом показали её, и о самой лампе, если её включили.
_PICTURES, _ITSELF = ("draw", "effect", "next"), ("on", "off")

#: Как ещё называют эффекты, которые лежат в самой лампе.
_ALSO = {"noise-fire": ("камин", "костёр", "пламя"), "fire-particles": ("искры", "светлячки"), "rain": ("ливень",),
         "starfield": ("звёзды", "космос", "звёздное небо"), "aurora": ("сияние",), "snake": ("змея",),
         "nyan-cat": ("нянкэт", "нян кэт"), "dna": ("спираль", "днк")}
#: Рисунок готов: что на нём. «Смотри» и «вот» здесь нельзя: в них своё ухо слышит «стоп», и колонка замолкает на
#: полуслове (замер 26.12: 0,31–0,55, у этих — не больше 0,17).
_DONE = "Готово: {}.", "Нарисовано: {}.", "Получилось: {}."
#: Рассвет к будильнику: картинка из комплекта и её ход — сама по себе она светает и темнеет по кругу.
_SUNRISE, _PACE = "Рассвет", "(0.5 - 0.5 * cos(t * 2 * pi / 120))"
#: Прежняя картинка гаснет плавно, и рано прибавить свет — вспыхнет она. После будильника лампа горит ещё час.
_FADE_S, _MORNING_MIN = 2.0, 60
#: Список, который колонка заводит в лампе, если своего у неё нет, и сколько секунд горит каждый эффект.
_CYCLE, _CYCLE_MOST, _CYCLE_S = "igor-cycle", 15, 60


def _named(name: str, **how: str) -> dict:
    """Картинка с именем. ``how`` — чем её зажечь: ``preset`` или ``playlist`` из лампы либо ``source``."""
    return {"name": name, "line": f"На лампе — {name}.", **how}


def _drawn(picture: lux.Picture) -> tuple:
    """Имена и картинка, которая лежит у колонки."""
    return (picture.name, *picture.names), _named(picture.name, source=picture.source)


_WARM = {"line": "Лампа горит тёплым белым.", "source": lux.fill((255, 150, 60))}


def _painted(asked: str, source: str, sheet: dict) -> dict:
    """Рисунок модели под именем, которое она ему дала; ``asked`` — чем просили, ``sheet`` — её лист: по нему рисунок
    потом поправят."""
    title = lux.title_in(source)
    return {**_named(title or lux.titled(asked), source=source), "asked": asked, "sheet": sheet,
            **({} if title else {"line": f"На лампе то, что попросили нарисовать: {asked}."})}


def _wished(what: str, before: Optional[dict]) -> str:
    """Чем просили картинку. Поправка этого не меняет: запомненный жираф найдётся по «жирафа», а не по «добавь луну»."""
    return before.get("asked", before["name"]) if before and amends(what) else what


def _on_air(seen: dict) -> Optional[dict]:
    """Что горит, по словам самой лампы. О картинке, которую ей прислали, она не помнит — ``None``."""
    preset = seen.get("activePresetId")
    name = seen.get("activePresetName") or preset
    if seen.get("activePlaylistId"):
        return {"playlist": seen["activePlaylistId"], "name": name,
                "line": "Картинки на лампе сменяют друг друга" + (f", сейчас — {name}." if name else ".")}
    return _named(name, preset=preset) if preset else None


class Light:
    """Одна лампа. Её адрес и последняя картинка — в ``lamp.json``, картинки, которые человек попросил запомнить, —
    в ``lamp_pictures``: ни перезапуск колонки, ни её обновление их не теряют.

    С лампой говорит один поток за раз (``_lock``); картинку модель рисует без него, а показывает, только если за это
    время не попросили другую (``_ticket``)."""

    def __init__(self, base: Path, log: Callable[[str], None], own_ip: Callable[[], str],
                 model: Optional[Callable[[str], str]] = None, painter: Optional[Callable[[str], str]] = None, *,
                 transport=lan_transport, find=find_lamp, clock=time.monotonic, pause=time.sleep) -> None:
        self.log = log
        #: Сказать человеку то, что выяснилось уже после ответа. Динамик подставляет свою очередь.
        self.tell: Callable[[str], object] = log
        #: Режиссёр придумывает сценку, художник пишет программу для того, чего в сценках нет.
        self._director, self._painter = model, painter
        self._own_ip, self._transport, self._find = own_ip, transport, find
        self._clock, self._pause = clock, pause
        self._path, self._shelf, folder = base / "lamp.json", base / "lamp_pictures", base / "assets" / "lamp"
        self._figures, self._pictures = folder / "figures.txt", lux.load_pictures(folder)
        self._kept = lux.load_pictures(self._shelf)
        self._book = self._read()
        self._lock, self._ticket, self._until, self._settled = threading.RLock(), 0, 0.0, 0.0
        self._since, self._pictured = -FRESH_S, False
        self._hand = ThreadPoolExecutor(1)

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str) -> Optional[Order]:
        """Фраза человека → просьба к лампе или ``None``: решит модель. Лампу не назвали («включи огонь») — слушаемся,
        только когда она в доме есть и такая картинка готова."""
        near = self._clock() < self._until
        order = asked(text, near)
        if near and self._before() and self._amended(order, text):
            order = Order("draw", text)
        if order and order.guess and not (self._book.get("url") and (order.do != "effect" or self._ready(order.what))):
            order = None
        self._talked(order)
        return order

    def _amended(self, order: Optional[Order], text: str) -> bool:
        """Поправка к картинке. Просто «синий» — тоже: одним цветом лампа горит, если назвали или включили её саму."""
        return amends(text) if order is None else order.do == "color" and self._pictured and asked(text) is None

    def _talked(self, order: Optional[Order]) -> None:
        self._until = self._clock() + NEAR_S if order else 0.0
        if order and order.do in _PICTURES + _ITSELF:
            self._pictured = order.do in _PICTURES

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло. Ждёт лампу — звать не из цикла событий."""
        try:
            with self._lock:
                lamp, seen = self._reach()
                self._after_dawn(lamp, order.do)
                said = getattr(self, f"_{order.do}")(lamp, seen, order.what.strip())
        except Exception as exc:  # noqa: BLE001 — человек ждёт ответа, чем бы лампа ни удивила
            self.log(f"💡 {order.do}: {type(exc).__name__}: {exc}")
            lost = isinstance(exc, LampError) and exc.kind == "offline"
            return self._phrase("lamp_lost") if lost else "Лампа не послушалась. Попробуй ещё раз."
        self.log(f"💡 {order.do}: {quoted(said)}")
        return said

    def answer(self, order: Order) -> str:
        """То же для тула модели: лампа задумалась — итог колонка скажет, когда он будет."""
        self._talked(order)
        job = self._hand.submit(self.do, order)
        try:
            return job.result(PATIENCE_S)
        except TimeoutError:
            job.add_done_callback(lambda done: self.tell(done.result()))
            return "Ищу лампу, сейчас скажу."

    def known(self) -> bool:
        """Лампа в этом доме уже отзывалась."""
        return bool(self._book.get("url"))

    def names(self) -> list:
        """Имена всех готовых картинок: тех, что просили запомнить, из лампы и из комплекта колонки."""
        return [names[0] for names, _ in self._all()]

    # ---------------------------------------------------------------- книга и связь

    def _read(self) -> dict:
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return book if isinstance(book, dict) else {}

    def _keep(self, **news) -> None:
        self._book.update(news)
        spare = self._path.with_suffix(".tmp")
        try:
            spare.write_text(json.dumps(self._book, ensure_ascii=False), encoding="utf-8")
            spare.replace(self._path)
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self.log(f"💡 lamp.json не записан: {exc}")

    def _reach(self) -> tuple:
        """Лампа и её состояние. Адрес ей раздаёт роутер: по прежнему не ответила — ищем заново."""
        known = self._book.get("url")
        if known:
            try:
                seen = Lamp(known, self._transport, KNOWN_S).status()
                if is_lamp(seen):
                    return Lamp(known, self._transport), self._corrected(seen)
            except LampError as exc:
                self.log(f"💡 по прежнему адресу лампы нет: {exc}")
        found = self._find(self._own_ip())
        if not found:
            raise LampError("offline", "в домашней сети её нет")
        lamp = Lamp(found, self._transport)
        seen = lamp.status()
        self.log(f"💡 лампа нашлась: {found}, прошивка {seen.get('version')}")
        self._keep(url=found)
        self._learn(lamp)
        self._same_time(lamp)
        return lamp, seen

    def _same_time(self, lamp: Lamp) -> None:
        """Часы на лампе идут по её поясу. Хозяин его не выбрал — пусть будет как у колонки."""
        try:
            lamp.adopt_timezone(os.environ.get("TZ", ""))
        except LampError as exc:
            self.log(f"💡 пояс колонки лампа не взяла: {exc}")

    def _corrected(self, seen: dict) -> dict:
        """Состояние лампы, в котором уже есть то, что колонка зажгла только что."""
        if self._clock() >= self._settled:
            return seen
        shown = {} if self._book["dark"] else self._book["shown"]
        return {**seen, "activePresetId": shown.get("preset"), "activePresetName": shown.get("name"),
                "activePlaylistId": shown.get("playlist")}

    def _learn(self, lamp: Lamp) -> bool:
        """Перечитать, какие эффекты лежат в лампе. ``True`` — есть новое."""
        effects = lamp.presets()
        if effects == self._book.get("effects"):
            return False
        self._keep(effects=effects)
        return True

    def _phrase(self, key: str) -> str:
        return random.choice(PHRASES[key])

    # ---------------------------------------------------------------- картинки

    def _all(self) -> Iterator[tuple]:
        """Все готовые: имена и сама картинка. Та, что просили запомнить, — раньше заводской с тем же именем."""
        yield from map(_drawn, self._kept)
        for preset, name in self._book.get("effects") or ():
            yield (name, *_ALSO.get(preset, ())), _named(name, preset=preset)
        yield from map(_drawn, self._pictures)

    def _ready(self, what: str, lamp: Optional[Lamp] = None, kept: bool = False) -> Optional[dict]:
        """Готовая картинка по имени в любой форме. С ``lamp`` речь точно о лампе: ищем и среди того, что в ней
        появилось, и по началу имён, которые просили запомнить: «жирафа» — это «Жираф ест листья». ``kept`` — только
        среди них."""
        def found(pictures: list, whole: bool) -> Optional[dict]:
            return next((picture for words in lux.called(what) for names, picture in pictures
                         if any(alike(name if whole else name[:len(words)], words) for name in map(words_of, names))),
                        None)

        ready = found(list(map(_drawn, self._kept) if kept else self._all()), whole=True)
        if ready or not lamp:
            return ready
        if kept:
            return found(list(map(_drawn, self._kept)), whole=False)
        return self._learn(lamp) and self._ready(what) or found(list(map(_drawn, self._kept)), whole=False)

    def _light(self, lamp: Lamp, picture: dict, looks: int = 1) -> tuple:
        """Зажечь. Отдаёт картинку, какой она осталась гореть, и её нагрузку (``None`` — прошивка не показывает)."""
        if "preset" in picture:
            lamp.activate(picture["preset"])
            return picture, None
        if "playlist" in picture:
            lamp.start_playlist(picture["playlist"])
            return picture, None
        source, frames = lux.equipped(picture["source"], self._figures), []
        lamp.run(source)
        for _ in range(looks):
            self._pause(LOOK_S)
            frames.append(lamp.frame())
        load = max((lux.load(frame) for frame in frames if frame), default=None)
        if load and load > lux.LOAD_MAX:
            source = lux.limited(source, lux.LOAD_MAX / load)
            lamp.run(source)
        return {**picture, "source": source}, load

    def _show(self, lamp: Lamp, picture: dict, looks: int = 1) -> str:
        """Зажечь и запомнить: после «выключи» «включи» вернёт то же."""
        self._ticket += 1
        shown, _ = self._light(lamp, picture, looks)
        self._remember(shown, dark=False)
        self._since = self._clock()
        self._keep(dawned=False)
        return picture["line"]

    def _remember(self, shown: Optional[dict], dark: bool) -> None:
        self._settled = self._clock() + SETTLE_S
        self._keep(shown=shown, dark=dark)

    def _burning(self, seen: dict) -> Optional[dict]:
        """Что горит. Присланной картинки лампа не назовёт, но её помнит колонка; ``None`` — не узнать."""
        shown = self._book.get("shown") or {}
        return _on_air(seen) or (shown if "source" in shown and not self._book.get("dark") else None)

    def _dark(self, lamp: Lamp, seen: dict) -> bool:
        """Погашена ли. Прошивка без выключателя об этом не скажет: погашенная она горит картинкой, в которой пусто."""
        if "power" in seen:
            return not seen["power"]["on"]
        return not _on_air(seen) and self._book.get("dark", True) and not any(lamp.frame())

    # ---------------------------------------------------------------- что умеет: лампа, её состояние, слова → ответ

    def _on(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if not self._dark(lamp, seen):
            return "Лампа уже горит."
        if "power" in seen and not self._book.get("dawned") and lamp.switch(True):  # картинку лампа помнит сама
            self._keep(dark=False)
            return self._phrase("lamp_on")
        try:
            self._show(lamp, self._book.get("shown") or _WARM)
        except LampError as exc:
            if exc.kind == "offline":
                raise
            self._show(lamp, _WARM)  # прежний эффект из лампы удалили
        return self._phrase("lamp_on")

    def _off(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return "Лампа и так не горит."
        self._ticket += 1
        lamp.turn_off()
        self._remember(self._burning(seen) or self._book.get("shown"), dark=True)
        return self._phrase("lamp_off")

    def _sleep(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """Погаснуть через ``what`` минут; «0» — передумали."""
        minutes = int(what) if what.isdigit() else -1
        if not 0 <= minutes <= SLEEP_MAX_MIN:
            return "Могу погасить лампу через сколько-то минут, но не позже чем через двенадцать часов."
        if not lamp.sleep_in(minutes):
            return "Таймера у лампы пока нет, ей нужна новая прошивка."
        if not minutes:
            return "Хорошо, сама лампа не погаснет."
        self._keep(dark=False)
        return f"Лампа погаснет через {span_words(MINUTE * minutes)}."

    def _brighter(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return self._on(lamp, seen, "")
        level = next((step for step in STEPS if step > lamp.brightness()), None)
        if level is None:
            return "Ярче некуда."
        lamp.set_brightness(level)
        return self._phrase("lamp_brighter")

    def _dimmer(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return "Лампа и так не горит."
        level = next((step for step in reversed(STEPS) if step < lamp.brightness()), None)
        if level is None:
            return "Темнее некуда, могу только выключить."
        lamp.set_brightness(level)
        return self._phrase("lamp_dimmer")

    def _brightness(self, lamp: Lamp, seen: dict, what: str) -> str:
        """«50», «+20», «-20»; пусто — сколько сейчас. Проценты — от самого яркого, что лампа умеет."""
        percent = round(100 * lamp.brightness() / BRIGHTNESS_MAX)
        value = re.search(r"([+-]?)\s*(\d+)", what)
        if not value:
            return f"Яркость лампы {percent} из ста."
        change = {"+": percent, "-": percent}.get(value[1], 0)
        percent = min(100, max(0, change + int(f"{value[1]}{value[2]}")))
        if not percent:
            return self._off(lamp, seen, "")
        lamp.set_brightness(max(1, round(BRIGHTNESS_MAX * percent / 100)))
        if self._dark(lamp, seen):
            self._on(lamp, seen, "")
        return f"Яркость лампы {percent} из ста."

    def _color(self, lamp: Lamp, seen: dict, what: str) -> str:
        """Один цвет во всю лампу. «Красный с синим» — уже рисунок."""
        found = lux.colour(what)
        if not found:
            return self._draw(lamp, seen, what)
        rgb, how = found
        return self._show(lamp, {"line": f"Лампа горит {how}.", "source": lux.fill(rgb)}, looks=0)

    def _text(self, lamp: Lamp, _seen: dict, what: str) -> str:
        source = lux.ticker(what)
        if not source:
            return "Такими буквами лампа писать не умеет."
        end = "" if what[-1] in ".!?" else "."
        return self._show(lamp, {"line": f"На лампе надпись: {what}{end}", "source": source}, looks=0)

    def _next(self, lamp: Lamp, seen: dict, _what: str) -> str:
        """Следующая из готовых, по кругу."""
        self._learn(lamp)
        now, names = (self._burning(seen) or {}).get("name"), self.names()
        place = names.index(now) + 1 if now in names else 0
        return self._show(lamp, [picture for _, picture in self._all()][place % len(names)])

    def _effect(self, lamp: Lamp, seen: dict, what: str) -> str:
        """«Включи огонь»: готовая картинка, а нет такой — нарисовать."""
        ready = what and self._ready(what, lamp)
        return self._show(lamp, ready) if ready else self._draw(lamp, seen, what)

    def _draw(self, lamp: Lamp, seen: dict, what: str) -> str:
        """Нарисовать новое — или показать рисунок, который просили запомнить. Пусто — что-нибудь другое."""
        if not what:
            now = (self._burning(seen) or {}).get("name")
            return self._show(lamp, random.choice([picture for names, picture in self._all() if names[0] != now]))
        ready = self._ready(what, lamp, kept=True) if self._director else self._spare(what)
        if ready:
            return self._show(lamp, ready)
        if self._director is None:
            return "Такой картинки у меня нет, а чтобы рисовать новые, нужен ключ DeepSeek."
        self._ticket += 1
        threading.Thread(target=self._paint, args=(lamp, what, self._ticket), daemon=True).start()
        return self._phrase("lamp_draw")

    def _list(self, lamp: Lamp, _seen: dict, _what: str) -> str:
        self._learn(lamp)
        names = self.names()
        some = ", ".join(random.sample(names, min(6, len(names))))
        return f"Есть {some} и другие, всего {len(names)}. А могу нарисовать, что попросишь."

    def _now(self, lamp: Lamp, seen: dict, _what: str) -> str:
        if self._dark(lamp, seen):
            return "Лампа не горит."
        shown = _named(_SUNRISE) if self._book.get("dawned") and not _on_air(seen) else self._burning(seen)
        line = (shown or {"line": "Лампа горит, а что на ней, я не знаю."})["line"]
        left = seen.get("power", {}).get("offInSeconds")
        return f"{line} Погаснет через {span_words(MINUTE * math.ceil(left / MINUTE))}." if left else line

    def _save(self, _lamp: Lamp, seen: dict, what: str) -> str:
        """Запомнить рисунок у себя. Лампе его не отдать: её список эффектов обрывается на третьем десятке."""
        shown = self._book.get("shown") or {}
        name = lux.titled(what or shown.get("name", ""))
        if _on_air(seen) or "source" not in shown or name == shown.get("name") and name in self.names():
            return "Такая картинка у меня уже есть."
        if not name:
            return "Скажи, как её назвать."
        lux.keep_picture(self._shelf, name, shown.get("asked", ""), shown["source"])
        self._kept = lux.load_pictures(self._shelf)
        self._keep(shown={**shown, **_named(name)})
        return f"Запомнил: {name}."

    def _cycle(self, lamp: Lamp, _seen: dict, _what: str) -> str:
        """Картинки по очереди: список, который завёл хозяин лампы, а нет его — из её эффектов."""
        lists = [playlist for playlist, _ in lamp.playlists()]
        if not lists:
            self._learn(lamp)
            effects = [preset for preset, _ in self._book["effects"][:_CYCLE_MOST]]
            lamp.save_playlist(_CYCLE, "По очереди", effects, _CYCLE_S)
        turn = {"line": "Картинки на лампе теперь сменяют друг друга.", "playlist": (lists or [_CYCLE])[0]}
        return self._show(lamp, turn)

    def _climate(self, _lamp: Lamp, seen: dict, _what: str) -> str:
        warmth, damp = seen.get("temperatureC"), seen.get("humidityPercent")
        if warmth is None:
            return "У лампы нет датчика температуры."
        warmth, damp = round(warmth), round(damp or 0)
        said = f"Датчик в лампе показывает {warmth} {plural(warmth, 'градус', 'градуса', 'градусов')}"
        return said + (f", влажность {damp} {plural(damp, 'процент', 'процента', 'процентов')}." if damp else ".")

    def _dawn(self, lamp: Lamp, _seen: dict, what: str) -> str:
        """Рассвет к будильнику: от темноты до утреннего света за ``what`` секунд. Прежняя картинка и яркость вернутся,
        когда лампу о чём-нибудь попросят, а сама она погаснет через час после будильника."""
        self._ticket += 1
        picture = next(picture for picture in self._pictures if picture.name == _SUNRISE)
        lamp.run(picture.source.replace(_PACE, f"clamp(t / {what}, 0, 1)"))
        self._keep(dawned=True, dark=False, before_dawn=self._book.get("before_dawn") or lamp.brightness())
        self._pause(_FADE_S)
        lamp.set_brightness(BRIGHTNESS_MAX)
        lamp.sleep_in(int(what) // 60 + _MORNING_MIN)
        return "Светает."

    def _after_dawn(self, lamp: Lamp, do: str) -> None:
        """Рассвет светит во всю силу и сам погаснет. Попросили лампу о другом — вернуть ей прежнюю яркость и не гасить:
        она нужна и дальше."""
        if self._book.get("before_dawn") and do not in ("dawn", "now", "list", "climate"):
            if do not in ("brighter", "dimmer", "brightness"):
                lamp.set_brightness(self._book["before_dawn"])
                lamp.sleep_in(0)
            self._keep(before_dawn=None)

    # ---------------------------------------------------------------- рисует модель

    def _before(self) -> Optional[dict]:
        """Картинка, которую ещё можно поправить: горит она, показали её недавно, и есть кому рисовать."""
        shown = self._book.get("shown") or {}
        fresh = self._clock() - self._since < FRESH_S and not self._book.get("dark")
        return shown if fresh and self._director and shown.get("name") else None

    def _paint(self, lamp: Lamp, what: str, ticket: int) -> None:
        """Нарисовать новое и рассказать, что вышло. Свой поток: модель думает секунды, а лампа тем временем нужна."""
        try:
            try:
                done = self._stage(lamp, what, ticket)
            except LampError:
                raise
            except Exception as exc:  # noqa: BLE001 — у провайдера модели их десяток: сеть, ключ, лимит
                self.log(f"💡 рисовать не вышло: {type(exc).__name__}: {exc}")
                done = False
            line = "" if done else self._instead(lamp, what, ticket)
        except LampError as exc:
            self.log(f"💡 рисунок не показать: {exc}")
            line = self._phrase("lamp_lost")
        if line:
            self.tell(line)

    def _instead(self, lamp: Lamp, what: str, ticket: int) -> str:
        """Рисунок не вышел: показать хотя бы похожее, если такое есть."""
        with self._lock:
            spare = self._spare(what)
            if ticket != self._ticket:
                return ""
            return self._show(lamp, spare) if spare else "Нарисовать это не получилось. Попроси другими словами."

    def _spare(self, what: str) -> Optional[dict]:
        """Что показать без модели: готовая картинка или фигурка с таким именем."""
        figure = None if (ready := self._ready(what)) else lux.figure_called(self._figures, what)
        return _named(figure.names[0].capitalize(), source=lux.figure_show(figure)) if figure else ready

    def _stage(self, lamp: Lamp, what: str, ticket: int) -> bool:
        """Сценка: модель придумывает лист, ставит её код."""
        before = self._before()
        order = question = scene.order_for(what, before)
        for _ in range(TRIES):
            answer = self._director(question)
            try:
                sheet = scene.kept(scene.read(answer), before)
                if sheet.get("lux") and self._painter:
                    return self._program(lamp, what, ticket, sheet, before)
                source = scene.compose(sheet, self._figures)
                trouble = self._try_on(lamp, _painted(_wished(what, before), source, sheet), ticket)
            except scene.SheetError as exc:
                trouble = str(exc)
            if not trouble:
                return True
            self.log(f"💡 переделываю сценку: {trouble}")
            question = f"{order}\n\nТвой прошлый лист:\n{answer}\n\n{trouble} Исправь и верни лист целиком."
        return False

    def _program(self, lamp: Lamp, what: str, ticket: int, sheet: dict, before: Optional[dict]) -> bool:
        """Узор, прибор, игра: программу на языке лампы модель пишет сама."""
        order, wish = lux.order_for(what), _wished(what, before)
        if before and before.get("sheet", {}).get("lux"):
            order += f"\n\nСейчас на лампе твоя программа:\n{before['source']}\nЕсли просят её поправить — поправь её."
        question = order
        for _ in range(TRIES):
            source = lux.code_of(self._painter(question))
            trouble = self._try_on(lamp, _painted(wish, source, sheet), ticket) if source else "В ответе нет программы."
            if not trouble:
                return True
            self.log(f"💡 переделываю рисунок: {trouble}")
            question = f"{order}\n\nТвоя прошлая программа:\n{source}\n\n{trouble} Исправь и верни программу целиком."
        return False

    def _try_on(self, lamp: Lamp, picture: dict, ticket: int) -> str:
        """Показать рисунок. Пусто — готово или попросили уже другое, иначе — что модели исправить."""
        with self._lock:
            if ticket != self._ticket:
                return ""
            try:
                shown, load = self._light(lamp, picture, looks=3)
            except LampError as exc:
                if exc.kind != "rejected":
                    raise
                return lux.complaint(exc.faults)
            if load == 0:
                self._light(lamp, self._lit_before(), looks=0)
                return "Лампа это приняла, но на экране ничего не видно."
            self._remember(shown, dark=False)
            self._since = self._clock()
        # Имя скажет, что модель поняла: просьбу могли расслышать не так
        named = lux.title_in(shown["source"])
        self.tell(random.choice(_DONE).format(named) if named else self._phrase("lamp_drawn"))
        return ""

    def _lit_before(self) -> dict:
        """Чем лампа горела до неудачного рисунка."""
        return {"source": DARK} if self._book.get("dark") else self._book.get("shown") or _WARM


# ------------------------------------------------------------------ тул модели

LAMP_TOOL = "lamp"
#: Что тул умеет и что ему для этого передать в ``what``.
_DEEDS = {
    "on": "", "off": "", "brighter": "", "dimmer": "",
    "sleep": f"in how many minutes the lamp goes out by itself, 1 to {SLEEP_MAX_MIN}; 0 — call that off",
    "brightness": "percent, 1 to 100, or a change, +20 or -20; empty — tell how bright it is",
    "color": "one colour in Russian («тёплый белый», «тёмно-синий») or RRGGBB",
    "draw": "what to show, in Russian, with the details the person gave («дракон над замком ночью»); empty — anything. "
            "A correction of the picture on the lamp goes here too, as it was said («пусть прыгает выше»)",
    "text": f"the words to write, {lux.TEXT_MAX} characters at most",
    "next": "", "cycle": "", "list": "", "now": "", "climate": "",
    "save": "the name to remember the present picture by; empty — what it was asked for with",
}
#: Чего нет в описании тула: как лампе попасть в домашнюю сеть. Имя и пароль её собственной сети — из её README.
LAMP_FACTS = (
    f"- A lamp at this home is yours to control: the `{LAMP_TOOL}` tool; never say you cannot. It has to be on the "
    "same Wi-Fi as you, then you find it yourself. Asked how to connect it, tell these steps briefly: plug the lamp "
    "in; join its own Wi-Fi «MYLAMP» from a phone, password 12345678; open http://192.168.4.1; press the Wi-Fi icon, "
    "choose «Клиент Wi-Fi», enter the home network and its password, press «Сохранить»; then say «Игорёк, включи "
    "лампу».\n")


def tool_row(light: Light) -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "The lamp at this home: a glowing cylinder of 32×16 coloured dots. Call it whenever the person wants something "
        "of the lamp or of the light in the room, however they put it («сделай уютно», «мне темно», «порадуй ребёнка "
        "лампой», «напиши на ней, как меня зовут»), and say nothing yourself: the speaker does it and answers. It acts "
        "at once; the only timer it has is `sleep`, to go out later. `draw` shows a ready picture by its name ("
        + ", ".join(light.names()) + ") and draws anything else anew in a few seconds: any creature, thing, scene "
        "or pattern. `next` — the next ready picture, `cycle` — all of them in turn, `list` — which there are, `now` — "
        "what is on the lamp, `save` — remember the present picture, to show it by its name later, `climate` — "
        "temperature and humidity in the room by its sensor.")
    what = "; ".join(f"`{do}` — {meaning}" for do, meaning in _DEEDS.items() if meaning)
    return LAMP_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": list(_DEEDS)},
        "what": {"type": "string", "description": f"For {what}. Otherwise omit."}}}, "action.local", "say"


def install_tool(stand, light: Light) -> None:
    """Обработчик тула: отвечает человеку сама колонка (``say``), а не модель."""

    def lamp(args: dict) -> tuple:
        do = str(args.get("do") or "")
        if do not in _DEEDS:
            return False, {"status": "rejected", "detail": f"лампа не умеет «{do}»"}
        do = "effect" if do == "draw" else do  # имена готовых картинок модель видит в описании тула
        return True, {"status": "done", "say": light.answer(Order(do, str(args.get("what") or "")))}

    setattr(stand.tools, f"_t_{LAMP_TOOL}", lamp)


def open_light(base: Path, log: Callable[[str], None], own_ip: Callable[[], str]) -> Optional[Light]:
    """Лампа колонки. ``None`` — в установке нет её картинок (выпуск постарше)."""
    folder = base / "assets" / "lamp"
    try:
        play, language = (folder / "director.txt").read_text(encoding="utf-8"), lux.painter(folder)
    except OSError as exc:
        log(f"💡 лампы нет: {exc}")
        return None
    director, painter = (station_deepseek.asker(rules, timeout=60, temperature=0.7, max_tokens=limit)
                         for rules, limit in ((play, 1500), (language, 4000)))
    return Light(base, log, own_ip, director, painter)
