"""Голос, который не молчит: MiniMax не отвечает — фразу говорит Яндекс.

26.12 на колонке соединение с MiniMax не открывалось, и готовый ответ прозвучал через шестнадцать секунд: сначала ждал
поток, потом синтез целиком, а у него три попытки. У запасного голос другой, зато человек слышит ответ.
"""
from __future__ import annotations

import asyncio
import os
from typing import AsyncIterator, Callable, NamedTuple, Optional, Sequence

import station_net

URL = "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize"
#: Втрое меньше данных, чем у MiniMax: запасной нужен как раз тогда, когда с сетью плохо.
RATE = 16000
#: Столько ждём первого звука, с. Обычно он через 0,5–1,2 с, самый поздний за день 25.12 — через 2,4.
PATIENCE_S = 4.0


class Piece(NamedTuple):
    """Кусок речи — как у ``rob_box_llm.tts.TTSChunk``."""

    samples: bytes
    sample_rate: int = RATE
    finish_reason: str = ""


class Yandex:
    """Яндекс SpeechKit REST v1, ключ — тот же, что у распознавания."""

    def __init__(self, key: str, folder: str, voice: str, client) -> None:
        self.key, self.folder, self.voice, self.client = key, folder, voice, client

    @classmethod
    def maybe_from_env(cls) -> Optional["Yandex"]:
        """Ключа нет — запасного голоса тоже."""
        key, folder = (os.environ.get(name, "").strip() for name in ("YANDEX_API_KEY", "YANDEX_FOLDER_ID"))
        voice = os.environ.get("RBX_SPARE_VOICE", "").strip() or "filipp"
        return cls(key, folder, voice, station_net.steady("AsyncClient", (3.0, 8.0, 8.0, 3.0))) if key else None

    async def stream(self, text: str) -> AsyncIterator[Piece]:
        form = {"text": text, "lang": "ru-RU", "voice": self.voice, "format": "lpcm", "sampleRateHertz": str(RATE)}
        if self.folder:
            form["folderId"] = self.folder
        async with self.client.stream("POST", URL, data=form,
                                      headers={"Authorization": f"Api-Key {self.key}"}) as answer:
            if answer.status_code != 200:
                raise RuntimeError(f"Яндекс: HTTP {answer.status_code} {(await answer.aread())[:120]!r}")
            async for data in answer.aiter_bytes():
                yield Piece(data)


async def _until_sound(stream):
    """Первый кусок со звуком; кончилось без него — исключение."""
    async for piece in stream:
        if piece.samples:
            return piece
    raise RuntimeError("синтез кончился без звука")


async def first_to_speak(voices: Sequence[tuple], log: Callable[[str], None]) -> AsyncIterator:
    """Речь того голоса, что зазвучал первым. ``voices`` — (имя, поток); следующего зовём, когда прежний молчит
    :data:`PATIENCE_S` или отказал. Отказали все — исключение первого."""
    left, waiting, error = list(voices), {}, None
    try:
        while left or waiting:
            if left:
                name, begin = left.pop(0)
                stream = begin()
                waiting[asyncio.ensure_future(_until_sound(stream))] = name, stream
            done, _ = await asyncio.wait(waiting, timeout=PATIENCE_S if left else None,
                                         return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                name, stream = waiting.pop(task)
                if task.exception():
                    error = error or task.exception()
                    log(f"🔊 {name} не говорит: {type(task.exception()).__name__}: {str(task.exception())[:120]}")
                    continue
                if name != voices[0][0]:
                    log(f"🔊 {voices[0][0]} молчит — говорит {name}")
                yield task.result()
                async for piece in stream:
                    yield piece
                return
        raise error
    finally:
        for task in waiting:
            task.cancel()
