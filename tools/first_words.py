#!/usr/bin/env python3
"""Голос первого дня: озвучить слова ``scripts/station_first.py`` и сложить в ``assets/first``.

    MINIMAX_API_KEY=… python tools/first_words.py [слово …]      без слов — все, которых ещё нет

Говорит тот же голос, что и колонка из коробки (``station_tts.HOME_VOICE``). Нужны сеть и ffmpeg с libopus; вся озвучка —
полтысячи букв."""

from __future__ import annotations

import audioop
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_first  # noqa: E402
import station_opus  # noqa: E402
import station_tts  # noqa: E402

RATE, URL = 24000, "https://api.minimax.io/v1/t2a_v2"
#: Кусок, по которому ищем края слова, байт (10 мс), и громкость, тише которой — тишина.
_PIECE, _QUIET = RATE // 100 * 2, 120


def question(text: str) -> bytes:
    """Просьба к MiniMax: одна фраза, без сжатия."""
    return json.dumps({"model": "speech-02-hd", "text": text, "stream": False,
                       "voice_setting": {"voice_id": station_tts.HOME_VOICE, "speed": 1.0, "pitch": 0},
                       "audio_setting": {"sample_rate": RATE, "format": "pcm", "channel": 1}}).encode()


def voiced(text: str, key: str) -> bytes:
    request = urllib.request.Request(URL, data=question(text), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        said = json.load(answer)
    if not (said.get("data") or {}).get("audio"):
        raise SystemExit(f"MiniMax не озвучил: {said.get('base_resp')}")
    return bytes.fromhex(said["data"]["audio"])


def trimmed(word: str, sound: bytes) -> bytes:
    """Слово без тишины по краям и вровень с голосом колонки. Цифры адреса идут подряд — пауза за ними короткая, а за
    фразой — как у человека."""
    loud = [at for at in range(0, len(sound), _PIECE) if audioop.rms(sound[at:at + _PIECE], 2) > _QUIET]
    after = 0.15 if len(word) == 1 else 0.4
    return (bytes(int(RATE * 0.03) * 2) + station_opus.even(sound[loud[0]:loud[-1] + _PIECE])
            + bytes(int(RATE * after) * 2))


def packed(sound: bytes) -> bytes:
    """Звук → Ogg Opus."""
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-c:a", "libopus",
         "-b:a", "20k", "-application", "voip", "-f", "ogg", "-"], input=sound, capture_output=True, check=True).stdout


def main(words: list) -> None:
    folder = ROOT / "assets" / "first"
    folder.mkdir(parents=True, exist_ok=True)
    for word in words or [word for word in station_first.WORDS if not (folder / station_first.file_of(word)).exists()]:
        path = folder / station_first.file_of(word)
        path.write_bytes(packed(trimmed(word, voiced(station_first.WORDS[word], os.environ["MINIMAX_API_KEY"]))))
        print(f"{path.name}: {path.stat().st_size} Б")


if __name__ == "__main__":
    main(sys.argv[1:])
