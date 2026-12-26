#!/usr/bin/env python3
"""Чужие звуки — открытые корпуса → ``data/corpus_<часть>.npz``:

* ``far``, ``crowd`` — Golos Сбера (https://www.openslr.org/114): просьбы умным колонкам издалека (12,7 ч) и чтение
  вслух (3,9 ч);
* ``sounds`` — ESC-50 (https://github.com/karolpiczak/ESC-50, CC BY-NC): две тысячи бытовых звуков по 5 с — звонки,
  птицы, посуда, шаги (2,8 ч).

До 26.12 «чужим» для модели были сорок озвученных слов, и за имя сходило всё, что на них не похоже, — даже птичья трель.
Качается 2,1 ГБ, в репозиторий ничего из этого не кладётся. Части ``*_test`` в обучение не идут: на них считаются ложные
срабатывания. Своя музыка — файлами в ``data/music``, её берёт сам ``train.py``.

    python corpora.py
"""
import io
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf
import torch
import torchaudio

HERE = Path(__file__).resolve().parent
RATE = 16000
SOURCE = "https://huggingface.co/datasets/bond005/sberdevices_golos_{}/resolve/main/data/{}"
FAR, CROWD = "100h_farfield", "10h_crowd"
PARTS = {
    "far_test": (FAR, "test-00000-of-00001-7fb58d4cda8ff9fe.parquet"),
    "far_0": (FAR, "validation-00000-of-00001-fd7b65d8512dcdb5.parquet"),
    "far_1": (FAR, "train-00000-of-00003-066abd799f2fa68d.parquet"),
    "far_2": (FAR, "train-00001-of-00003-5a54f288ebe5fa98.parquet"),
    "far_3": (FAR, "train-00002-of-00003-d00e7bb216665874.parquet"),
    "crowd_test": (CROWD, "validation-00000-of-00001-58253c41d3f63473.parquet"),
    "crowd_0": (CROWD, "train-00000-of-00003-85be0fb4b3de87ab.parquet"),
}
SOUNDS = "https://github.com/karolpiczak/ESC-50/archive/refs/heads/master.zip"


def fetch(url: str, name: str) -> Path:
    path = HERE / "data" / "corpora" / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        loading = path.with_suffix(".part")
        urllib.request.urlretrieve(url, loading)
        loading.rename(path)
    return path


def read(source) -> np.ndarray:
    """Любой звуковой файл → 16 кГц моно, int16."""
    wav, rate = sf.read(source, dtype="float32", always_2d=True)
    wav = torch.from_numpy(wav.mean(1))
    if rate != RATE:
        wav = torchaudio.functional.resample(wav, rate, RATE)
    return (wav.clamp(-1, 1) * 32767).to(torch.int16).numpy()


def speech(part: str):
    """(звук, текст) фраз Golos."""
    source = fetch(SOURCE.format(*PARTS[part]), f"{part}.parquet")
    for batch in pq.ParquetFile(source).iter_batches(batch_size=64, columns=["audio", "transcription"]):
        for row in batch.to_pylist():
            yield read(io.BytesIO(row["audio"]["bytes"])), row["transcription"] or ""


def sounds(test: bool):
    """(звук, пусто) записей ESC-50: имя файла начинается с номера доли, пятая — для проверки."""
    with zipfile.ZipFile(fetch(SOUNDS, "esc50.zip")) as archive:
        for name in sorted(archive.namelist()):
            if name.endswith(".wav") and name.rsplit("/", 1)[1].startswith("5") == test:
                yield read(io.BytesIO(archive.read(name))), ""


def main() -> None:
    parts = {part: speech(part) for part in PARTS} | {"sounds_test": sounds(True), "sounds": sounds(False)}
    for part, rows in parts.items():
        target = HERE / "data" / f"corpus_{part}.npz"
        if target.exists():
            continue
        waves, texts = zip(*rows)
        bounds = np.cumsum([0, *map(len, waves)])
        np.savez(target, sound=np.concatenate(waves), bounds=bounds, texts=np.array(texts))
        print(f"{part}: {len(waves)} записей, {bounds[-1] / RATE / 3600:.1f} ч", flush=True)


if __name__ == "__main__":
    main()
