"""Сценка для лампы: лист, который придумала модель, → программа на языке Lux (ADR-0148).

Модель решает, кто на картинке, что он делает, где и какая погода, и отвечает коротким листом JSON — поля и слова в нём
описаны ей в ``assets/lamp/director.txt``. Кому где стоять, какого он размера и как движется, решает код: смысл просьбы
модель чувствует, а место на экране — нет, у неё рыба закрывала кота, а свечи стояли перед тортом."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional, Union

import station_lux as lux
from station_stage import (AIRY, LIGHTS, PACE, PLACES, ROUND, SHOWS, SKY, TALL, WEATHER, WIDE, Actor, Stage, big_sun,
                           heaven, sky)

#: Что герой делает, что от него исходит и где второй — слова листа, которые понимает код.
DOES = ("stand walk run ride swim fly jump flip dance sleep shake spin swing pulse fall rise eat").split()
GIVES = ("fire water fountain lava smoke steam exhaust sparks magic hearts notes tears zzz bubbles light").split()
WHERE = ("ahead behind above below on").split()
#: Летит вперёд — герой отступает к краю; поднимается — ему нужно место сверху.
_FORWARD, _UPWARD = ("fire", "water", "magic"), ("fountain", "lava", "smoke", "steam", "notes", "hearts", "zzz")
#: Ряд, с которого начинается надпись, и сколько в ней букв.
_WORDS_TOP, _WORDS_MAX = 11, 24


class SheetError(ValueError):
    """Лист не сыграть: что в нём не так, словами для модели."""


# ------------------------------------------------------------------ лист


def order_for(what: str, before: Optional[dict] = None) -> str:
    """Просьба модели. ``before`` — картинка, которая сейчас на лампе: вдруг это поправка к ней."""
    order = f"Нарисуй: {what}."
    if not before:
        return order
    sheet = before.get("sheet")
    if not sheet:  # из комплекта или из самой лампы: известно только имя
        return f"Сейчас на лампе готовая картинка «{before['name']}», листа у неё нет.\n\nНовая просьба. {order}"
    now = json.dumps({key: value for key, value in sheet.items() if key != "art"}, ensure_ascii=False)
    art = " Героя ты рисовал сам, его art сохранён: пришли новый, только если правишь сам рисунок." * ("art" in sheet)
    return f"Сейчас на лампе твоя сценка по просьбе «{before.get('asked', '')}»:\n{now}{art}\n\nНовая просьба. {order}"


def read(answer: str) -> dict:
    """Лист из ответа модели."""
    start, end = answer.find("{"), answer.rfind("}")
    try:
        sheet = json.loads(answer[start:end + 1])
    except ValueError:
        raise SheetError("В ответе нет листа JSON.") from None
    if not isinstance(sheet, dict):
        raise SheetError("Лист должен быть объектом JSON.")
    return sheet


def kept(sheet: dict, before: Optional[dict]) -> dict:
    """Лист с рисунком, который модель сделала раньше: героя она оставила, а сам рисунок не повторила."""
    drawn = (before or {}).get("sheet", {})
    same = "art" in drawn and "art" not in sheet and sheet.get("who") and sheet.get("who") == drawn.get("who")
    return {**sheet, "art": drawn["art"]} if same else sheet


def _word(sheet: dict, key: str, known) -> str:
    """Слово листа, если код его понимает. Выдумала модель другое — его просто нет."""
    said = str(sheet.get(key) or "").strip().lower()
    return said if said in known else ""


def _paints(said) -> list:
    """Цвета списком или строкой: «white blue red»."""
    words = said if isinstance(said, list) else re.findall(r"[a-z]+", str(said or "").lower())
    return [paint for paint in (str(word).strip().lower() for word in words) if paint in lux.PAINTS]


def _found(book: Path, who: str) -> Optional[lux.Figure]:
    """Фигурка по имени: «пожарная машина» или ``fire_engine``."""
    slug = re.sub(r"[^a-z0-9]+", "_", who.lower()).strip("_")
    return (lux.figure_by_slug(book, slug) if slug else None) or lux.figure_called(book, who)


def _drawn(art: dict) -> lux.Drawing:
    """Рисунок, который модель сделала сама: ``{"paints": {"Y": "ffaa00"}, "rows": ["..YY..", …]}``."""
    rows = [str(row).rstrip() for row in art.get("rows") or [] if str(row).strip()]
    width = max(map(len, rows), default=0)
    if not 4 <= len(rows) <= 15 or not 3 <= width <= 16:
        raise SheetError("В art нужно от 4 до 15 рядов, в каждом не больше 16 точек.")
    letters, colours = {}, []
    for key, value in (art.get("paints") or {}).items():
        code = str(value).lstrip("#")
        if len(str(key)) != 1 or not re.fullmatch(r"[0-9a-fA-F]{6}", code):
            raise SheetError(f"Краска «{key}» в art непонятна: нужна одна буква и цвет вида ff8800.")
        if key not in ".o":
            letters[key] = chr(65 + len(colours))
            colours.append(tuple(bytes.fromhex(code)))
    unknown = sorted(set("".join(rows)) - set(letters) - set(".o "))
    if unknown:
        raise SheetError(f"В art нет краски для букв: {', '.join(unknown)}.")
    return lux.Drawing(colours, ["".join("." if dot == " " else letters.get(dot, dot) for dot in row).ljust(width, ".")
                                 for row in rows])


# ------------------------------------------------------------------ расстановка


def compose(sheet: dict, book: Path) -> str:
    """Лист → программа. ``book`` — набор фигурок. Не сыграть — :class:`SheetError`: её слова уйдут модели."""
    stage, name = Stage(book), lux.titled(str(sheet.get("name") or ""))
    who, second, words = (str(sheet.get(key) or "").strip() for key in ("who", "second", "text"))
    show = _word(sheet, "show", SHOWS)
    if show and not who:
        SHOWS[show](stage, _paints(sheet.get("paints")))
        _write(stage, words)
        return stage.program(name)
    does, place, weather, light = (_word(sheet, key, known) for key, known in (
        ("does", DOES), ("place", PLACES), ("weather", WEATHER), ("light", LIGHTS)))
    if not (who or place or weather or words):
        raise SheetError("Лист пустой: нет ни героя, ни места, ни show.")
    art = sheet.get("art")
    hero = _drawn(art) if isinstance(art, dict) and art.get("rows") else _found(book, who) if who else None
    if who and hero is None:
        raise SheetError(f"Фигурки «{who}» нет. Назови похожую из списка или нарисуй сам в art.")
    other = _found(book, second) if second and hero else None
    if second and hero and other is None:
        raise SheetError(f"Фигурки «{second}» нет. Назови другую или убери second.")

    right = str(sheet.get("look") or "").lower() == "right"
    if does == "flip":
        place = "slope"
    if place != "clouds" or light:
        sky(stage, light)
    ground = PLACES[place](stage, PACE.get(does, 0) if hero else 0, right, light) if place else TALL
    if does == "flip":
        _ramps(stage, right)
    view = not hero and (light == "sunset" or place == "sea" and light)
    above = _word(sheet, "sky", SKY)
    heaven(stage, "" if view and above == "sun" else above, right)
    if view:
        big_sun(stage, light, 0 if place in ("mountains", "slope", "city") else 4 if light == "sunset" else 1)
    if weather:
        WEATHER[weather](stage)
    _write(stage, words)
    if hero:  # последним: искрам и дыму достаются слои, которые остались
        _heroes(stage, sheet, hero, other, (does or "stand", right, ground, place, bool(words)))
    return stage.program(name)


def _heroes(stage: Stage, sheet: dict, hero: Union[lux.Figure, lux.Drawing], other: Optional[lux.Figure],
            how: tuple) -> None:
    """Герой, второй и то, что от героя исходит."""
    does, right, ground, place, words = how
    paint, second_paint = (_word(sheet, key, lux.PAINTS) for key in ("paint", "second_paint"))
    gives = _word(sheet, "gives", GIVES) or ("zzz" if does == "sleep" else "")
    where, airy = _word(sheet, "where", WHERE) or "ahead", place in AIRY
    floor = min(ground, _WORDS_TOP - 1) if words else TALL if airy else ground  # надпись занимает низ
    count = sheet.get("count")
    if isinstance(count, int) and 2 <= count <= 5 and not other:
        _crowd(stage, hero, count, (does, right, floor, paint, airy))
        return
    height = min(_room(does, gives, bool(place), bool(other), words), floor - 1)
    drawing = lux.fitting(hero, WIDE, height + 1) if isinstance(hero, lux.Figure) else hero
    flag = isinstance(hero, lux.Figure) and hero.slug.startswith("flag_")
    actor = Actor("flag" if flag else "hero", drawing, paint, right)
    left, top = (WIDE - actor.width) / 2, floor - actor.height
    if airy and (other or gives not in _UPWARD):
        top = top / 2
    if gives in _FORWARD and not other:
        left = 0 if right else WIDE - actor.width
    actor = actor._replace(left=int(left), top=int(top) + (place == "sea"))
    if other:
        actor, prop = _pair(actor, other, second_paint, (where, right, floor, gives))
        _second(stage, prop, does, where, actor)
    height_now = _play(stage, actor, "run" if does == "eat" else does)
    if gives:
        _gives(stage, gives, actor, height_now)


def _room(does: str, gives: str, place: bool, other: bool, words: bool) -> int:
    """Во сколько рядов герой: один и на чёрном — во всю лампу, а чем больше вокруг дела, тем он меньше."""
    if other or words or gives in _FORWARD:
        return 9
    if gives in _UPWARD or does in ("jump", "flip", "fall", "rise"):
        return 9 if place else 11
    return 11 if place or does in PACE else 14


def _pair(actor: Actor, other: lux.Figure, paint: str, how: tuple) -> tuple:
    """Двое: кто где стоит. Они не задевают друг друга, а вместе умещаются с одной стороны лампы."""
    where, right, floor, gives = how
    if where in ("above", "below", "on"):
        prop = Actor("second", lux.fitting(other, WIDE, max(7, TALL - actor.height + 3)), paint, right)
        prop = prop._replace(left=int((WIDE - prop.width) / 2), top=0 if where == "above" else floor - prop.height)
        if where == "above":
            return actor._replace(top=floor - actor.height), prop
        return actor._replace(top=max(0, prop.top - actor.height + (2 if where == "on" else 0))), prop
    narrow = WIDE + 2 - actor.width - (2 if gives in _FORWARD else 0)
    prop = Actor("second", lux.fitting(other, max(7, narrow), 9), paint, right)
    first = (where == "behind") == right  # второй — слева
    prop = prop._replace(left=-1 if first else WIDE + 1 - prop.width, top=actor.top + actor.height - prop.height)
    return actor._replace(left=WIDE + 1 - actor.width if first else -1), prop


def _second(stage: Stage, prop: Actor, does: str, where: str, actor: Actor) -> None:
    """Второй на своём месте. Того, кого едят, тянет к герою, и у самого рта он пропадает."""
    if does == "eat":
        way = f"{prop.left:g} {'-' if actor.right else '+'} {abs(prop.middle - actor.front):g} * fract(t * 0.4)"
        stage.twice(stage.cast(prop), way, f"y = {prop.top:g} + sin(t * 4)", "visible = step(fract(t * 0.4), 0.85)",
                    "z = 5", *_eyes(prop))
        return
    under = where in ("on", "below")
    move = {"run": "stand" if under else "jump", "ride": "ride", "swim": "swim"}.get(does, "stand")
    x, y, more = _moves(move, prop)
    # Высокому на корабле не выпрямиться: он встаёт за борт
    hidden = where == "on" and actor.top + actor.height > prop.top + 2
    stage.twice(stage.cast(prop), x, f"y = {y}", f"z = {5 if hidden else 3}", *_eyes(prop), *more)


def _crowd(stage: Stage, hero: Union[lux.Figure, lux.Drawing], count: int, how: tuple) -> None:
    """Несколько одинаковых — по кругу, каждый в свой такт."""
    does, right, floor, paint, airy = how
    every = ROUND / count
    drawing = lux.fitting(hero, int(every) + 1, 12 if count < 3 else 10) if isinstance(hero, lux.Figure) else hero
    actor = Actor("hero", drawing, paint, right)
    top = floor - actor.height
    x, y, more = _moves(does, actor._replace(top=top // 2 if airy else top, left=round((every - actor.width) / 2)))
    late = re.sub(r"\bt \*", "(t + k * 0.6) *", y)
    stage.layer(stage.cast(actor), f"x = k * {every:g} + {x}", f"y = {late}", "z = 4", *_eyes(actor, does == "sleep"),
                *more, times=count)


def _ramps(stage: Stage, right: bool) -> None:
    """Трамплин едет навстречу и оказывается под героем, когда тот взлетает."""
    rows = (".....##", "...####", ".######", "#######")
    stage.sprites["ramp"] = lux.sprite("ramp", *(row if right else row[::-1] for row in rows))
    stage.twice("ramp", "13 - fract(t / 3) * 16" if right else "fract(t / 3) * 16 - 4", "y = 9",
                "color rgb(140, 155, 180)", "z = -4")


def _write(stage: Stage, words: str) -> None:
    """Надпись внизу, на чёрном: короткая — с обеих сторон, длинная идёт по кругу."""
    line = lux.lettered(words)[:_WORDS_MAX].rstrip()
    if not line:
        return
    stage.field("rgb(0, 0, 0)", f"step({_WORDS_TOP - 1}, y)", 8.5)
    stage.sprites["words"] = f'text words "{line}"\n'
    long, look = 4 * len(line) - 1, (f"y = {_WORDS_TOP}", "color rgb(255, 120, 20)", "z = 9")
    if long <= WIDE:
        stage.twice("words", f"{(WIDE - long) // 2}", *look)
    else:
        stage.layer("words", "x = 0 - t * 4" if long <= ROUND else f"x = 16 - fmod(t * 7, {long + ROUND})", *look)


# ------------------------------------------------------------------ движение


def _moves(does: str, actor: Actor) -> tuple:
    """Как движется тот, кто что-то делает: выражения для x (от левого края сценки) и y и прочие строки слоя."""
    left, top = f"{actor.left:g}", f"{actor.top:g}"
    path = 2 * actor.height + TALL
    high = min(4, max(2, actor.top + 1))
    moves = {
        "walk": (left, f"{top} - abs(sin(t * 5))"),
        "run": (left, f"{top} - 1.6 * abs(sin(t * 9))"),
        "ride": (left, f"{top} - step(0.86, fract(t * 1.7))"),
        "swim": (left, f"{top} + sin(t * 1.6)"),
        "fly": (f"{left} + 0.7 * sin(t * 0.9)", f"{top} + 1.3 * sin(t * 1.8)"),
        "jump": (left, f"{top} - {high:g} * abs(sin(t * 3))"),
        "flip": (left, f"{top} - 48 * max(0, fract(t / 3) - 0.5) * (1 - fract(t / 3))",
                 f"rotation = {'' if actor.right else '-'}2 * pi * max(0, 2 * fract(t / 3) - 1)", "smooth = 1"),
        "dance": (f"{left} + 1.2 * sin(t * 4)", f"{top} - 1.4 * abs(sin(t * 4))"),
        "shake": (f"{left} + step(0.5, fract(t * 8))", top),
        "spin": (left, top, "rotation = t * 3", "smooth = 1"),
        "swing": (left, f"{top} + 0.5", "rotation = 0.35 * sin(t * 2)", "smooth = 1"),
        "fall": (f"{left} + 1.5 * sin(t * 1.5)", f"fmod(t * 5, {path}) - {actor.height}"),
        "rise": (left, f"{TALL} - fmod(t * 5, {path})"),
        "sleep": (left, top),
    }
    # Живой дышит и когда просто стоит, а дом и торт — нет
    x, y, *more = moves.get(does) or (left, f"{top} + 0.6 * sin(t * 1.7)" if actor.alive else top)
    return x, y, more


def _eyes(actor: Actor, asleep: bool = False) -> list:
    return [] if not actor.alive else ["frame = 1" if asleep else lux.BLINK]


def _play(stage: Stage, actor: Actor, does: str) -> str:
    """Вывести героя на сцену. Отдаёт выражение его высоты: за ним полетят искры и дым."""
    x, y, more = _moves(does, actor)
    if does == "dance":  # в такт поворачивается то влево, то вправо
        for right, now in ((False, "step(fract(t * 0.64), 0.4999)"), (True, "step(0.5, fract(t * 0.64))")):
            stage.twice(stage.cast(actor, right), x, f"y = {y}", "z = 4", f"visible = {now}", *_eyes(actor))
    elif does == "pulse":  # тук-тук и пауза: на каждом ударе больше
        beat = "step(fract(t), 0.14) + step(0.28, fract(t)) * step(fract(t), 0.42)"
        small = actor._replace(name=actor.name + "_in", drawing=lux.smaller(actor.drawing))
        inner = actor.left + (actor.width - small.width) / 2, actor.top + (actor.height - small.height) / 2
        stage.twice(stage.cast(actor), x, f"y = {actor.top:g}", "z = 4", f"visible = {beat}")
        stage.twice(stage.cast(small), f"{inner[0]:g}", f"y = {inner[1]:g}", "z = 4", f"visible = 1 - ({beat})")
    else:
        stage.twice(stage.cast(actor), x, f"y = {y}", "z = 4", *_eyes(actor, does == "sleep"), *more)
    return y


# ------------------------------------------------------------------ что от героя исходит


def _gives(stage: Stage, what: str, actor: Actor, y: str) -> None:
    middle, mouth = f"{actor.middle - 0.5:g}", f"{y} + {actor.height * 0.4:.1f}"
    ahead, behind = (f"{actor.front:g} +", f"{actor.left + 1:g} -") if actor.right else (
        f"{actor.front:g} -", f"{actor.left + actor.width - 2:g} +")
    if what == "fire":
        stage.motes(12, f"{ahead} 8 * {{p}}", f"{mouth} + 4 * {{p}} * sin({{n}} * 2.4)",
                    "color hsv(48 - 44 * {p}, 1, 1)", "alpha = 1.2 - {p}", "smooth = 1", "blend = add",
                    "visible = step(0.35, fract(t * 0.3))", "z = 6", speed=1.1)
    elif what == "water":  # с крыши, дугой — и сверху на того, кто впереди
        stage.motes(14, f"{ahead} 9 * {{p}} - {1 if actor.right else -1}", f"{y} + 1 - 15 * {{p}} + 21 * {{p}} * {{p}}",
                    "color rgb(80, 170, 255)", "alpha = 1.4 - {p}", "z = 6", speed=1.3)
    elif what == "magic":
        stage.motes(12, f"{ahead} 9 * {{p}}", f"{mouth} + 2.5 * sin({{p}} * 9 + {{n}})",
                    "color hsv({n} * 47 + t * 80, 0.9, 1)", "alpha = 1.2 - {p}", "smooth = 1", "z = 6", speed=1.2)
    elif what in ("fountain", "lava"):
        colour = "rgb(90, 170, 255)" if what == "fountain" else "hsv(44 - 40 * {p}, 1, 1)"
        high = max(3.0, actor.top)
        stage.motes(14, f"{middle} + 6 * {{p}} * sin({{n}} * 2.6)",
                    f"{y} - {4 * high:g} * {{p}} + {4.6 * high:g} * {{p}} * {{p}}", f"color {colour}",
                    "alpha = 1.3 - {p}", "z = 6", speed=0.8)
    elif what in ("smoke", "steam"):
        colour = "rgb(95, 90, 105)" if what == "smoke" else "rgb(120, 130, 145)"
        stage.motes(8, f"{middle} + {{p}} * 3 * sin({{n}} * 2.2 + t)", f"{y} + 1 - 6 * {{p}}", f"color {colour}",
                    "scale = 1 + floor(2 * {p})", "alpha = 0.8 * (1 - {p})", "z = 4", speed=0.5)
    elif what == "exhaust":
        stage.motes(9, f"{behind} 6 * {{p}}", f"{y} + {actor.height * 0.75:.1f} + 2 * {{p}} * sin({{n}} * 2.2)",
                    "color hsv(46 - 40 * {p}, 1 - 0.4 * {p}, 1 - 0.5 * {p})", "alpha = 1.1 - {p}", "smooth = 1",
                    "z = 1", speed=1.3)
    elif what == "sparks":
        turn = "{n} * 0.785 + t * 0.6"
        stage.motes(8, f"{middle} + {actor.width * 0.6:.1f} * cos({turn})",
                    f"{actor.top + actor.height / 2:g} + {actor.height * 0.6:.1f} * sin({turn})",
                    "color rgb(255, 200, 80)", "alpha = pow(abs(sin(t * 2.3 + {n} * 1.7)), 5)", "z = 6")
    elif what in ("hearts", "notes", "zzz"):
        name, shape, colour, number = {
            "hearts": ("heart", lux.sprite("heart", "#.#", "###", ".#."), "hsv(345, 1, 1)", 4),
            "notes": ("note", lux.sprite("note", ".##", ".#.", "##."), "hsv(t * 60 + {n} * 90, 0.9, 1)", 4),
            "zzz": ("zed", 'text zed "Z"\n', "rgb(120, 150, 230)", 2)}[what]
        stage.sprites[name] = shape
        stage.motes(number, f"{ahead} {{p}} * 3 + 1.5 * sin({{p}} * 6 + {{n}}) - 1", f"{y} + 2 - 9 * {{p}}",
                    f"color {colour}", "alpha = 1.3 - {p}", "z = 6", use=name, speed=0.35)
    elif what == "tears":
        stage.motes(4, f"{middle} - 2.5 + 5 * ({{n}} % 2)", f"{y} + {actor.height * 0.45:.1f} + 8 * {{p}} * {{p}}",
                    "color rgb(60, 150, 255)", "alpha = 1.3 - {p}", "z = 6", speed=0.7)
    elif what == "bubbles":
        stage.motes(6, f"{actor.front:g} + 1.2 * sin({{p}} * 9 + {{n}})", f"{mouth} - 10 * {{p}}",
                    "color rgb(110, 180, 220)", "alpha = 1 - 0.6 * {p}", "smooth = 1", "z = 6", speed=0.4)
    elif what == "light":
        middle_y = actor.top + actor.height / 2
        stage.field(f"rgb({lux.shine(actor.drawing, actor.paint)})", " + ".join(
            f"0.6 * max(0, 1 - dist(x, y, {actor.middle - 0.5 + side:g}, {middle_y:g}) / 9)" for side in (0, WIDE))
            + " + 0.05 * sin(t * 2)", -9)
