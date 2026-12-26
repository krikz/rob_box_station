"""Вопрос модели DeepSeek ключом колонки — вне разговора: оформить issue, нарисовать картинку для лампы."""

from __future__ import annotations

import asyncio
import os
from typing import Callable, Optional


def asker(system: str, *, timeout: float, temperature: float, max_tokens: int) -> Optional[Callable[[str], str]]:
    """Вопрос → ответ, ждёт сколько надо: звать из своего потока. ``None`` — ключа ``DEEPSEEK_API_KEY`` нет."""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return None

    async def answer(question: str) -> str:
        from rob_box_llm.provider import LLMMessage, LLMSettings  # noqa: PLC0415
        from rob_box_llm.providers.deepseek import DeepSeekProvider  # noqa: PLC0415

        provider = DeepSeekProvider(api_key=key, timeout=timeout)
        try:
            response = await provider.complete(
                [LLMMessage(role="system", content=system), LLMMessage(role="user", content=question)],
                settings=LLMSettings(temperature=temperature, max_tokens=max_tokens),
            )
        finally:
            # provider.aclose() из ядра v0.7.13 ничего не закрывает: is_closed у клиента — метод, а не признак
            await provider._client.close()  # noqa: SLF001
        return response.content

    return lambda question: asyncio.run(answer(question))
