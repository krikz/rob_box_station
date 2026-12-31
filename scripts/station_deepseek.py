"""DeepSeek: где он отвечает и вопрос ему вне разговора — оформить issue, нарисовать картинку для лампы.

Живёт он в двух местах: у самого DeepSeek — за деньги на счёте — и у MiniMax, в подписке. 28.12 счёт опустел посреди
дня: разговор ушёл к запасной модели, а лампа рисовать и радио искать перестали — запасных у них не было."""

from __future__ import annotations

import asyncio
import os
from typing import Callable, NamedTuple, Optional

import station_net


class Place(NamedTuple):
    """Имя для цепочки ядра и журнала, адрес, модель и переменная с ключом."""

    name: str
    url: str
    model: str
    key: str


#: Первой — подписка: она оплачена на месяц вперёд. Модель в обоих местах одна и та же.
PLACES = (Place("deepseek-minimax", "https://api.minimax.io/v1", "DeepSeek-Flash", "MINIMAX_API_KEY"),
          Place("deepseek", "https://api.deepseek.com", "deepseek-flash", "DEEPSEEK_API_KEY"))
#: Чтобы модель сначала подумала. Ядро рассуждения выключает в каждом запросе: разговору нужны секунды, а не десятки.
_THOUGHTFUL = {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}


def _key(place: Place) -> str:
    return os.environ.get(place.key, "").strip()


def brain(name: str):
    """DeepSeek из подписки MiniMax — для цепочки ядра; само оно знает только второе место. Другое имя — ``None``."""
    place = PLACES[0]
    if name != place.name:
        return None
    from rob_box_harness.providers.deepseek import build_deepseek_provider  # noqa: PLC0415

    if not _key(place):
        raise RuntimeError(f"нет ключа {place.key}")
    made = build_deepseek_provider(api_key=_key(place), base_url=place.url, model=place.model, sdk_max_retries=0)
    made.name = made._inner.name = name  # noqa: SLF001 — откажет одно место, второе ядро по тому же имени не пропустит
    return made


def asker(system: str, *, timeout: float, max_tokens: int, temperature: Optional[float] = None,
          thinking: bool = False) -> Optional[Callable[[str], str]]:
    """Вопрос → ответ, ждёт сколько надо: звать из своего потока. ``None`` — ключа нет ни к одному месту.

    ``timeout`` — сколько ждать весь ответ одного места; молчит — спросим во втором раньше (:func:`station_net.silent_s`).
    ``thinking`` — подумать, прежде чем ответить: от десяти секунд до минуты, и мысли входят в ``max_tokens``.
    Температуру думающая модель не берёт."""
    places = [(place, _key(place)) for place in PLACES if _key(place)]
    if not places:
        return None

    async def answer(question: str) -> str:
        from rob_box_llm.provider import LLMMessage, LLMSettings  # noqa: PLC0415
        from rob_box_llm.providers.deepseek import DeepSeekProvider  # noqa: PLC0415

        thoughtful = type("ThoughtfulDeepSeek", (DeepSeekProvider,), {"_ALWAYS_BODY": _THOUGHTFUL})
        for number, (place, key) in enumerate(places, 1):
            provider = (thoughtful if thinking else DeepSeekProvider)(
                base_url=place.url, api_key=key, model=place.model, timeout=timeout)
            try:
                response = await asyncio.wait_for(provider.complete(
                    [LLMMessage(role="system", content=system), LLMMessage(role="user", content=question)],
                    settings=LLMSettings(temperature=temperature, max_tokens=max_tokens),
                    silence_s=station_net.silent_s(), again=station_net.till_again,
                ), timeout)
                return response.content
            except Exception:  # noqa: BLE001 — кончились деньги, нет сети, нет модели в подписке: спросим во втором
                if number == len(places):
                    raise
            finally:
                await provider.aclose()

    return lambda question: asyncio.run(answer(question))
