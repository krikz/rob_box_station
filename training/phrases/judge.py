"""Замер программой колонки: свои просьбы, чужие фразы и шум — и что из этого она примет.

    python judge.py ../../assets/phrases/phrases.bin

* **живые** — проверочная часть Golos: люди издалека говорят «афина, громче», «салют, следующий». Имя чужого помощника здесь
  то же, что своё, — слово вокруг просьбы;
* **озвученные** — папки ``probes/*`` с файлами ``<дело>_….wav``: голоса, которых в обучении не было, в тишине и в шуме;
* **чужие** — остальные фразы той же части Golos: колонка не должна принять ни одной;
* **шум** — бытовые звуки и салон без слов (``corpora.py`` и ``cabin.py`` из ``training/kws``)."""
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from golos import Phrases

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
import station_phrases as station  # noqa: E402

TESTS = ["farfield_test_test-00000.tar", "crowd_test_test-00000.tar"]
NAMES = {"афина", "салют", "джой", "сбер"}
KWS = HERE.parent / "kws" / "data"
PROGRAM = HERE / "out" / "phrases_run.x86_64"
LISTED = station.LISTED + "".join(f"\n+{name}" for name in sorted(NAMES)).encode("cp1251")
DO = {phrase: do for do, phrase in station.ROWS}
#: На эти просьбы колонка отвечает одинаково или почти одинаково.
SAME = ({"mashina", "diagnostika"}, {"mashina", "podklyuchis"}, {"sleduyushchii", "prodolzhai"})
#: Дела, которые в списке слились с соседними.
MERGED = {"dvigatel": "mashina", "toplivo": "benzin", "avtomobil": "mashina"}


def bare(text: str) -> str:
    """Фраза без имени помощника."""
    words = text.split()
    while words and words[0] in NAMES:
        words = words[1:]
    while words and words[-1] in NAMES:
        words = words[:-1]
    return " ".join(words)


def heard(model: str, sound: np.ndarray) -> station.Heard:
    told = subprocess.run([str(PROGRAM), model, "40", str(station.WASTE)], input=LISTED + b"\0" + sound.astype("<i2").tobytes(),
                          stdout=subprocess.PIPE, check=True).stdout
    return station.understood(told.decode("utf-8"))


def clips(folder: Path) -> list:
    rows = []
    for path in sorted(folder.glob("*.wav")):
        do = path.name.split("_")[0]
        do = MERGED.get(do, do)
        if do in station.WISHES:
            with wave.open(str(path)) as clip:
                rows.append((np.frombuffer(clip.readframes(clip.getnframes()), np.int16), do))
    return rows


def noises(many: int = 1000) -> list:
    """Куски по 2–4 с из бытовых звуков и салона, тихие и громкие."""
    chance, rows = np.random.default_rng(3), []
    for name, share in (("corpus_sounds_test.npz", 0.7), ("corpus_cabin.npz", 0.3)):
        if not (KWS / name).exists():
            continue
        book = np.load(KWS / name)
        sound, bounds = book["sound"], book["bounds"]
        for _ in range(int(many * share)):
            place, size = int(chance.integers(len(bounds) - 1)), int(chance.integers(2 * 16000, 4 * 16000))
            whole = sound[bounds[place]:bounds[place + 1]]
            begin = int(chance.integers(max(len(whole) - size, 1)))
            piece = whole[begin:begin + size].astype(np.float32)
            if len(piece) > 8000 and np.abs(piece).max() > 30:
                rows.append(((piece * chance.uniform(0.05, 0.9) * 32767 / np.abs(piece).max()).astype(np.int16), ""))
    return rows


def main() -> None:
    model = sys.argv[1]
    phrases = Phrases([name for name in TESTS if (HERE / "tar" / name).exists()])
    known = [number for number, text in enumerate(phrases.text) if bare(str(text)) in DO]
    strange = [number for number, text in enumerate(phrases.text) if bare(str(text)) not in DO]
    sets = {"живые": [(phrases[number][0], DO[bare(phrases[number][1])]) for number in known]}
    sets |= {folder.name: clips(folder) for folder in sorted((HERE / "probes").glob("*")) if folder.is_dir()}
    step = max(len(strange) // 3500, 1)
    sets |= {"чужие": [(phrases[number][0], None) for number in strange[::step]], "шум": [(sound, None) for sound, _ in noises()]}
    pool = ThreadPoolExecutor(8)
    print(f"{'':26} всего   верно: ближайшая | без облака | облако думает   неверно: без облака | облако думает")
    for name, rows in sets.items():
        told = list(pool.map(lambda row: heard(model, row[0]), rows))
        right = [do is not None and (one.do == do or any({one.do, do} <= group for group in SAME))
                 for one, (_, do) in zip(told, rows)]
        line = [f"{name:26} {len(rows):5}   {100 * np.mean(right):5.1f} %"]
        for good in (True, False):
            for mark in (station.SURE, station.HASTY):
                line.append(f"{100 * np.mean([ok == good and station.sure(one, mark) for ok, one in zip(right, told)]):6.2f} %")
        print("   ".join(line), flush=True)
        if name == "чужие":
            for one, number in sorted(zip(told, strange[::step]), key=lambda row: -row[0].worth)[:12]:
                if station.sure(one, station.SURE):
                    print(f"      {one.worth:.2f} «{one.phrase}» ← «{phrases.text[number]}»")


if __name__ == "__main__":
    main()
