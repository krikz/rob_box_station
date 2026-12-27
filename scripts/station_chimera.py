"""Крики зверей голосом Химеры: «изобрази слона», «порычи крокодилом».

Просьбу узнаёт ядро (``rob_box_dialog.code_order``) и заказывает крик само — модели ждать незачем. Рядом просят что-то
ещё («…погромче») — решает модель. У каждого зверя по три крика; который прозвучит, говорят слова человека («пошипи
крокодилом» — шипение), а не сказали — любой, но не тот же, что в прошлый раз.

Крики и ``profile.json`` в ``assets/chimera`` — те же файлы, что у робота (``sound_pack/chimera`` в
krikz/rob_box_project).
"""

from __future__ import annotations

import audioop
import json
import random
import wave
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_offline

#: Тул ядра: чей крик и слова человека.
CRY_TOOL = "chimera_perform"
#: Он же словами колонки: в каталоге ядра он описан для робота и его музыки.
CRY_TOOL_DESCRIPTION = (
    "Play the cry of an animal, made by CHIMERA. Call it when the person asks you to imitate one of these («изобрази "
    "слона», «как кричит тюлень»); any growl («порычи», «как медведь») is the alligator's. It sounds at once, no words "
    "needed. For an animal that is not listed speak its cry yourself and nothing else: «Мяу! Мр-р-мяу!».")
#: С этих слов просят зверя подать голос. Без них тула у модели нет: на «чем отличается крокодил от аллигатора?» она
#: рычала вместо ответа (27.12).
CRY_WORDS = tuple(
    "изобраз покаж сделай издай издает издаёт передразн подражай побудь звук голос говорит говорят крич крик рыч рык "
    "порыч зарыч воет вой повой мяук лает лай полай гав пищ писк трещ стрекоч кряк хрюк мыч ржет ржёт карк щебе чирик "
    "жужж квак поет поёт труб шип пошип".split())
#: Робот перекрикивает свои колёса: его крики на 10 дБ громче речи. Дома хватит четырёх.
HOME_GAIN = 0.5


class Cry(NamedTuple):
    """Крик: чей, как называется, файл и начала слов, которыми просят именно его («шип» — «пошипи»)."""

    creature: str
    name: str
    path: Path
    words: tuple = ()

    def pcm(self) -> bytes:
        """Звук крика — таким же потоком, как готовые фразы колонки."""
        with wave.open(str(self.path)) as wav:
            rate, frames = wav.getframerate(), wav.readframes(wav.getnframes())
        return audioop.mul(audioop.ratecv(frames, 2, 1, rate, station_offline.RATE, None)[0], 2, HOME_GAIN)


def load_cries(base: Path) -> tuple:
    """Крики комплекта. Нет файла — нет и крика."""
    folder = base / "assets" / "chimera"
    rows = json.loads((folder / "profile.json").read_text(encoding="utf-8"))["calls"]
    cries = (Cry(row["creature"], row["call"], folder / row["file"], tuple(row["words"])) for row in rows)
    return tuple(cry for cry in cries if cry.path.is_file())


def pick(cries: tuple, creature: str, text: str, last: str, choose: Callable = random.choice) -> Optional[Cry]:
    """Крик зверя по словам человека; ``last`` — какой звучал в прошлый раз. Зверя нет — ``None``."""
    own = [cry for cry in cries if cry.creature == creature]
    said = text.lower().replace("ё", "е").split()
    asked = [cry for cry in own if any(stem in word for stem in cry.words for word in said)]
    fresh = [cry for cry in asked or own if cry.name != last]
    return choose(fresh or asked or own) if own else None


def install_tool(stand, cries: tuple, log: Callable[[str], None]) -> None:
    """Обработчик тула. Динамик — ``stand.rbx_live``: стенд без него (сухой прогон) не кричит."""
    last: dict = {}

    def cry(args: dict) -> tuple:
        live, creature = getattr(stand, "rbx_live", None), str(args.get("creature") or "")
        chosen = pick(cries, creature, str(args.get("text") or ""), last.get(creature, "")) if live else None
        if chosen is None:
            return False, {"status": "rejected", "reason": "unknown_creature"}
        last[creature] = chosen.name
        log(f"🐘 {creature}: {chosen.name}")
        live.sound(chosen.pcm(), f"{creature}: {chosen.name}")
        return True, {"status": "done", "call": chosen.name}

    setattr(stand.tools, f"_t_{CRY_TOOL}", cry)
