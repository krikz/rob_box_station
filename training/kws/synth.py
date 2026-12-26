#!/usr/bin/env python3
"""Озвучка имени и похожих слов сотнями случайных голосов Silero (офлайн, видеокарта) → ``data/synth.npz``.

До 26.12 голосов было пять, и модель узнавала имя у них, а не у людей. Виды фраз: ``name`` — начинается с имени,
``stop``/``louder``/``quieter`` — слово команды, ``near`` — похоже на имя, ``other`` — просьба без имени или с чужим.

    python synth.py
"""
import random
import time
from pathlib import Path

import numpy as np
import torch
import torchaudio
import yaml

HERE = Path(__file__).resolve().parent
VOICES = HERE / "data" / "voices"
NAMED = ("aidar", "baya", "kseniya", "xenia", "eugene")  # именные голоса v4_ru — по три раза, со своими фразами
RATES, PITCHES = ("slow", "medium", "medium", "fast", "fast", "x-fast"), ("low", "medium", "medium", "high")


def load_tts():
    model, _ = torch.hub.load("snakers4/silero-models", "silero_tts", language="ru", speaker="v4_ru", trust_repo=True)
    model.to(torch.device("cuda" if torch.cuda.is_available() else "cpu"))
    return model


def make_voices(model, count: int) -> list:
    """Случайные голоса; однажды созданный лежит в ``data/voices`` и звучит одинаково во всех фразах."""
    VOICES.mkdir(parents=True, exist_ok=True)
    paths = [VOICES / f"voice_{number:03d}.pt" for number in range(count)]
    for path in paths:
        if not path.exists():
            model.apply_tts(text="Проба голоса.", speaker="random", sample_rate=24000)
            model.save_random_voice(str(path))
    return paths


def phrases(cfg: dict, rnd: random.Random) -> list:
    """Фразы одного голоса: имя отдельно и с просьбой, слова команд, похожее, просьбы без имени."""
    names, requests = cfg["names"], cfg["requests"]
    chosen = [("name", text) for text in names[:3] + rnd.sample(names[3:], 3)]
    chosen += [("name", f"{names[0]}, {request}") for request in rnd.sample(requests, 5)]
    chosen += [(kind, rnd.choice(words)) for kind, words in cfg["words"].items()]
    chosen += [("near", text) for text in rnd.sample(cfg["near"], 9)]
    chosen += [("other", f"{rnd.choice(cfg['others'])}, {request}") for request in rnd.sample(requests, 3)]
    return chosen + [("other", request) for request in rnd.sample(requests, 2)]


def say(model, text: str, rnd: random.Random, speaker: str, voice: "Path | None") -> torch.Tensor:
    ssml = f'<speak><prosody rate="{rnd.choice(RATES)}" pitch="{rnd.choice(PITCHES)}">{text}</prosody></speak>'
    own = {"voice_path": str(voice)} if voice else {}
    wav = model.apply_tts(ssml_text=ssml, speaker=speaker, sample_rate=24000, put_accent=True, put_yo=True, **own)
    return torchaudio.functional.resample(wav.float().cpu(), 24000, 16000)


def trimmed(wav: torch.Tensor) -> torch.Tensor:
    """Без тишины по краям: обучению надо знать, что имя — в самом начале записи."""
    loud = torch.nonzero(wav.abs() > 0.02 * wav.abs().max()).flatten()
    return wav[max(0, int(loud[0]) - 160): int(loud[-1]) + 480] if len(loud) else wav


def main() -> None:
    cfg = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
    model, started = load_tts(), time.time()
    speakers = [("random", path) for path in make_voices(model, cfg["voices"])]
    speakers += [(name, None) for name in NAMED for _ in range(3)]
    sound, bounds, kinds = [], [0], []
    for number, (speaker, voice) in enumerate(speakers):
        rnd = random.Random(f"{speaker}|{number}")
        for kind, text in phrases(cfg, rnd):
            try:
                wav = trimmed(say(model, text, rnd, speaker, voice))
            except Exception as exc:  # noqa: BLE001 — одна фраза не валит озвучку
                print(f"пропуск «{text}» {speaker}: {exc}")
                continue
            sound.append((wav / (wav.abs().max() + 1e-6) * 30000).to(torch.int16).numpy())
            bounds.append(bounds[-1] + len(sound[-1]))
            kinds.append(kind)
    np.savez(HERE / "data" / "synth.npz", sound=np.concatenate(sound), bounds=np.array(bounds), kinds=np.array(kinds))
    print(f"озвучено {len(kinds)} фраз, {len(speakers)} голосов, {bounds[-1] / 16000 / 60:.0f} мин "
          f"за {time.time() - started:.0f} с")


if __name__ == "__main__":
    main()
