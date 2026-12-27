#!/usr/bin/env python3
"""Замер хода: сколько из него — запрос к модели (сеть и она сама), а сколько — ядро на процессоре колонки.

Печатает по каждому запросу время, токены вопроса и ответа, попадание в кэш DeepSeek и размер в знаках. Звука нет::

    # на колонке, рядом со station_host.py
    /data/opt/python/bin/python3.12 -X utf8 probe_turn.py "Игорёк, как дела?" "Игорёк, расскажи анекдот"
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("ROBOT_LLM_VERBOSE", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import station_host as sh  # noqa: E402  (кладёт пути ядра в sys.path)

sh.load_env()
import openai.resources.chat.completions as occ  # noqa: E402

PHRASES = sys.argv[1:] or ["Игорёк, как дела?", "Игорёк, который час?", "Игорёк, расскажи короткий анекдот."]
CALLS: list = []
_create = occ.AsyncCompletions.create


async def _timed(self, *args, **asked):
    began = time.time()
    answer = await _create(self, *args, **asked)
    usage = answer.usage
    extra = (getattr(usage, "model_extra", None) or {}) if usage else {}
    chars, tools = sum(len(str(m.get("content") or "")) for m in asked["messages"]), len(str(asked.get("tools", "")))
    CALLS.append(f"{time.time() - began:.2f} с {asked.get('model')}: вопрос {getattr(usage, 'prompt_tokens', None)} "
                 f"токенов, из кэша {extra.get('prompt_cache_hit_tokens')}, ответ "
                 f"{getattr(usage, 'completion_tokens', None)}; знаков {chars}, тулы {tools}")
    return answer


async def main() -> None:
    occ.AsyncCompletions.create = _timed
    with tempfile.TemporaryDirectory(prefix="probe_") as folder:
        stand = sh.make_stand(argparse.Namespace(db=os.environ.get("RBX_DB", ""), workdir=folder))
        try:
            for phrase in PHRASES:
                CALLS.clear()
                began = time.time()
                turn = await sh.take_turn(stand, phrase)
                print(f"«{phrase}» — {time.time() - began:.2f} с, сказал {turn.said}")
                print("".join(f"   {call}\n" for call in CALLS), end="")
                if os.environ.get("RBX_PROBE_LOG") == "1":
                    print(turn.log)
        finally:
            stand.close()


asyncio.run(main())
