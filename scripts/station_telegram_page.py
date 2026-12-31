"""Страница «Телеграм»: подключить бота и пригласить в чат с колонкой тех, кто живёт дома."""

from __future__ import annotations

import html

from station_telegram import Chat

_PRESS = "Нажми любую кнопку на колонке и повтори: так видно, что ты рядом с ней."
_HOW = """<h2>Как завести бота</h2><ol>
<li>Открой в Telegram <a href="https://t.me/BotFather" target="_blank" rel="noopener">@BotFather</a> и напиши ему
<b>/newbot</b>.</li>
<li>Придумай имя — «Игорёк дома» — и адрес, который кончается на <b>bot</b>.</li>
<li>Он пришлёт токен: длинную строку с двоеточием. Скопируй её сюда и никому больше не показывай.</li></ol>"""


#: Уходит ли в чат и запись голоса: что об этом сказать и что на кнопке.
_WITH_VOICE = {True: ("вместе со словами в чат уходит и сама запись", "Отправлять только слова"),
               False: ("в чат уходят только слова, запись не хранится и дома", "Отправлять и голос")}


class TelegramPage:
    def __init__(self, chat: Chat) -> None:
        self._chat, self._note = chat, ""

    def press(self, form: dict, allowed: bool) -> None:
        """Кнопка на странице. ``allowed`` — только что нажали кнопку и на самой колонке."""
        chat, name, token = self._chat, form.get("name", ""), "".join(form.get("token", "").split())
        deed = {"join": lambda: chat.join(token, form.get("via", "")), "leave": chat.leave,
                "add": lambda: chat.add(name), "drop": lambda: chat.drop(name), "voices": chat.with_voices,
                }.get(form.get("do", ""))
        self._note = "" if deed is None else deed() or "" if allowed else _PRESS

    def waits(self) -> bool:
        return False

    def body(self) -> str:
        note = f'<p class="note">{html.escape(self._note)}</p>' if self._note else ""
        return f"""<h1>Телеграм</h1><p><a href="/">← на главную</a></p>{note}{self._middle()}"""

    def _middle(self) -> str:
        chat = self._chat
        if not chat.bot:
            return f"""<p>У колонки может быть свой чат: «Игорёк, передай маме, что я поел» придёт ей туда, а её ответ
прозвучит дома. И просить колонку можно оттуда же — откуда угодно.</p>{_HOW}
<form method="post"><label>Токен бота<input name="token" type="password" autocomplete="off" maxlength="80"
placeholder="123456789:AA…"></label>
<label>Проходы <small>если Telegram закрыт: адрес и порт своей машины, с которой он виден. Лучше два, в разных местах,
через запятую: пропадёт один — колонка пойдёт через другой</small>
<input name="via" autocomplete="off" maxlength="200" placeholder="пусто — напрямую" value="{html.escape(chat.via)}">
</label><button name="do" value="join">Подключить</button> <small>сначала нажми любую кнопку на колонке, потом
эту</small></form>"""
        lost = f"""<p class="note">Telegram сейчас не отвечает ({html.escape(chat.trouble)}): письма подождут на
колонке.</p>""" if chat.trouble else ""
        way = f"через {html.escape(chat.way)}" if chat.way else "напрямую"
        return f"""<p>Бот: <b>@{html.escape(chat.bot)}</b> <small>{way}</small></p>{lost}
<h2>Кто живёт дома</h2><p><small>Каждому — своя ссылка. Человек открывает её у себя, нажимает «Старт», и чат готов:
чужих бот не слушает.</small></p>{"".join(map(_person, chat.people))}
<form method="post"><label>Кого ещё<input name="name" maxlength="24" autocomplete="off" placeholder="Мама"></label>
<button name="do" value="add">Добавить</button></form>
<h2>Голос</h2><p><small>«Игорёк, передай маме, что…» — {_WITH_VOICE[chat.voices][0]}. Голосовое из чата звучит дома
само.</small></p>
<form method="post"><button name="do" value="voices">{_WITH_VOICE[chat.voices][1]}</button></form>
<form method="post"><button name="do" value="leave">Забыть этого бота</button></form>"""


def _person(one: dict) -> str:
    name, link = html.escape(one["name"]), html.escape(one["link"])
    state = "чат открыт" if one["open"] else f'пригласить: <a href="{link}" target="_blank" rel="noopener">{link}</a>'
    return f"""<form method="post"><b>{name}</b> <small>{state}</small> <input type="hidden" name="name" value="{name}">
<button name="do" value="drop">Убрать</button></form>"""
