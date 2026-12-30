#!/usr/bin/env python3
"""Просьбы без облака: озвучить слова из ``words.yaml`` и обучить на них модель ``out/words.bin`` для ``kws_run``.

Сеть и чужая речь — те же, что у модели имени (``train.py``). Отличий три. Слово ищут не в микрофоне подряд, а в готовой
фразе, когда колонку назвали, а облако молчит (``scripts/station_own_words.py``), — поэтому модель отдельная, и имени она
не трогает. Просят чаще всего в дороге — под речью звучит салон машины (``cabin.py``), и громче, чем шум дома. И часть
примеров — живые голоса, а не озвучка (``golos_words.py``).

    python cabin.py           # шум салона → data/corpus_cabin.npz
    python golos_words.py     # фразы Golos с нашими словами → data/spoken
    python words.py synth     # голосами Silero → data/words.npz, двадцать минут
    python words.py train     # → out/words.bin, час на 4 ГБ
"""
import json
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
HELD = 40  # столько последних голосов — только в проверку
#: Из чего пачка: слова — столько поровну на всех, тишина — столько, остальное — чужое; из чего чужое: трудные места
#: корпуса — всё прочее.
WORDS, SILENT = 0.56, 0.05
STRANGERS = {"speech": 0.34, "near": 0.26, "other": 0.14}
SURE = (0.5, 0.6, 0.7, 0.8)
#: Сколько живых записей слова хватает на его полную долю: меньше — и доля меньше, иначе сеть заучит их наизусть.
ENOUGH = 60
#: Последняя минута записи салона — только в проверку, с.
CABIN_TEST_S = 60


