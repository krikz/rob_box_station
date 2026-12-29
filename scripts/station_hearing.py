"""Чем колонка слушает: программы между микрофонами и хостом и заводские слова без облака.

Лучшая — ``hearing`` (``tools/hearing``): обработка звука из прошивки, та же, что слушала для Алисы. Ей нужны четыре
микрофона и то, что играет динамик, — вход ``multi_capture``. Назад приходят три канала: обработанный — в распознавание
и поиск фраз; «без шума», где вычтено и то, что звучало последние секунды, — второму уху, пока колонка звучит; все
три — заводским словам (:class:`Words`). Прошивка другая — эхо вычитает ``echo``, а нет и её — микрофон как есть.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from array import array
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_words import words_of

HEARING, ECHO = "assets/hearing/hearing", "assets/echo/echo"
#: Заводские слова, которые колонке нужны, пока она звучит. Модель знает и другие: «дальше», «включи свет», «лайк».
ENOUGH, LOUDER, QUIETER = ("стоп", "хватит", "пауза"), "громче", "тише"
#: Числа, которые вслух начинаются со «сто»: 28.12 колонка услышала «стоп» (0,84) в своём «сто девяносто два, сто
#: шестьдесят восемь…» и осеклась на адресе лампы.
_HUNDRED = re.compile(r"(?<!\d)\d*1\d\d(?:\d{3})*(?!\d)")
#: Слушатель слов упал — поднять снова не раньше, чем через столько секунд.
REVIVE_S = 30.0


class Levels(NamedTuple):
    """Громкость (RMS кадра): что громче — громкий голос, что громче — уже голос, а не комната. И пик имени: тише —
    это шум, в котором имя только послышалось."""

    loud: int
    low: int
    peak: int


#: Микрофон как есть и после ``echo``: шум комнаты 13–45, голос с метра — около двухсот.
RAW = Levels(150, 60, 600)
#: После заводской обработки шума почти нет — 3, — а голос вдвое тише сырого. Замер 26.12 на ``10.1.1.13``, три с
#: половиной минуты: негромкий голос с другого конца комнаты — 10–50. С прежними порогами он весь был «тишиной», и
#: просьба обрывалась через 0,8 с после имени: из девяти таких — пять, а вполголоса — все.
CLEAN = Levels(75, 12, 100)


class Front(NamedTuple):
    """Программа между микрофонами и хостом: путь и сколько каналов она отдаёт. Первый канал — главный."""

    program: str
    channels: int
    levels: Levels = RAW


def fronts(base: Path) -> list:
    """Что из этого работает на этой колонке, лучшее — первым. Пусто — микрофон идёт в хост сам."""
    found = []
    for name, *gives in ((HEARING, 3, CLEAN), (ECHO, 1, RAW)):
        path = base / name
        try:
            path.chmod(0o755)  # обновление кладёт файлы без права запуска
            if name == HEARING:  # библиотека — в прошивке, а прошивки бывают разные
                subprocess.run([str(path), "check"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            continue
        found.append(Front(str(path), *gives))
    return found


def channel(block: bytes, number: int, channels: int) -> bytes:
    """Один канал из кадра, где они идут вперемешку."""
    if channels == 1:
        return block
    samples = array("h")
    samples.frombytes(block)
    return samples[number::channels].tobytes()


def names_a_word(line: str) -> bool:
    """Есть ли среди слов колонки такое, на которое она сама и откликнется. «Сто» её ухо принимает за «стоп», а в строке
    оно часто стоит числом."""
    return not {*ENOUGH, LOUDER, QUIETER, "сто"}.isdisjoint(words_of(line)) or bool(_HUNDRED.search(line))


class Words:
    """Слушатель заводских слов: каналы — в программу, услышанное слово — в ``said``, из её потока."""

    def __init__(self, program: str, said: Callable[[str], None], log: Callable[[str], None]) -> None:
        self.program, self.said, self.log = program, said, log
        self.proc: Optional[subprocess.Popen] = None
        self.retry_at = 0.0

    def hear(self, block: bytes) -> None:
        try:
            if self.proc is None:
                if time.monotonic() < self.retry_at:
                    return
                self.retry_at = time.monotonic() + REVIVE_S
                # nice: хор считается на грани времени, и слова ему уступают
                self.proc = subprocess.Popen(["nice", "-n", "10", self.program, "words"], bufsize=0,
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                os.set_blocking(self.proc.stdin.fileno(), False)  # не поспевает — кадр мимо, а микрофон не ждёт
                threading.Thread(target=self._listen, args=(self.proc,), daemon=True).start()
            self.proc.stdin.write(block)
        except OSError as exc:
            self.log(f"⚠ заводские слова: {type(exc).__name__}: {exc} — подниму через {REVIVE_S:.0f} с")
            self.close()

    def _listen(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            self.said(line.decode("utf-8", "replace").strip())

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.wait()
            proc.stdin.close()
