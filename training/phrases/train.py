"""Обучение сети «звук → буквы» на Golos.

    python train.py --out run1 --hours 6           → run1/last.pt (продолжит с него же, если прервать), run1/log.txt"""
import argparse
import copy
import json
import math
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from golos import RATE, Phrases
from letters import BLANK, read, spelled
from net import SIGNS, Net
from sound import DEVICE, STEP, Picture, Street, blots

HERE = Path(__file__).resolve().parent
KWS, CAR = Path.home() / "kws_robot" / "data", Path.home() / "v15_car_words3" / "data"
SILENT = 0.05  # доля примеров, где голоса нет: на шуме сеть должна молчать, а не угадывать буквы


def waves(path: Path) -> list:
    """Записи из ``corpus_*.npz`` модели имени."""
    if not path.exists():
        return []
    table = np.load(path)
    sound, bounds = table["sound"], table["bounds"]
    return [sound[begin:end] for begin, end in zip(bounds, bounds[1:])]


class Packs(torch.utils.data.Sampler):
    """Пачки из фраз почти одной длины, до половины секунды: в пачке — столько секунд звука. Недобранная ждёт своих."""

    def __init__(self, seconds: np.ndarray, whole: float, seed: int) -> None:
        self.shelf = np.ceil(seconds * RATE / STEP + 1e-3).astype(int)
        self.whole, self.random = whole, random.Random(seed)

    def __iter__(self):
        order, waiting = list(range(len(self.shelf))), {}
        self.random.shuffle(order)
        for number in order:
            shelf = int(self.shelf[number])
            pack = waiting.setdefault(shelf, [])
            pack.append(number)
            if len(pack) >= max(int(self.whole * RATE / STEP / shelf), 1):
                yield waiting.pop(shelf)


