"""Страница «Пылесос»: подключить его один раз и забыть, если нужно.

Ключ пылесоса знает только аккаунт Xiaomi. Проще всего войти в него по ссылке (:mod:`station_xiaomi`): колонка дождётся
входа и заберёт ключ сама. У кого ключ уже есть, вписывает его, и колонка находит, чей он, по домашней сети."""

from __future__ import annotations

import html
import http.client
import re
import threading
from typing import Callable, Optional

from station_miio import MiioError
from station_vacuum import Vacuum
from station_vacuum_ask import Order
from station_xiaomi import Account, Ticket, XiaomiError

_PRESS = "Нажми любую кнопку на колонке и повтори: так видно, что ты рядом с ней."


class VacuumPage:
    """Подключение идёт в своём потоке: входа ждут минуты. ``joined`` — пылесос подключился."""

    def __init__(self, vacuum: Vacuum, log: Callable[[str], None], joined: Callable[[], None] = lambda: None, *,
                 account=Account) -> None:
        self._vacuum, self._log, self._joined, self._account = vacuum, log, joined, account
        self._ticket: Optional[Ticket] = None
        self._note, self._turn = "", 0

    # ---------------------------------------------------------------- что нажали

    def press(self, form: dict, allowed: bool) -> None:
        """Кнопка на странице. ``allowed`` — только что нажали кнопку и на самой колонке."""
        do, token = form.get("do", ""), "".join(form.get("token", "").split()).lower()
        if not (do or token):
            return
        self._turn += 1  # прежнего входа больше не ждём
        self._ticket = None
        self._note = _PRESS if not allowed else self._by_token(token) if token else (
            self._invite() if do == "join" else self._forget())

    def _invite(self) -> str:
        try:
            account = self._account()
            self._ticket = account.invite()
        except (OSError, http.client.HTTPException, XiaomiError) as exc:
            self._log(f"🧹 вход в Xiaomi: {type(exc).__name__}: {exc}")
            return "Xiaomi не отвечает. Проверь интернет и попробуй ещё раз."
        threading.Thread(target=self._wait, args=(account, self._ticket, self._turn), daemon=True).start()
        return ""

    def _wait(self, account: Account, ticket: Ticket, turn: int) -> None:
        """Дождаться входа, забрать ключ и рассказать на странице, что вышло."""
        try:
            account.wait(ticket, lambda: turn == self._turn)
            found, seen = account.vacuums()
            note = self._adopt(found) if found else (
                f"Вошли, но пылесоса в аккаунте нет, всего устройств: {seen}. Он подключён в Mi Home под этим же "
                "входом?")
        except (OSError, http.client.HTTPException, XiaomiError) as exc:
            self._log(f"🧹 вход в Xiaomi: {type(exc).__name__}: {exc}")
            note = "Войти не вышло: ссылка живёт пять минут. Нажми «Подключить» ещё раз."
        if turn == self._turn:
            self._ticket, self._note = None, note

    def _by_token(self, token: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            return "Ключ — это 32 знака: цифры и буквы от a до f."
        try:
            return self._adopt([self._vacuum.owner_of(token)])
        except MiioError as exc:
            return ("Устройств Xiaomi в этой сети не слышно. Пылесос включён, и вайфай у него тот же, что у колонки?"
                    if exc.kind == "offline" else "Ни одно устройство Xiaomi в этой сети такой ключ не приняло.")

    def _adopt(self, found: list) -> str:
        """Запомнить первый, с которым колонка умеет говорить, и сразу спросить, как у него дела."""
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
            self._joined()
            return (f"Готово, «{device.name}» подключён. {self._vacuum.do(Order('status'))} Колонка сейчас "
                    "перезапустится, это полминуты.")
        return trouble

    def _forget(self) -> str:
        self._vacuum.forget()
        return "Забыл его вместе с ключом."

    # ---------------------------------------------------------------- что видно

    def waits(self) -> bool:
        """Ждём входа: странице пора обновиться самой."""
        return self._ticket is not None

    def body(self) -> str:
        note = f'<p class="note">{html.escape(self._note)}</p>' if self._note else ""
        return f"""<h1>Пылесос</h1><p><a href="/">← настройки</a></p>{note}{self._middle()}"""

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
<form method="post"><button name="do" value="forget">Забыть этот пылесос</button></form>"""
        return """<p>Робот-пылесос Xiaomi будет убирать по просьбе: «Игорёк, пропылесось».</p>
<p>Он уже должен работать в приложении Mi Home, и вайфай у него и у колонки должен быть один.</p>
<form method="post"><button name="do" value="join">Подключить</button> <small>сначала нажми любую кнопку на
колонке, потом эту: откроется ссылка на вход в Xiaomi. Войти нужно один раз</small></form>
<h2>Ключ уже есть</h2><form method="post"><label>Ключ (token) <small>32 знака; колонка сама найдёт, чей он</small>
<input name="token" maxlength="40" autocomplete="off"></label>
<button type="submit">Подключить по ключу</button></form>"""
