"""Страница колонки (``assets/page/index.html``): что происходит сейчас и пульт ко всему, что она умеет.

Раз в пару секунд страница спрашивает ``GET /state``, нажатое шлёт в ``POST /do``, написанную фразу — в
``POST /say``: та идёт тем же путём, что и сказанная вслух, только ответ на неё — текстом. Решают всё те же разборы и
устройства, которые слушаются голоса; здесь — перевод с кнопок на их язык."""
from __future__ import annotations

import asyncio
import base64
import re
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_light
import station_lux
import station_media_ask
import station_nap
import station_routine
import station_tv
import station_vacuum_ask

#: Столько страница ждёт ответа на письмо и столько знаков в нём самое большее.
LETTER_S, LETTER_CHARS = 90.0, 500
#: Как часто спрашивать у устройств, что с ними, пока страница открыта.
GLANCE_S = 5.0
#: Что странице можно попросить у проигрывателя, лампы, пылесоса и телевизора.
PLAYER = ("pause", "resume", "next", "previous", "back", "ahead", "again", "sleep")
LAMP = ("on", "off", "brightness", "effect", "draw", "follow", "dance")
VACUUM = {"start": "start", "pause": "stop", "home": "home"}
TV = ("pause", "play", "next", "previous", "on", "off", "volume", "show", "channel")
#: «Сказка Золушка» в поле «Включить» — то же, что «включи сказку Золушка» вслух.
_THINGS = {"сказка": "сказку", "книга": "книгу", "аудиокнига": "аудиокнигу", "передача": "передачу",
           "станция": "станцию", "музыка": "музыку"}


class Letter(NamedTuple):
    """Фраза со страницы. ``aloud`` — ответить и вслух, ``answer`` — куда положить ответ, ``who`` — кто её написал, если
    не со страницы, а из чата (:mod:`station_telegram`). ``again`` — не писали, а сказали, когда не было связи
    (:mod:`station_pending`)."""

    text: str
    aloud: bool
    answer: asyncio.Future
    who: str = ""
    again: bool = False


