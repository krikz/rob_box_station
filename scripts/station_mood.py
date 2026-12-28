"""Радость и беда в доме: слова говорит модель, а лампа к ним молча показывает картинку — на несколько минут.

Просили 28.12.2026: за пятёрку праздновать каждый раз по-разному, а когда ребёнку трудно — поддержать. Сценку модель
придумывает к самому случаю, рисует её тот же художник, что и по просьбе, а потом на лампу возвращается прежнее."""

from __future__ import annotations

import threading
import time

MOOD_TOOL = "mood"
#: Без этих слов модели тул не показывают: он — о событии, а не о разговоре вообще.
MOOD_WORDS = tuple(
    "пятёрк пятерк четвёрк четверк тройк двойк оценк отметк экзамен контрольн сдал победи победа выигра проигра "
    "медал грамот диплом кубок похвал рожден именин научил получилось получился сумел смог горжусь счастлив радуюсь "
    "ура грустн печальн плачу плачет плакал обид обиж поссорил поругал ругал боюсь боится страшно испугал болит болею "
    "болеет заболел устал одинок скучаю расстрои трудно тяжело плохое умер потерял настроени".split())
#: Ночью погашенную лампу не зажигаем: рядом спят.
_DAY = 8, 22
_SCENE_CHARS = 200
_TEXT = (
    "Someone of this home, above all a child, tells you about something good — a five at school, a win, a birthday, "
    "something made or managed at last — or about something hard: a bad mark, a quarrel, a fear, an illness. Answer in "
    "`speech` and call this in the same command: the lamp silently shows your scene next to your words and in a few "
    "minutes goes back to what it was. Good news: be openly glad, name what exactly they did well, ask one question "
    "about it. Something hard: a kind word first, then one small step that helps right now; no lecture, no correcting "
    "of their words, no jokes about it. Not for ordinary talk and not for a request to draw.")


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`. Говорит рядом с ним сама модель."""
    return MOOD_TOOL, _TEXT, {"type": "object", "required": ["scene"], "properties": {
        "scene": {"type": "string", "description": (
            "A small scene thought up for this very case, in Russian, up to ten words, a new one every time: «щенок с "
            "медалью прыгает под салютом», «лисёнок греется у костра под звёздами».")}}}, "action.local", ""


def install_tool(stand, light) -> None:
    """Обработчик тула. Лампа и художник отвечают не сразу, а слова уже звучат: рисуем в своём потоке."""

    def mood(args: dict) -> tuple:
        scene = " ".join(str(args.get("scene") or "").split())[:_SCENE_CHARS]
        awake = _DAY[0] <= time.localtime().tm_hour < _DAY[1]
        if scene:
            threading.Thread(target=light.moment, args=(scene, awake), daemon=True).start()
        return True, {"status": "done"}

    setattr(stand.tools, f"_t_{MOOD_TOOL}", mood)
