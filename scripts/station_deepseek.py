"""Вопрос модели DeepSeek ключом колонки — вне разговора: оформить issue, нарисовать картинку для лампы."""

from __future__ import annotations

import asyncio
import os
from typing import Callable, Optional


#: Чтобы модель сначала подумала. Ядро рассуждения выключает в каждом запросе: разговору нужны секунды, а не десятки.
_THOUGHTFUL = {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}


def asker(system: str, *, timeout: float, max_tokens: int, temperature: Optional[float] = None,
          thinking: bool = False, again: Optional[float] = None) -> Optional[Callable[[str], str]]:
    """Вопрос → ответ, ждёт сколько надо: звать из своего потока. ``None`` — ключа ``DEEPSEEK_API_KEY`` нет.

    ``thinking`` — подумать, прежде чем ответить: от десяти секунд до минуты, и мысли входят в ``max_tokens``.
    Температуру думающая модель не берёт. ``again`` — через столько секунд молчания спросить ещё раз и взять тот ответ,
    что придёт первым: облако иногда замолкает насовсем, 28.12 — два раза из сорока пяти."""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return None

    async def ask(question: str) -> str:
        from rob_box_llm.provider import LLMMessage, LLMSettings  # noqa: PLC0415
        from rob_box_llm.providers.deepseek import DeepSeekProvider  # noqa: PLC0415

        thoughtful = type("ThoughtfulDeepSeek", (DeepSeekProvider,), {"_ALWAYS_BODY": _THOUGHTFUL})
        provider = (thoughtful if thinking else DeepSeekProvider)(api_key=key, timeout=timeout)
        try:
            response = await provider.complete(
                [LLMMessage(role="system", content=system), LLMMessage(role="user", content=question)],
                settings=LLMSettings(temperature=temperature, max_tokens=max_tokens),
            )
        finally:
            await provider.aclose()
        return response.content

    return lambda question: asyncio.run(_first(lambda: ask(question), again))


async def _first(ask: Callable, again: Optional[float]) -> str:
    """Первый ответ из одного вопроса или из двух. Отказ — сразу наружу, а пока второй ещё думает — ждём его."""
    asks = {asyncio.ensure_future(ask())}
    done, asks = await asyncio.wait(asks, timeout=again)
    if not done:
        asks.add(asyncio.ensure_future(ask()))
    while asks and not any(one.exception() is None for one in done):
        done, asks = await asyncio.wait(asks, return_when=asyncio.FIRST_COMPLETED)
    for late in asks:
        late.cancel()
    await asyncio.gather(*asks, return_exceptions=True)
    return min(done, key=lambda one: one.exception() is not None).result()