def config() -> dict:
    return yaml.safe_load((HERE / "words.yaml").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ озвучка

def phrases(cfg: dict, rnd: random.Random) -> list:
    """Фразы одного голоса: (слово или вид чужого, где слово в записи, текст)."""
    chosen = []
    for word, ways in cfg["words"].items():
        chosen += [(word, "say", text) for text in rnd.sample(ways["say"], 2)]
        chosen += [(word, "last", text) for text in rnd.sample(ways["last"], 2)]
        chosen += [(word, "last", f"игорёк, {rnd.choice(ways['say'])}")]  # так его и просят: «Игорёк, расход»
        chosen += [(word, "first", rnd.choice(ways["first"]))]
    chosen += [("near", "say", text) for text in rnd.sample(cfg["near"], 18)]
    chosen += [("other", "say", text) for text in rnd.sample(cfg["requests"], 5)]
    return chosen


def fitted(place: str, wave: torch.Tensor) -> torch.Tensor:
    """От длинной фразы обучению нужен край, где слово: с ним — секунда с четвертью."""
    most = base.RATE * 5 // 4
    return wave if place == "say" else wave[-most:] if place == "last" else wave[:most]


def synth() -> None:
    import synth as voice  # noqa: PLC0415  (озвучка модели имени: голоса и чистка тишины)

    cfg, started = config(), time.time()
    model = voice.load_tts()
    speakers = [("random", path) for path in voice.make_voices(model, cfg["voices"])]
    speakers += [(name, None) for name in voice.NAMED for _ in range(3)]
    sound, bounds, kinds, places, owners = [], [0], [], [], []
    for number, (speaker, path) in enumerate(speakers):
        rnd = random.Random(f"дорога|{speaker}|{number}")
        for kind, place, text in phrases(cfg, rnd):
            try:
                wave = fitted(place, voice.trimmed(voice.say(model, text, rnd, speaker, path)))
            except Exception as exc:  # noqa: BLE001 — одна фраза не валит озвучку
                print(f"пропуск «{text}» {speaker}: {exc}")
                continue
            sound.append((wave / (wave.abs().max() + 1e-6) * 30000).to(torch.int16).numpy())
            bounds.append(bounds[-1] + len(sound[-1]))
            kinds.append(kind)
            places.append(place)
            owners.append(number)
        if number % 50 == 0:
            print(f"голос {number}, {time.time() - started:.0f} с", flush=True)
    np.savez(VOICED, sound=np.concatenate(sound), bounds=np.array(bounds), kinds=np.array(kinds),
             places=np.array(places), owners=np.array(owners))
    print(f"озвучено {len(kinds)} фраз, {len(speakers)} голосов, {bounds[-1] / 16000 / 60:.0f} мин "
          f"за {time.time() - started:.0f} с")


# ------------------------------------------------------------------ звук вокруг слова

class Clips(base.Clips):
    """Те же записи, но на видеокарте вдвое короче: восемь бит на отсчёт (μ-law), иначе в 4 ГБ всё не помещается. Шум
    от этого — на 38 дБ тише звука, а под речью и так гул."""

    def __init__(self, waves: list) -> None:
        waves = [wave for wave in waves if len(wave) > base.RATE // 20]
        self.length = torch.tensor([len(wave) for wave in waves], device=base.DEVICE)
        self.start = torch.cumsum(self.length, 0) - self.length
        level = np.abs(np.arange(-32768, 32768, dtype=np.float32)) / 32768
        code = np.sign(np.arange(-32768, 32768)) * np.log1p(255 * level) / np.log(256)
        table = np.round(code * 127 + 128).astype(np.uint8)  # отсчёт → байт: таблицей, а не логарифмом на каждый
        self.sound = torch.from_numpy(np.concatenate([table[wave.astype(np.int32) + 32768] for wave in waves])).to(base.DEVICE)
        back = (np.arange(256, dtype=np.float32) - 128) / 127
        self.back = torch.from_numpy(np.sign(back) * (256 ** np.abs(back) - 1) / 255).float().to(base.DEVICE)

    def cut(self, index: torch.Tensor, begin: torch.Tensor, speed: torch.Tensor) -> torch.Tensor:
        place = begin[:, None] + torch.arange(base.WINDOW, device=base.DEVICE)[None] * speed[:, None]
        left = torch.floor(place).long()
        length = self.length[index][:, None]
        address = self.start[index][:, None] + left.clamp(min=0).minimum(length - 2)
        first, second = self.back[self.sound[address].int()], self.back[self.sound[address + 1].int()]
        return (first + (second - first) * (place - left)) * ((left >= 0) & (left + 1 < length))


def rumble(count: int) -> torch.Tensor:
    """Гул дороги: чем выше, тем тише, а поверх — ноты двигателя. Салонов в записи один, а машин много."""
    spectrum = torch.fft.rfft(torch.randn(count, base.WINDOW, device=base.DEVICE))
    hertz = torch.arange(spectrum.shape[1], device=base.DEVICE).clamp(min=1)[None].float()
    corner, slope = base.uniform(count, 25, 160)[:, None], base.uniform(count, 0.8, 1.9)[:, None]
    noise = torch.fft.irfft(spectrum / (1 + (hertz / corner) ** slope), base.WINDOW)
    time_s = torch.arange(base.WINDOW, device=base.DEVICE)[None] / base.RATE
    engine = torch.zeros_like(noise)
    first = base.uniform(count, 25, 115)[:, None]
    for number in range(1, 7):
        phase = base.uniform(count, 0, 6.28)[:, None]
        engine += torch.sin(6.2832 * first * number * time_s + phase) * base.uniform(count, 0, 1)[:, None] / number
    return noise / base.level(noise) + engine / base.level(engine) * base.uniform(count, 0, 0.9)[:, None]


class Tone:
    """Микрофон и корпус колонки: одни частоты громче, другие тише, низ срезан — у каждого примера по-своему."""

    POINTS = (60, 150, 300, 600, 1200, 2400, 4800, 8000)

    def __init__(self) -> None:
        hertz = np.arange(base.WINDOW // 2 + 1)
        place = np.interp(np.log(np.maximum(hertz, 1)), np.log(self.POINTS), np.arange(len(self.POINTS)))
        low = np.minimum(place.astype(int), len(self.POINTS) - 2)
        bank = np.zeros((len(hertz), len(self.POINTS)), dtype=np.float32)
        bank[np.arange(len(hertz)), low] = 1 - (place - low)
        bank[np.arange(len(hertz)), low + 1] += place - low
        self.bank = torch.from_numpy(bank).to(base.DEVICE)
        self.hertz = torch.from_numpy(hertz.astype(np.float32)).to(base.DEVICE)[None]

    def __call__(self, x: torch.Tensor) -> torch.Tensor:
        size = len(x)
        curve = torch.randn(size, len(self.POINTS), device=base.DEVICE) * base.uniform(size, 0, 5)[:, None]
        gain = 10 ** (curve @ self.bank.T / 20)
        cut = base.uniform(size, 0, 260)[:, None] * (torch.rand(size, 1, device=base.DEVICE) < 0.6)
        gain = gain * self.hertz / (self.hertz + cut + 1e-3)
        return torch.fft.irfft(torch.fft.rfft(x) * gain, base.WINDOW)


def spoken(words) -> dict:
    """Живые фразы: слово → [(звук, отсчёт начала слова, длина слова)]."""
    found, index = {word: [] for word in words}, HERE / "data" / "spoken.jsonl"
    if not index.exists():
        return found
    for line in index.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        path = HERE / "data" / "spoken" / row["file"]
        if row["kind"] in found and path.exists():
            begin, end = row["begin"] * base.RATE, row["end"] * base.RATE
            if 0.2 * base.RATE < end - begin < base.RATE:
                found[row["kind"]].append((base.read_wav(path), begin, end - begin))
    return found


# ------------------------------------------------------------------ обучение

class Mixer(base.Mixer):
    """Пачки примеров: слово целиком в окне, вокруг — остаток фразы, чужая речь и шум."""

    def __init__(self, labels: list, cfg: dict) -> None:  # noqa: super — записей имени здесь нет
        self.labels, self.tone = labels, Tone()
        table = np.load(VOICED)
        sound, bounds, kinds = table["sound"], table["bounds"], table["kinds"]
        places, owners = table["places"], table["owners"]
        train = owners < owners.max() + 1 - HELD - 15  # именные голоса идут последними, они — в обучении
        train |= owners >= cfg["voices"]
        self.held = [(kinds[i], sound[bounds[i]:bounds[i + 1]]) for i in np.flatnonzero(~train)]

        def clips(kind: str, place: str) -> base.Clips:
            rows = np.flatnonzero(train & (kinds == kind) & (places == place))
            return Clips([sound[bounds[i]:bounds[i + 1]] for i in rows])

        self.words = {word: {place: clips(word, place) for place in ("say", "last", "first")} for word in cfg["words"]}
        self.voiced = {kind: clips(kind, "say") for kind in ("near", "other")}
        self.live, self.held_live = {}, []
        for word, rows in spoken(cfg["words"]).items():
            random.Random(word).shuffle(rows)
            aside = len(rows) // 8
            self.held_live += [(word, wave) for wave, _, _ in rows[:aside]]
            rows = rows[aside:]
            if rows:
                place = torch.tensor([row[1:] for row in rows], device=base.DEVICE)
                share = cfg["spoken"] * min(1.0, len(rows) / ENOUGH)
                self.live[word] = (Clips([row[0] for row in rows]), place[:, 0], place[:, 1], share)
        parts = [part for part in ("far_0", "far_1", "far_2", "far_3", "crowd_0", "sounds")
                 if (base.DATA / f"corpus_{part}.npz").exists()]
        self.speech = Clips([wave for part in parts for wave in strange(part, cfg["stems"])] + base.music())
        self.room = Clips([wave for wave in strange("sounds", ())])
        cabin, test = strange("cabin", ()), CABIN_TEST_S * base.RATE
        self.cabin, self.held_cabin = Clips([wave[:-test] for wave in cabin]), [wave[-test:] for wave in cabin]
        self.hard = None
        said = sum(len(clips) for ways in self.words.values() for clips in ways.values())
        hours = int(self.speech.length.sum()) / base.RATE / 3600
        print(f"слова {said}, похожее {len(self.voiced['near'])}, корпус {hours:.1f} ч, живые: "
              + ", ".join(f"{word} {len(found[0])}" for word, found in self.live.items()), flush=True)

    def word(self, word: str, count: int) -> torch.Tensor:
        """Слово целиком: одно — где угодно в окне; в конце фразы — у правого края, в начале — у левого; у живых
        голосов — где угодно, и вокруг него их же фраза."""
        found = self.live.get(word)
        live = int(count * found[3] + float(torch.rand(1))) if found else 0
        alone, last = int((count - live) * 0.3), int((count - live) * 0.45)
        x = []
        for place, amount in (("say", alone), ("last", last), ("first", count - live - alone - last)):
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
        x = [self.with_talk(torch.cat(x), share=0.35)]
        if live:
            clips, start, size, _ = found
            index, speed = clips.pick(live), base.uniform(live, 0.9, 1.12)
            spare = (base.WINDOW * speed - size[index]).clamp(min=0)
            x.append(clips.cut(index, start[index] - base.uniform(live, 0, 1) * spare, speed))
        return torch.cat(x)

    def strangers(self, count: int) -> torch.Tensor:
        parts = {kind: int(count * share) for kind, share in STRANGERS.items()}
        x = [self.speech.anywhere(parts["speech"]), *(self.said(kind, parts[kind]) for kind in ("near", "other"))]
        rest = count - sum(parts.values())
        if self.hard is None:
            return torch.cat([*x, self.speech.anywhere(rest)])
        row = torch.randint(len(self.hard[0]), (rest,), device=base.DEVICE)
        begin = self.hard[1][row] + base.uniform(rest, -1600, 1600)
        return torch.cat([*x, self.speech.cut(self.hard[0][row], begin, base.uniform(rest, 0.92, 1.08))])

    def in_the_room(self, x: torch.Tensor, silence: torch.Tensor) -> torch.Tensor:
        """Салон машины, шум комнаты, чужой разговор или шипение — под речью и вместо неё; потом — микрофон."""
        size, which = len(x), torch.rand(len(x), 1, device=base.DEVICE)
        silence = silence[:, None]
        recorded = torch.rand(size, 1, device=base.DEVICE) < 0.5
        cabin = self.cabin.anywhere(size)
        cabin = torch.where(recorded, cabin / base.level(cabin), rumble(size))
        sounds = (self.room.anywhere(size), self.speech.anywhere(size), base.hiss(size), cabin)
        room, talk, noise, cabin = (sound / base.level(sound) for sound in sounds)
        driving = which >= 0.55
        noise = torch.where(which < 0.2, room, torch.where((which < 0.35) & ~silence, talk, torch.where(driving, cabin, noise)))
        # гул машины почти весь ниже голоса: он и громче голоса ещё не прячет слов
        above = torch.where(driving[:, 0], base.uniform(size, -9, 25), base.uniform(size, 2, 34))
        x = x + noise * torch.where(silence, 1.0, base.level(x) * 10 ** (-above[:, None] / 20))
        x = self.tone(x)
        x = x / (x.abs().amax(-1, keepdim=True) + 1e-6) * 10 ** base.uniform(size, -2.0, -0.05)[:, None]
        return torch.round(x * 32768).clamp(-32768, 32767) / 32768

    def batch(self, size: int) -> tuple:
        words = self.labels[2:]
        each, silent = int(size * WORDS / len(words)), int(size * SILENT)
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
    padded = Clips([np.pad(wave, base.RATE // 2) for wave in waves])
    index, _, scores = windows(model, feats, padded, base.RATE // 10)
    best = torch.zeros(len(waves), scores.shape[1], device=base.DEVICE)
    return best.scatter_reduce(0, index[:, None].expand_as(scores), scores, "amax")


def driven(waves: list, cabin: list, above: float) -> list:
    """Те же записи в салоне: гул слабее голоса на ``above`` дБ; место в записи салона у каждой своё."""
    rnd, out = random.Random(0), []
    for wave in waves:
        noise = rnd.choice(cabin)
        begin = rnd.randrange(len(noise) - len(wave)) if len(noise) > len(wave) else 0
        noise, voice = noise[begin:begin + len(wave)].astype(np.float32), wave.astype(np.float32)
        gain = np.sqrt((voice ** 2).mean() / ((noise ** 2).mean() + 1)) * 10 ** (-above / 20)
        mixed = voice.copy()
        mixed[:len(noise)] += noise * gain
        out.append((mixed / np.abs(mixed).max() * 20000).astype(np.int16))
    return out


def report(model: nn.Module, feats: nn.Module, mixer: Mixer, tests: dict) -> str:
    words, lines = mixer.labels[2:], []
    in_car = {"озвучка": mixer.held, "живые": mixer.held_live}
    for name, rows in in_car.items():
        rows = [(kind, wave) for kind, wave in rows if kind in words]
        if not rows:
            continue
        waves, wanted = [wave for _, wave in rows], torch.tensor([words.index(kind) for kind, _ in rows], device=base.DEVICE)
        for title, sounds in (("тихо", waves), ("гул 0 дБ", driven(waves, mixer.held_cabin, 0.0))):
            best = best_of(model, feats, sounds)
            right = best.gather(1, wanted[:, None])[:, 0]
            lines.append(f"{name}, {title}: " + "/".join(f"{(right >= sure).float().mean():.0%}" for sure in SURE))
            if name == "озвучка" and title != "тихо":
                each = [(right[wanted == at] >= 0.6).float().mean() for at in range(len(words))]
                lines.append("  " + ", ".join(f"{word} {share:.0%}" for word, share in zip(words, each)))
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
