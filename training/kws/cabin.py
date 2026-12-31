#!/usr/bin/env python3
"""Шум салона, автобуса и улицы → ``data/corpus_cabin.npz``: из машины просят чаще всего, а в ESC-50 её почти нет.

Записи — DEMAND (Thiemann, Ito, Vincent; CC BY 4.0), копия на Hugging Face. Там они подряд, без имён: восемнадцать мест
по алфавиту, каждое — шестнадцать микрофонов в 16 кГц и столько же в 48.

    python cabin.py     # четверть часа, 0,9 ГБ; нужны pyarrow и soundfile
"""
import io
import subprocess
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import soundfile

DATA = Path(__file__).resolve().parent / "data"
SOURCE = ("https://huggingface.co/datasets/voice-biomarkers/DEMAND-acoustic-noise/resolve/main/data/"
          "train-{:05d}-of-00022.parquet")
#: Файл → номер первой записи в нём; место → номера его записей в 16 кГц. Из шестнадцати микрофонов берём каждый третий.
FIRST = {18: 460, 19: 485}
PLACES = {"bus": range(464, 480), "car": range(496, 510)}
EVERY = 3


def main() -> None:
    sound, bounds, texts = [], [0], []
    for number, first in FIRST.items():
        path = DATA / f"demand_{number}.parquet"
        if not path.exists():
            subprocess.run(["curl", "-sL", "--fail", "-o", str(path), SOURCE.format(number)], check=True)
        table = pq.read_table(path)
        for row in range(table.num_rows):
            place = next((name for name, rows in PLACES.items() if first + row in rows and (first + row) % 16 % EVERY == 0), "")
            if not place:
                continue
            wave, rate = soundfile.read(io.BytesIO(table["audio"][row].as_py()["bytes"]), dtype="float32")
            assert rate == 16000, f"запись {first + row}: {rate} Гц — порядок записей изменился"
            sound.append((wave / (np.abs(wave).max() + 1e-6) * 30000).astype(np.int16))
            bounds.append(bounds[-1] + len(wave))
            texts.append(place)
    np.savez(DATA / "corpus_cabin.npz", sound=np.concatenate(sound), bounds=np.array(bounds), texts=np.array(texts))
    print(f"{len(texts)} записей, {bounds[-1] / 16000 / 60:.0f} мин: {', '.join(sorted(set(texts)))}")


if __name__ == "__main__":
    main()
