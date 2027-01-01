"""Ей ли это сказали: судья слушает вместе с колонкой и пока только пишет в журнал, что решил бы.

Имя бывает слышно и там, где его нет: 31.12 своё ухо услышало «Игорёк», 0,97, в чужом разговоре — и колонка в него
влезла. А после вопроса она слушает без имени, и за ответ сойдёт любая фраза рядом. За два дня в дороге из 136 фраз без
имени она приняла пятнадцать, и штук пять были не ей.

Судья — Jev: он не разговаривает, а выбирает из двух, «колонке» или «людям», за полсекунды — пока модель разговора ещё
думает над ответом. Спрашивать его надо именно выбором: на «да или нет» он отвечает наугад (83 фразы, 31.12: различает
0,98 против 0,58, где 0,5 — монетка). Ответит ли колонка, решает пока код, как и раньше: сначала — сравнить по журналу.

Ключ — ``JEV_API_KEY``. Нет его — нет и судьи: слова дальше обычных облаков не уходят."""

from __future__ import annotations

import os
import threading
import time
from typing import Callable, Optional

import station_net
from station_words import quoted

URL, MODEL, KEY = "https://api.typesafe.ai/v1/systemone", "jev-1.13.0", "JEV_API_KEY"
#: Дольше судья уже не нужен: модель разговора к этому времени ответила. Что сказала колонка, помним столько.
WAIT_S, LATELY_S = 3.0, 60.0
#: Отказ насовсем: ключ не тот или «not available in your region» — отвечает он не во всякой сети. Слова туда больше не шлём,
#: а через столько проверим снова.
_CLOSED, _CLOSED_S = (401, 403, 451), 12 * 3600.0
_WHOM = {
    "type": "choice",
    "instructions": "A smart speaker at home heard this phrase. Whom was the phrase said to?",
    "criteria": {
        "speaker": "To the smart speaker: a command it can carry out (music, volume, lamp, timer, weather, messages), "
                   "a question to it, or an answer to what it has just asked or told",
        "people": "To another person in the room or on the phone, a remark about somebody or something, or words "
                  "from a TV"}}


def _judged(key: str, state: dict, client: Optional[object] = None) -> float:
    """Насколько судья уверен, что сказано колонке: от нуля до единицы."""
    client = client or station_net.steady("Client", WAIT_S)
    answer = client.post(URL, headers={"Authorization": f"Bearer {key}"}, json={
        "model": MODEL, "state": state, "questions": {"whom": _WHOM}})
    answer.raise_for_status()
    return float(answer.json()["answers"]["whom"]["probabilities"]["speaker"])


class ToMe:
    def __init__(self, log: Callable[[str], None], ask=_judged, clock: Callable[[], float] = time.monotonic) -> None:
        self._log, self._ask, self._clock = log, ask, clock
        self._said, self._at, self._till = "", float("-inf"), float("-inf")

    def said(self, line: str) -> None:
        """Колонка сказала это: без этих слов «второй» и «а завтра?» — просто слова."""
        self._said, self._at = line, self._clock()

    def wonder(self, words: str, awaited: bool) -> None:
        """Имени в этих словах нет, а колонка их приняла: ``awaited`` — слушала без имени, иначе имя послышалось. Никого
        не ждёт."""
        key = os.environ.get(KEY, "").strip()
        if not key or self._clock() < self._till:
            return
        before = self._said if self._clock() - self._at < LATELY_S else ""
        why = ("the wake word was only half-heard; the name is not in the words" if not awaited else
               "the speaker asked a question and waits for the answer" if before.rstrip().endswith("?") else
               "the speaker has just answered and still listens")
        state = {"heard phrase (Russian)": words, "why the speaker is listening": why}
        if before:
            state["what the speaker said just before (Russian)"] = before[-300:]
        threading.Thread(target=self._wonder, args=(key, words, awaited, state), daemon=True).start()

    def _wonder(self, key: str, words: str, awaited: bool, state: dict) -> None:
        began = self._clock()
        try:
            sure = self._ask(key, state)
        except Exception as exc:  # noqa: BLE001 — сеть, ключ, срок: судья молчит, а колонка живёт как жила
            code = getattr(getattr(exc, "response", None), "status_code", 0)
            if code in _CLOSED:
                self._till = self._clock() + _CLOSED_S
            return self._log(f"⚖ судья не ответил: {code or type(exc).__name__}"
                             + "; спрошу снова часов через двенадцать" * (code in _CLOSED))
        self._log(f"⚖ {quoted(words)} — {'мне' if sure >= 0.5 else 'не мне'}, {sure:.2f} за "
                  f"{self._clock() - began:.1f} с; {'слушала без имени' if awaited else 'имя послышалось'}")
