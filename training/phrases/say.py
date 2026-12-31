"""Озвучка своих фраз сотнями голосов Silero → куски в том же виде, что Golos: обучение подхватит их на следующем круге.

    python say.py texts.jsonl 0 3        # какая доля работы наша: нулевая из трёх; считает процессор, потоком на долю
Четвёртым — метка куска, если озвучивают ещё один список: ``python say.py more.jsonl 0 3 b``."""
import io
import json
import random
import sys
import tarfile
import time
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
import soundfile
import torch
import torchaudio

HERE = Path(__file__).resolve().parent
VOICES = sorted((Path.home() / "kws_robot" / "data" / "voices").glob("voice_*.pt"))
NAMED = ("aidar", "baya", "kseniya", "xenia", "eugene")
RATES, PITCHES = ("slow", "medium", "medium", "fast", "fast", "x-fast"), ("low", "medium", "medium", "high")
WHOLE = 2500  # фраз в куске


def main() -> None:
    table, mine, shares, mark = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), "".join(sys.argv[4:])
    torch.set_num_threads(1)
    model = torch.package.PackageImporter(str(Path.home() / "models" / "silero_v4_ru.pt")).load_pickle("tts_models", "model")
    model.to(torch.device("cpu"))
    rows = [json.loads(line) for line in open(table, encoding="utf-8")][mine::shares]
    chance, began, seconds, done = random.Random(f"{mark}{mine}"), time.time(), 0.0, 0
    for start in range(0, len(rows), WHOLE):
        target = HERE / "tar" / f"crowd_train_own{mark}{mine}-{start // WHOLE:05d}.tar"
        if target.exists():
            continue
        with tarfile.open(target.with_suffix(".tmp"), "w") as tar:
            for number, text in enumerate(rows[start:start + WHOLE], start):
                voice = chance.choice(VOICES) if chance.random() < 0.93 else chance.choice(NAMED)
                own = {"speaker": "random", "voice_path": str(voice)} if isinstance(voice, Path) else {"speaker": voice}
                ssml = f'<speak><prosody rate="{chance.choice(RATES)}" pitch="{chance.choice(PITCHES)}">{text}</prosody></speak>'
                try:
                    with redirect_stdout(io.StringIO()):
                        wav = model.apply_tts(ssml_text=ssml, sample_rate=24000, put_accent=True, put_yo=True, **own)
                except Exception as exc:  # noqa: BLE001 — одна фраза не валит озвучку
                    print(f"пропуск «{text}»: {type(exc).__name__} {str(exc)[:80]}", flush=True)
                    continue
                wav = torchaudio.functional.resample(wav.float(), 24000, 16000).numpy()
                loud = np.flatnonzero(np.abs(wav) > 0.02 * np.abs(wav).max())
                if not len(loud):
                    continue
                wav = wav[max(int(loud[0]) - 160, 0): int(loud[-1]) + 480]
                wav = np.concatenate([np.zeros(chance.randrange(6400)), wav, np.zeros(chance.randrange(6400))])
                sound = (wav / (np.abs(wav).max() + 1e-6) * 32000 * chance.uniform(0.2, 0.95)).astype(np.int16)
                packed = io.BytesIO()
                soundfile.write(packed, sound, 16000, format="OGG", subtype="OPUS")
                told = json.dumps({"text": text, "duration": len(sound) / 16000}, ensure_ascii=False).encode()
                for kind, data in (("opus", packed.getvalue()), ("json", told)):
                    member = tarfile.TarInfo(f"own{mark}{mine}_{number:06d}.{kind}")
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
                seconds, done = seconds + len(sound) / 16000, done + 1
                if done % 200 == 0:
                    print(f"{done} из {len(rows)}, звука {seconds / 3600:.1f} ч, {seconds / (time.time() - began):.0f} с звука в секунду", flush=True)
        target.with_suffix(".tmp").rename(target)
        print(target.name, flush=True)


if __name__ == "__main__":
    main()
