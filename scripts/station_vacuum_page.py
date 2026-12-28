"""Страница «Пылесос»: подключить его один раз, показать ему места на плане дома и забыть, если нужно.

Ключ пылесоса и план дома знает только облако Xiaomi. Проще всего войти в него по ссылке (:mod:`station_xiaomi`):
колонка дождётся входа и заберёт ключ и план сама. У кого ключ уже есть, вписывает его, и колонка находит, чей он, по
домашней сети. Вход живёт в памяти до её перезапуска: на диск он не попадает."""

from __future__ import annotations

import base64
import contextlib
import html
import http.client
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from station_floor import read, room_of
from station_miio import MiioError
from station_places import NAME_MOST, SIDE, SIDES, Place
from station_vacuum import Vacuum
from station_vacuum_ask import Order
from station_xiaomi import Account, Ticket, XiaomiError

_PRESS = "Нажми любую кнопку на колонке и повтори: так видно, что ты рядом с ней."
#: Карту пылесос выкладывает не сразу: столько раз и через столько секунд за ней зайти.
PLAN_TRIES, PLAN_S = 5, 3.0
#: Карта, которую разобрать не вышло, ждёт обновления здесь. Это план дома: он в памяти колонки, а не на диске.
KEPT = Path("/tmp/vacuum_map.raw")
#: Чего стоит в сети ждать.
_LOST = (OSError, http.client.HTTPException, XiaomiError)

_STYLE = """<style>.plan{position:relative;cursor:crosshair;margin:12px 0;padding:8px;border-radius:14px;
background:var(--card);border:1px solid var(--line)}.plan div{position:relative}.plan img{display:block;width:100%;
image-rendering:pixelated}.plan span{position:absolute;transform:translate(-50%,-50%);font-size:13px;
background:rgba(255,255,255,.8);color:#222;border-radius:6px;padding:0 5px;pointer-events:none;white-space:nowrap}
.plan .aim{border:3px solid #d33;border-radius:50%;width:14px;height:14px;padding:0;background:none}
.check select{flex:1;margin:0}.spots{margin:24px 0}.spots form{display:flex;gap:6px;align-items:center;margin:8px 0}
.spots b{flex:1}.spots button{padding:8px 11px}form{margin:16px 0}</style>"""
#: Нажатие на план — долями ширины и высоты: каким его показал браузер, колонка не знает.
_SCRIPT = """<script>document.getElementById("plan").addEventListener("click",function(e){
var box=this.getBoundingClientRect(),form=document.getElementById("point");
form.across.value=(e.clientX-box.left)/box.width;form.down.value=(e.clientY-box.top)/box.height;form.submit();});
</script>"""
#: Обновить страницу — не повторить нажатое: иначе пылесос поехал бы ещё раз.
_ONCE = "<script>history.replaceState(null,\"\",location.href)</script>"


