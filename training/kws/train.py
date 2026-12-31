#!/usr/bin/env python3
"""Обучение модели имени (DS-CNN на log-mel, окно 1 с) → ``out/kws_model.bin`` для ``kws_run``.

Примеры собираются пачками прямо на видеокарте, каждый раз новые: слово в случайном месте окна, скорость, эхо комнаты,
шум, громкость; после имени часто звучит чужая речь — в жизни за ним сразу идёт просьба. Чужие примеры — корпуса речи и
звуков (``corpora.py``), своя музыка, записи колонки, похожие слова (``synth.py``) и трудные места корпусов, где модели
почудилось имя: они ищутся заново по ходу обучения.

Живые записи (``pull_real.sh``): ``data/real/igorek``, ``data/real/_unknown_``, ``data/miss``. Промахи размечает
человек: ``data/calls.txt`` — имена файлов из ``miss``, где колонку и правда звали; остальные считаются шумом комнаты.

    python train.py --holdout 2026-12-24T06:00   # записи с этой минуты — только в проверку: честный замер
    python train.py                              # на всех записях — модель для колонки
"""
import argparse
import datetime
import json
import struct
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import torchaudio
import yaml

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
RATE = WINDOW = 16000  # окно модели — секунда
N_MELS, N_FFT, HOP = 40, 400, 160  # 25 мс окно, 10 мс шаг
SILENCE, UNKNOWN, NAME = "_silence_", "_unknown_", "igorek"
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"  # без видеокарты — только проверить, что запускается
#: Из чего пачка: имя, тишина и слова команд — остальное чужое; из чего чужое: трудное — всё, что осталось.
SHARES = {NAME: 0.24, "stop": 0.05, "louder": 0.04, "quieter": 0.04, SILENCE: 0.07}
STRANGERS = {"speech": 0.3, "real": 0.18, "near": 0.12, "other": 0.12}
MINE_EVERY = 1000
SURE = (0.5, 0.8, 0.9, 0.95)


def _bytes() -> tuple:
    """Таблицы μ-law: отсчёт → байт и байт → отсчёт. Восемь бит вместо шестнадцати — и записей помещается вдвое больше, а
    шум от этого на 38 дБ тише звука: под речью и так есть чему шуметь."""
    sample = np.arange(-32768, 32768, dtype=np.float32) / 32768
    code = np.sign(sample) * np.log1p(255 * np.abs(sample)) / np.log(256)
    back = (np.arange(256, dtype=np.float32) - 128) / 127
    return np.round(code * 127 + 128).astype(np.uint8), np.sign(back) * (256 ** np.abs(back) - 1) / 255


