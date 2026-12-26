"""Своё ухо колонки: программа ``kws_run`` слушает микрофон без остановки и говорит, слышны ли имя и «стоп».

До 26.12 своя модель слушала только то, что поймал порог громкости, а он ждал голоса погромче. Сказанное на треть тише
обычного колонка не замечала вовсе, у сказанного чуть тише терялось начало: облако получало «…рёк» и писало «Чек» или
«Кошелёк». Ухо слышит имя и вчетверо тише (замер и обучение — ``training/kws``), а стоит это пятой части одного ядра.

Программа и веса (``assets/kws``) приезжают с обновлением, как голос Химеры: собрать их на колонке нечем.
"""
from __future__ import annotations

import os
import select
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional

PROGRAM, MODEL = "assets/kws/kws_run", "assets/kws/igorek.bin"
#: Отсчётов 16 кГц до первого ответа и между ответами: программа судит о последней секунде раз в 0,1 с.
WINDOW, STEP = 16000, 1600
#: Ответа нет дольше — программа зависла. Упала или зависла — поднять снова не раньше, чем через REVIVE_S.
ANSWER_S, REVIVE_S = 1.0, 30.0


class Ear:
    """Кадры микрофона — программе, её ответы — фразе (:class:`station_host.Vad`). Нет программы — ухо молчит."""

    def __init__(self, base: Path, log: Callable[[str], None], every: int = 1) -> None:
        """``every`` — через сколько шагов отвечать: вдвое реже — вдвое дешевле процессору."""
        self.program, self.model, self.log = base / PROGRAM, base / MODEL, log
        self.every = every
        self.proc: Optional[subprocess.Popen] = None
        self.retry_at = 0.0
        self.fed = self.told = 0  # отсчётов отдано, ответов получено
        self.tail = b""

    def hear(self, frame: bytes) -> dict:
        """Отдать кадр. Набралось на новый ответ — {слово: вероятность}, иначе пусто."""
        if self.proc is None and (time.monotonic() < self.retry_at or not self._start()):
            return {}
        try:
            self.proc.stdin.write(frame)
            self.fed += len(frame) // 2
            line = b""
            while self.told < (self.fed - WINDOW) // (STEP * self.every) + 1:
                line = self._line()
                self.told += 1
            words = line.decode("ascii", "replace").split()
            return dict(zip(words[::2], map(float, words[1::2])))
        except (OSError, ValueError) as exc:
            self.log(f"⚠ своё ухо: {type(exc).__name__}: {exc} — слушаю громкий голос, подниму через {REVIVE_S:.0f} с")
            self.close()
            return {}

    def _start(self) -> bool:
        self.retry_at = time.monotonic() + REVIVE_S
        self.fed = self.told = 0
        self.tail = b""
        if not (self.program.is_file() and self.model.is_file()):
            return False
        try:
            if not os.access(self.program, os.X_OK):
                self.program.chmod(0o755)  # обновление кладёт файлы без права запуска
            self.proc = subprocess.Popen([str(self.program), str(self.model), str(self.every)], bufsize=0,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as exc:
            self.log(f"⚠ своё ухо не запустилось: {exc}")
            return False
        return True

    def _line(self) -> bytes:
        """Строка ответа; программа молчит или закончилась — ``OSError``."""
        while b"\n" not in self.tail:
            if not select.select([self.proc.stdout], [], [], ANSWER_S)[0]:
                raise TimeoutError("программа не отвечает")
            data = os.read(self.proc.stdout.fileno(), 4096)
            if not data:
                raise OSError(f"программа закончилась, код {self.proc.poll()}")
            self.tail += data
        line, self.tail = self.tail.split(b"\n", 1)
        return line

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.stdin.close()
            proc.stdout.close()
            proc.wait()
