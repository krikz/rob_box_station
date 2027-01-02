"""Записи для своей модели имени (``training/kws``): что колонка сохраняет и как узнаёт промахи облака.

* ``pos`` / ``neg`` / ``miss`` — у каждого вида свой потолок (``RBX_KWS_CAP_POS_MB`` 5, ``…_NEG_MB`` 10, ``…_MISS_MB``
  4): 09.11 общий съели «чужие» фразы (264 против 14 обращений). Файлы не удаляются — забирает их ``pull_real.sh``.
* ``miss`` — облако не записало имя, а колонку звали: имя услышала своя модель, или в ближайшие :data:`MISS_WINDOW_S`
  секунд позвали снова. Прослушать и разметить их должен человек: это сырьё.
* ``neg`` — чужая фраза, в которой модели почудилось имя (:data:`HARD`). Прочие разговоры комнаты не пишутся вовсе:
  чужой речи в обучении хватает открытых корпусов, а дома записывать её незачем. Имя слышно уверенно, а облако его не
  записало и звать снова не стали — это ``miss``: может, человек махнул рукой.
* ``index.jsonl`` — строка на файл: вид, текст облака, насколько слышно имя, чьё распознавание.
* Фраза ложится сжатой (Ogg Opus, ``station_opus``) и целиком: семь килобайт вместо семидесяти. 30.12 в машине на флешке
  было меньше 8 МБ — и из целой дороги просьб, на которых своему уху и учиться, не сохранилось ни одной.
* На ``/data`` всегда остаётся ``RBX_KWS_FREE_MB`` (3,5) свободных: обновлению и офлайн-фразам нужно место. Меньше — самые
  старые записи уступают новым: дома их полсотни, а нужнее всего те, что из машины.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import wave
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterable, Optional

from station_clock import steady
from station_keep import keep
from station_name import HEARD, LOUD_PEAK, MAYBE, RATE, in_text, loud, words_of

MISS_WINDOW_S = 15.0
#: Чужая фраза, в которой имя слышно хотя бы так, — трудная: на ней модель учится. Легче — не пишется.
HARD = 0.2
#: Столько от фразы пишется: имя — в её начале. Сжатая — целиком: в ней и просьба. Во сколько раз она короче, не меньше.
CLIP_S, WHOLE_S, PACKED = 2.4, 8.0, 6
#: Старые записи уступают место новым пачкой, не меньше стольких байт: указатель после этого переписывается целиком.
YIELD = 1 << 16
_NAMED = re.compile(r'"file": "([^"]+)"')


def _mb(name: str, default: float) -> int:
    try:
        return int(float(os.environ.get(name, str(default))) * 2**20)
    except ValueError:
        return int(default * 2**20)


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class KwsCollector:
    """Копит секунды фраз по видам; ``observe`` — на каждую фразу после STT, ``promote_misses`` — на обращение."""

    def __init__(self, folder: Path, log: Callable[[str], None], free_path: Optional[Path] = None,
                 peak: int = LOUD_PEAK, pack: Optional[Callable[[bytes], bytes]] = None) -> None:
        """``peak`` — пик, тише которого имя без слов облака — шум (``station_name.loud``); ``pack`` — сжать звук, пусто —
        не вышло. Сжимается фраза в своём потоке: это десятая доля секунды, а человек ждёт ответа."""
        self.folder, self.log, self.peak = Path(folder), log, peak
        self._pack, self._pen = pack, ThreadPoolExecutor(1) if pack else None
        self.free_path = Path(free_path) if free_path else self.folder.parent
        self.caps = {"pos": _mb("RBX_KWS_CAP_POS_MB", 5), "neg": _mb("RBX_KWS_CAP_NEG_MB", 10),
                     "miss": _mb("RBX_KWS_CAP_MISS_MB", 4)}
        self.min_free = _mb("RBX_KWS_FREE_MB", 3.5 if pack else 8)
        self.recent: deque = deque(maxlen=12)  # (время, pcm, текст, имя, провайдер) фраз без имени, ждут окно промаха
        self._used: dict = {}
        self._seq = 0
        self._full_logged: set = set()

    # ------------------------------------------------------------------ место

    def used(self, kind: str) -> int:
        if kind not in self._used:
            path = self.folder / kind
            self._used[kind] = sum(f.stat().st_size for f in path.glob("real__*")) if path.exists() else 0
        return self._used[kind]

    def _free(self) -> int:
        try:
            st = os.statvfs(self.free_path)
            return st.f_bavail * st.f_frsize
        except (OSError, AttributeError):  # Windows (тесты) — не ограничиваем
            return 1 << 40

    def _lacks(self, size: int) -> int:
        """Скольких байт не хватает, чтобы записать ``size`` и оставить свободным, сколько положено."""
        return self.min_free + size - self._free()

    def _room(self, kind: str, size: int) -> bool:
        if self.used(kind) + size > self.caps[kind]:
            reason = f"потолок {self.caps[kind] // 2**20} МБ"
        elif self._lacks(size) > sum(map(self.used, self.caps)):  # не хватит, даже если убрать все прежние
            reason = f"на диске меньше {self.min_free / 2**20:g} МБ"
        else:
            return True
        if kind not in self._full_logged:  # один раз за запуск, а не на каждую фразу
            self._full_logged.add(kind)
            self.log(f"🔑 kws: {kind} больше не копится — {reason}; забрать: training/kws/pull_real.sh")
        return False

    def _give_way(self, lacks: int) -> None:
        """Освободить столько байт: самые старые записи, чьи бы ни были, уступают новой."""
        gone: set = set()
        for path in sorted(self.folder.glob("*/real__*"), key=lambda one: one.name):  # в имени — когда записана
            if lacks <= 0:
                break
            kind, size = path.parent.name, path.stat().st_size
            self._used[kind] = self.used(kind) - size
            path.unlink()
            gone.add(f"{kind}/{path.name}")
            lacks -= size
        index = self.folder / "index.jsonl"
        if gone and index.exists():
            rows = index.read_text(encoding="utf-8", errors="replace").splitlines()  # в машине питание рвётся: строка бывает и битой
            keep(index, "".join(f"{row}\n" for row in rows if (named := _NAMED.search(row)) and named[1] not in gone))
        if gone:
            self.log(f"🔑 kws: места мало — старых записей убрано {len(gone)}")

    # ------------------------------------------------------------------ запись

    def save(self, kind: str, chunk: bytes, meta: dict) -> str:
        """Фразу — на флешку. Ответ — её имя там, пусто — места нет."""
        if not self._room(kind, len(chunk) // (PACKED if self._pack else 1)):
            return ""
        self._seq += 1  # несколько промахов пишутся в одну миллисекунду — имя не должно совпасть
        now = time.time()
        name = f"real__{int(now * 1000)}_{self._seq}"
        job = (kind, name, chunk, {"at": round(now, 1), **meta})
        if self._pen:
            self._pen.submit(self._write, *job)
        else:
            self._write(*job)
        return name

    def _write(self, kind: str, name: str, chunk: bytes, meta: dict) -> None:
        try:
            small = self._pack(chunk) if self._pack else b""
            name, data = (f"{name}.ogg", small) if small else (f"{name}.wav", wav_bytes(chunk[:int(RATE * CLIP_S) * 2]))
            if (lacks := self._lacks(len(data))) > 0:
                self._give_way(max(lacks, YIELD))
            (self.folder / kind).mkdir(parents=True, exist_ok=True)
            (self.folder / kind / name).write_bytes(data)
            self._used[kind] = self.used(kind) + len(data)
            with open(self.folder / "index.jsonl", "a", encoding="utf-8") as idx:
                idx.write(json.dumps({"file": f"{kind}/{name}", "kind": kind, **meta}, ensure_ascii=False) + "\n")
        except OSError as exc:
            self.log(f"kws: пример не сохранён: {exc}")

    def close(self) -> None:
        """Дописать начатое."""
        if self._pen:
            self._pen.shutdown()

    def _head(self, pcm: bytes) -> bytes:
        """Начало фразы вместе с запасом до неё — там имя."""
        return pcm[: int(RATE * (WHOLE_S if self._pack else CLIP_S)) * 2]

    def observe(self, pcm: bytes, text: str, wake_words: Iterable[str], name: float = 0.0, provider: str = "",
                now: Optional[float] = None) -> str:
        """Фраза после STT → ``pos``/``miss``/``pending`` (ждёт окно промаха)/пусто. ``neg`` пишет :meth:`settle`."""
        now = steady() if now is None else now
        self.settle(now)
        where = in_text(text, wake_words)
        meta = {"text": text, "name": round(name, 3), "stt": provider}
        if where == "start":
            return "pos" if self.save("pos", self._head(pcm), meta) else ""
        if where == "inside":
            return ""  # где имя — без меток времени STT не знаем
        if where == "empty" and name >= MAYBE and loud(pcm, self.peak):
            return "miss" if self.save("miss", self._head(pcm), {**meta, "why": "no_text"}) else ""
        # «чужое» ждёт окно промаха: пришло обращение — это была попытка позвать (miss), не пришло — neg
        self.recent.append((now, pcm, text, name, provider))
        return "pending"

    def unheard(self, pcm: bytes, name: float, wish: str = "") -> None:
        """Звали, а облако молчало: что сказали, разберёт человек; ``wish`` — что разобрало своё ухо. На этих фразах и
        учатся слова, понятные без облака: дома, на хорошей связи, их ни шума машины, ни таких просьб нет."""
        self.save("pos", self._head(pcm), {"text": "", "name": round(name, 3), "why": "no_cloud", "own": wish})

    def settle(self, now: Optional[float] = None, window: float = MISS_WINDOW_S) -> None:
        """Фразы старше окна промаха без обращения следом — чужие: трудные записываются, прочие забываются."""
        now = steady() if now is None else now
        while self.recent and now - self.recent[0][0] > window:
            _t, pcm, text, name, provider = self.recent.popleft()
            if words_of(text) and name >= HARD:
                kind, why = ("miss", {"why": "heard"}) if name >= HEARD else ("neg", {})
                self.save(kind, self._head(pcm), {"text": text, "name": round(name, 3), "stt": provider, **why})

    def promote_misses(self, now: Optional[float] = None, window: float = MISS_WINDOW_S) -> int:
        """Колонку позвали: фразы за ``window`` секунд до этого, где имя слышно (:data:`HARD`), а облако его не
        записало, — вероятные промахи. Прочие — разговор: его не пишем.

        Сюда же попадает сама фраза ``now``, если имя в ней узнал код, а не облако. Возвращает, сколько было попыток
        до удачной (для лога «вейк с N-й попытки»): она сама — не попытка.
        """
        now = steady() if now is None else now
        self.settle(now, window)
        tries = [r for r in self.recent if 0 <= now - r[0] <= window and (r[3] >= HARD or r[0] == now)]
        self.recent.clear()
        for at, pcm, text, name, provider in tries:
            self.save("miss", self._head(pcm), {"text": text, "name": round(name, 3), "stt": provider,
                                                "why": "before_wake", "gap_s": round(now - at, 1)})
        return sum(at < now for at, *_ in tries)
