#!/usr/bin/env python3
"""Просьбы без облака: озвучить слова из ``words.yaml`` и обучить на них модель ``out/words.bin`` для ``kws_run``.

Устройство сети, шумы, эхо и чужая речь — те же, что у модели имени (``train.py``). Отличие одно: слово ищут не в
микрофоне подряд, а в готовой фразе, когда колонку назвали, а облака нет (``scripts/station_own_words.py``), — поэтому
модель отдельная, и имени она не трогает.

    python words.py synth     # голосами Silero → data/words.npz, десять минут
    python words.py train     # → out/words.bin, полчаса на 4 ГБ
"""
import random
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import train as base  # noqa: E402

VOICED = HERE / "data" / "words.npz"
HELD = 48  # столько последних голосов — только в проверку
#: Из чего пачка: слова поровну, тишина — столько, остальное — чужое; из чего чужое: трудные места корпуса — всё прочее.
WORD, SILENT = 0.068, 0.06
STRANGERS = {"speech": 0.36, "near": 0.24, "other": 0.14}
SURE = (0.6, 0.7, 0.8, 0.9)


def config() -> dict:
    return yaml.safe_load((HERE / "words.yaml").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ озвучка

def phrases(cfg: dict, rnd: random.Random) -> list:
    """Фразы одного голоса: (слово или вид чужого, где слово в записи, текст)."""
    chosen = []
    for word, ways in cfg["words"].items():
        chosen += [(word, "say", text) for text in rnd.sample(ways["say"], 2)]
        chosen += [(word, "last", text) for text in rnd.sample(ways["last"], 3)]
        chosen += [(word, "first", rnd.choice(ways["first"]))]
    chosen += [("near", "say", text) for text in rnd.sample(cfg["near"], 15)]
    chosen += [("other", "say", text) for text in rnd.sample(cfg["requests"], 5)]
    return chosen


def synth() -> None:
    import synth as voice  # noqa: PLC0415  (озвучка модели имени: голоса и чистка тишины)

    cfg, started = config(), time.time()
    model = voice.load_tts()
    speakers = [("random", path) for path in voice.make_voices(model, cfg["voices"])]
    speakers += [(name, None) for name in voice.NAMED for _ in range(3)]
    sound, bounds, kinds, places, owners, texts = [], [0], [], [], [], []
    for number, (speaker, path) in enumerate(speakers):
        rnd = random.Random(f"машина|{speaker}|{number}")
        for kind, place, text in phrases(cfg, rnd):
            try:
                wave = voice.trimmed(voice.say(model, text, rnd, speaker, path))
            except Exception as exc:  # noqa: BLE001 — одна фраза не валит озвучку
                print(f"пропуск «{text}» {speaker}: {exc}")
                continue
            sound.append((wave / (wave.abs().max() + 1e-6) * 30000).to(torch.int16).numpy())
            bounds.append(bounds[-1] + len(sound[-1]))
            kinds.append(kind)
            places.append(place)
            owners.append(number)
            texts.append(text)
        if number % 50 == 0:
            print(f"голос {number}, {time.time() - started:.0f} с", flush=True)
    np.savez(VOICED, sound=np.concatenate(sound), bounds=np.array(bounds), kinds=np.array(kinds),
             places=np.array(places), owners=np.array(owners), texts=np.array(texts))
    print(f"озвучено {len(kinds)} фраз, {len(speakers)} голосов, {bounds[-1] / 16000 / 60:.0f} мин "
          f"за {time.time() - started:.0f} с")


# ------------------------------------------------------------------ обучение

class Mixer(base.Mixer):
    """Пачки примеров: слово целиком в окне, вокруг — остаток фразы, чужая речь и шум."""

    def __init__(self, labels: list, cfg: dict) -> None:  # noqa: super — записей имени здесь нет
        self.labels = labels
        table = np.load(VOICED)
        sound, bounds, kinds = table["sound"], table["bounds"], table["kinds"]
        places, owners = table["places"], table["owners"]
        train = owners < owners.max() + 1 - HELD - 15  # именные голоса идут последними, они — в обучении
        train |= owners >= cfg["voices"]
        self.held = [(kinds[i], sound[bounds[i]:bounds[i + 1]]) for i in np.flatnonzero(~train)]

        def clips(kind: str, place: str) -> base.Clips:
            rows = np.flatnonzero(train & (kinds == kind) & (places == place))
            return base.Clips([sound[bounds[i]:bounds[i + 1]] for i in rows])

        self.words = {word: {place: clips(word, place) for place in ("say", "last", "first")} for word in cfg["words"]}
        self.voiced = {kind: clips(kind, "say") for kind in ("near", "other")}
        parts = [part for part in ("far_0", "far_1", "far_2", "far_3", "crowd_0", "sounds")
                 if (base.DATA / f"corpus_{part}.npz").exists()]
        self.speech = base.Clips([wave for part in parts for wave in strange(part, cfg["stems"])] + base.music())
        self.room = base.Clips([wave for wave in strange("sounds", ())])
        self.hard = None
        said = sum(len(clips) for ways in self.words.values() for clips in ways.values())
        hours = int(self.speech.length.sum()) / base.RATE / 3600
        print(f"слова {said}, похожее {len(self.voiced['near'])}, корпус {hours:.1f} ч", flush=True)

    def word(self, word: str, count: int) -> torch.Tensor:
        """Слово целиком: одно — где угодно в окне; в конце фразы — у правого края, в начале — у левого."""
        alone, last = int(count * 0.35), int(count * 0.4)
        x = []
        for place, amount in (("say", alone), ("last", last), ("first", count - alone - last)):
            clips = self.words[word][place]
            index, speed = clips.pick(amount), base.uniform(amount, 0.86, 1.18)
            if place == "last":
                begin = clips.length[index] - base.WINDOW * speed + base.uniform(amount, 0, 0.3 * base.RATE)
            elif place == "first":
                begin = -base.uniform(amount, 0, 0.35 * base.RATE)
            else:
                spare = (base.WINDOW * speed - clips.length[index].clamp(max=int(0.9 * base.RATE))).clamp(min=0)
                begin = -base.uniform(amount, 0, 1) * spare
            x.append(clips.cut(index, begin, speed))
        return self.with_talk(torch.cat(x), share=0.35)

    def strangers(self, count: int) -> torch.Tensor:
        parts = {kind: int(count * share) for kind, share in STRANGERS.items()}
        x = [self.speech.anywhere(parts["speech"]), *(self.said(kind, parts[kind]) for kind in ("near", "other"))]
        rest = count - sum(parts.values())
        if self.hard is None:
            return torch.cat([*x, self.speech.anywhere(rest)])
        row = torch.randint(len(self.hard[0]), (rest,), device=base.DEVICE)
        begin = self.hard[1][row] + base.uniform(rest, -1600, 1600)
        return torch.cat([*x, self.speech.cut(self.hard[0][row], begin, base.uniform(rest, 0.92, 1.08))])

    def batch(self, size: int) -> tuple:
        words = self.labels[2:]
        each, silent = int(size * WORD), int(size * SILENT)
        x = [torch.zeros(silent, base.WINDOW, device=base.DEVICE), *(self.word(word, each) for word in words)]
        x.append(self.strangers(size - silent - each * len(words)))
        x = torch.cat(x)
        y = torch.cat([torch.zeros(silent, dtype=torch.long, device=base.DEVICE),
                       torch.arange(2, 2 + len(words), device=base.DEVICE).repeat_interleave(each),
                       torch.ones(size - silent - each * len(words), dtype=torch.long, device=base.DEVICE)])
        return self.in_the_room(base.reverb(x), y == 0), y


def strange(part: str, stems) -> list:
    """Фразы корпуса без наших слов."""
    table = np.load(base.DATA / f"corpus_{part}.npz")
    sound, bounds, texts = table["sound"], table["bounds"], table["texts"]
    return [sound[bounds[i]:bounds[i + 1]] for i in range(len(texts))
            if not any(stem in str(texts[i]).lower() for stem in stems)]


@torch.no_grad()
def windows(model: nn.Module, feats: nn.Module, clips: base.Clips, hop: int) -> tuple:
    """Окна всех записей: (запись, отсчёт, вероятности слов)."""
    places = [np.arange(0, max(0, length - base.WINDOW) + 1, hop) for length in clips.length.tolist()]
    index = torch.from_numpy(np.repeat(np.arange(len(places)), [len(place) for place in places])).to(base.DEVICE)
    begin = torch.from_numpy(np.concatenate(places)).float().to(base.DEVICE)
    model.eval()
    scores = [torch.softmax(model(feats(clips.cut(i, b, torch.ones_like(b)))), -1)[:, 2:]
              for i, b in zip(index.split(512), begin.split(512))]
    return index, begin, torch.cat(scores)


def mine(model: nn.Module, feats: nn.Module, mixer: Mixer) -> None:
    index, begin, scores = windows(model, feats, mixer.speech, 2400)
    top = torch.topk(scores.max(-1).values, 8000).indices
    mixer.hard = (index[top], begin[top])


def best_of(model: nn.Module, feats: nn.Module, waves: list) -> torch.Tensor:
    """Для каждой записи — насколько слышно каждое слово в лучшем её месте; вокруг записи — по полсекунды тишины."""
    padded = base.Clips([np.pad(wave, base.RATE // 2) for wave in waves])
    index, _, scores = windows(model, feats, padded, base.RATE // 10)
    best = torch.zeros(len(waves), scores.shape[1], device=base.DEVICE)
    return best.scatter_reduce(0, index[:, None].expand_as(scores), scores, "amax")


def report(model: nn.Module, feats: nn.Module, mixer: Mixer, tests: dict) -> str:
    words, lines = mixer.labels[2:], []
    for number, word in enumerate(words):
        best = best_of(model, feats, [wave for kind, wave in mixer.held if kind == word])
        others = torch.cat([best[:, :number], best[:, number + 1:]], 1).max(1).values
        lines.append(f"{word} " + "/".join(f"{(best[:, number] >= sure).float().mean():.0%}" for sure in SURE)
                     + f" (чужое слово {(others >= 0.8).float().mean():.0%})")
    best = best_of(model, feats, [wave for kind, wave in mixer.held if kind in ("near", "other")]).max(1).values
    lines.append("похожее " + "/".join(f"{(best >= sure).float().mean():.1%}" for sure in SURE))
    for kind, waves in tests.items():
        best = best_of(model, feats, waves).max(1).values
        lines.append(f"{kind} " + "/".join(f"{(best >= sure).float().mean():.1%}" for sure in SURE))
    return "; ".join(lines)


def teach() -> None:
    cfg = config()
    plan = cfg["train"]
    labels = [base.SILENCE, base.UNKNOWN, *cfg["words"]]
    torch.manual_seed(0)
    mixer = Mixer(labels, cfg)
    tests = {"просьбы": strange("far_test", cfg["stems"])[:1500], "звуки": strange("sounds_test", ())}
    feats = base.Features().to(base.DEVICE)
    model, smooth = (base.DSCNN(len(labels), plan["stem"], plan["blocks"]).to(base.DEVICE) for _ in range(2))
    smooth.load_state_dict(model.state_dict())
    opt = torch.optim.AdamW(model.parameters(), lr=plan["lr"], weight_decay=2e-3)
    rate = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=plan["lr"], total_steps=plan["steps"], pct_start=0.15)
    scaler, started = torch.amp.GradScaler("cuda"), time.time()
    for step in range(1, plan["steps"] + 1):
        x, y = mixer.batch(plan["batch"])
        with torch.autocast("cuda", dtype=torch.float16):
            mel = base.masked(feats(x, throat=base.uniform(len(x), 0.84, 1.18)))
            loss = F.cross_entropy(model(mel).float(), y, label_smoothing=0.03)
        opt.zero_grad()
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        scaler.step(opt)
        scaler.update()
        rate.step()
        fresh = 1 - min(0.999, step / (step + 20))
        for slow, fast in zip(smooth.state_dict().values(), model.state_dict().values()):
            slow.lerp_(fast, fresh) if slow.is_floating_point() else slow.copy_(fast)
        if step % 1000 == 0 or step == plan["steps"]:
            mine(smooth, feats, mixer)
            print(f"шаг {step}, {time.time() - started:.0f} с, потеря {loss.item():.3f} | "
                  f"{report(smooth, feats, mixer, tests)}", flush=True)
            base.export(smooth, labels, plan["stem"], plan["blocks"], HERE / "out" / "words.bin")
    print(f"out/words.bin: {(HERE / 'out' / 'words.bin').stat().st_size} байт")


if __name__ == "__main__":
    {"synth": synth, "train": teach}[sys.argv[1]]()
