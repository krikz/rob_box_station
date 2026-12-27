"""Вопрос модели DeepSeek ключом колонки — вне разговора: оформить issue, нарисовать картинку для лампы."""

from __future__ import annotations

import asyncio
import os
from typing import Callable, Optional


#: Чтобы модель сначала подумала. Ядро рассуждения выключает в каждом запросе: разговору нужны секунды, а не десятки.
_THOUGHTFUL = {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}


def asker(system: str, *, timeout: float, max_tokens: int, temperature: Optional[float] = None,
          thinking: bool = False) -> Optional[Callable[[str], str]]:
    """Вопрос → ответ, ждёт сколько надо: звать из своего потока. ``None`` — ключа ``DEEPSEEK_API_KEY`` нет.

    ``thinking`` — подумать, прежде чем ответить: от десяти секунд до минуты, и мысли входят в ``max_tokens``.
    Температуру думающая модель не берёт."""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return None

    async def answer(question: str) -> str:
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

    return lambda question: asyncio.run(answer(question))
