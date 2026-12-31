"""Golos в Opus: указатель всех фраз в кусках ``tar`` и чтение любой из них без распаковки.

    python golos.py        → index_<кусок>.npz рядом с каждым куском, который докачан"""
import io
import json
import sys
import tarfile
from pathlib import Path

import numpy as np
import soundfile

from letters import fits, plain

HERE = Path(__file__).resolve().parent
TARS = HERE / "tar"
RATE = 16000


def index(path: Path) -> Path:
    """Где в куске лежит звук каждой фразы, сколько он длится и что в нём сказано. Кусок ещё качается (``.part``) — то, что
    уже есть: дальше он только растёт."""
    whole = path.suffix != ".part"
    target = path.with_suffix(".npz") if whole else path.with_suffix(".now.npz")
    if whole and target.exists():
        return target
    sounds, words = {}, {}
    try:
        with tarfile.open(path) as tar:
            for member in tar:
                name, _, kind = member.name.rpartition(".")
                if kind == "opus":
                    sounds[name] = (member.offset_data, member.size)
                elif kind == "json":
                    told = json.loads(tar.extractfile(member).read())
                    words[name] = (plain(told["text"]), float(told["duration"]))
    except (tarfile.ReadError, ValueError):
        if whole:
            raise
    names = [name for name in sounds if name in words and fits(words[name][0])]  # звук лежит раньше слов: он уже весь здесь
    np.savez(target, offset=np.array([sounds[name][0] for name in names], np.int64),
             size=np.array([sounds[name][1] for name in names], np.int32),
             seconds=np.array([words[name][1] for name in names], np.float32),
             text=np.array([words[name][0] for name in names]))
    print(path.name, "фраз", len(names), "из", len(sounds), "часов", round(sum(words[name][1] for name in names) / 3600, 1), flush=True)
    return target


class Phrases:
    """Фразы нескольких кусков подряд: ``phrases[номер]`` → звук int16 и текст."""

    def __init__(self, parts: list, shortest: float = 0.5, longest: float = 9.0) -> None:
        books = [(part, np.load(index(TARS / part))) for part in parts]
        self.parts = parts
        self.part = np.concatenate([np.full(len(book["size"]), number, np.int16) for number, (_, book) in enumerate(books)])
        self.offset, self.size, self.seconds, self.text = (
            np.concatenate([book[name] for _, book in books]) for name in ("offset", "size", "seconds", "text"))
        good = (self.seconds >= shortest) & (self.seconds <= longest)
        letters = np.array([len(text) for text in self.text])
        good &= letters < self.seconds * 28  # быстрее не говорят: текст не от этого звука
        for name in ("part", "offset", "size", "seconds", "text"):
            setattr(self, name, getattr(self, name)[good])
        self._open: dict = {}

    def __len__(self) -> int:
        return len(self.size)

    def __getitem__(self, number: int) -> tuple:
        part = int(self.part[number])
        if part not in self._open:
            path = TARS / self.parts[part]
            self._open[part] = open(path if path.exists() else path.with_suffix(""), "rb")  # докачан и назван как следует
        tar = self._open[part]
        tar.seek(int(self.offset[number]))
        sound, rate = soundfile.read(io.BytesIO(tar.read(int(self.size[number]))), dtype="int16")
        assert rate == RATE, rate
        return sound if sound.ndim == 1 else sound[:, 0], str(self.text[number])


if __name__ == "__main__":
    for one in sorted(TARS.glob(sys.argv[1] if len(sys.argv) > 1 else "*.tar")):
        index(one)
