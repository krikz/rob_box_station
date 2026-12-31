"""Звук на видеокарте: дорога, комната, микрофон — и картинка частот, какую увидит сеть.

Гул салона (``rumble``) и кривая микрофона (``Tone``) — от модели слов (``training/kws/words.py``)."""
from functools import lru_cache

import numpy as np
import torch
import torch.nn.functional as F

RATE, WINDOW, HOP, FFT, BANDS = 16000, 400, 160, 512, 64
LOW_HZ, HIGH_HZ, FLOOR = 90.0, 7600.0, 1e-6
#: Длины пачек кратны половине секунды: у видеокарты под каждую длину свой план преобразования Фурье, и делать его долго.
STEP, FAST, SLOW = 8000, 1.18, 0.86
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"


def uniform(count: int, low: float, high: float) -> torch.Tensor:
    return torch.rand(count, device=DEVICE) * (high - low) + low


def level(x: torch.Tensor, length: torch.Tensor = None) -> torch.Tensor:
    """Громкость (среднеквадратичная) каждого примера; тишина вокруг фразы её не занижает."""
    power = (x ** 2).sum(-1) / (length if length is not None else x.shape[-1])
    return power.clamp(min=1e-12).sqrt()[:, None]


# ------------------------------------------------------------------ частоты

