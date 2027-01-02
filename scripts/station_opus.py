"""Голосовые сообщения: звук из них и они из звука.

Telegram пишет их в Ogg Opus, а у колонки для него ничего нет: считает программа ``assets/voice/voice`` (исходник —
``tools/voice``). Заодно запись выравнивается по громкости: шёпот из кармана дома не расслышать, а микрофон колонки сам
пишет тихо."""

from __future__ import annotations

import audioop
import os
import subprocess
from pathlib import Path
from typing import Callable

PROGRAM = "assets/voice/voice"
#: Звук колонки и её микрофона, отсчётов в секунду: такой отдаёт и берёт программа.
OPEN_RATE, PACK_RATE = 24000, 16000
#: Дольше программа не считает: минута речи — это меньше секунды.
WAIT_S = 30.0
#: Как громко звучит громкая четверть записи — как голос самой колонки, — предел пика и во сколько раз усиливать.
LEVEL, PEAK, GAIN_MOST = 2800, 29000, 40.0
_PIECE = 6400


class Opus:
    def __init__(self, base: Path, log: Callable[[str], None], *, run=subprocess.run) -> None:
        self._program, self._log, self._run = base / PROGRAM, log, run

    def sound(self, message: bytes) -> bytes:
        """Сообщение → звук, 24 кГц. Пусто — не открылось."""
        return even(self.open(message))

    def open(self, message: bytes) -> bytes:
        """То же, а громкость — какая есть: своя речь колонки уже ровная."""
        return self._do("open", message)

    def message(self, sound: bytes) -> bytes:
        """Фраза с микрофона, 16 кГц → сообщение. Пусто — не вышло."""
        return self._do("pack", even(sound))

    def pack(self, sound: bytes, bits: int = 0) -> bytes:
        """Фраза, 16 кГц → Ogg Opus: ввосьмеро короче — распознаванию по медленной связи. ``bits`` — плотнее обычного, бит в
        секунду. Пусто — не вышло."""
        return self._do("pack", sound, *[str(bits)] * bool(bits))

    def _do(self, what: str, data: bytes, *more: str) -> bytes:
        if not data:
            return b""
        try:
            if not os.access(self._program, os.X_OK):
                self._program.chmod(0o755)  # обновление кладёт файлы без права запуска
            done = self._run([str(self._program), what, *more], input=data, capture_output=True, timeout=WAIT_S)
        except (OSError, subprocess.SubprocessError) as exc:
            self._log(f"🗣 голосовое: {type(exc).__name__}: {exc}")
            return b""
        if done.returncode:
            self._log(f"🗣 голосовое: {done.stderr.decode('utf-8', 'replace').strip()[-120:]}")
        return b"" if done.returncode else done.stdout


def even(sound: bytes) -> bytes:
    """Та же запись, но громкая четверть её — на уровне голоса колонки, а пики в пределах."""
    sound = sound[:len(sound) // 2 * 2]
    loud = sorted(audioop.rms(sound[at:at + _PIECE], 2) for at in range(0, len(sound), _PIECE))
    level, peak = loud[len(loud) * 3 // 4] if loud else 0, audioop.max(sound, 2) if sound else 0
    return audioop.mul(sound, 2, min(LEVEL / level, PEAK / peak, GAIN_MOST)) if level and peak else sound