class VacuumPage:
    """Вход и план идут в своём потоке: их ждут минуты. ``joined`` — пылесос подключился."""

    def __init__(self, vacuum: Vacuum, log: Callable[[str], None], joined: Callable[[], None] = lambda: None, *,
                 account=Account, pause=time.sleep, kept: Path = KEPT) -> None:
        self._vacuum, self._log, self._joined, self._account = vacuum, log, joined, account
        self._pause, self._ticket, self._entered, self._drawing = pause, None, None, False
        self._note, self._turn, self._kept = "", 0, kept
        #: Куда ткнули на плане: место без имени.
        self._aim: Optional[Place] = None
        if vacuum.known() and not vacuum.places.floor:
            with contextlib.suppress(OSError, ValueError):  # в прошлый раз не разобрали, а обновление научило
                self._learn(kept.read_bytes())
                kept.unlink()

    # ---------------------------------------------------------------- что нажали

    def press(self, form: dict, allowed: bool) -> None:
        """Кнопка на странице. ``allowed`` — только что нажали кнопку и на самой колонке: она нужна, чтобы подключить,
        забыть и взять план, а для мест и уборки — нет: то же в той же комнате просят и вслух."""
        do, token = form.get("do", ""), "".join(form.get("token", "").split()).lower()
        here = {"point": self._pointed, "name": self._named, "clean": self._clean, "goto": self._goto,
                "drop": self._drop}.get(do)
        if here:
            self._note = here(form) if self._vacuum.known() else ""
            return
        if not (do or token):
            return
        self._turn += 1  # прежнего входа больше не ждём
        self._ticket, self._drawing = None, False
        self._note = _PRESS if not allowed else self._by_token(token) if token else (
            self._enter(do) if do in ("join", "plan") else self._forget())

    def _enter(self, do: str) -> str:
        """Войти в Xiaomi — за ключом или за планом. Уже входили — план взять сразу."""
        if do == "plan" and self._entered:
            self._drawing = True
            threading.Thread(target=self._draw, args=(self._entered, self._turn), daemon=True).start()
            return ""
        try:
            account = self._account()
            self._ticket = account.invite()
        except _LOST as exc:
            self._log(f"🧹 вход в Xiaomi: {type(exc).__name__}: {exc}")
            return "Xiaomi не отвечает. Проверь интернет и попробуй ещё раз."
        threading.Thread(target=self._wait, args=(account, self._ticket, self._turn, do), daemon=True).start()
        return ""

    def _wait(self, account: Account, ticket: Ticket, turn: int, do: str) -> None:
        """Дождаться входа, забрать ключ и план и рассказать на странице, что вышло."""
        try:
            account.wait(ticket, lambda: turn == self._turn)
            found, seen = account.vacuums()
            self._log(f"🧹 в аккаунте Xiaomi: {', '.join(account.models) or 'пусто'}")
            self._entered = account
            if not found:
                note = (f"Вошли, но пылесоса в аккаунте нет, всего устройств: {seen}. Он подключён в Mi Home под этим "
                        "же входом?")
            elif do == "plan":
                note = self._plan(account)
            else:
                note = self._adopt(found, account)
        except Exception as exc:  # noqa: BLE001 — что бы облако ни выкинуло, страница ждать вечно не должна
            self._log(f"🧹 вход в Xiaomi: {type(exc).__name__}: {exc}")
            note = "Войти не вышло: ссылка живёт пять минут. Нажми кнопку ещё раз."
        if turn == self._turn:
            self._ticket, self._note = None, note

    def _draw(self, account: Account, turn: int) -> None:
        note = self._plan(account)
        if turn == self._turn:
            self._drawing, self._note = False, note

    def _plan(self, account: Account) -> str:
        """Свежий план: попросить пылесос выложить его и забрать из облака."""
        trouble: Exception = XiaomiError("карты в облаке нет")
        raw = b""
        try:
            self._vacuum.chart()
        except MiioError as exc:  # спит — возьмём, что лежит с прошлого раза
            self._log(f"🧹 выложить карту: {exc.kind}: {exc}")
        for attempt in range(PLAN_TRIES):
            if attempt:
                self._pause(PLAN_S)
            try:
                raw = account.plan(self._vacuum.number())
                self._learn(raw)
                return "План на месте. Нажми на нём комнату или место и дай имя."
            except (*_LOST, ValueError) as exc:
                trouble = exc
        self._log(f"🧹 план не вышел: {type(trouble).__name__}: {trouble}")
        if isinstance(trouble, ValueError):
            return self._keep(raw)
        return f"План взять не вышло: {trouble}. Открой пылесос в Mi Home, чтобы там появилась карта, и повтори."

    def _learn(self, raw: bytes) -> None:
        floor = read(raw)
        self._vacuum.places.learn(floor)
        self._log(f"🧹 план дома: {floor.width} на {floor.height}, комнат {len(floor.rooms())}")

    def _keep(self, raw: bytes) -> str:
        """Карта пришла незнакомого вида: оставить её до обновления, чтобы не звать хозяина входить ещё раз."""
        with os.fdopen(os.open(self._kept, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
            file.write(raw)
        self._log(f"🧹 карта осталась в {self._kept}: {len(raw)} байт")
        return ("План пришёл, но карт такого вида я ещё не знаю. Скажи разработчикам: карту я сохранил, входить ещё "
                "раз не придётся.")

    def _by_token(self, token: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            return "Ключ — это 32 знака: цифры и буквы от a до f."
        try:
            return self._adopt([self._vacuum.owner_of(token)])
        except MiioError as exc:
            return ("Устройств Xiaomi в этой сети не слышно. Пылесос включён, и вайфай у него тот же, что у колонки?"
                    if exc.kind == "offline" else "Ни одно устройство Xiaomi в этой сети такой ключ не приняло.")

    def _adopt(self, found: list, account: Optional[Account] = None) -> str:
        """Запомнить первый, с которым колонка умеет говорить, взять план и сразу спросить, как у пылесоса дела."""
        trouble = ""
        for device in found:
            try:
                self._vacuum.adopt(device)
            except ValueError as exc:
                self._log(f"🧹 нашёлся «{device.name}», но {exc}")
                trouble = trouble or f"Нашёлся «{device.name}», но {exc}. Напиши разработчикам: добавим."
                continue
            except OSError as exc:
                return f"Ключ не записался: {exc}."
            if account:
                self._plan(account)
            self._joined()
            return (f"Готово, «{device.name}» подключён. {self._vacuum.do(Order('status'))} Колонка сейчас "
                    "перезапустится, это полминуты.")
        return trouble

    def _forget(self) -> str:
        self._vacuum.forget()
        self._kept.unlink(missing_ok=True)
        return "Забыл его вместе с ключом и планом."

    # ---------------------------------------------------------------- места

    def _pointed(self, form: dict) -> str:
        """Ткнули в план: ``across`` и ``down`` — доли ширины и высоты."""
        floor = self._vacuum.places.floor
        try:
            across, down = float(form.get("across", "")), float(form.get("down", ""))
        except ValueError:
            return ""
        if not floor or not (0 <= across <= 1 and 0 <= down <= 1):
            return ""
        x = floor.left + across * floor.width * floor.cell
        y = floor.bottom + (1 - down) * floor.height * floor.cell
        self._aim = Place("точка на плане", room_of(floor, x, y), round(x), round(y))
        return ""

    def _spot(self, form: dict) -> Optional[Place]:
        """О каком месте речь: о названном или о том, куда ткнули, — всей комнате или только квадрате."""
        if form.get("place"):
            return self._vacuum.places.find(form["place"])
        if not self._aim:
            return None
        side = form.get("side", "")
        return self._aim._replace(room=self._aim.room if form.get("whole") else 0,
                                  side=int(side) if side.isdigit() and int(side) in SIDES else SIDE)

    def _named(self, form: dict) -> str:
        spot = self._spot(form)
        if not spot:
            return "Сначала нажми место на плане."
        try:
            place = self._vacuum.places.add(form.get("name", ""), spot.room, spot.x, spot.y, spot.side)
        except ValueError as exc:
            return f"Не запомнил: {exc}."
        self._aim = None
        return f"Запомнил: {place.name}. Скажи «Игорёк, пропылесось» и это место."

    def _clean(self, form: dict) -> str:
        """Нажали «Убрать» — значит, уборки и хотят: переспрашивать, как вслух, незачем."""
        spot = self._spot(form)
        if not spot:
            return "Сначала нажми место на плане."
        said = self._vacuum.do(Order("start", spot))
        return self._vacuum.do(Order("go")) if self._vacuum.asking() else said

    def _goto(self, form: dict) -> str:
        spot = self._spot(form)
        return self._vacuum.do(Order("goto", spot)) if spot else "Сначала нажми место на плане."

    def _drop(self, form: dict) -> str:
        self._vacuum.places.drop(form.get("place", ""))
        return ""

    # ---------------------------------------------------------------- что видно

    def waits(self) -> bool:
        """Ждём входа или план: странице пора обновиться самой."""
        return self._ticket is not None or self._drawing

    def body(self) -> str:
        note = f'<p class="note">{html.escape(self._note)}</p>' if self._note else ""
        return f"""{_STYLE}<h1>Пылесос</h1><p><a href="/">← на главную</a></p>{note}{self._middle()}{_ONCE}"""

    def _middle(self) -> str:
        known, ticket = self._vacuum.about(), self._ticket
        if ticket:
            return f"""<p class="note">Жду, пока войдёшь: <a href="{html.escape(ticket.url)}" target="_blank"
rel="noreferrer">открыть вход в Xiaomi</a>. Аккаунт — тот же, что в Mi Home.</p>
<p>Открыл с компьютера? Наведи камеру телефона на код:</p><p><img src="{html.escape(ticket.picture)}" width="240"
height="240" alt="QR-код входа" referrerpolicy="no-referrer"></p>
<p><small>Пароль колонка не видит: он вводится на странице самой Xiaomi. Войдёшь — эта страница обновится
сама.</small></p>"""
        if known:
            return f"""<p>Подключён: <b>{html.escape(known["name"])}</b>
<small>{html.escape(known["model"])}, {html.escape(known["host"])}</small></p>
<p>Говори: «Игорёк, пропылесось», «пылесос, стоп», «пылесос, на базу», «где пылесос», «сколько у него зарядки».</p>
{self._home()}
<form method="post"><button name="do" value="forget">Забыть этот пылесос</button></form>"""
        return """<p>Робот-пылесос Xiaomi будет убирать по просьбе: «Игорёк, пропылесось».</p>
<p>Он уже должен работать в приложении Mi Home, и вайфай у него и у колонки должен быть один.</p>
<form method="post"><button name="do" value="join">Подключить</button> <small>сначала нажми любую кнопку на
колонке, потом эту: откроется ссылка на вход в Xiaomi. Войти нужно один раз</small></form>
<h2>Ключ уже есть</h2><form method="post"><label>Ключ (token) <small>32 знака; колонка сама найдёт, чей он</small>
<input name="token" maxlength="40" autocomplete="off"></label>
<button type="submit">Подключить по ключу</button></form>"""

    def _home(self) -> str:
        """План дома и места на нём."""
        if self._drawing:
            return '<p class="note">Беру план у пылесоса, это до четверти минуты…</p>'
        floor, again = self._vacuum.places.floor, """<form method="post"><button name="do" value="plan">{}</button>
<small>сначала нажми любую кнопку на колонке. План пылесос отдаёт только в облако, поэтому понадобится вход в Xiaomi;
живёт он до перезапуска колонки</small></form>"""
        if not floor:
            return f"""<h2>Комнаты и места</h2><p>Покажи пылесосу кухню или место под столом — и он уберёт только там:
«Игорёк, пропылесось на кухне», «пылесос, подъедь к дивану».</p>{again.format("Взять план дома")}"""
        named = {row.room: row.name for row in self._vacuum.places.rows if row.room}
        tags = [_tag(floor, *floor.dock, "база")]
        tags += [_tag(floor, *spot, named.get(number) or floor.names.get(number) or f"комната {number}")
                 for number, spot in floor.rooms().items()]
        tags += [_tag(floor, row.x, row.y, row.name) for row in self._vacuum.places.rows if not row.room]
        tags += [_tag(floor, self._aim.x, self._aim.y, "", "aim")] if self._aim else []
        picture = base64.b64encode(floor.picture()).decode("ascii")
        return f"""<h2>Комнаты и места</h2>
<p><small>Нажми на плане комнату или место: убрать там, подъехать туда или дать имя.</small></p>
<div class="plan"><div id="plan"><img src="data:image/png;base64,{picture}" alt="План дома">{"".join(tags)}</div></div>
<form method="post" id="point"><input type="hidden" name="do" value="point"><input type="hidden" name="across">
<input type="hidden" name="down"></form>{_SCRIPT}{self._aimed(named)}{self._spots()}{again.format("Обновить план")}"""

    def _aimed(self, named: dict) -> str:
        """Что делать с местом, в которое ткнули."""
        if not self._aim:
            return ""
        room, sides = self._aim.room, ""
        for side in SIDES:
            metres = f"{side / 1000:g}".replace(".", ",")
            sides += f'<option value="{side}"{" selected" * (side == SIDE)}>{metres} на {metres} м</option>'
        whole = f"""<label class="check"><input type="radio" name="whole" value="1"
checked> вся комната: {html.escape(named.get(room) or f"номер {room}")}</label>""" if room else ""
        return f"""<form method="post">{whole}<label class="check"><input type="radio" name="whole"
value=""{"" if room else " checked"}> только место <select name="side">{sides}</select></label>
<label>Имя <small>«кухня», «у дивана»</small><input name="name" maxlength="{NAME_MOST}" autocomplete="off"></label>
<button name="do" value="name">Запомнить</button> <button name="do" value="clean">Убрать</button>
<button name="do" value="goto">Подъехать</button></form>"""

    def _spots(self) -> str:
        rows = "".join(f"""<form method="post"><input type="hidden" name="place" value="{html.escape(row.name)}">
<b>{html.escape(row.name)}</b><button name="do" value="clean">Убрать</button>
<button name="do" value="goto">Подъехать</button><button name="do" value="drop">Забыть</button></form>"""
                       for row in self._vacuum.places.rows)
        return f'<div class="spots">{rows}</div>' if rows else ""


def _tag(floor, x: float, y: float, text: str, kind: str = "") -> str:
    """Подпись на плане — долями его ширины и высоты."""
    left = 100 * (x - floor.left) / (floor.width * floor.cell)
    top = 100 * (1 - (y - floor.bottom) / (floor.height * floor.cell))
    if not (0 <= left <= 100 and 0 <= top <= 100):
        return ""
    return f'<span class="{kind}" style="left:{left:.1f}%;top:{top:.1f}%">{html.escape(text)}</span>'
