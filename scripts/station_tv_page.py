"""Страница «Телевизор»: подключить приставку на Android один раз и забыть, если нужно.

Приставка впускает того, чей ключ ей разрешили с пульта. Колонка находит её в домашней сети, стучится — на экране
появляется «Разрешить отладку?», и дальше ответ за человеком."""

from __future__ import annotations

import html
import ipaddress
import threading
from typing import Callable, Optional

from station_adb import AdbError
from station_tv import Tv

_PRESS = "Нажми любую кнопку на колонке и повтори: так видно, что ты рядом с ней."
_HOW = """<h2>Что сделать на приставке</h2><ol>
<li>Настройки → «Об устройстве» → нажми на «Номер сборки» семь раз: появится «Для разработчиков».</li>
<li>Настройки → «Для разработчиков» → включи «Отладку по USB» и «Отладку по сети» («Отладка по Wi-Fi», «ADB over
network»).</li>
<li>Нажми «Подключить» здесь и разреши отладку на экране телевизора: поставь галочку «Всегда» и нажми «ОК».</li></ol>"""


class TvPage:
    """Подключение идёт в своём потоке: ответа с пульта ждут до минуты. ``joined`` — приставка впустила."""

    def __init__(self, tv: Tv, log: Callable[[str], None], joined: Callable[[], None] = lambda: None) -> None:
        self._tv, self._log, self._joined = tv, log, joined
        self._note, self._busy = "", False

    def press(self, form: dict, allowed: bool) -> None:
        """Кнопка на странице. ``allowed`` — только что нажали кнопку и на самой колонке."""
        do = form.get("do", "")
        if not do or self._busy:
            return
        if not allowed:
            self._note = _PRESS
        elif do == "forget":
            self._tv.forget()
            self._note = "Забыл приставку."
        else:
            host = form.get("host", "").strip()
            if host and not _address(host):
                self._note = "Адрес — это четыре числа через точку: 192.168.1.50."
                return
            self._note, self._busy = "", True
            threading.Thread(target=self._join, args=(host,), daemon=True).start()

    def _join(self, host: str) -> None:
        """Найти и познакомиться; что вышло — на страницу."""
        try:
            self._note = self._joining([host] if host else self._tv.near())
        except Exception as exc:  # noqa: BLE001 — что бы приставка ни выкинула, страница ждать вечно не должна
            self._log(f"📺 подключение: {type(exc).__name__}: {exc}")
            self._note = "Не вышло. Попробуй ещё раз."
        self._busy = False

    def _joining(self, hosts: list) -> str:
        if not hosts:
            return "Приставок с включённой отладкой в этой сети не слышно. Проверь второй шаг и что вайфай у нас один."
        trouble: Optional[AdbError] = None
        for host in hosts:
            try:
                about = self._tv.join(host)
            except AdbError as exc:
                self._log(f"📺 {host}: {exc.kind}: {exc}")
                trouble = exc
                continue
            self._joined()
            return f"Готово, «{about['name']}» подключена. Колонка сейчас перезапустится, это полминуты."
        return ("Приставка не впустила: на экране телевизора нужно было разрешить отладку. Попробуй ещё раз."
                if trouble and trouble.kind != "broken" else "Там отвечает не приставка на Android.")

    # ---------------------------------------------------------------- что видно

    def waits(self) -> bool:
        """Ищем или ждём ответа с пульта: странице пора обновиться самой."""
        return self._busy

    def body(self) -> str:
        note = f'<p class="note">{html.escape(self._note)}</p>' if self._note else ""
        return f"""<h1>Телевизор</h1><p><a href="/">← на главную</a></p>{note}{self._middle()}"""

    def _middle(self) -> str:
        if self._busy:
            return """<p class="note">Стучусь к приставке. Посмотри на телевизор: там появится «Разрешить отладку?».
Поставь галочку «Всегда» и нажми «ОК».</p>"""
        known = self._tv.about()
        if known:
            return f"""<p>Подключена: <b>{html.escape(known["name"])}</b>
<small>{html.escape(known["host"])}</small></p>
<p>Говори: «Игорёк, включи на телевизоре мультики про котиков», «телевизор, пауза», «сделай телевизор потише», «открой
на телевизоре ютуб», «что идёт по телевизору?», «выключи телевизор».</p>
<form method="post"><button name="do" value="forget">Забыть эту приставку</button></form>"""
        return f"""<p>Приставка на Android будет слушаться голоса: «Игорёк, включи на телевизоре мультики про котиков».
Ставить на неё ничего не нужно.</p>{_HOW}
<form method="post"><button name="do" value="join">Подключить</button> <small>сначала нажми любую кнопку на
колонке, потом эту</small><label>Адрес приставки <small>не обязательно: колонка поищет её сама</small>
<input name="host" maxlength="15" inputmode="decimal" autocomplete="off" placeholder="192.168.1.50"></label></form>"""


def _address(text: str) -> bool:
    """Адрес из домашней сети: чужие по этой странице не ищут."""
    try:
        return ipaddress.IPv4Address(text).is_private
    except ValueError:
        return False