class Clips:
    """Записи одного вида на видеокарте: звук подряд, начала и длины."""

    def __init__(self, waves: list) -> None:
        waves = [wave for wave in waves if len(wave) > RATE // 20]
        self.length = torch.tensor([len(wave) for wave in waves], device=DEVICE)
        self.start = torch.cumsum(self.length, 0) - self.length
        pack, back = _bytes()
        sound = np.concatenate([pack[wave.astype(np.int32) + 32768] for wave in waves])
        self.sound, self.back = torch.from_numpy(sound).to(DEVICE), torch.from_numpy(back).float().to(DEVICE)

    def __len__(self) -> int:
        return len(self.length)

    def pick(self, count: int) -> torch.Tensor:
        return torch.randint(len(self), (count,), device=DEVICE)

    def cut(self, index: torch.Tensor, begin: torch.Tensor, speed: torch.Tensor) -> torch.Tensor:
        """Окна [записи, WINDOW] с отсчёта ``begin`` на скорости ``speed``; до начала записи и после конца — ноль."""
        place = begin[:, None] + torch.arange(WINDOW, device=DEVICE)[None] * speed[:, None]
        left = torch.floor(place).long()
        length = self.length[index][:, None]
        address = self.start[index][:, None] + left.clamp(min=0).minimum(length - 2)
        first, second = self.back[self.sound[address].int()], self.back[self.sound[address + 1].int()]
        return (first + (second - first) * (place - left)) * ((left >= 0) & (left + 1 < length))

    def anywhere(self, count: int) -> torch.Tensor:
        """Случайные окна: треть — от начала записи (так фразу слушает колонка), прочие — откуда угодно."""
        index = self.pick(count)
        room = (self.length[index] - WINDOW).clamp(min=0)
        begin = torch.where(uniform(count, 0, 1) < 0.35, uniform(count, -4000, 1600), uniform(count, 0, 1) * room)
        return self.cut(index, begin, uniform(count, 0.88, 1.14))


def uniform(count: int, low: float, high: float) -> torch.Tensor:
    return torch.rand(count, device=DEVICE) * (high - low) + low


def level(x: torch.Tensor) -> torch.Tensor:
    return x.pow(2).mean(-1, keepdim=True).sqrt() + 1e-6


def read_wav(path: Path) -> np.ndarray:
    """WAV колонки: заголовок 44 байта, дальше s16le 16 кГц моно."""
    return np.frombuffer(path.read_bytes()[44:], dtype="<i2")


def onset(wave: np.ndarray) -> int:
    """Отсчёт, с которого в записи звучит голос: до него — запас тишины, у каждой записи свой."""
    frames = wave[: len(wave) // 480 * 480].reshape(-1, 480).astype(np.float32)
    levels = np.sqrt((frames ** 2).mean(1))
    return 480 * int(np.argmax(levels >= 0.2 * np.quantile(levels, 0.9)))


def recorded(path: Path) -> float:
    """Когда записано: имя файла — ``real__<миллисекунды>_<номер>.wav``."""
    return int(path.stem.split("__")[1].split("_")[0]) / 1000


def reverb(x: torch.Tensor, share: float = 0.45) -> torch.Tensor:
    """Эхо комнаты: у доли примеров — свёртка с затухающим шумом, затухание и громкость эха у каждого свои."""
    pick = torch.nonzero(torch.rand(len(x), device=DEVICE) < share).flatten()
    count, length = len(pick), 6400
    fade = torch.exp(-torch.arange(length, device=DEVICE)[None] / RATE / uniform(count, 0.015, 0.12)[:, None])
    tail = torch.randn(count, length, device=DEVICE) * fade
    tail[:, :32] = 0
    tail = tail / (tail.pow(2).sum(-1, keepdim=True).sqrt() + 1e-6) * uniform(count, 0.1, 1.1)[:, None]
    tail[:, 0] = 1.0
    size = WINDOW + length
    out = x.clone()
    out[pick] = torch.fft.irfft(torch.fft.rfft(x[pick], size) * torch.fft.rfft(tail, size), size)[:, :WINDOW]
    return out


def hiss(count: int) -> torch.Tensor:
    """Белый, розовый и «красный» шум поровну."""
    spectrum = torch.fft.rfft(torch.randn(count, WINDOW, device=DEVICE))
    tilt = torch.randint(3, (count, 1), device=DEVICE) * 0.5
    return torch.fft.irfft(spectrum / torch.arange(spectrum.shape[1], device=DEVICE).clamp(min=1)[None] ** tilt, WINDOW)


def rumble(count: int) -> torch.Tensor:
    """Гул дороги: чем выше, тем тише, а поверх — ноты двигателя. Салонов в записи один, а машин много."""
    spectrum = torch.fft.rfft(torch.randn(count, WINDOW, device=DEVICE))
    hertz = torch.arange(spectrum.shape[1], device=DEVICE).clamp(min=1)[None].float()
    corner, slope = uniform(count, 25, 160)[:, None], uniform(count, 0.8, 1.9)[:, None]
    noise = torch.fft.irfft(spectrum / (1 + (hertz / corner) ** slope), WINDOW)
    time_s = torch.arange(WINDOW, device=DEVICE)[None] / RATE
    engine, first = torch.zeros_like(noise), uniform(count, 25, 115)[:, None]
    for number in range(1, 7):
        phase = uniform(count, 0, 6.28)[:, None]
        engine += torch.sin(6.2832 * first * number * time_s + phase) * uniform(count, 0, 1)[:, None] / number
    return noise / level(noise) + engine / level(engine) * uniform(count, 0, 0.9)[:, None]


class Tone:
    """Микрофон и корпус колонки: одни частоты громче, другие тише, низ срезан — у каждого примера по-своему."""

    POINTS = (60, 150, 300, 600, 1200, 2400, 4800, 8000)

    def __init__(self) -> None:
        hertz = np.arange(WINDOW // 2 + 1)
        place = np.interp(np.log(np.maximum(hertz, 1)), np.log(self.POINTS), np.arange(len(self.POINTS)))
        low = np.minimum(place.astype(int), len(self.POINTS) - 2)
        bank = np.zeros((len(hertz), len(self.POINTS)), dtype=np.float32)
        bank[np.arange(len(hertz)), low] = 1 - (place - low)
        bank[np.arange(len(hertz)), low + 1] += place - low
        self.bank = torch.from_numpy(bank).to(DEVICE)
        self.hertz = torch.from_numpy(hertz.astype(np.float32)).to(DEVICE)[None]

    def __call__(self, x: torch.Tensor) -> torch.Tensor:
        size = len(x)
        curve = torch.randn(size, len(self.POINTS), device=DEVICE) * uniform(size, 0, 5)[:, None]
        cut = uniform(size, 0, 260)[:, None] * (torch.rand(size, 1, device=DEVICE) < 0.6)
        gain = 10 ** (curve @ self.bank.T / 20) * self.hertz / (self.hertz + cut + 1e-3)
        return torch.fft.irfft(torch.fft.rfft(x) * gain, WINDOW)


class Cabin:
    """Салон машины: записи (``cabin.py``) пополам с гулом, который собирает :func:`rumble`. Последняя минута каждой записи —
    только в проверку."""

    def __init__(self) -> None:
        table = np.load(DATA / "corpus_cabin.npz")
        sound, bounds = table["sound"], table["bounds"]
        waves = [sound[begin:end] for begin, end in zip(bounds, bounds[1:])]
        self.clips, self.held = Clips([wave[:-60 * RATE] for wave in waves]), [wave[-60 * RATE:] for wave in waves]

    def anywhere(self, count: int) -> torch.Tensor:
        recorded = self.clips.anywhere(count)
        return torch.where(torch.rand(count, 1, device=DEVICE) < 0.5, recorded / level(recorded), rumble(count))


class Mixer:
    """Все записи по видам и сборка пачки примеров."""

    def __init__(self, labels: list, real_share: float, holdout: float) -> None:
        self.labels, self.real_share = labels, real_share
        said, misses = calls(), sorted((DATA / "miss").glob("*.wav"))
        names = sorted((DATA / "real" / NAME).glob("*.wav")) + [path for path in misses if path.name in said]
        others = sorted((DATA / "real" / UNKNOWN).glob("*.wav"))
        self.held_names = [read_wav(path) for path in names if recorded(path) >= holdout]
        self.held_others = [read_wav(path) for path in others if recorded(path) >= holdout]
        spoken = [read_wav(path) for path in names if recorded(path) < holdout]
        spoken = [wave for wave in spoken if len(wave) > RATE // 2]
        self.names, self.onset = Clips(spoken), torch.tensor([onset(wave) for wave in spoken], device=DEVICE)
        self.others = Clips([read_wav(path) for path in others if recorded(path) < holdout])
        room = [read_wav(path) for path in misses if path.name not in said and recorded(path) < holdout]
        self.room = Clips(room + [read_wav(path) for path in (DATA / "noise").glob("*.wav")])
        table = np.load(DATA / "synth.npz")
        sound, bounds, kinds = table["sound"], table["bounds"], table["kinds"]
        self.voiced = {kind: Clips([sound[bounds[i]:bounds[i + 1]] for i in np.flatnonzero(kinds == kind)])
                       for kind in np.unique(kinds)}
        self.speech = Clips([wave for part in parts() for wave in corpus(part)] + music())
        self.cabin, self.tone = Cabin(), Tone()
        self.hard = None  # (запись, отсчёт) мест корпуса, где модель слышит имя, — кладёт :func:`mine`
        print(f"живые: имя {len(self.names)}, чужие {len(self.others)}, шум {len(self.room)}; отложено "
              f"{len(self.held_names)}/{len(self.held_others)}; озвучка {sum(map(len, self.voiced.values()))}; корпус "
              f"{int(self.speech.length.sum()) / RATE / 3600:.1f} ч", flush=True)

    def said_names(self, count: int) -> torch.Tensor:
        """Имя в окне целиком, на разных местах: микрофон слушают подряд, и такое окно найдётся всегда. Окна без
        начала слова («…горёк») в примеры не идут: на них модель училась отзываться на «ларёк» и «пузырёк»."""
        real = int(count * self.real_share)
        index = self.names.pick(real)
        live = self.names.cut(index, self.onset[index] - uniform(real, 0, 0.3 * RATE), uniform(real, 0.9, 1.12))
        clips, count = self.voiced["name"], count - real
        index, speed = clips.pick(count), uniform(count, 0.85, 1.2)
        spare = (WINDOW * speed - clips.length[index].clamp(max=int(0.8 * RATE))).clamp(min=0)
        voiced = clips.cut(index, -uniform(count, 0, 1) * spare, speed)
        return torch.cat([live, self.with_talk(voiced)])

    def said(self, kind: str, count: int) -> torch.Tensor:
        """Озвученное слово или фраза в случайном месте окна."""
        clips = self.voiced[kind]
        index, speed = clips.pick(count), uniform(count, 0.85, 1.2)
        spare = (WINDOW * speed - clips.length[index]).clamp(min=0)
        return self.with_talk(clips.cut(index, -uniform(count, 0, 1) * spare, speed))

    def with_talk(self, x: torch.Tensor, share: float = 0.6) -> torch.Tensor:
        """В тихих местах окна у доли примеров звучит чужая речь: слово редко сказано одно."""
        quiet = (F.max_pool1d(x[:, None].abs(), 801, 1, 400) < 1e-3).float()
        quiet = F.avg_pool1d(quiet, 401, 1, 200)[:, 0]
        talk = self.speech.anywhere(len(x))
        gain = level(x) / level(talk) * 10 ** (uniform(len(x), -18, 3)[:, None] / 20)
        return x + talk * gain * quiet * (uniform(len(x), 0, 1)[:, None] < share)

    def strangers(self, count: int) -> torch.Tensor:
        parts = {kind: int(count * share) for kind, share in STRANGERS.items()}
        live = self.others.pick(parts["real"])
        x = [self.speech.anywhere(parts["speech"]),
             self.others.cut(live, uniform(len(live), -4000, 5000), uniform(len(live), 0.9, 1.12)),
             self.said("near", parts["near"]), self.said("other", parts["other"])]
        rest = count - sum(parts.values())
        if self.hard is None:
            return torch.cat([*x, self.speech.anywhere(rest)])
        row = torch.randint(len(self.hard[0]), (rest,), device=DEVICE)
        begin = self.hard[1][row] + uniform(rest, -1600, 1600)
        return torch.cat([*x, self.speech.cut(self.hard[0][row], begin, uniform(rest, 0.92, 1.08))])

    def batch(self, size: int) -> tuple:
        counts = {kind: int(size * share) for kind, share in SHARES.items()}
        counts[UNKNOWN] = size - sum(counts.values())
        make = {NAME: self.said_names, UNKNOWN: self.strangers,
                SILENCE: lambda count: torch.zeros(count, WINDOW, device=DEVICE)}
        x = torch.cat([make[kind](count) if kind in make else self.said(kind, count) for kind, count in counts.items()])
        y = torch.cat([torch.full((count,), self.labels.index(kind), device=DEVICE) for kind, count in counts.items()])
        return self.in_the_room(reverb(x), y == self.labels.index(SILENCE)), y

    #: Из чего шум под речью: комната, чужой разговор вдали и салон машины, остальное — шипение. На сколько дБ он тише речи:
    #: дома и в машине — там гул почти весь ниже голоса, и громче голоса он ещё не прячет слов. Доля примеров со своим
    #: микрофоном: у остальных он такой, каким записан.
    SOUNDS, ROOM_DB, CABIN_DB, TONED = (0.26, 0.1, 0.32), (4, 34), (-6, 25), 0.5

    def in_the_room(self, x: torch.Tensor, silence: torch.Tensor) -> torch.Tensor:
        """Шум комнаты, чужой разговор вдали, салон машины или шипение — под речью и вместо неё; громкость — любая."""
        size, which = len(x), torch.rand(len(x), 1, device=DEVICE)
        silence = silence[:, None]
        room, talk, ride = (sum(self.SOUNDS[:number]) for number in (1, 2, 3))
        noise = hiss(size)
        for sound, place in ((self.cabin.anywhere(size), which < ride), (self.speech.anywhere(size), (which < talk) & ~silence),
                             (self.room.anywhere(size), which < room)):
            noise = torch.where(place, sound / level(sound), noise)
        driving = ((which >= talk) & (which < ride))[:, 0]
        above = torch.where(driving, uniform(size, *self.CABIN_DB), uniform(size, *self.ROOM_DB))
        x = x + noise / level(noise) * torch.where(silence, 1.0, level(x) * 10 ** (-above[:, None] / 20))
        x = torch.where(torch.rand(size, 1, device=DEVICE) < self.TONED, self.tone(x), x)
        x = x / (x.abs().amax(-1, keepdim=True) + 1e-6) * 10 ** uniform(size, -2.0, -0.05)[:, None]
        return torch.round(x * 32768).clamp(-32768, 32767) / 32768


def calls() -> set:
    """Промахи облака, где колонку и правда звали, — разметил человек."""
    path = DATA / "calls.txt"
    return set(path.read_text(encoding="utf-8").split()) if path.exists() else set()


def parts() -> list:
    """Части корпусов, на которых учимся: какие скачаны."""
    return [part for part in ("far_0", "far_1", "far_2", "far_3", "crowd_0", "sounds")
            if (DATA / f"corpus_{part}.npz").exists()]


def corpus(part: str) -> list:
    """Фразы корпуса, в которых нет «игор…»."""
    table = np.load(DATA / f"corpus_{part}.npz")
    sound, bounds, texts = table["sound"], table["bounds"], table["texts"]
    return [sound[bounds[i]:bounds[i + 1]] for i in range(len(texts)) if "игор" not in str(texts[i]).lower()]


def music() -> list:
    """Своя музыка (``data/music``, любые файлы) кусками по 5 с: песни рядом с колонкой звучат чаще, чем говорят."""
    from corpora import read  # noqa: PLC0415

    tracks = [read(path) for path in sorted((DATA / "music").glob("*"))]
    return [track[at: at + 5 * RATE] for track in tracks for at in range(0, len(track) - RATE, 5 * RATE)]


class Features(nn.Module):
    """log-mel минус среднее по времени — то же считает ``kws_run.c``.

    ``throat`` — длина голосового тракта примера: частоты растянуты или сжаты, и один голос звучит чужим — женским,
    детским, басом. Живых записей имени две сотни, и почти все — одного человека."""

    def __init__(self) -> None:
        super().__init__()
        self.register_buffer("hann", torch.hann_window(N_FFT, periodic=True))
        bank = torchaudio.functional.melscale_fbanks(N_FFT // 2 + 1, 20.0, RATE / 2 - 400, N_MELS, RATE)
        self.register_buffer("bank", bank)

    def forward(self, wav: torch.Tensor, throat: "torch.Tensor | None" = None) -> torch.Tensor:
        power = torch.fft.rfft(wav.unfold(-1, N_FFT, HOP) * self.hann).abs() ** 2  # [записи, кадры, частоты]
        if throat is not None:
            place = (torch.arange(power.shape[-1], device=wav.device)[None] * throat[:, None]).clamp(max=N_FFT // 2 - 1)
            low = place.long()[:, None].expand_as(power)
            power = torch.lerp(power.gather(-1, low), power.gather(-1, low + 1), (place - place.long())[:, None])
        x = torch.log(power @ self.bank + 1e-6).transpose(1, 2)
        return (x - x.mean(-1, keepdim=True)).unsqueeze(1)


class DSCNN(nn.Module):
    """Маленькая DS-CNN: первый слой 5×5 с шагом 2 и блоки «по каналам 3×3, потом точечно».

    Блок — ``[каналы, шаг, размах]``. Размах раздвигает ядро по времени (1, 2, 4…): без него сеть видела звук кусками
    по 0,2 с и не отличала «игорёк» от тех же слогов вразброс, с ним последний блок видит всё слово. Счёта это не
    прибавляет."""

    def __init__(self, classes: int, stem: int, blocks: list) -> None:
        super().__init__()
        first = nn.Conv2d(1, stem, 5, stride=2, padding=2, bias=False)
        self.stem = nn.Sequential(first, nn.BatchNorm2d(stem), nn.ReLU())
        layers, before = [], stem
        for width, stride, spread in blocks:
            layers += [nn.Conv2d(before, before, 3, stride=stride, padding=(1, spread), dilation=(1, spread),
                                 groups=before, bias=False), nn.BatchNorm2d(before), nn.ReLU(),
                       nn.Conv2d(before, width, 1, bias=False), nn.BatchNorm2d(width), nn.ReLU()]
            before = width
        self.body = nn.Sequential(*layers)
        self.head = nn.Linear(before, classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.head(self.body(self.stem(x)).mean((2, 3)))


def masked(x: torch.Tensor) -> torch.Tensor:
    """У трети примеров закрыта полоса частот, у трети — кусок времени: модель не держится за одну примету."""
    for size, axis in ((6, 2), (14, 3)):
        begin = torch.randint(x.shape[axis] - size, (len(x), 1), device=DEVICE)
        width = torch.randint(1, size + 1, (len(x), 1), device=DEVICE) * (torch.rand(len(x), 1, device=DEVICE) < 0.35)
        line = torch.arange(x.shape[axis], device=DEVICE)[None]
        hidden = (line >= begin) & (line < begin + width)
        x = x.masked_fill(hidden[:, None, :, None] if axis == 2 else hidden[:, None, None], 0.0)
    return x


@torch.no_grad()
def name_heard(model: nn.Module, feats: nn.Module, clips: Clips, hop: int, label: int) -> tuple:
    """Окна всех записей с шагом ``hop``: (запись, отсчёт, вероятность имени)."""
    places = [np.arange(0, max(0, length - WINDOW) + 1, hop) for length in clips.length.tolist()]
    index = torch.from_numpy(np.repeat(np.arange(len(places)), [len(place) for place in places])).to(DEVICE)
    begin = torch.from_numpy(np.concatenate(places)).float().to(DEVICE)
    model.eval()
    scores = [torch.softmax(model(feats(clips.cut(i, b, torch.ones_like(b)))), -1)[:, label]
              for i, b in zip(index.split(512), begin.split(512))]
    return index, begin, torch.cat(scores)


def mine(model: nn.Module, feats: nn.Module, mixer: Mixer) -> None:
    index, begin, scores = name_heard(model, feats, mixer.speech, 2400, mixer.labels.index(NAME))
    top = torch.topk(scores, 6000).indices
    mixer.hard = (index[top], begin[top])


def road(count: int, seed: int) -> np.ndarray:
    """Гул для проверки: шины и ветер до двух килогерц — громкость единица."""
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(count).astype(np.float32))
    hertz = np.arange(len(spectrum)) * RATE / count
    noise = np.fft.irfft(spectrum / (1 + (np.maximum(hertz, 20) / 120) ** 1.1), count)
    return noise / np.sqrt((noise ** 2).mean())


def driven(waves: list, cabin: list, above: float) -> list:
    """Те же записи в машине: гул слабее голоса на ``above`` дБ. Через одну — настоящий салон и :func:`road`."""
    out = []
    for number, wave in enumerate(waves):
        voice = wave.astype(np.float32)
        if number % 2:
            noise = road(len(wave), number)
        else:
            ride = cabin[number // 2 % len(cabin)]
            begin = (number * 7919) % (len(ride) - len(wave))
            noise = ride[begin:begin + len(wave)].astype(np.float32)
            noise /= np.sqrt((noise ** 2).mean()) + 1
        loud = np.sqrt(np.sort(voice ** 2)[len(voice) // 2:].mean())
        mixed = voice + noise * loud * 10 ** (-above / 20)
        out.append((mixed * min(1.0, 32000 / np.abs(mixed).max())).astype(np.int16))
    return out


def heard_in(model: nn.Module, feats: nn.Module, waves: list, label: int) -> str:
    """Доля фраз, где имя слышно хотя бы в одном окне: пороги 0,5 / 0,8 / 0,9 / 0,95."""
    if not waves:
        return "—"
    # полсекунды тишины по краям: микрофон слушает подряд, и слово проходит через все места окна
    index, _, scores = name_heard(model, feats, Clips([np.pad(wave, RATE // 2) for wave in waves]), RATE // 10, label)
    best = torch.zeros(len(waves), device=DEVICE).scatter_reduce(0, index, scores, "amax")
    return " / ".join(f"{(best >= sure).float().mean():.1%}" for sure in SURE)


def false_per_hour(model: nn.Module, feats: nn.Module, waves: list, label: int) -> str:
    """Сколько раз в час чужой речи, идущей подряд, модели почудится имя; срабатывания ближе 1,5 с — одно."""
    talk = np.concatenate(waves)
    _, begin, scores = name_heard(model, feats, Clips([talk]), RATE // 10, label)
    counts = []
    for sure in SURE:
        places = begin[scores >= sure]
        counts.append(int((places.diff() > 1.5 * RATE).sum()) + 1 if len(places) else 0)
    return " / ".join(f"{count / (len(talk) / RATE / 3600):.1f}" for count in counts)


def export(model: nn.Module, labels: list, stem: int, blocks: list, path: Path) -> None:
    """Веса для ``kws_run``: ``KWS2``, int32 [классы, полосы, окно, шаг, кадры, частота, каналы первого слоя, блоков],
    int32 [каналы, шаг, размах] каждого блока, float32 — окно Ханна, банк mel, первый слой, блоки, выход (BatchNorm
    слит в свёртки), int32 — длина меток и сами метки через ``\\n``."""
    state = {key: value.detach().float().cpu() for key, value in model.state_dict().items()}

    def folded(conv: str, norm: str) -> list:
        scale = state[f"{norm}.weight"] / torch.sqrt(state[f"{norm}.running_var"] + 1e-5)
        bias = state[f"{norm}.bias"] - state[f"{norm}.running_mean"] * scale
        return [state[f"{conv}.weight"] * scale.view(-1, 1, 1, 1), bias]

    parts = [Features().hann, Features().bank, *folded("stem.0", "stem.1")]
    for layer in range(0, 6 * len(blocks), 3):
        parts += folded(f"body.{layer}", f"body.{layer + 1}")
    parts += [state["head.weight"], state["head.bias"]]
    text = "\n".join(labels).encode("utf-8")
    frames = 1 + (WINDOW - N_FFT) // HOP
    path.parent.mkdir(exist_ok=True)
    with open(path, "wb") as out:
        out.write(b"KWS2" + struct.pack("<8i", len(labels), N_MELS, N_FFT, HOP, frames, RATE, stem, len(blocks)))
        out.write(b"".join(struct.pack("<3i", *block) for block in blocks))
        for part in parts:
            out.write(part.numpy().astype("<f4").tobytes())
        out.write(struct.pack("<i", len(text)) + text)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--holdout", default="", help="записи с этого времени (UTC) — только в проверку")
    ap.add_argument("--out", type=Path, default=HERE / "out" / "kws_model.bin")
    ap.add_argument("--set", nargs="*", default=[], metavar="ключ=число", help="поправить train из config.yaml")
    ap.add_argument("--full", action="store_true", help="без половинной точности: на Quadro T2000 она всемеро медленнее")
    args = ap.parse_args()
    cfg = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
    t = cfg["train"] | {key: json.loads(value) for key, value in (pair.split("=") for pair in args.set)}
    since = datetime.datetime.fromisoformat(args.holdout or "2100-01-01").replace(tzinfo=datetime.timezone.utc)
    labels = [SILENCE, UNKNOWN, NAME, *cfg["words"]]
    torch.manual_seed(0)
    mixer = Mixer(labels, t["real_share"], since.timestamp())
    tests = {"просьб": corpus("far_test"), "чтения": corpus("crowd_test"), "звуков": corpus("sounds_test")}
    feats = Features().to(DEVICE)
    model, smooth = (DSCNN(len(labels), t["stem"], t["blocks"]).to(DEVICE) for _ in range(2))
    smooth.load_state_dict(model.state_dict())  # среднее весов по ходу обучения: оно и уходит на колонку
    opt = torch.optim.AdamW(model.parameters(), lr=t["lr"], weight_decay=2e-3)
    plan = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=t["lr"], total_steps=t["steps"], pct_start=0.15)
    scaler, started = torch.amp.GradScaler("cuda", enabled=not args.full), time.time()
    for step in range(1, t["steps"] + 1):
        x, y = mixer.batch(t["batch"])
        with torch.autocast("cuda", dtype=torch.float16, enabled=not args.full):
            mel = masked(feats(x, throat=uniform(len(x), 0.86, 1.16)))
            loss = F.cross_entropy(model(mel).float(), y, label_smoothing=0.03)
        opt.zero_grad()
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        scaler.step(opt)
        scaler.update()
        plan.step()
        fresh = 1 - min(0.999, step / (step + 20))
        for slow, fast in zip(smooth.state_dict().values(), model.state_dict().values()):
            slow.lerp_(fast, fresh) if slow.is_floating_point() else slow.copy_(fast)
        if step % MINE_EVERY == 0 or step == t["steps"]:
            mine(smooth, feats, mixer)
            name = labels.index(NAME)
            false = [f"{kind} {false_per_hour(smooth, feats, waves, name)}" for kind, waves in tests.items()]
            ridden = driven(mixer.held_names, mixer.cabin.held, 6.0)
            print(f"шаг {step}, {time.time() - started:.0f} с, потеря {loss.item():.3f} | имя "
                  f"{heard_in(smooth, feats, mixer.held_names, name)}, в гуле "
                  f"{heard_in(smooth, feats, ridden, name)} | чужие у колонки "
                  f"{heard_in(smooth, feats, mixer.held_others, name)} | ложных в час: {', '.join(false)}", flush=True)
    export(smooth, labels, t["stem"], t["blocks"], args.out)
    print(f"{args.out}: {args.out.stat().st_size} байт")


if __name__ == "__main__":
    main()
