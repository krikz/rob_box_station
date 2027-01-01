"""Сценка для лампы: лист, который придумала модель, → программа на языке Lux (ADR-0148).

Модель решает, кто на картинке, что он делает, где и какая погода, и отвечает коротким листом JSON — поля и слова в нём
описаны ей в ``assets/lamp/director.txt``. Кому где стоять, какого он размера и как движется, решает код: смысл просьбы
модель чувствует, а место на экране — нет, у неё рыба закрывала кота, а свечи стояли перед тортом."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable, Optional, Union

import station_company as company
import station_film
import station_lux as lux
from station_film import SheetError
from station_stage import (AIRY, AROUND, CALLED, FOR_A_HERO, LAYERS, LIGHTS, PACE, PLACES, ROUND, SENSORS, SHOWS, SKY,
                           SOLID, TALL, WEATHER, WIDE, Actor, Stage, behind, big_sun, heaven, sky)
from station_wear import HATS, worn
from station_words import alike, words_of

#: Что герой делает, что от него исходит и где второй — слова листа, которые понимает код.
DOES = ("stand walk run ride swim fly jump flip dance circle sleep shake spin swing pulse fall rise eat throw grow"
        ).split()
GIVES = ("fire shot sound water stream fountain lava smoke steam exhaust sparks magic hearts notes tears zzz bubbles "
         "light").split()
WHERE = ("ahead behind above below on").split()
#: Во сколько раз быстрее обычного всё движется.
SPEEDS = {"slow": 0.5, "fast": 1.8}
#: Летит вперёд — герой отступает к краю; поднимается — ему нужно место сверху. Герой не шире ``_SLIM`` вместе с каймой
#: оставляет место и во весь рост.
_FORWARD, _SLIM = ("fire", "shot", "sound", "water", "stream", "magic"), 9
_UPWARD = ("fountain", "lava", "smoke", "steam", "notes", "hearts", "zzz")
#: Танцуют несколько — и вместе идут по кругу. А хоровод водят вокруг кого-то: столько их и столько точек в секунду.
_RING_DANCE, _RING, _RING_PACE = 1.5, 4, 2.2
#: Как часто стреляет: доля пути снаряда. На первых долях — вспышка.
_SHOT = "fract(t * 0.5)"
#: Превращение: сколько секунд каждый на сцене, какую долю их он растёт и сколько их бывает.
_TURN_S, _GROWS, _TURNS_MOST = 3.2, 0.36, 5
#: Вокруг неё водят хоровод, если не сказано вокруг кого.
_TREE, _TOWER = "christmas_tree", "kremlin_clock"
#: Что в листе о герое: мультик говорит об этом сам.
_HERO = ("who", "second", "does", "art", "draw", "then", "wears", "count", "look", "people")
#: Голову крупно художник рисует отдельно от него самого, и дома она лежит под своим именем. Что в листе ей ни к чему.
_CLOSE, _BODILY = " крупно", ("does", "act", "second", "second_paint", "where", "gives", "then", "count", "place", "sky", "wears")
#: Ряд, с которого начинается надпись, и сколько в ней букв.
_WORDS_TOP, _WORDS_MAX = 11, 24


class Stranger(SheetError):
    """Героя нет ни в наборе, ни среди нарисованных дома, и художник его не нарисовал."""


# ------------------------------------------------------------------ лист


def order_for(what: str, before: Optional[dict] = None, own: Iterable[str] = ()) -> str:
    """Просьба модели. ``before`` — картинка, которая сейчас на лампе: вдруг это поправка к ней; ``own`` — герои,
    которых художник уже рисовал дома."""
    order = f"Нарисуй: {what.strip(' .')}."
    if names := ", ".join(name for name in own if not name.endswith(_CLOSE)):
        order = f"Кроме ФИГУРОК, у этой лампы есть: {names}.\n{order}"
    if not before:
        return order
    sheet = before.get("sheet")
    if not sheet:  # из комплекта или из самой лампы: известно только имя
        return f"Сейчас на лампе готовая картинка «{before['name']}», листа у неё нет.\n\nНовая просьба. {order}"
    now = json.dumps(_plain(sheet), ensure_ascii=False)
    art = " Героя ты рисовал сам, его art сохранён: пришли новый, только если правишь сам рисунок." * ("art" in sheet)
    art += (" Тех, кто в draw, нарисовал художник. Описание меняй, только если правят их самих: по новому он нарисует"
            " заново.") * ("draw" in sheet)
    art += (" Движение из act поставил хореограф, и на лампе только оно. Просят не о движении — верни act как есть."
            " Поправляют движение, говорят, что герой не двигается, или их должно быть двое — тот же act и в нём fix:"
            " что поправить, словами человека. Меняют героя — тот же act с новым who.") * ("act" in sheet)
    return f"Сейчас на лампе твоя сценка по просьбе «{before.get('asked', '')}»:\n{now}{art}\n\nНовая просьба. {order}"


def again_for(before: dict) -> str:
    """Просьба нарисовать то же, но лучше: «ерунда получилась, перерисуй». Прошлые листы — перед глазами, чтобы не
    повторить ни один: 27.12 человек сказал «перерисуй» пять раз и пять раз увидел почти ту же картинку."""
    order = lux.order_for(before.get("asked") or before["name"], before.get("added", ()))
    sheets = "\n".join(json.dumps(_plain(sheet), ensure_ascii=False) for sheet in tried(before))
    drawn = " Героя ты рисовал сам в art, и вышел он неузнаваемым." * any("art" in sheet for sheet in tried(before))
    drawn += (" Тех, кто в draw, художник нарисует заново: опиши их точнее, по каким приметам их узнают, — или смени"
              " подход.") * any("draw" in sheet for sheet in tried(before))
    drawn += " Движение из act хореограф поставит заново." * any("act" in sheet for sheet in tried(before))
    drawn += (" Уточнения сильнее первой просьбы: кто герой и что он делает — по последнему из них."
              ) * bool(before.get("added"))
    return (f"{order}\n\nТы это уже рисовал, и человеку не понравилось"
            + (f".{drawn} Твои прошлые листы:\n{sheets}" if sheets else f": на лампе было «{before['name']}»."))


def tried(before: dict) -> list:
    """Листы этой же просьбы, от первого к последнему: тот, что на лампе, — последний."""
    return [sheet for sheet in (*before.get("tried", ()), before.get("sheet")) if sheet]


def _plain(sheet: dict) -> dict:
    """Лист без своего рисунка и без поз: двести точек и сотня углов модели уже ничего не скажут. Голова в нём зовётся, как
    тот, чья она."""
    plain = {key: value for key, value in sheet.items() if key != "art"}
    if sheet.get("close"):
        plain["who"] = sheet["who"].removesuffix(_CLOSE)
        plain["draw"] = {name.removesuffix(_CLOSE): look for name, look in (sheet.get("draw") or {}).items()}
    return {**plain, "act": ordered(sheet)} if ordered(sheet) else plain


def ordered(sheet: dict) -> dict:
    """Какое движение режиссёр заказал хореографу: кто, что делает, о чём спросить поиск и что поправить. Сколько их, он
    пишет в ``count``, а хореограф читает только о герое."""
    act, many = sheet.get("act") if isinstance(sheet.get("act"), dict) else {}, sheet.get("count")
    act = {} if sheet.get("people") else act  # кукла у хореографа одна, а их несколько
    order = {key: str(act[key]) for key in ("who", "does", "find", "fix") if act.get(key)}
    if order and isinstance(many, int) and many > 1 and "дв" not in order.get("who", "").lower():
        order["who"] = ", ".join(filter(None, (order.get("who"), "их двое")))
    return order


def screen_of(sheet: dict, book: Path) -> dict:
    """Каким снимать мультик для этой сценки: сколько в нём рядов до пола — под надписью и на траве он ниже — и нужна ли
    кайма: на чёрном она не видна, а на пёстром кукла без неё теряется."""
    place, show = _word(sheet, "place", PLACES), _word(sheet, "show", SHOWS)
    place = place or (show if FOR_A_HERO.get(show) == "place" else "")
    ground = PLACES[place](Stage(book), 0, False, "") if place else behind(Stage(book), show, [], True) if show else TALL
    lettered = lux.lettered(str(sheet.get("text") or ""))
    return {"tall": min(ground, _WORDS_TOP - 1) if lettered else ground,
            "rim": bool(place or show or _word(sheet, "weather", WEATHER) or _word(sheet, "light", LIGHTS)),
            "shade": ground < TALL and not lettered}


def fresh(sheet: dict, before: dict) -> dict:
    """Лист, какого ещё не было. Имя не в счёт: на лампе его не видно. Узор и героя художник по тому же листу рисует
    заново."""
    def seen(one: dict) -> dict:
        return {key: value for key, value in one.items() if key != "name"}

    if not (sheet.get("lux") or sheet.get("draw") or ordered(sheet)) and seen(sheet) in map(seen, tried(before)):
        raise SheetError("Такой лист уже был, и он не понравился. Придумай другой.")
    return sheet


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
    """Лист с тем, что сделано раньше, а модель не повторила: герой тот же — и свой рисунок тот же; делает он то же — и
    движение от хореографа."""
    was = (before or {}).get("sheet", {})
    if was.get("people") and (sheet.get("who") == was["who"] or before.get("posed")):
        return {**sheet, "who": was["who"], "people": company.listed(sheet.get("people"), was["people"]) or was["people"]}
    if not sheet.get("who") or sheet["who"] != was.get("who"):
        return sheet
    drawn = "art" in was and not {"art", "draw"} & set(sheet)
    moves = ordered(was) and "act" not in sheet and sheet.get("does") == was.get("does")
    return {**sheet, **({"art": was["art"]} if drawn else {}), **({"act": was["act"]} if moves else {})}


def alone(sheet: dict) -> dict:
    """Герой с картинки — один и во всю лампу: чем он крупнее, тем больше похож. Без героя — лист как есть."""
    return {key: said for key, said in sheet.items() if key in ("name", "who", "look", "does", "draw", "photo")
            } if sheet.get("who") else sheet


def closer(sheet: dict) -> dict:
    """Лист с ``close`` — одна голова во всю лампу: без дела, места и второго. Без ``close`` — лист как есть."""
    who = str(sheet.get("who") or "").strip()
    if not sheet.get("close") or not who or sheet.get("people"):
        return {key: said for key, said in sheet.items() if key != "close"}
    looks = [str(look) for look in sheet["draw"].values()] if isinstance(sheet.get("draw"), dict) else []
    return {**{key: said for key, said in sheet.items() if key not in (*_BODILY, "photo", "draw")}, "who": who + _CLOSE,
            **({"draw": {who + _CLOSE: looks[0]}} if looks else {})}


def _word(sheet: dict, key: str, known) -> str:
    """Слово листа, если код его понимает. Выдумала модель другое — его просто нет."""
    said = str(sheet.get(key) or "").strip().lower()
    return said if said in known else ""


def _paints(said) -> list:
    """Цвета списком или строкой: «white blue red»."""
    words = said if isinstance(said, list) else re.findall(r"[a-z]+", str(said or "").lower())
    return [paint for paint in (str(word).strip().lower() for word in words) if paint in lux.PAINTS or paint in SENSORS]


def _found(book: Path, who: str) -> Optional[lux.Figure]:
    """Фигурка по имени: «пожарная машина» или ``fire_engine``."""
    slug = re.sub(r"[^a-z0-9]+", "_", who.lower()).strip("_")
    return (lux.figure_by_slug(book, slug) if slug else None) or lux.figure_called(book, who)


def _turns_into(sheet: dict) -> list:
    """В кого герой превращается по очереди: имена списком или через запятую."""
    said = sheet.get("then")
    names = said if isinstance(said, list) else re.split(r"[,→]", str(said or ""))
    return [name for name in (str(name).strip() for name in names) if name][:_TURNS_MOST - 1]


def _by_letters(sheet: dict) -> bool:
    """Героя модель нарисовала сама."""
    return isinstance(sheet.get("art"), dict) and bool(sheet["art"].get("rows"))


def strangers(sheet: dict, book: Path, exact: bool = False) -> dict:
    """Кого из героев листа нет в наборе: имя → описание для художника. Модель его не дала — пусто.

    «Бэтмен» в наборе — прозвище супергероя в синем: описали его художнику — значит, нужен свой. ``exact`` — рисуют
    по картинке: описанная кошка — та самая, и готовая вместо неё не годится."""
    looks = sheet["draw"] if isinstance(sheet.get("draw"), dict) else {}
    names = [str(sheet.get(key) or "").strip() for key in ("who", "second")] + _turns_into(sheet)
    names = names[1:2] if sheet.get("people") else names[_by_letters(sheet):]  # людей рисует код, а не художник
    names = [name for name in names if name]
    said = {name: next((str(look) for key, look in looks.items() if alike(words_of(str(key)), words_of(name))), "")
            for name in names}
    found = {name: _found(book, name) for name in names}
    lost = [name for name in names if not found[name]
            or said[name] and (exact or not alike(words_of(found[name].names[0]), words_of(name)))]
    if len(lost) == len(looks) == 1:  # «Соник» в who и «ёжик Соник» в draw — один и тот же
        return dict(zip(lost, map(str, looks.values())))
    return {name: said[name] for name in lost}


def articles(sheet: dict) -> dict:
    """Кто из нарисованных художником есть на самом деле: имя героя листа → статья Википедии о нём."""
    said = sheet["photo"] if isinstance(sheet.get("photo"), dict) else {}
    names = [str(sheet.get(key) or "").strip() for key in ("who", "second")] + _turns_into(sheet)
    return {name: str(article).strip() for name in names for key, article in said.items()
            if name and article and alike(words_of(str(key)), words_of(name))}


def _cast(name: str, book: Path, drawn: Optional[dict], otherwise: str) -> lux.Figure:
    """Герой листа: из тех, кого нарисовал художник, или из набора. Нет нигде — ``otherwise``: что делать модели."""
    figure = (drawn or {}).get(name) or _found(book, name)
    if figure is None:
        raise Stranger(f"Фигурки «{name}» нет. {otherwise}")
    return figure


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
    return lux.bright_eyed(lux.Drawing(colours, [
        "".join("." if dot == " " else letters.get(dot, dot) for dot in row).ljust(width, ".") for row in rows]))


def shows(book: Path) -> list:
    """Свет без героя, который можно включить по имени и без модели: имена и программа."""
    return [(names, compose({"name": names[0], "show": show}, book)) for show, names in CALLED.items()]


# ------------------------------------------------------------------ расстановка


def compose(sheet: dict, book: Path, drawn: Optional[dict] = None, film: Optional[station_film.Film] = None) -> str:
    """Лист → программа. ``book`` — набор фигурок, ``drawn`` — кого из героев нарисовал художник, по именам в листе,
    ``film`` — мультик, который поставил хореограф: он вместо героя и второго. Не сыграть — :class:`SheetError`: её
    слова уйдут модели."""
    if film:
        sheet = {key: value for key, value in sheet.items() if key not in _HERO}
    stage = Stage(book, SPEEDS.get(_word(sheet, "speed", SPEEDS), 1))
    name = lux.titled(str(sheet.get("name") or ""))
    who, second, words = (str(sheet.get(key) or "").strip() for key in ("who", "second", "text"))
    people = [(drawn or {})[one] if isinstance(one, str) else one for one in company.listed(sheet.get("people"), drawn or ())]
    does, place, weather, light, above = (_word(sheet, key, known) for key, known in (
        ("does", DOES), ("place", PLACES), ("weather", WEATHER), ("light", LIGHTS), ("sky", SKY)))
    show = _word(sheet, "show", SHOWS)
    if does == "circle" and who and _found(book, who):  # вокруг ёлки: она посередине, большая
        people = []
    if show and not (who or people or film or place or weather or above):
        SHOWS[show](stage, _paints(sheet.get("paints")))
        _write(stage, words)
        return stage.program(name)
    if FOR_A_HERO.get(show) == "weather" and not weather:
        weather, show = show, ""
    elif FOR_A_HERO.get(show) == "place" and not place:
        place, show = show, ""
    if not (who or people or place or weather or words or show or film):
        raise SheetError("Лист пустой: нет ни героя, ни места, ни show.")
    art = sheet.get("art")
    hero = None if people else _drawn(art) if _by_letters(sheet) else _cast(
        who, book, drawn, "Назови похожую из списка или нарисуй сам в art.") if who else None
    hat = _word(sheet, "wears", HATS)
    hero = worn(hero, hat) if hero and hat else hero
    turns = [_cast(one, book, drawn, "Назови в then другую или убери её.")
             for one in _turns_into(sheet)] if hero else []
    other = _cast(second, book, drawn, "Назови другую или убери second.") if second and (
        hero and not turns or people) else None

    right = str(sheet.get("look") or "").lower() == "right"
    if does == "flip":
        place = "slope"
    if place == "garden" and (turns or does == "grow"):  # среди чужих цветов свой не разглядеть
        place = "field"
    seen = [getattr(one, "slug", "") for one in (hero, other)]
    if place == "holiday" and (does == "circle" or _TREE in seen):  # второй ёлки не нужно
        place = "floor"
    if place == "city" and seen[0] == _TOWER:  # среди чужих окон башни не видно
        place = ""
    if show and place in SOLID:
        raise SheetError(f"За place {place} фона show не видно: она во весь экран. Оставь что-то одно.")
    ground = behind(stage, show, _paints(sheet.get("paints")), bool(hero or people or film)) if show else TALL
    if not show and (place != "clouds" or light):
        sky(stage, light)
    if place:
        ground = PLACES[place](stage, PACE.get(does, 0) if hero else 0, right, light)
    if does == "flip":
        _ramps(stage, right)
    view = not (hero or people or film or show) and (light == "sunset" or place == "sea" and light)
    if other and above and other.slug == SKY[above]:  # единорог уже едет по радуге — второй в небе не нужно
        above = ""
    heaven(stage, "" if view and above == "sun" else above, right)
    if view:
        big_sun(stage, light, 0 if place in ("mountains", "slope", "city") else 4 if light == "sunset" else 1)
    if weather:
        WEATHER[weather](stage)
    _write(stage, words)
    if film:
        _filmed(stage, film, _word(sheet, "gives", GIVES), bool(light or show))
    elif people:
        company.parade(stage, people, other, does, _WORDS_TOP - 1 if words else TALL if place in AIRY else ground)
    elif hero and does == "circle":
        _circle(stage, hero, other or lux.figure_by_slug(book, _TREE), (right, min(ground, 15), sheet))
    elif turns or does == "grow":
        floor = min(ground, _WORDS_TOP - 1) if words else ground
        _turns(stage, [hero, *turns], (does, right, floor, (place or show) in AIRY, _word(sheet, "paint", lux.PAINTS)))
    elif hero and sheet.get("close") and isinstance(hero, lux.Figure):
        _portrait(stage, hero, _WORDS_TOP - 1 if words else TALL)
    elif hero:  # последним: искрам и дыму достаются слои, которые остались
        scenery = place or show
        _heroes(stage, sheet, hero, other, (does or "stand", right, ground, scenery, bool(words), 4 * bool(above)))
    if stage.count > LAYERS:
        raise SheetError("Столько сразу на лампе не поместится. Убери weather, sky или second.")
    return stage.program(name)


#: Свет позади того, кто в чёрном: на тёмной лампе его не видно.
_BACKLIGHT = "rgb(64, 0, 92)"


def _filmed(stage: Stage, film: station_film.Film, gives: str, lit: bool) -> None:
    """Мультик с обеих сторон лампы и то, что от куклы исходит."""
    if film.black and not lit:
        stage.field(_BACKLIGHT, z=-19)
    stage.sprites["puppet"] = film.sprite("puppet")
    left, frame = film.played()
    stage.twice("puppet", left, f"y = {film.top}", frame, "z = 4")
    if film.shade:
        stage.sprites["shade"] = film.shadow("shade")
        stage.twice("shade", left, f"y = {len(film.frames[0])}", frame, "color rgb(0, 0, 0)", "alpha = 0.6", "z = 3")
    if gives:  # искрам и нотам нужен не рисунок, а место и цвет: где кукла и какого она роста
        speed = film.lap * film.pace / len(film.frames)
        stage.going = f" {'-' if speed < 0 else '+'} t * {abs(speed):.3f}" if speed else ""
        high = len(film.frames[0]) - film.top
        actor = Actor("puppet", lux.Drawing([film.glow], ["A" * 9] * (high - 1)), left=2, top=film.top, right=True)
        _gives(stage, gives, actor, f"{film.top}")


def _heroes(stage: Stage, sheet: dict, hero: Union[lux.Figure, lux.Drawing], other: Optional[lux.Figure],
            how: tuple) -> None:
    """Герой, второй и то, что от героя исходит."""
    does, right, ground, place, words, roof = how  # roof — сколько рядов сверху оставить луне
    paint, second_paint = (_word(sheet, key, lux.PAINTS) for key in ("paint", "second_paint"))
    gives = _word(sheet, "gives", GIVES) or ("zzz" if does == "sleep" else "")
    where, airy = _word(sheet, "where", WHERE) or "ahead", place in AIRY
    if does == "eat" and other:  # еда — перед самым ртом и маленькая: 27.12 петух клевал зёрнышко, стоя на колосе
        where, other = "ahead", other._replace(sizes=other.sizes[:1])
    if does == "throw" and other:  # снежок не больше того, кто его бросил
        other = other._replace(sizes=other.sizes[:1])
    floor = min(ground, _WORDS_TOP - 1) if words else TALL if airy else ground  # надпись занимает низ
    count = sheet.get("count")
    crowd = isinstance(count, int) and 2 <= count <= 5 and not other
    speed = AROUND.get(does, _RING_DANCE if crowd and does == "dance" else 0)
    if other and where in _STACKED and does in ("walk", "run") and not other.small.alive:
        speed = 0  # по крыше ходят, а не разъезжают вместе с домом
    stage.going = f" {'+' if right else '-'} t * {speed:g}" if speed else ""
    if crowd:
        _crowd(stage, hero, count, (does, right, floor, paint, airy, roof))
        return
    drawing = mate = None
    if other:  # струе между двоими тоже нужно место
        drawing, mate = _together(hero, other, where, floor - roof, 12 if gives in _FORWARD else 14)
    elif isinstance(hero, lux.Figure):
        drawing = lux.fitting(hero, WIDE, min(_room(does, gives, bool(place), words or bool(roof)), floor - 1) + 1)
        if gives in _FORWARD and gives != "shot" and not (place or words or roof):
            drawing = max(drawing, lux.fitting(hero, _SLIM, floor - 1), key=lambda one: len(one.rows))
    flag = isinstance(hero, lux.Figure) and hero.slug.startswith("flag_")
    actor = Actor("flag" if flag else "hero", drawing or hero, paint, right)
    left, top = (WIDE - actor.width) / 2, floor - actor.height
    if airy and (other or gives not in (*_UPWARD, "shot")):  # снаряд рвётся сверху
        top = max(top / 2, min(roof, top))
    if gives in _FORWARD and not other:
        left = 0 if right else WIDE - actor.width
    actor = actor._replace(left=int(left), top=int(top) + (place == "sea"))
    if mate:
        actor, prop = _pair(actor, Actor("second", mate, second_paint, right), where, floor)
        _second(stage, prop, does, where, actor)
    if mate and does == "fall" and where == "below":  # яблоко падает на голову, а не сквозь неё
        does = f"onto {prop.top - actor.height + 2:g}"
    height_now = _play(stage, actor, "run" if does in ("eat", "throw") else does)
    if gives:
        _gives(stage, gives, actor, height_now)


def _portrait(stage: Stage, hero: lux.Figure, floor: int) -> None:
    """Одна голова, с обеих сторон лампы: стоит на срезе шеи, моргает, кивает и поглядывает то влево, то вправо."""
    drawing = next((one for one in reversed(hero.sizes) if len(one.rows) <= floor and len(one.rows[0]) <= WIDE - 2), hero.sizes[0])
    actor, turn = Actor("hero", drawing), "fract(t * 0.11)"
    top = 2 * (floor - actor.height) // 3  # круглая морда шеи не имеет и ниже головы на шее: висит повыше
    for right, now in ((False, f"step({turn}, 0.4999)"), (True, f"step(0.5, {turn})")):
        stage.twice(stage.cast(actor, right), f"{(WIDE - actor.width) // 2}", f"y = {top} + step(0.94, fract(t * 0.3))",
                    "z = 4", f"visible = {now}", *[lux.BLINK] * drawing.alive)


def _room(does: str, gives: str, place: bool, tight: bool) -> int:
    """Во сколько рядов герой: один и на чёрном — во всю лампу, а чем больше вокруг дела, тем он меньше. ``tight`` —
    место нужно надписи или луне."""
    if tight or gives in _FORWARD:
        return 9 if tight or place or gives == "shot" else 11
    if gives in _UPWARD or does in ("jump", "flip", "fall", "rise"):
        return 9 if place else 11
    return 11 if place or does in AROUND else 14


#: Второй под героем, на нём или над ним.
_STACKED = ("above", "below", "on")


def _together(hero: Union[lux.Figure, lux.Drawing], other: lux.Figure, where: str, floor: int, wide: int) -> tuple:
    """Рисунки двоих, которым вместе хватает места: рядом — ``wide`` точек на обоих, друг на друге — до земли. Из
    таких — самые крупные."""
    ones = hero.sizes if isinstance(hero, lux.Figure) else [hero]

    def size(drawing: lux.Drawing) -> tuple:
        return len(drawing.rows[0]), len(drawing.rows)

    def extra(one: lux.Drawing, two: lux.Drawing) -> int:
        """На сколько точек они не умещаются."""
        (left, high), (right, low) = size(one), size(two)
        if where in _STACKED:
            return max(0, high + low - floor + (1 if where == "above" else -2 * (where == "on"))) + max(
                0, max(left, right) - WIDE + 2)
        return max(0, left + right - wide) + max(0, max(high, low) - 9)

    def amount(one: lux.Drawing, two: lux.Drawing) -> int:
        (left, high), (right, low) = size(one), size(two)
        return left * high + right * low + min(left * high, right * low)  # мелочи не разглядеть, пусть растут оба

    one, two = min(((one, two) for one in ones for two in other.sizes),
                   key=lambda pair: (extra(*pair), -amount(*pair)))
    if extra(one, two) > 2 and where != "on" and isinstance(hero, lux.Drawing):  # свой рисунок не уменьшить
        width, height = size(two)
        fits = f"не выше {floor - height - 1} рядов" if where in _STACKED else f"не шире {wide - width} точек"
        raise SheetError(f"Рисунок в art не оставил места для second. Нарисуй {fits} или убери second.")
    return one, two


def _pair(actor: Actor, prop: Actor, where: str, floor: int) -> tuple:
    """Двое: кто где стоит."""
    if where in _STACKED:
        prop = prop._replace(left=int((WIDE - prop.width) / 2), top=0 if where == "above" else floor - prop.height)
        if where == "above":
            return actor._replace(top=floor - actor.height), prop
        return actor._replace(top=max(0, prop.top - actor.height + (2 if where == "on" else 0))), prop
    first = (where == "behind") == actor.right  # второй — слева
    prop = prop._replace(left=-1 if first else WIDE + 1 - prop.width, top=actor.top + actor.height - prop.height)
    return actor._replace(left=WIDE + 1 - actor.width if first else -1), prop


def _second(stage: Stage, prop: Actor, does: str, where: str, actor: Actor) -> None:
    """Второй на своём месте. Того, кого едят, тянет к герою, и у самого рта он пропадает; брошенный улетает дугой."""
    ahead, back = ("+", "-") if actor.right else ("-", "+")
    if does == "eat":
        way = f"{prop.left:g} {back} {abs(prop.middle - actor.front):g} * fract(t * 0.4)"
        stage.twice(stage.cast(prop), way, f"y = {prop.top:g} + sin(t * 4)", "visible = step(fract(t * 0.4), 0.85)",
                    "z = 5", *_look(prop, "stand"))
        return
    if does == "throw":
        flown = "max(0, fract(t * 0.5) * 1.5 - 0.5)"
        arc = f"y = {prop.top:g} - {4 * prop.top + 6:g} * {flown} * (1 - {flown})"
        stage.twice(stage.cast(prop), f"{prop.left:g} {ahead} 16 * {flown}", arc, "z = 5", *_look(prop, "stand"))
        return
    if prop.alive and where not in _STACKED:  # вдвоём идут, танцуют и плывут
        move = {"dance": "jump"}.get(does, does if does in ("walk", "run", "jump", "swim", "fly") else "stand")
    else:
        move = {"run": "stand" if where in _STACKED else "jump", "ride": "ride", "swim": "swim"}.get(does, "stand")
    x, y, more = _moves(move, prop)
    # Высокому на корабле не выпрямиться: он встаёт за борт
    hidden = where == "on" and actor.top + actor.height > prop.top + 2
    stage.twice(stage.cast(prop), x, f"y = {y}", f"z = {5 if hidden else 3}", *_look(prop, move), *more)


def _crowd(stage: Stage, hero: Union[lux.Figure, lux.Drawing], count: int, how: tuple) -> None:
    """Несколько одинаковых — по кругу, каждый в свой такт."""
    does, right, floor, paint, airy, roof = how
    every, tall = ROUND / count, 12 if count < 3 and not roof else 10
    if isinstance(hero, lux.Drawing) and len(hero.rows[0]) > every:
        raise SheetError(f"Для count {count} рисунок в art не шире {int(every)} точек, а у тебя {len(hero.rows[0])}: "
                         "они налезут друг на друга. Нарисуй такого же, но мелкого.")
    drawing = lux.fitting(hero, int(every) + 1, tall) if isinstance(hero, lux.Figure) else hero
    actor = Actor("hero", drawing, paint, right)
    top = floor - actor.height
    top = max(top // 2, min(roof, top)) if airy else top
    x, y, more = _moves(does, actor._replace(top=top, left=round((every - actor.width) / 2)))
    late = re.sub(r"\bt \*", "(t + k * 0.6) *", y)
    stage.layer(stage.cast(actor), f"x = k * {every:g} + {x}{stage.going}", f"y = {late}", "z = 4", *_look(actor, does),
                *more, times=count)


def _circle(stage: Stage, hero: Union[lux.Figure, lux.Drawing], other: lux.Figure, how: tuple) -> None:
    """Хоровод: маленькие идут по кругу перед тем, вокруг кого его водят, а его, большого, видно поверх голов. Мальчик и
    девочка — через одного."""
    right, floor, sheet = how
    paint, second_paint = (_word(sheet, key, lux.PAINTS) for key in ("paint", "second_paint"))
    middle = Actor("second", lux.fitting(other, WIDE, floor + 1), second_paint)
    middle = middle._replace(left=(WIDE - middle.width) / 2, top=floor - middle.height)
    stage.twice(stage.cast(middle), f"{middle.left:g}", f"y = {middle.top:g}", "z = -3", *_look(middle, "stand"))
    every, heroes = ROUND // _RING, [hero]
    if isinstance(hero, lux.Figure) and hero.slug in ("boy", "girl"):
        heroes = [lux.figure_by_slug(stage.book, slug) for slug in ("girl", "boy")]
    for place, one in enumerate(heroes):
        drawing = lux.fitting(one, every + 1, every) if isinstance(one, lux.Figure) else one
        if len(drawing.rows[0]) > every:
            raise SheetError(f"Для хоровода рисунок в art не шире {every} точек. Нарисуй такого же, но мелкого.")
        actor, step = Actor(f"hero{place or ''}", drawing, paint, right), every * len(heroes)
        stage.layer(stage.cast(actor), f"x = k * {step} + {place * every} {'+' if right else '-'} t * {_RING_PACE}",
                    f"y = {floor - actor.height} - 1.3 * abs(sin(t * 4 + k * 1.6 + {place * 0.8}))", "z = 4",
                    *_look(actor, "walk"), times=_RING // len(heroes))


def _turns(stage: Stage, heroes: list, how: tuple) -> None:
    """Герой растёт и превращается: семечко — росток — дерево — и снова семечко. Каждый появляется мелким и вырастает,
    а рождается он в искрах."""
    does, right, floor, airy, paint = how
    number, does = len(heroes), "" if does == "grow" else does
    now = f"fract(t * {1 / (_TURN_S * number + (number == 1)):.4f})"
    for place, hero in enumerate(heroes):  # семечко меньше ростка, росток меньше дерева
        high = (floor - 1) * (0.55 + 0.45 * place / (number - 1) if number > 1 else 1)
        sizes = [hero] if isinstance(hero, lux.Drawing) else [
            drawing for drawing in hero.sizes if len(drawing.rows) <= high and len(drawing.rows[0]) <= 14][-3:]
        sizes = sizes or hero.sizes[:1]
        for step, drawing in enumerate(sizes):
            born, gone = place + step * _GROWS / 2, place + ((step + 1) * _GROWS / 2 if drawing != sizes[-1] else 1)
            actor = Actor(f"turn{place}_{step}", drawing, "" if place else paint, right)
            top = floor - actor.height
            actor = actor._replace(left=int((WIDE - actor.width) / 2), top=top // 2 if airy else top)
            x, y, more = _moves(does or "stand", actor)
            stage.twice(stage.cast(actor), x, f"y = {y}", "z = 4", *_look(actor, does), *more,
                        f"visible = step({born / number:.4f}, {now}) * step({now}, {gone / number - 0.0002:.4f})")
    if number > 1:
        _burst(stage, 9, "7.5", floor / 2, (8, 7), f"clamp(3 * fract({now} * {number}), 0, 1)",
               "color hsv(30 + k * 8, 0.8, 1)", "alpha = 1 - {p}")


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
    if does.startswith("onto "):  # упал и полежал: ниже этого ряда не проваливается
        low = float(does[5:])
        return left, f"min({low:g}, fmod(t * 7, {low + actor.height + 8:g}) - {actor.height})", []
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
        "spin": (left, top, *([] if actor.alive else ["rotation = t * 3", "smooth = 1"])),
        "swing": (left, f"{top} + 0.5", "rotation = 0.35 * sin(t * 2)", "smooth = 1"),
        "fall": (f"{left} + 1.5 * sin(t * 1.5)", f"fmod(t * 5, {path}) - {actor.height}"),
        "rise": (left, f"{TALL} - fmod(t * 5, {path})"),
        "sleep": (left, top),
    }
    # Живой дышит и когда просто стоит, а дом и торт — нет
    x, y, *more = moves.get(does) or (left, f"{top} + 0.6 * sin(t * 1.7)" if actor.alive else top)
    return x, y, more


#: Сколько раз в секунду герой шагает, машет крыльями или крутит колёса.
_STEPS = {"walk": 1.6, "run": 3, "eat": 3, "ride": 4, "swim": 1.5, "fly": 2.5, "jump": 1, "dance": 1.3, "shake": 4,
          "swing": 0.64, "rise": 2, "fall": 2}


def _look(actor: Actor, does: str) -> list:
    """Какой из рисунков героя показать: спит — глаза закрыты, идёт — шагает, а стоит — моргает."""
    rows, step = actor.drawing.rows, actor.drawing.step
    if does == "sleep":
        return ["frame = 1"] * actor.alive
    if step and does in _STEPS and not (does == "ride" and actor.alive):  # на санках не шагают
        return [lux.stepping(actor.drawing, _STEPS[does])]
    if step and not actor.alive and rows[-2:] == step[-2:]:  # пламя свечи, винт, огни — живут и когда стоят
        return [lux.stepping(actor.drawing, 2)]
    return [lux.BLINK] * actor.alive


def _play(stage: Stage, actor: Actor, does: str) -> str:
    """Вывести героя на сцену. Отдаёт выражение его высоты: за ним полетят искры и дым."""
    x, y, more = _moves(does, actor)
    if does == "dance" or does == "spin" and actor.alive:  # поворачивается то влево, то вправо
        turn = f"fract(t * {0.64 if does == 'dance' else 1.7})"
        for right, now in ((False, f"step({turn}, 0.4999)"), (True, f"step(0.5, {turn})")):
            stage.twice(stage.cast(actor, right), x, f"y = {y}", "z = 4", f"visible = {now}", *_look(actor, does))
    elif does == "pulse":  # тук-тук и пауза: на каждом ударе больше
        beat = "step(fract(t), 0.14) + step(0.28, fract(t)) * step(fract(t), 0.42)"
        small = actor._replace(name=actor.name + "_in", drawing=lux.smaller(actor.drawing))
        inner = actor.left + (actor.width - small.width) / 2, actor.top + (actor.height - small.height) / 2
        stage.twice(stage.cast(actor), x, f"y = {actor.top:g}", "z = 4", f"visible = {beat}")
        stage.twice(stage.cast(small), f"{inner[0]:g}", f"y = {inner[1]:g}", "z = 4", f"visible = 1 - ({beat})")
    else:
        stage.twice(stage.cast(actor), x, f"y = {y}", "z = 4", *_look(actor, does), *more)
    return y


# ------------------------------------------------------------------ что от героя исходит


def _burst(stage: Stage, sparks: int, left: str, top: float, wide: tuple, when: str, *look: str) -> None:
    """Искры разлетаются во все стороны, с обеих сторон лампы: ``when`` — доля их пути. Не осталось слоёв — без них."""
    sparks = min(sparks, (LAYERS - stage.count) // 2)
    if sparks < 4:
        return
    turn = f"(k * {6.2832 / sparks:.4f})"
    stage.layer("dot", f"x = floor(k / {sparks}) * 16 + {left} + {wide[0]} * sqrt({when}) * cos{turn}",
                f"y = {top:g} + {wide[1]} * sqrt({when}) * sin{turn}", *(line.replace("{p}", when) for line in look),
                f"visible = step(0.01, {when}) * step({when}, 0.99)", "smooth = 1", "z = 7", times=2 * sparks)


def _shot(stage: Stage, actor: Actor, y: str, ahead: str) -> None:
    """Выстрел: вспышка у дула, снаряд с хвостом уходит вверх и рвётся над тем, кто впереди."""
    muzzle = f"{y} + {actor.height * 0.3:.1f}"
    flown, boom = f"clamp({_SHOT} * 2.6 - (k % 4) * 0.06, 0, 1)", f"clamp({_SHOT} * 2.6 - 1, 0, 1)"
    stage.sprites["flash"] = lux.sprite("flash", ".#.", "###", ".#.")
    stage.twice("flash", f"{actor.front + (1 if actor.right else -3):g}", f"y = {muzzle} - 1",
                "color rgb(255, 190, 40)", f"visible = step({_SHOT}, 0.07)", "z = 7")
    stage.layer("dot", f"x = floor(k / 4) * 16 + {ahead} 9 * {flown}{stage.going}", f"y = mix({muzzle}, 3, {flown})",
                "color rgb(255, 170 - 40 * (k % 4), 30)", "alpha = 1 - 0.22 * (k % 4)",
                f"visible = step(0.02, {flown}) * step({flown}, 0.99)", "z = 6", times=8)
    _burst(stage, 10, f"{ahead} 9{stage.going}", 3, (5, 4), boom, "color hsv(50 - 46 * {p}, 1, 1)", "alpha = 1.2 - {p}")


def _gives(stage: Stage, what: str, actor: Actor, y: str) -> None:
    middle, mouth = f"{actor.middle - 0.5:g}", f"{y} + {actor.height * 0.4:.1f}"
    ahead, behind = (f"{actor.front:g} +", f"{actor.left + 1:g} -") if actor.right else (
        f"{actor.front:g} -", f"{actor.left + actor.width - 2:g} +")
    if what == "shot":
        _shot(stage, actor, y, ahead)
    elif what == "sound":  # дуги от самого рта: рычит, лает, гудит
        arcs = max(1, min(3, (LAYERS - stage.count) // 8))
        far = f"(1 + 8 * fract(t * 0.9 + floor(k % {4 * arcs} / 4) / {arcs}))"
        stage.layer("dot", f"x = floor(k / {4 * arcs}) * 16 + {ahead} {far} * cos((k % 4 - 1.5) * 0.45){stage.going}",
                    f"y = {mouth} + {far} * sin((k % 4 - 1.5) * 0.45)", f"color hsv(50 - 4 * {far}, 0.8, 1)",
                    f"alpha = 1.15 - {far} / 9", "smooth = 1", "z = 6", times=8 * arcs)
    elif what == "fire":
        stage.motes(12, f"{ahead} 8 * {{p}}", f"{mouth} + 4 * {{p}} * sin({{n}} * 2.4)",
                    "color hsv(48 - 44 * {p}, 1, 1)", "alpha = 1.2 - {p}", "smooth = 1", "blend = add",
                    "visible = step(0.35, fract(t * 0.3))", "z = 6", speed=1.1)
    elif what == "water":  # с крыши, дугой — и сверху на того, кто впереди
        stage.motes(14, f"{ahead} 9 * {{p}} - {1 if actor.right else -1}", f"{y} + 1 - 15 * {{p}} + 21 * {{p}} * {{p}}",
                    "color rgb(80, 170, 255)", "alpha = 1.4 - {p}", "z = 6", speed=1.3)
    elif what == "stream":  # тонкая струйка из середины героя, дугой до земли: светлые капли бегут среди тёмных
        fall = actor.height * 0.45
        stage.motes(18, f"{ahead} 7.4 * {{p}} - {1 if actor.right else -1}",
                    f"{y} + {actor.height - fall:.1f} - 7 * {{p}} + {6 + fall:.1f} * {{p}} * {{p}}",
                    "color hsv(208, 0.75 - 0.5 * step(1.5, {n} % 3), 1)", "z = 6", speed=0.7)
        if LAYERS - stage.count >= 10:  # брызги — если для них осталось место
            stage.motes(5, f"{ahead} 7 + 2.5 * sin({{n}} * 2.4) * {{p}}",
                        f"{y} + {actor.height - 1:g} - 8 * {{p}} * (1 - {{p}})",
                        "color rgb(120, 200, 255)", "alpha = 1 - {p}", "z = 6", speed=1.4)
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
    elif what == "light":  # от героя до ближайшей из двух сторон — не дальше восьми точек
        aside = f"abs((x + 40 - ({actor.middle - 0.5:g}{stage.going}) % 16) % 16 - 8)"
        far = f"dist({aside}, y, 0, {actor.top + actor.height / 2:g})"
        stage.field(f"rgb({lux.shine(actor.drawing, actor.paint)})",
                    f"0.6 * max(0, 1 - {far} / 9) + 0.05 * sin(t * 2)", -9)
