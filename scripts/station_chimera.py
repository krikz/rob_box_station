"""Крики зверей голосом Химеры: «помяукай», «изобрази слона» — и звери сказок.

Просьбу узнаёт ядро (``rob_box_dialog.code_order``) и заказывает крик само — модели ждать незачем. Рядом просят что-то
ещё («…погромче») — решает модель. У каждого зверя по два-три крика; который прозвучит, говорят слова человека («пошипи
крокодилом» — шипение), а не сказали — любой, но не тот же, что в прошлый раз.

Сказка назвала волка — за абзацем он воет. Кому и когда подать голос, решает ядро (``rob_box_dialog.plan.cries``): новых
зверей — до шести, а в сказке на ночь — тишина.

Крики и ``profile.json`` в ``assets/chimera`` — те же файлы, что у робота (``sound_pack/chimera`` в
krikz/rob_box_project).
"""

from __future__ import annotations

import audioop
import json
import random
import re
import wave
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_offline
from station_words import same

#: Тул ядра: чей крик и слова человека.
CRY_TOOL = "chimera_perform"
#: Он же словами колонки: в каталоге ядра он описан для робота и его музыки.
CRY_TOOL_DESCRIPTION = (
    "Play the cry of an animal, made by CHIMERA. Call it when the person asks you to imitate one of these («изобрази "
    "слона», «как кричит тюлень»); a lion, a tiger and a dragon roar like the bear. It sounds at once, no words "
    "needed. For an animal that is not listed speak its cry yourself and nothing else: «И-а! И-а!».")
#: С этих слов просят зверя подать голос. Без них тула у модели нет: на «чем отличается крокодил от аллигатора?» она
#: рычала вместо ответа (27.12).
CRY_WORDS = tuple(
    "изобраз покаж сделай издай издает издаёт передразн подражай побудь звук голос говорит говорят крич крик рыч рык "
    "порыч зарыч воет вой повой мяук лает лай полай гав пищ писк трещ стрекоч кряк хрюк мыч ржет ржёт карк щебе чирик "
    "жужж квак поет поёт труб шип пошип кудах гогоч гогот кулды".split())
#: Робот перекрикивает свои колёса: его крики на 10 дБ громче речи. Дома хватит четырёх, а в сказке зверь не громче
#: рассказчика.
HOME_GAIN, TALE_GAIN = 0.5, 0.35

#: Сразу после крика: «а кошку?», «а как лев рычит?» — просят следующего.
_NEXT = re.compile(r"(?P<name>\w+\W+)??(?:ну\s+|и\s+)?(?:а|и|теперь|ещё|еще)(?:\s+(?:теперь|как|ещё|еще))*\s+"
                   r"(?P<who>[а-яё]+)(?:\s+(?:говорит|кричит|делает|воет|рычит|по[её]т|лает|мычит))?\W*",
                   re.IGNORECASE)
_BEASTS = ("аллигатор крокодил волк ворона змея коза комар корова кошка кот котик лошадь конь лягушка медведь мышь "
           "мышка петух птица птичка свинья поросенок слон собака собачка пес сова тюлень утка лев тигр дракон осел "
           "ослик овца баран курица курочка цыпленок обезьяна гусь индюк сверчок пчела муха лиса заяц еж ежик кит "
           "дельфин бык жираф зебра голубь кукушка").split()


class Cry(NamedTuple):
    """Крик: чей, как называется, файл и начала слов, которыми просят именно его («шип» — «пошипи»)."""

    creature: str
    name: str
    path: Path
    words: tuple = ()

    def pcm(self, gain: float = HOME_GAIN) -> bytes:
        """Звук крика — таким же потоком, как готовые фразы колонки."""
        with wave.open(str(self.path)) as wav:
            rate, frames = wav.getframerate(), wav.readframes(wav.getnframes())
        return audioop.mul(audioop.ratecv(frames, 2, 1, rate, station_offline.RATE, None)[0], 2, gain)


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


def another(text: str, calls: list) -> str:
    """«Изобрази корову» — «а кошку?»: просьба целиком. 29.12 на второе модель ответила словом «Мяу!». ``calls`` — тулы
    прошлого хода: кричал в нём зверь или нет."""
    match = _NEXT.fullmatch(text.strip()) if calls and calls[-1][0] == CRY_TOOL else None
    who = match["who"].lower().replace("ё", "е") if match else ""
    if not any(same(who, beast) for beast in _BEASTS):
        return text
    return f"{match['name'] or ''}изобрази {match['who']}"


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


def install_tales(stand, cries: tuple, log: Callable[[str], None]) -> None:
    """Звери сказки: ``stand.ports`` узнаёт, за какими абзацами кто кричит, и сам крик. Шёпотом и на письмо со страницы
    (``live.wordy``) рассказ идёт без криков."""
    from rob_box_dialog.plan import cries as tale  # noqa: PLC0415  (ядро — в пути только у хоста)

    known, last = tuple(dict.fromkeys(cry.creature for cry in cries)), {}

    def beasts(perf) -> dict:
        live = getattr(stand, "rbx_live", None)
        if live is None or live.wordy():
            return {}
        return tale.cues(perf.segments, tale.told_with(perf.kind, known))

    def cry(beast) -> None:
        chosen = pick(cries, beast.sound, beast.caption, last.get(beast.sound, ""))
        last[beast.sound] = chosen.name
        log(f"🐾 {beast.caption}: {chosen.name}")
        stand.rbx_live.sound(chosen.pcm(TALE_GAIN), beast.caption)

    stand.ports.beasts, stand.ports.cry = beasts, cry
