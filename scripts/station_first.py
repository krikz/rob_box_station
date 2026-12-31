"""Первый день: колонку поставили, а ключей у неё ещё нет.

Слышать, думать и говорить ей помогают облака. Без ключа она до 31.12 не подавала признаков жизни — ни звука, ни огонька,
и Wi-Fi с телефона ей было не дать: ждала одна страница, а о ней ещё надо знать. Теперь говорит сама, чего ей не хватает и
что набрать на телефоне. Голос её, но готовый — приезжает с выпуском (``assets/first``, собирает ``tools/first_words.py``), —
а свой адрес она складывает из цифр. Нажали любую кнопку — повторит."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Awaitable, Callable, List, Optional

#: Страницу открывали не раньше — значит, она ещё перед человеком.
READING_S = 900.0
#: Файл → что в нём сказано.
WORDS = {
    "hello": "Привет! Я Игорёк.",
    "no_wifi": "Вайфая у меня пока нет. Открой на телефоне с Андроидом, в Хроме, сайт импрув, дефис, вай-фай, точка ком. "
               "Нажми «Коннект», выбери меня, а когда попросят — нажми на мне любую кнопку.",
    "no_keys": "Я уже в сети, но слышать и думать мне пока нечем: нужен ключ. Набери на телефоне, в браузере, мой адрес.",
    "again": "Ещё раз.",
    "page": "Там написано, какой ключ нужен и где его взять. Впиши его, нажми на мне любую кнопку, а потом, внизу страницы, "
            "«Сохранить».",
    "save": "Минуту жду. Нажимай внизу страницы «Сохранить».",
    "saved": "Ключ подошёл! Перезапускаюсь, это полминуты.",
    "wifi_refused": "В эту сеть меня не пустили. Проверь пароль и попробуй ещё раз.",
    "wifi_later": "Такой сети рядом нет. Я её запомнил: окажется рядом — подключусь сам.",
    **dict(zip("0123456789", "ноль один два три четыре пять шесть семь восемь девять".split())), ".": "точка"}
#: В имени файла точке не место.
_FILES = {".": "dot"}


def file_of(word: str) -> str:
    return f"{_FILES.get(word, word)}.ogg"


def lines(address: str) -> List[str]:
    """Что сказать: сети нет — как её дать, есть — куда зайти. Адрес диктует по цифре и дважды."""
    if not address:
        return ["hello", "no_wifi"]
    return ["hello", "no_keys", *address, "again", *address, "page"]


def sound(base: Path, words: List[str], opened: Callable[[bytes], bytes]) -> bytes:
    """Слова подряд, 24 кГц. ``opened`` — Ogg Opus → звук; записи нет — без неё."""
    voiced = []
    for word in words:
        try:
            voiced.append(opened((base / "assets" / "first" / file_of(word)).read_bytes()))
        except OSError:
            continue
    return b"".join(voiced)


class Teller:
    """Говорит по одному. Новое перебивает прежнее: ключ уже подошёл — дослушивать адрес незачем. А то же самое заново не
    начинает: кнопку жмут и трижды подряд."""

    def __init__(self, play: Callable[[tuple], Awaitable[None]]) -> None:
        self._play, self._words = play, ()
        self._job: Optional[asyncio.Task] = None

    def say(self, *words: str) -> asyncio.Task:
        """Сказать это, а не названо — чего не хватает. Ждать — ``asyncio.wait``: перебьют — задача отменится."""
        if self._job and not self._job.done():
            if self._words == words:
                return self._job
            self._job.cancel()
        self._words, self._job = words, asyncio.ensure_future(self._play(words))
        return self._job
