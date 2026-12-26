"""Облака готовы к вопросу: соединения открываются, пока человек договаривает, и не рвутся между репликами.

Вопрос колонке — три облака подряд: распознавание, модель, голос. Новое соединение с каждым — имя, TCP, TLS — стоит
0,13–0,18 с (замер 26.12 на колонке), а библиотеки рвут его через пять секунд тишины: платил каждый вопрос.
"""
from __future__ import annotations

import asyncio
import time
from typing import Iterable

#: Столько соединение живёт без дела, с. Сами облака не рвут его и дольше: Яндекс — где-то между 100 и 150 с,
#: DeepSeek и MiniMax держали все 150 (замер 26.12).
KEEP_S = 100.0


def steady(kind: str, timeout):
    """``httpx.Client`` или ``httpx.AsyncClient``, который не рвёт соединение между репликами."""
    import httpx  # noqa: PLC0415  (на ПК, где идут тесты, его нет)

    return getattr(httpx, kind)(timeout=timeout, limits=httpx.Limits(keepalive_expiry=KEEP_S))


def steady_brains() -> list:
    """Модель ядра: соединение не рвётся, и перед вопросом никто не спрашивает у DeepSeek остаток на счёте.

    Спрашивало ядро (``HealthAwareFallbackLLM``): раз в пять минут, до самого запроса и по новому соединению —
    0,55–1,66 с. Колонку спрашивают реже, так что ждал почти каждый вопрос. Кончатся деньги — DeepSeek ответит 402, и
    ядро само уйдёт к запасному; проверка заранее экономила ему один отказ.

    Звать до сборки стенда. Ответ — список: при сборке в него ляжет соединение основной модели, для :class:`Ready`."""
    import openai.resources.chat.completions  # noqa: PLC0415, F401  (иначе эти 0,4 с импорта — в первом вопросе)
    from openai import _constants  # noqa: PLC0415
    from rob_box_harness.core import assembly  # noqa: PLC0415

    _constants.DEFAULT_CONNECTION_LIMITS.keepalive_expiry = KEEP_S
    assembly._default_balance_checkers = lambda spec: {}  # noqa: SLF001
    lines, build = [], assembly.build_provider

    def noticed(name):
        provider = build(name)
        client = getattr(getattr(provider, "_inner", provider), "_client", None)
        if client is not None and not lines:
            lines.append((client._client, str(client.base_url)))  # noqa: SLF001
        return provider

    assembly.build_provider = noticed
    return lines


class Ready:
    """Прозвучало имя — открыть соединения: к концу фразы они уже есть."""

    def __init__(self, lines: Iterable[tuple]) -> None:
        """``lines`` — (клиент ``httpx``, адрес): куда сейчас пойдёт вопрос."""
        self.lines, self.at, self.tasks = list(lines), -KEEP_S, ()

    def open(self) -> None:
        """По лёгкому запросу в каждое облако. Открывали недавно — соединения ещё живы."""
        now = time.monotonic()
        if now - self.at >= KEEP_S / 2:
            self.at = now
            self.tasks = [asyncio.ensure_future(self._greet(client, url)) for client, url in self.lines]

    @staticmethod
    async def _greet(client, url: str) -> None:
        try:
            if asyncio.iscoroutinefunction(client.head):
                await client.head(url)
            else:
                await asyncio.to_thread(client.head, url)
        except Exception:  # noqa: BLE001 — сети нет: об этом скажет сам вопрос
            pass