def bank() -> np.ndarray:
    """Треугольники шкалы мел: частоты спектра → полосы."""
    mel = lambda hertz: 2595 * np.log10(1 + hertz / 700)
    edges = 700 * (10 ** (np.linspace(mel(LOW_HZ), mel(HIGH_HZ), BANDS + 2) / 2595) - 1)
    hertz = np.arange(FFT // 2 + 1) * RATE / FFT
    rows = []
    for left, middle, right in zip(edges, edges[1:], edges[2:]):
        wide = max(middle - left, RATE / FFT), max(right - middle, RATE / FFT)  # уже одной частоты треугольник пуст
        rows.append(np.clip(np.minimum((hertz - middle) / wide[0] + 1, (middle - hertz) / wide[1] + 1), 0, None))
    table = np.stack(rows).astype(np.float32)
    assert (table.sum(1) > 0.5).all()
    return table


class Picture:
    """Звук → полосы частот по кадрам в 10 мс; каждая полоса — в своём среднем и размахе за всю фразу.

    Преобразование Фурье — умножением на таблицу: у видеокарты под каждый новый размер пачки свой план, и на них уходило
    больше времени, чем на саму сеть."""

    def __init__(self) -> None:
        window = np.hanning(WINDOW + 1)[:-1]
        turn = 2 * np.pi * np.arange(WINDOW)[:, None] * np.arange(FFT // 2 + 1)[None] / FFT
        self.real = torch.from_numpy((window[:, None] * np.cos(turn)).astype(np.float32)).to(DEVICE)
        self.imag = torch.from_numpy((window[:, None] * np.sin(turn)).astype(np.float32)).to(DEVICE)
        self.bank = torch.from_numpy(bank()).to(DEVICE)

    @staticmethod
    def frames(length: torch.Tensor) -> torch.Tensor:
        return 1 + torch.div(length - WINDOW, HOP, rounding_mode="floor").clamp(min=0)

    def __call__(self, x: torch.Tensor, length: torch.Tensor) -> tuple:
        cut = F.pad(x, (0, max(0, WINDOW - x.shape[1]))).unfold(1, WINDOW, HOP)
        power = (cut @ self.real) ** 2 + (cut @ self.imag) ** 2
        picture = torch.log(power @ self.bank.T + FLOOR).transpose(1, 2)
        frames = self.frames(length)
        mask = (torch.arange(picture.shape[2], device=x.device)[None] < frames[:, None])[:, None].float()
        middle = (picture * mask).sum(2, keepdim=True) / frames[:, None, None]
        wide = (((picture - middle) ** 2 * mask).sum(2, keepdim=True) / frames[:, None, None]).sqrt()
        return (picture - middle) / (wide + 0.1) * mask, frames


def blots(picture: torch.Tensor, frames: torch.Tensor) -> torch.Tensor:
    """Стереть случайные полосы и мгновения: сеть учится обходиться без них (SpecAugment)."""
    size, bands, long = picture.shape
    band, moment = torch.arange(bands, device=DEVICE)[None], torch.arange(long, device=DEVICE)[None]
    keep = torch.ones_like(picture)
    for _ in range(2):
        wide = uniform(size, 0, 11)[:, None]
        begin = uniform(size, 0, 1)[:, None] * (bands - wide)
        keep *= (~((band >= begin) & (band < begin + wide))).float()[:, :, None]
        wide = torch.minimum(uniform(size, 0, 1)[:, None] * 0.07 * frames[:, None], torch.tensor(18.0, device=DEVICE))
        begin = uniform(size, 0, 1)[:, None] * (frames[:, None] - wide)
        keep *= (~((moment >= begin) & (moment < begin + wide))).float()[:, None]
    return picture * keep


# ------------------------------------------------------------------ шум и комната

def rumble(count: int, size: int) -> torch.Tensor:
    """Гул дороги: чем выше, тем тише, а поверх — ноты двигателя."""
    spectrum = torch.fft.rfft(torch.randn(count, size, device=DEVICE))
    hertz = torch.linspace(0, RATE / 2, spectrum.shape[1], device=DEVICE).clamp(min=1)[None]
    corner, slope = uniform(count, 25, 160)[:, None], uniform(count, 0.8, 1.9)[:, None]
    noise = torch.fft.irfft(spectrum / (1 + (hertz / corner) ** slope), size)
    second = torch.arange(size, device=DEVICE)[None] / RATE
    engine, first = torch.zeros_like(noise), uniform(count, 25, 115)[:, None]
    for number in range(1, 7):
        engine += torch.sin(6.2832 * first * number * second + uniform(count, 0, 6.28)[:, None]) * uniform(count, 0, 1)[:, None] / number
    return noise / level(noise) + engine / level(engine) * uniform(count, 0, 0.9)[:, None]


def hiss(count: int, size: int) -> torch.Tensor:
    """Шипение: от белого до коричневого."""
    spectrum = torch.fft.rfft(torch.randn(count, size, device=DEVICE))
    hertz = torch.linspace(0, RATE / 2, spectrum.shape[1], device=DEVICE).clamp(min=30)[None]
    return torch.fft.irfft(spectrum / hertz ** uniform(count, 0, 1.0)[:, None], size)


@lru_cache(maxsize=64)
def _octaves(size: int, points: tuple) -> torch.Tensor:
    hertz = np.linspace(0, RATE / 2, size)
    return torch.from_numpy(np.interp(np.log(np.maximum(hertz, 1)), np.log(points), np.arange(len(points)))).to(DEVICE)


def tone(x: torch.Tensor) -> torch.Tensor:
    """Микрофон и корпус: одни частоты громче, другие тише, низ срезан, верх иногда глуше."""
    points = (60, 150, 300, 600, 1200, 2400, 4800, 8000)
    count, size = x.shape
    spectrum = torch.fft.rfft(x)
    hertz = torch.linspace(0, RATE / 2, spectrum.shape[1], device=DEVICE)
    place = _octaves(spectrum.shape[1], points)
    low = place.long().clamp(max=len(points) - 2)
    part = (place - low).float()[None]
    curve = torch.randn(count, len(points), device=DEVICE) * uniform(count, 0, 5)[:, None]
    gain = 10 ** ((curve[:, low] * (1 - part) + curve[:, low + 1] * part) / 20)
    cut = uniform(count, 0, 260)[:, None] * (torch.rand(count, 1, device=DEVICE) < 0.6)
    top = torch.where(torch.rand(count, 1, device=DEVICE) < 0.15, uniform(count, 3200, 7000)[:, None], 1e9)
    gain = gain * hertz / (hertz + cut + 1e-3) / (1 + (hertz / top) ** 8)
    return torch.fft.irfft(spectrum * gain, size)


class Noises:
    """Настоящие шумы в памяти видеокарты, по восемь бит на отсчёт (μ-law)."""

    def __init__(self, waves: list) -> None:
        level_of = np.abs(np.arange(-32768, 32768, dtype=np.float32)) / 32768
        code = np.sign(np.arange(-32768, 32768)) * np.log1p(255 * level_of) / np.log(256)
        table = np.round(code * 127 + 128).astype(np.uint8)
        self.sound = torch.from_numpy(np.concatenate([table[wave.astype(np.int32) + 32768] for wave in waves])).to(DEVICE)
        back = (np.arange(256, dtype=np.float32) - 128) / 127
        self.back = torch.from_numpy(np.sign(back) * (256 ** np.abs(back) - 1) / 255).float().to(DEVICE)

    def anywhere(self, count: int, size: int) -> torch.Tensor:
        begin = torch.randint(max(len(self.sound) - size, 1), (count,), device=DEVICE)
        return self.back[self.sound[(begin[:, None] + torch.arange(size, device=DEVICE)[None]) % len(self.sound)].int()]


class Room:
    """Отражения комнаты: случайные хвосты, от салона машины до зала."""

    def __init__(self, count: int = 256, size: int = STEP) -> None:
        second = torch.arange(size, device=DEVICE)[None] / RATE
        fades = 10 ** (-3 * second / uniform(count, 0.06, 0.55)[:, None])
        tail = torch.randn(count, size, device=DEVICE) * fades
        tail[:, :16] = 0
        tail = tail / level(tail) / size ** 0.5 * uniform(count, 0.15, 1.1)[:, None]
        tail[:, 0] = 1
        self.tails, self.size = tail, size

    def __call__(self, x: torch.Tensor) -> torch.Tensor:
        long = x.shape[1] + self.size
        tails = self.tails[torch.randint(len(self.tails), (len(x),), device=DEVICE)]
        return torch.fft.irfft(torch.fft.rfft(x, long) * torch.fft.rfft(tails, long), long)[:, :x.shape[1]]


class Street:
    """Чистая фраза → какой её услышит колонка: быстрее или медленнее, в комнате или в машине, тихо, своим микрофоном."""

    def __init__(self, sounds: list, cabin: list) -> None:
        self.sounds, self.cabin, self.room = Noises(sounds), Noises(cabin) if cabin else None, Room()

    def paced(self, x: torch.Tensor, length: torch.Tensor) -> tuple:
        """Темп и высота голоса разом: от мужского к детскому и обратно."""
        speed = uniform(len(x), SLOW, FAST)
        length_now = (length / speed).long()
        place = torch.arange(-int(-x.shape[1] / SLOW // STEP) * STEP, device=DEVICE)[None] * speed[:, None]
        left = place.long().clamp(max=x.shape[1] - 2)
        first, second = x.gather(1, left), x.gather(1, left + 1)
        inside = torch.arange(place.shape[1], device=DEVICE)[None] < length_now[:, None]
        return (first + (second - first) * (place - left)) * inside, length_now

    def __call__(self, x: torch.Tensor, length: torch.Tensor, silent: float = 0.0) -> tuple:
        """``silent`` — в какой доле примеров голоса нет, один шум. Третьим отдаёт, в каких именно."""
        x, length = self.paced(x, length)
        count, size = x.shape
        reverb = torch.rand(count, 1, device=DEVICE) < 0.45
        x = torch.where(reverb, self.room(x), x)
        loud = level(x, length)
        which = torch.rand(count, 1, device=DEVICE)
        cabin = rumble(count, size)
        if self.cabin:
            real = self.cabin.anywhere(count, size)
            cabin = torch.where(torch.rand(count, 1, device=DEVICE) < 0.5, real / level(real), cabin)
        talk = x.roll(1, 0).roll(int(torch.randint(size, (1,))), 1)
        sound = torch.where(which < 0.25, self.sounds.anywhere(count, size), torch.where(
            which < 0.33, talk, torch.where(which < 0.68, cabin, hiss(count, size))))
        driving = (which >= 0.33) & (which < 0.68)
        above = torch.where(driving, uniform(count, -8, 25)[:, None], uniform(count, 1, 32)[:, None])
        alone = (torch.rand(count, 1, device=DEVICE) < silent) & ((which < 0.25) | (which >= 0.33))  # чужая речь — не шум
        x = torch.where(alone, 0.0, x)
        quiet = which >= 0.85  # каждая седьмая — в тишине
        x = x + torch.where(quiet, 0.0, 1.0) * sound / level(sound) * loud * 10 ** (-above / 20)
        x = tone(x)
        x = x / (x.abs().amax(-1, keepdim=True) + 1e-6) * 10 ** uniform(count, -2.1, -0.05)[:, None]
        return torch.round(x * 32768).clamp(-32768, 32767) / 32768, length, alone[:, 0]
