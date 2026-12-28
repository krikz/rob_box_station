"""Художник: рисует героев, которых нет в наборе фигурок лампы, и сам смотрит, что вышло (ADR-0148).

До 28.12 такого героя выкладывала буквами модель, которая придумывает сценку: выходило неузнаваемо, а сама она этого не
видела — «с каждой просьбой хуже». Теперь три рисунка сразу делает модель картинок, :mod:`station_dots` переводит их в
точки, а зрячая модель смотрит на эти точки и говорит, в каком герой узнаётся. Он остаётся дома, и второй раз готов
сразу. Всё это в подписке MiniMax: один герой — десятая доля процента её недельного запаса."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import ssl
import subprocess
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from pathlib import Path
from typing import Callable, Optional

import station_dots
import station_lux as lux
from station_words import alike, quoted, words_of

_URL, _KEY = "https://api.minimax.io/v1", "MINIMAX_API_KEY"
#: Сколько ждём рисунки, сколько — опоздавшие, когда первые готовы, и сколько — слова зрячей модели, с. Обычно рисунки
#: выходят за 12, слова — за 5, а одно соединение из пяти в плохой час зависает насовсем (замер 29.12).
_DRAW_S, _LATE_S, _LOOK_S = 45, 8, 25
#: Рисунки в точки, с: колонке нужно по две на каждый.
_DOTS_S = 60
#: Столько героев помним: каждый — около килобайта.
_KEPT = 300
#: Имя из фильма облако не пропускает: такой у отказа код.
_REFUSED = "1026"
#: Из чего герой и сколько таких рисунков: крупные куски видны и в четырнадцати точках, а тени и штрихи — нет. Бумага
#: выходит чище, фетр — ярче. Запросов два: зависнет один — останется другой. Больше десяти в минуту облако не берёт.
_STYLES = (("paper cut-out applique", "smooth bright solid-color paper", 2), ("felt applique", "bright solid felt", 1))
_ORDER = ("Children's {craft} of {look}. A few very large simple pieces of {stuff}, oversized head with huge eyes if "
          "it is a character, simple calm pose, thick stubby limbs, strong contrast between neighboring pieces, no "
          "thin parts, no text, fills the whole frame, isolated on a plain solid {back} background, no shadow")
#: Фон и краски, которые с ним сольются: по фону героя и вырезаем.
_BACKS = (("magenta #ff00ff", "red pink purple violet lilac magenta crimson scarlet coral rose raspberry burgundy"),
          ("green #00ff00", "green lime olive emerald"), ("cyan #00ffff", "blue cyan turquoise teal azure"))
_LOOK = ("{count} pixel-art pictures in a row, numbered from left to right starting with 1. Each is meant to show: "
         "{look}. For each say honestly in a few words what it looks like by itself. Then choose the one a child would "
         "recognize best, and say which way it faces: towards the left edge, towards the right edge, or front. Answer "
         "only with JSON: {{\"seen\": [\"...\"], \"best\": 1, \"faces\": \"left|right|front\"}}")


class Refused(RuntimeError):
    """Облако ответило отказом: код и его слова."""


def _asked(path: str, body: dict, within: float) -> dict:
    """Вопрос MiniMax → ответ."""
    import certifi  # noqa: PLC0415

    request = urllib.request.Request(f"{_URL}/{path}", json.dumps(body).encode(), {
        "Authorization": f"Bearer {os.environ.get(_KEY, '').strip()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=within,
                                context=ssl.create_default_context(cafile=certifi.where())) as response:
        answer = json.load(response)
    told = answer.get("base_resp") or {}
    if told.get("status_code"):
        raise Refused(f"{told['status_code']} {told.get('status_msg', '')}")
    return answer


def nameless(look: str) -> str:
    """Описание без имён: «Batman in dark gray suit, side view» → «dark gray suit, side view». По приметам выходит тот
    же герой."""
    parts = (" ".join(word for word in part.split() if not word[0].isupper()) for part in look.split(","))
    plain = (re.sub(r"^(?:(?:the|a|an|of|from|in|with|and|by)(?: |$))+", "", part) for part in parts)
    return ", ".join(filter(None, plain))


def _named_or_not(act: Callable, look: str):
    """``act`` с описанием героя, а не пропустило облако его имя — то же без имён."""
    try:
        return act(look)
    except Refused as exc:
        if not str(exc).startswith(_REFUSED):
            raise
        return act(nameless(look))


def _back(look: str) -> str:
    """Фон, краски которого в описании нет; есть любая — та, о которой сказано меньше."""
    words = re.findall(r"[a-z]+", look.lower())
    return min(_BACKS, key=lambda back: sum(words.count(word) for word in back[1].split()))[0]


class Artist:
    """Рисует и помнит нарисованных. Ждёт облако, поэтому звать — из своего потока."""

    def __init__(self, base: Path, log: Callable[[str], None], *, ask: Callable = _asked, run=subprocess.run) -> None:
        self._book, self._log, self._ask, self._run = base / "lamp_heroes.txt", log, ask, run
        self._lock = threading.Lock()

    def names(self) -> list:
        """Кого здесь уже рисовали, новые — в конце."""
        return [line.split("|", 2)[1] for line in self._lines()]

    def known(self, name: str) -> Optional[lux.Figure]:
        """Герой, которого уже рисовали, по имени в любой форме."""
        return next((lux.figure_of(line) for line in self._lines() if _of(line, name)), None)

    def draw(self, name: str, look: str) -> Optional[lux.Figure]:
        """Нарисовать героя: ``look`` — кто это и по чему его узнают, по-английски. Не вышло — ``None``."""
        try:
            drawn, seen = self._best(look)
        except (OSError, ValueError, KeyError, TypeError, Refused, subprocess.SubprocessError) as exc:
            self._log(f"🎨 {quoted(name)} не нарисовал: {type(exc).__name__}: {exc}")
            return None
        self._log(f"🎨 {quoted(name)}: {seen}")
        line = f"hero|{' '.join(re.split(r'[|,\s]+', name)).strip()}|{drawn}"
        self._keep(line)
        return lux.figure_of(line)

    # ---------------------------------------------------------------- как

    def _best(self, look: str) -> tuple:
        """Рисунок, в котором героя узнают, — как в наборе фигурок, без имён — и что в нём увидела зрячая модель."""
        drafts = [draft for draft in _named_or_not(self._drafts, look) if draft]
        if not drafts:
            raise ValueError("на рисунках пусто")
        try:
            best, faces, seen = _named_or_not(lambda words: self._look(words, drafts), look)
        except (OSError, ValueError, KeyError, TypeError, Refused) as exc:  # рисунок и без её слов лучше, чем никакого
            self._log(f"🎨 не разглядел: {type(exc).__name__}: {exc}")
            best, faces, seen = 0, "", []
        best = best if 0 <= best < len(drafts) else 0
        return _turned(drafts[best]) if faces == "right" else drafts[best], (
            f"{best + 1} из {len(drafts)}{f' — {seen[best]}' if best < len(seen) else ''}")

    def _drafts(self, look: str) -> list:
        """Рисунки в точках. Первые готовы — остальных ждём недолго."""
        hands = ThreadPoolExecutor(len(_STYLES), thread_name_prefix="artist")
        try:
            jobs = [hands.submit(self._drawn, look, *style) for style in _STYLES]
            with contextlib.suppress(TimeoutError):
                next((job for job in as_completed(jobs, _DRAW_S + _DOTS_S) if not job.exception()), None)
            done = wait(jobs, _LATE_S).done
        finally:
            hands.shutdown(wait=False)
        drafts = [draft for job in jobs if job in done and not job.exception() for draft in job.result()]
        if not drafts:
            raise next((job.exception() for job in jobs if job in done), TimeoutError("облако рисунков молчит"))
        return drafts

    def _drawn(self, look: str, craft: str, stuff: str, count: int) -> list:
        """Рисунки одним запросом — и сразу в точки, отдельной программой: колонке и без того есть что считать."""
        answer = self._ask("image_generation", {
            "model": "image-01", "prompt": _ORDER.format(craft=craft, stuff=stuff, look=look, back=_back(look)),
            "width": 512, "height": 512, "n": count, "response_format": "base64", "prompt_optimizer": False}, _DRAW_S)
        done = self._run(["nice", "-n", "10", sys.executable, "-X", "utf8", station_dots.__file__],
                         input=json.dumps(answer["data"]["image_base64"]).encode(), capture_output=True,
                         timeout=_DOTS_S)
        if done.returncode:
            raise ValueError(done.stderr.decode("utf-8", "replace").strip()[-160:])
        return json.loads(done.stdout)

    def _look(self, look: str, drafts: list) -> tuple:
        """Посмотреть на рисунки в точках: какой лучше (с нуля), куда герой смотрит и что видно на каждом."""
        picture = base64.b64encode(station_dots.sheet(drafts)).decode()
        said = self._ask("coding_plan/vlm", {"prompt": _LOOK.format(count=len(drafts), look=look),
                                             "image_url": f"data:image/png;base64,{picture}"}, _LOOK_S)["content"]
        told = json.loads(said[said.find("{"):said.rfind("}") + 1])
        return int(told["best"]) - 1, str(told.get("faces")), [str(one) for one in told.get("seen") or []]

    # ---------------------------------------------------------------- память

    def _lines(self) -> list:
        try:
            return self._book.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def _keep(self, line: str) -> None:
        """Запомнить героя вместо прежнего с тем же именем."""
        with self._lock:
            others = [other for other in self._lines() if not _of(other, line.split("|", 2)[1])]
            spare = self._book.with_suffix(".new")
            spare.write_text("".join(f"{one}\n" for one in [*others, line][-_KEPT:]), encoding="utf-8")
            spare.replace(self._book)


def _of(line: str, name: str) -> bool:
    """Строка набора — об этом герое."""
    words = words_of(name)
    return bool(words) and alike(words_of(line.split("|", 2)[1]), words)


def _turned(figure: str) -> str:
    """Рисунок, который смотрит вправо, — влево, как все в наборе."""
    fields = figure.split("|")
    fields[1::2] = ["/".join(row[::-1] for row in rows.split("/")) for rows in fields[1::2]]
    return "|".join(fields)


def artist_here(base: Path, log: Callable[[str], None]) -> Optional[Artist]:
    """Художник, если есть чем рисовать: ключ MiniMax."""
    return Artist(base, log) if os.environ.get(_KEY, "").strip() else None
