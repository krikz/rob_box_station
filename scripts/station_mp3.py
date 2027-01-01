"""Речь из облака — сжатой: одна и та же фраза едет впятеро, а на медленной связи вдесятеро короче.

Несжатой речи MiniMax нужно 768 кбит на каждую секунду: звук едет шестнадцатеричными цифрами внутри JSON. Сеть в машине
за этим не поспевала — каждая шестая фраза 30.12 начиналась позже трёх секунд, — и между репликами сказки висела тишина.
В MP3 на 64 кбит/с фраза на шесть секунд — 99 КБ вместо 590, и на слух она та же; на 32 кбит/с — 51 КБ, пропадает только
верх, от 8,7 кГц. Разбирает программа ``voice`` (``tools/voice``), кадр за кадром: звучит с первого же куска."""
from __future__ import annotations

import asyncio
import contextlib
import subprocess
from pathlib import Path
from typing import AsyncIterator, Callable, Optional

import station_net
import station_opus
from station_tts import Piece

#: Бит в секунде речи: обычно и на медленной связи.
BITS, SLOW_BITS = 64000, 32000
#: Столько байт звука берём за раз; столько ждём пробу при запуске, с.
TAKE, TRY_S = 32 * 1024, 5.0
#: Кадр тишины, 24 мс: по нему видно, что программа есть и MP3 понимает.
SILENCE = b"\xff\xf3\x44\xc4" + bytes(92)


class Mp3:
    """Разбор сжатой речи. ``able`` — просить ли её: программы нет или она не справилась — речь идёт несжатой, как
    раньше."""

    def __init__(self, base: Path, log: Callable[[str], None]) -> None:
        self._command, self._log = (str(base / station_opus.PROGRAM), "speech"), log
        self.able = self._works()
        if not self.able:
            log("🔊 сжатую речь разобрать нечем — прошу несжатую")

    def _works(self) -> bool:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            Path(self._command[0]).chmod(0o755)  # обновление кладёт файлы без права запуска
            done = subprocess.run(self._command, input=SILENCE, capture_output=True, timeout=TRY_S)
            return done.returncode == 0 and done.stdout[:4] == (24000).to_bytes(4, "little")
        return False

    @property
    def bits(self) -> int:
        return SLOW_BITS if station_net.PACE.slow else BITS

    async def sound(self, stream: AsyncIterator) -> AsyncIterator[Piece]:
        """Куски MP3 → куски звука, сразу. Облако оборвало речь — последним кусок с ``finish_reason="error"``, как у
        ``MiniMaxTTSProvider``; отказало — его же исключение."""
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise self._unable(exc) from exc
        pour = asyncio.ensure_future(_pour(stream, proc.stdin))
        try:
            try:
                rate = int.from_bytes(await proc.stdout.readexactly(4), "little")
            except asyncio.IncompleteReadError:
                end = await pour  # отказ облака — его словами
                raise (RuntimeError("синтез кончился без звука") if end in (None, "error")
                       else self._unable("в ответе облака речи нет")) from None
            odd = b""
            while data := await proc.stdout.read(TAKE):
                data = odd + data
                whole = len(data) // 2 * 2  # отсчёт — два байта
                odd = data[whole:]
                yield Piece(data[:whole], rate)
            if await pour == "error" or await proc.wait():  # или программа упала посреди фразы
                yield Piece(b"", rate, "error")
        finally:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            pour.cancel()
            await asyncio.gather(pour, proc.wait(), return_exceptions=True)

    def _unable(self, why) -> RuntimeError:
        """Дальше — несжатой: её разбирать не надо."""
        self.able = False
        self._log(f"🔊 сжатую речь не разобрать ({why}) — прошу несжатую")
        return RuntimeError(f"MP3: {why}")


async def _pour(stream: AsyncIterator, pipe: asyncio.StreamWriter) -> Optional[str]:
    """Речь из облака — программе. Чем кончилась; ``None`` — ни одного куска звука не было."""
    last = None
    try:
        async for piece in stream:
            if piece.samples:
                pipe.write(piece.samples)
                await pipe.drain()
            if piece.samples or last is not None:
                last = piece.finish_reason or last or ""
        return last
    except (BrokenPipeError, ConnectionResetError):  # программа кончилась раньше речи
        return last or ""
    finally:
        pipe.close()