def gather(rows: list) -> tuple:
    """Фразы пачки → один массив, длины, буквы подряд и сколько их у каждой."""
    long = -(-max(len(sound) for sound, _ in rows) // STEP) * STEP
    pack = np.zeros((len(rows), long), np.int16)
    for place, (sound, _) in enumerate(rows):
        pack[place, :len(sound)] = sound
    signs = [spelled(text) for _, text in rows]
    return (torch.from_numpy(pack), torch.tensor([len(sound) for sound, _ in rows]),
            torch.tensor([number for line in signs for number in line]), torch.tensor([len(line) for line in signs]),
            [text for _, text in rows])


def distance(one, other) -> int:
    """Сколько правок между двумя рядами."""
    row = list(range(len(other) + 1))
    for number, left in enumerate(one, 1):
        before, row[0] = row[0], number
        for place, right in enumerate(other, 1):
            before, row[place] = row[place], min(row[place] + 1, row[place - 1] + 1, before + (left != right))
    return row[-1]


@torch.no_grad()
def checked(net: Net, loader, picture: Picture, street: Street = None, most: int = 10 ** 9) -> tuple:
    """Ошибки в буквах и словах, %, и несколько примеров."""
    net.eval()
    letters = words = letter_slips = word_slips = done = 0
    shown = []
    for pack, length, _, _, texts in loader:
        x, length = pack.to(DEVICE).float() / 32768, length.to(DEVICE)
        if street:
            x, length, _ = street(x, length)
        seen, frames = picture(x, length)
        signs, frames = net(seen, frames)
        for row, long, text in zip(signs.argmax(1).tolist(), frames.tolist(), texts):
            said = read(row[:long]).strip()
            letter_slips += distance(said, text)
            word_slips += distance(said.split(), text.split())
            letters, words = letters + len(text), words + len(text.split())
            shown.append((text, said))
        done += len(texts)
        if done >= most:
            break
    net.train()
    return 100 * letter_slips / letters, 100 * word_slips / words, shown[:3]


def main() -> None:
    ask = argparse.ArgumentParser()
    ask.add_argument("--out", default="run")
    ask.add_argument("--parts", default="farfield_train_*.tar*,crowd_train_*.tar*")
    ask.add_argument("--steps", type=int, default=50000)
    ask.add_argument("--pack", type=float, default=320.0, help="секунд звука в пачке")
    ask.add_argument("--rate", type=float, default=2e-3)
    ask.add_argument("--workers", type=int, default=8)
    ask.add_argument("--every", type=int, default=1000)
    args = ask.parse_args()
    out = HERE / args.out
    out.mkdir(exist_ok=True)
    torch.backends.cudnn.benchmark = False
    log = (out / "log.txt").open("a", encoding="utf-8")

    def say(*words) -> None:
        line = time.strftime("%H:%M:%S ") + " ".join(map(str, words))
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    tests = {name: Phrases([name]) for name in ("farfield_test_test-00000.tar", "crowd_test_test-00000.tar")
             if (HERE / "tar" / name).exists()}
    loaders = {name.split("_")[0]: torch.utils.data.DataLoader(one, batch_sampler=[list(range(start, min(start + 64, len(one))))
               for start in range(0, len(one), 64)], collate_fn=gather, num_workers=2) for name, one in tests.items()}
    picture = Picture()
    street = Street(waves(KWS / "corpus_sounds.npz"), waves(CAR / "corpus_cabin.npz"))
    net = Net().to(DEVICE)
    calm = copy.deepcopy(net).eval()
    decay, plain = [], []
    for weight in net.parameters():
        (decay if weight.ndim > 1 else plain).append(weight)
    tuner = torch.optim.AdamW([{"params": decay, "weight_decay": 1e-2}, {"params": plain, "weight_decay": 0.0}], lr=args.rate,
                              betas=(0.9, 0.98), fused=DEVICE == "cuda")
    step, saved = 0, out / "last.pt"
    if saved.exists():
        state = torch.load(saved, map_location=DEVICE, weights_only=True)
        net.load_state_dict(state["net"])
        calm.load_state_dict(state["calm"])
        tuner.load_state_dict(state["tuner"])
        step = state["step"]
        say("продолжаю с шага", step)
    say("весов", sum(one.numel() for one in net.parameters()), "видеокарта", torch.cuda.get_device_name() if DEVICE == "cuda" else "нет")

    def rate(at: int) -> float:
        warm = 0.04 * args.steps
        return args.rate * (at / warm if at < warm else max(0.5 * (1 + math.cos(math.pi * (at - warm) / (args.steps - warm))), 0.005))

    slowly = [one for one in calm.state_dict().values() if one.is_floating_point()]
    quickly = [one for one in net.state_dict().values() if one.is_floating_point()]
    began, losses, heard = time.time(), [], 0.0
    epoch = step
    while step < args.steps:
        epoch += 1
        parts = sorted(path.name for mask in args.parts.split(",") for path in (HERE / "tar").glob(mask)
                       if path.suffix in (".tar", ".part"))
        phrases = Phrases(parts)  # каждый круг — заново: куски ещё качаются
        say("круг: кусков", len(parts), "фраз", len(phrases), "часов", round(float(phrases.seconds.sum()) / 3600, 1))
        loader = torch.utils.data.DataLoader(phrases, batch_sampler=Packs(phrases.seconds, args.pack, epoch), collate_fn=gather,
                                             num_workers=args.workers, prefetch_factor=6, pin_memory=True)
        for pack, length, signs, sizes, _ in loader:
            for group in tuner.param_groups:
                group["lr"] = rate(step)
            with torch.no_grad():
                x, length, alone = street(pack.to(DEVICE, non_blocking=True).float() / 32768, length.to(DEVICE), SILENT)
                signs, sizes = signs.to(DEVICE), sizes.to(DEVICE)
                signs = signs[~alone.repeat_interleave(sizes)]  # один шум — ни одной буквы
                sizes = sizes * ~alone
                seen, frames = picture(x, length)
                seen = blots(seen, frames)
            told, long = net(seen, frames)  # в половинной точности эта видеокарта умножает матрицы всемеро медленнее
            chance = F.log_softmax(told, 1).permute(2, 0, 1)
            loss = F.ctc_loss(chance, signs, long, sizes, blank=BLANK, reduction="sum", zero_infinity=True) / sizes.sum()
            tuner.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 2.0)
            tuner.step()
            step += 1
            slow = min(0.9995, (step + 1) / (step + 20))
            with torch.no_grad():
                torch._foreach_lerp_(slowly, quickly, 1 - slow)
            losses.append(loss.detach())
            heard += length.sum()
            if step % 100 == 0:
                losses = [float(one) for one in losses[-100:]]
                spent = time.time() - began
                say(f"шаг {step}, потеря {np.mean(losses[-100:]):.3f}, темп {rate(step):.1e}, звука в секунду {float(heard) / RATE / spent:.0f} с, "
                    f"память {torch.cuda.max_memory_allocated() / 2 ** 30 if DEVICE == 'cuda' else 0:.1f} ГБ")
            if step % args.every == 0 or step == args.steps:
                torch.save({"net": net.state_dict(), "calm": calm.state_dict(), "tuner": tuner.state_dict(), "step": step}, out / "new.pt")
                (out / "new.pt").replace(saved)
                for name, one in loaders.items():
                    slips = checked(calm, one, picture, most=600)
                    road = checked(calm, one, picture, street, most=300)
                    say(f"  {name}: букв {slips[0]:.1f} %, слов {slips[1]:.1f} %; в шуме букв {road[0]:.1f} %, слов {road[1]:.1f} %")
                    for text, said in slips[2]:
                        say(f"    «{text}» → «{said}»")
            if step >= args.steps:
                break


if __name__ == "__main__":
    main()
