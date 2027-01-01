"""Голос, который не молчит: MiniMax не отвечает — фразу говорит Яндекс.

26.12 на колонке соединение с MiniMax не открывалось, и готовый ответ прозвучал через шестнадцать секунд: сначала ждал
поток, потом синтез целиком, а у него три попытки. У запасного голос другой, зато человек слышит ответ.
"""
from __future__ import annotations

import asyncio
import audioop
import os
from typing import AsyncIterator, Callable, NamedTuple, Optional, Sequence

import station_net

#: Голос колонки из коробки, пока на странице не выбрали другой. До 31.12 чистая говорила по-русски голосом ядра
#: ``male-qn-qingse``, китайским: нашу спас выбор, сделанный ещё в ноябре.
HOME_VOICE = "Russian_ReliableMan"
URL = "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize"
#: Отсчётов в секунду у несжатой речи: втрое меньше данных, чем у MiniMax, — запасной нужен, когда с сетью плохо. Сжатая
#: (``station_mp3``) ещё вчетверо короче.
RATE = 16000
#: Столько ждём первого звука от MiniMax, с: обычно он через 0,5–1,2 с, самый поздний за день 25.12 — через 2,4.
#: Тормозит он полосами (26.12 — по 3,3–5,5 с на каждую фразу), поэтому после опоздания следующую фразу ждём меньше.
PATIENCE_S, HASTE_S = 2.5, 0.8
#: Фразу, до которой очередь ещё не дошла, ждём дольше и просим у MiniMax дважды: чужой голос посреди сказки хуже. И
#: столько же — первую, если связь медленная.
AHEAD_S = 4.0


class Piece(NamedTuple):
    """Кусок речи — как у ``rob_box_llm.tts.TTSChunk``."""

    samples: bytes
    sample_rate: int = RATE
    finish_reason: str = ""


class Manner(NamedTuple):
    """Темп или тон речи: где записан, обычный, шаг просьбы и края, за которыми слова не разобрать."""

    name: str
    usual: float
    step: float
    low: float
    high: float

    def now(self) -> float:
        try:
            return min(self.high, max(self.low, float(os.environ.get(self.name) or self.usual)))
        except ValueError:
            return self.usual

    def moved(self, way: int) -> float:
        """Шаг в сторону ``way``, а ноль — назад к обычному. На краю остаётся, где стоял."""
        return round(min(self.high, max(self.low, self.now() + way * self.step)), 2) if way else self.usual


#: Во сколько раз быстрее обычного и на сколько полутонов выше.
SPEED, PITCH = Manner("RBX_SPEED", 1.0, 0.2, 0.6, 1.8), Manner("RBX_PITCH", 0.0, 3.0, -12.0, 12.0)


class Yandex:
    """Яндекс SpeechKit REST v1, ключ — тот же, что у распознавания."""

    def __init__(self, key: str, folder: str, voice: str, client, spent: Optional[Callable] = None, mp3=None) -> None:
        self.key, self.folder, self.voice, self.client, self.mp3 = key, folder, voice, client, mp3
        self.spent = spent or (lambda text: None)

    @classmethod
    def maybe_from_env(cls, spent: Optional[Callable] = None, mp3=None) -> Optional["Yandex"]:
        """Ключа нет — запасного голоса тоже. ``spent(текст)`` — записать сказанное в счёт (``station_spent``),
        ``mp3`` — чем разбирать сжатую речь (:class:`station_mp3.Mp3`)."""
        key, folder = (os.environ.get(name, "").strip() for name in ("YANDEX_API_KEY", "YANDEX_FOLDER_ID"))
        voice = os.environ.get("RBX_SPARE_VOICE", "").strip() or "filipp"
        client = station_net.steady("AsyncClient", (3.0, 8.0, 8.0, 3.0)) if key else None
        return cls(key, folder, voice, client, spent, mp3) if key else None

    async def stream(self, text: str, gain: float = 1.0) -> AsyncIterator[Piece]:
        """Речь кусками; ``gain`` — тише: шептать этот голос не умеет."""
        if self.mp3 and self.mp3.able:
            speech = self.mp3.sound(self._said(text, {"format": "mp3"}))
        else:
            speech = _by_samples(self._said(text, {"format": "lpcm", "sampleRateHertz": str(RATE)}))
        async for piece in speech:
            yield piece._replace(samples=audioop.mul(piece.samples, 2, gain))

    async def _said(self, text: str, sound: dict) -> AsyncIterator[Piece]:
        """Ответ облака, как он идёт по сети; ``sound`` — в каком виде просим."""
        form = {"text": text, "lang": "ru-RU", "voice": self.voice, "speed": f"{SPEED.now():g}", **sound}
        if self.folder:
            form["folderId"] = self.folder
        async with self.client.stream("POST", URL, data=form,
                                      headers={"Authorization": f"Api-Key {self.key}"}) as answer:
            if answer.status_code != 200:
                raise RuntimeError(f"Яндекс: HTTP {answer.status_code} {(await answer.aread())[:120]!r}")
            self.spent(text)
            async for data in answer.aiter_bytes():
                yield Piece(data)


