#!/usr/bin/env python3
"""Замер моделей имени той же программой, что стоит на колонке (``out/kws_run.x86_64``), и как она слушает: звук подряд,
шум комнаты, громкость голоса — обычная, вдвое и вчетверо тише, — и те же записи в машине, в гуле дороги.

Записи с ``--since`` модель видеть не должна — ``train.py --holdout`` с той же минутой. Ложные срабатывания считаются в
час чужого звука, идущего подряд: части ``*_test`` корпусов, ни одна модель на них не учится.
``--show`` печатает ошибки последней модели с текстом облака — на экран: в репозиторий тексты и записи не кладут.

    python evaluate.py --since 2026-12-24T06:00 out/holdout.bin
"""
import argparse
import datetime
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from train import DATA, HERE, NAME, RATE, UNKNOWN, calls, corpus, driven, read_wav, recorded

RUNNER = HERE / "out" / "kws_run.x86_64"
SURE = (0.5, 0.7, 0.8, 0.9, 0.95)
ROOM_RMS = 28.0  # шум комнаты у колонки: 13–45 RMS (замер 07.11)


def listen(model: Path, pcm: np.ndarray) -> np.ndarray:
    """Насколько слышно имя — раз в 0,1 с."""
    out = subprocess.run([str(RUNNER), str(model)], input=pcm.astype("<i2").tobytes(), capture_output=True, check=True)
    return np.array([float(line.split()[1]) for line in out.stdout.decode().splitlines()])


def in_room(voice: np.ndarray, room: np.ndarray, gain: float, rng: np.random.Generator) -> np.ndarray:
    """Голос среди шума комнаты, полсекунды до него и после."""
    edge = RATE // 2
    start = rng.integers(0, len(room) - len(voice) - 2 * edge)
    bed = room[start: start + len(voice) + 2 * edge].copy()
    bed[edge: edge + len(voice)] += voice * gain
    return np.clip(np.round(bed), -32768, 32767)


def times(scores: np.ndarray, sure: float) -> int:
    """Срабатывания; ближе 1,5 с — одно."""
    places = np.flatnonzero(scores >= sure)
    return int((np.diff(places) > 15).sum()) + 1 if len(places) else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("models", nargs="+", type=Path)
    ap.add_argument("--since", default="1970-01-01", help="записи с этого времени (UTC)")
    ap.add_argument("--show", action="store_true", help="показать ошибки последней модели")
    args = ap.parse_args()
    since = datetime.datetime.fromisoformat(args.since).replace(tzinfo=datetime.timezone.utc).timestamp()
    texts = {}
    for line in (DATA / "index.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        texts[Path(row["file"]).name] = row["text"]
    room = np.concatenate([read_wav(path) for path in sorted((DATA / "noise").glob("*.wav"))]).astype(np.float64)
    room *= ROOM_RMS / np.sqrt((room ** 2).mean())
    table = np.load(DATA / "corpus_cabin.npz")
    cabin = [table["sound"][begin:end][-60 * RATE:] for begin, end in zip(table["bounds"], table["bounds"][1:])]
    named, misses = sorted((DATA / "real" / NAME).glob("*.wav")), sorted((DATA / "miss").glob("*.wav"))
    said = calls()
    sets = {"имя, облако его записало": (named, 1.0),
            "имя, облако его потеряло": ([path for path in misses if path.name in said], 1.0),
            "имя вдвое тише": (named, 0.5), "имя вчетверо тише": (named, 0.25),
            **{f"имя в машине, гул на {above} дБ тише голоса": (named, 1.0, above) for above in (12, 6, 0)},
            "чужие фразы у колонки": (sorted((DATA / "real" / UNKNOWN).glob("*.wav")), 1.0),
            "шум без слов": ([path for path in misses if path.name not in said], 1.0)}
    titles = [f"{model.stem} {sure}" for model in args.models for sure in SURE]
    print("| имя слышно не ниже | " + " | ".join(titles) + " |")
    print("|---|" + "---|" * len(args.models) * len(SURE))
    with ThreadPoolExecutor(8) as pool:
        for title, (paths, gain, *above) in sets.items():
            paths, rng, cells = [path for path in paths if recorded(path) >= since], np.random.default_rng(0), []
            voices = [read_wav(path) for path in paths]
            sounds = [in_room(voice.astype(np.float64), room, gain, rng) for voice in voices] if not above else driven(
                [np.pad(voice, RATE // 2) for voice in voices], cabin, above[0])
            for model in args.models:
                best = np.array(list(pool.map(lambda pcm: listen(model, pcm).max(), sounds)))
                cells += [f"{(best >= sure).mean():.0%}" if len(best) else "—" for sure in SURE]
            print(f"| {title}, {len(paths)} | " + " | ".join(cells) + " |")
            wrong = best < SURE[2] if "имя" in title else best >= SURE[0]
            for index in np.flatnonzero(wrong) if args.show else ():
                print(f"    {best[index]:.2f} «{texts.get(paths[index].name, '')}»")
        tests = {"просьбы другим колонкам": "far_test", "чтение вслух": "crowd_test", "бытовые звуки": "sounds_test",
                 "просьбы другим колонкам в машине": "far_test"}
        for title, part in tests.items():
            talk, cells = np.concatenate(corpus(part)), []
            hours = len(talk) / RATE / 3600
            pieces = [talk[at: at + 121 * RATE] for at in range(0, len(talk), 120 * RATE)]
            if "машине" in title:
                pieces = driven([piece[:59 * RATE] for piece in pieces], cabin, 6.0)
                hours = sum(map(len, pieces)) / RATE / 3600
            for model in args.models:
                scores = list(pool.map(lambda pcm: listen(model, pcm), pieces))
                cells += [f"{sum(times(piece, sure) for piece in scores) / hours:.1f}" for sure in SURE]
            print(f"| ложных в час: {title}, {hours:.1f} ч | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
