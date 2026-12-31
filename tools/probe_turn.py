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
from rob_box_llm.providers.deepseek import _OpenAICompatibleProvider as Brain  # noqa: E402

PHRASES = sys.argv[1:] or ["Игорёк, как дела?", "Игорёк, который час?", "Игорёк, расскажи короткий анекдот."]
CALLS: list = []
_complete = Brain.complete


async def _timed(self, messages, *, tools=(), **how):
    began, messages, tools = time.time(), tuple(messages), tuple(tools)
    answer = await _complete(self, messages, tools=tools, **how)
    usage = answer.raw.usage or {}
    cached = usage.get("prompt_cache_hit_tokens") or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    CALLS.append(f"{time.time() - began:.2f} с {self.name}: вопрос {usage.get('prompt_tokens')} токенов, из кэша {cached}, "
                 f"ответ {usage.get('completion_tokens')}; знаков {sum(len(str(one.content)) for one in messages)}, "
                 f"тулы {len(str(tools))}")
    return answer


async def main() -> None:
    Brain.complete = _timed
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