class Letters:
    """Фразы, написанные на странице: по одной, между сказанными вслух."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue = asyncio.Queue()

    async def ask(self, text: str, aloud: bool, who: str = "", again: bool = False) -> str:
        """Отдать фразу разговору и дождаться, что на неё ответят."""
        letter = Letter(text, aloud, asyncio.get_running_loop().create_future(), who, again)
        self._queue.put_nowait(letter)
        return await asyncio.wait_for(letter.answer, LETTER_S)

    async def before(self, voice: asyncio.Future) -> Optional[Letter]:
        """Письмо, если оно пришло раньше, чем кто-то договорил вслух; иначе ``None``."""
        waiting = asyncio.ensure_future(self._queue.get())
        try:
            await asyncio.wait({voice, waiting}, return_when=asyncio.FIRST_COMPLETED)
            return waiting.result() if waiting.done() else None
        finally:
            waiting.cancel()


class Page:
    """Что страница видит и что может. ``volume(проценты)`` и ``mute(выключить)`` — громкость и микрофон колонки,
    ``wifi()`` — имя её сети."""

    def __init__(self, live, letters: Letters, state: dict, *, percent: Callable[[], int],
                 volume: Callable[[int], None], mute: Callable[[bool], bool], wifi: Callable[[], str], version: str,
                 path: Path) -> None:
        self._live, self._letters, self._state, self._percent = live, letters, state, percent
        self._volume, self._mute, self._wifi, self._version, self._path = volume, mute, wifi, version, path
        self._note = [0, ""]
        #: Что выяснилось позже ответа — тому, кто просил из чата: имя, строка и о лампе ли она.
        self.chat: Callable[[str, str, bool], None] = lambda who, line, lamp: None
        self._swept, self._swept_at, self._net, self._net_at = "", -GLANCE_S, "", -60.0

    def html(self, name: str = "index") -> str:
        return self._path.with_name(f"{name}.html").read_text(encoding="utf-8")

    def note(self, line: str) -> None:
        """Сказать тому, кто на странице, что выяснилось позже ответа: «Готово: кот на крыше»."""
        self._note = [self._note[0] + 1, line]

    # ---------------------------------------------------------------- что видно

    def state(self) -> dict:
        """Всё, что показывает страница. Спрашивает устройства — звать не из цикла событий."""
        live, now = self._live, time.monotonic()
        if now - self._net_at > 30.0:
            self._net, self._net_at = self._wifi(), now
        return {"version": self._version, "time": time.strftime("%H:%M"), "wifi": self._net, "note": self._note,
                "doing": live.doing, "muted": bool(self._state["mic_muted"]), "nap": station_nap.clock(),
                "volume": self._percent(),
                "player": live.player.about() if live.player else {},
                "lamp": live.light.about() if live.light else None,
                "alarms": live.alarms and {"ringing": bool(live.alarms.ringing), "rows": live.alarms.rows()},
                "routines": live.routines.rows() if live.routines else None,
                "vacuum": self._sweeper(), "mail": live.mail.shown() if live.mail else [],
                "unsent": live.mail.unsent() if live.mail else [],
                "tv": live.tv.glance() if live.tv and live.tv.known() else None,
                "spent": live.spent.line() if live.spent else ""}

    def _sweeper(self) -> Optional[dict]:
        vacuum = self._live.vacuum
        if not vacuum or not vacuum.known():
            return None
        if time.monotonic() - self._swept_at > GLANCE_S:
            self._swept, self._swept_at = vacuum.glance(), time.monotonic()
        return {"name": vacuum.about()["name"] or "Пылесос", "line": self._swept,
                "places": [row.name for row in vacuum.places.rows]}

    def frame(self) -> bytes:
        """Кадр с диодов лампы; погашена или не отвечает — пусто."""
        return self._live.light.frame() if self._live.light else b""

    def shot(self) -> bytes:
        """Он же — для снимка в чат: пока рисуют новое, снимать прежнее незачем."""
        light = self._live.light
        return b"" if not light or (light.about() or {}).get("painting") else light.frame()

    # ---------------------------------------------------------------- что нажали

    async def do(self, wish: dict) -> str:
        """Выполнить нажатое и сказать, что вышло. Непонятное — ``ValueError``."""
        deeds = {"volume": self._to_volume, "mic": self._to_mic, "player": self._to_player, "play": self._to_play,
                 "lamp": self._to_lamp, "alarm": self._to_alarm, "routine": self._to_routine,
                 "vacuum": self._to_vacuum, "tv": self._to_tv, "mail": self._to_mail, "picture": self._to_picture}
        deed = deeds.get(str(wish.get("what")))
        if deed is None:
            raise ValueError("страница просит то, чего колонка не умеет")
        self._live.from_page()
        return await deed(wish)

    async def say(self, text: str, aloud: bool, who: str = "") -> str:
        """Написанная фраза — в разговор. ``who`` — кто пишет из чата."""
        text = " ".join(text.split())[:LETTER_CHARS]
        if not text:
            raise ValueError("фраза пустая")
        return await self._letters.ask(text, aloud, who)

    async def _to_volume(self, wish: dict) -> str:
        self._volume(max(0, min(100, int(wish["percent"]))))
        return ""

    async def _to_mic(self, wish: dict) -> str:
        hears = self._mute(not wish["on"])
        if wish["on"]:
            return "Снова слушаю." if hears else ("Микрофон выключен кнопкой на самой колонке, и включить его можно только "
                                                  "ею: отсюда питания ему не дать.")
        return "Микрофон выключен: меня не позвать, пока не включишь."

    async def _to_player(self, wish: dict) -> str:
        do = str(wish.get("do"))
        if not self._live.player or do not in PLAYER:
            raise ValueError("такой кнопки у проигрывателя нет")
        order = station_media_ask.Order(do, seconds=int(wish.get("seconds") or 0))
        return await asyncio.to_thread(self._live.player.do, order)

    async def _to_play(self, wish: dict) -> str:
        """«Радио джаз», «сказка Золушка». Код не понял — решит модель, как и вслух."""
        text = " ".join(str(wish.get("text", "")).split())[:LETTER_CHARS]
        first, _, rest = text.partition(" ")
        text = f"включи {_THINGS.get(first.lower(), first)} {rest}".strip()
        order = self._live.player.asked(text) if self._live.player else None
        return await asyncio.to_thread(self._live.player.do, order) if order else await self.say(text, False)

    async def _to_lamp(self, wish: dict) -> str:
        do = str(wish.get("do"))
        if not self._live.light or do not in LAMP:
            raise ValueError("такой кнопки у лампы нет")
        order = station_light.Order(do, str(wish.get("text", ""))[:LETTER_CHARS])
        return await asyncio.to_thread(self._live.light.do, order)

    async def _to_picture(self, wish: dict) -> str:
        """Картинка с телефона: в точки её перевела страница (``picture.html``), здесь — программа для лампы."""
        if not self._live.light:
            raise ValueError("лампы в доме нет")
        name = station_lux.titled(str(wish.get("name") or ""))
        source = station_lux.photo(name, int(wish["wide"]), [base64.b64decode(shot) for shot in wish["frames"]],
                                   float(wish.get("seconds") or 0))
        return await asyncio.to_thread(self._live.light.hang, name, source)

    async def _to_alarm(self, wish: dict) -> str:
        alarms = self._live.alarms
        if not alarms:
            raise ValueError("будильников у колонки нет")
        if wish.get("drop"):
            return alarms.drop(str(wish["drop"]))
        return alarms.typed(str(wish.get("say", ""))[:LETTER_CHARS])

    async def _to_routine(self, wish: dict) -> str:
        """Сценарий забыть, а исполнить и назначить — теми же словами, что и вслух."""
        if not self._live.routines:
            raise ValueError("сценариев у колонки нет")
        if wish.get("forget"):
            return self._live.routines.do(station_routine.Order("forget", str(wish["forget"])))
        return await self.say(str(wish.get("say", "")), False)

    async def _to_vacuum(self, wish: dict) -> str:
        """Нажали «Убрать» — значит, уборки и хотят: переспрашивать, как вслух, незачем."""
        vacuum, do = self._live.vacuum, VACUUM.get(str(wish.get("do")))
        if not vacuum or not do:
            raise ValueError("такой кнопки у пылесоса нет")
        place = str(wish.get("place") or "") if do == "start" else ""
        said = await asyncio.to_thread(vacuum.now, station_vacuum_ask.Order(do, place))
        self._swept_at = -GLANCE_S
        return said

    async def _to_mail(self, wish: dict) -> str:
        """Письмо бригады прочли с экрана, а с ``text`` — и ответили. ``drop`` — своё письмо разработчикам убрать."""
        if not self._live.mail:
            raise ValueError("писем у колонки нет")
        if wish.get("drop"):
            self._live.mail.drop(int(wish["drop"]))
            return ""
        return self._live.mail.seen(int(wish["letter"]), " ".join(str(wish.get("text", "")).split())[:LETTER_CHARS])

    async def _to_tv(self, wish: dict) -> str:
        """Телевизор сейчас зазвучит — своё радио на паузу, как и по просьбе вслух."""
        tv, do, player = self._live.tv, str(wish.get("do")), self._live.player
        if not tv or do not in TV:
            raise ValueError("такой кнопки у телевизора нет")
        if do in station_tv.LOUD and player and player.playing:
            await asyncio.to_thread(player.do, station_media_ask.Order("pause"))
        said = await asyncio.to_thread(tv.do, station_tv.Order(do, str(wish.get("text", ""))[:LETTER_CHARS]))
        await asyncio.to_thread(tv.settle)
        return said


def addressed(text: str, wake_words) -> str:
    """Письмо — колонке, даже если её не назвали."""
    return text if any(word in text.lower() for word in wake_words) else f"Игорёк, {text}"


def told(lines: list) -> str:
    """Ответ для страницы: по строке на реплику, одинаковые подряд — один раз."""
    whole = [line.strip() for line in lines if line.strip()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(
        line for before, line in zip([None, *whole], whole) if line != before))