async def _by_samples(stream: AsyncIterator) -> AsyncIterator[Piece]:
    """Те же куски, но целыми отсчётами: отсчёт — два байта, а сеть режет где попало."""
    odd = b""
    async for piece in stream:
        data = odd + piece.samples
        whole = len(data) // 2 * 2
        data, odd = data[:whole], data[whole:]
        yield piece._replace(samples=data)


async def _until_sound(stream):
    """Первый кусок со звуком; кончилось без него — исключение."""
    async for piece in stream:
        if piece.samples:
            return piece
    raise RuntimeError("синтез кончился без звука")


class Voices:
    """Фразу говорит голос, который зазвучал первым; запасного зовём, когда основной молчит или отказал."""

    def __init__(self, log: Callable[[str], None]) -> None:
        self.log, self.patience = log, PATIENCE_S

    async def speech(self, voices: Sequence[tuple], patience: float = 0.0) -> AsyncIterator:
        """Куски речи. ``voices`` — (имя, поток) по порядку; отказали все — исключение первого. ``patience`` — сколько
        ждать каждого, если фраза ещё не нужна: опоздание не считается."""
        left, waiting, error = list(voices), {}, None
        haste = AHEAD_S if station_net.PACE.slow else self.patience
        try:
            while left or waiting:
                if left:
                    name, begin = left.pop(0)
                    stream = begin()
                    waiting[asyncio.ensure_future(_until_sound(stream))] = name, stream
                done, _ = await asyncio.wait(waiting, timeout=(patience or haste) if left else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    station_net.PACE.hurry()  # сеть на месте? Нет её — ждать никого не придётся
                for task in done:
                    name, stream = waiting.pop(task)
                    if task.exception():
                        said = task.exception()
                        error = error or said
                        self.log(f"🔊 {name} не говорит: {type(said).__name__}: {str(said)[:120]}")
                        continue
                    late = name != voices[0][0]
                    if late:
                        self.log(f"🔊 {voices[0][0]} молчит — говорит {name}")
                    if not patience:
                        self.patience = HASTE_S if late or not left else PATIENCE_S
                    yield task.result()
                    async for piece in stream:
                        yield piece
                    return
            raise error
        finally:
            for task in waiting:
                task.cancel()


class Ahead:
    """Речь, которую забирают из сети сразу и целиком, а звучит она, когда дойдёт очередь.

    30.12 сказки слушали в машине: перед каждой фразой — секунда тишины на синтез, а в туннеле рассказ рвался. Теперь
    следующие фразы готовы, пока звучит эта."""

    def __init__(self, speech: AsyncIterator) -> None:
        self._pieces: asyncio.Queue = asyncio.Queue()
        self._whole = False
        self._task = asyncio.ensure_future(self._take(speech))

    async def _take(self, speech: AsyncIterator) -> None:
        try:
            broken = False
            async for piece in speech:
                broken = broken or piece.finish_reason == "error"
                self._pieces.put_nowait(piece)
            self._whole = not broken
            self._pieces.put_nowait(None)
        except Exception as exc:  # noqa: BLE001 — сеть, отказ: об этом узнает тот, кто слушает
            self._pieces.put_nowait(exc)

    @property
    def fetching(self) -> bool:
        return not self._task.done()

    @property
    def failed(self) -> bool:
        """Речь не дошла или оборвалась: к своей очереди фразу просят заново — сеть могла и вернуться."""
        return self._task.done() and not self._whole

    def then(self, call: Callable[[], None]) -> None:
        """Позвать, когда речь дошла, — или стало ясно, что не дойдёт."""
        self._task.add_done_callback(lambda _task: call())

    async def __aiter__(self):
        while True:
            piece = await self._pieces.get()
            if piece is None:
                return
            if isinstance(piece, Exception):
                raise piece
            yield piece

    def drop(self) -> None:
        """Не понадобится."""
        self._task.cancel()
