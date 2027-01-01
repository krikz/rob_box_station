"""Люди рядом, во всю лампу: семья, друзья, команда — с присланного снимка или названные словами.

01.01 хозяин прислал в чат селфи, где их четверо, а на лампе вышла горстка цветных человечков в четырнадцать точек: «он не
сообразил, что можно на всю поверхность лампы разместить всех четверых горизонтально». Кто на снимке, зрячая модель называет
приметами — шапка, волосы, борода, куртка, — словами из короткого списка, а рисует по ним код (ADR-0148): на каждого
приходится восемь точек в ширину, и у модели, которая рисует картинки, человек такой величины на себя не похож.

Так же, рядом, стоят и рисунки с пиксельной картинки (:mod:`station_pixelart`): они готовые, и вместо примет у них — имена."""

from __future__ import annotations

from typing import Container, Optional

import station_lux as lux
from station_stage import ROUND, TALL, Stage

#: Приметы и слова, которыми их называют; первое — когда о примете не сказано. О волосах не сказано — по :data:`_TRESSES`.
TRAITS = {
    "who": "man woman boy girl baby".split(),
    "hat": "none knitted pompom santa cap brimmed beret hood helmet crown".split(),
    "hair": "short none curly long tail braids".split(),
    "face": "none beard moustache".split(),
    "eyes": "bare glasses sunglasses goggles".split(),
    "mouth": "calm smile open tongue".split(),
}
#: Приметы, у которых слово — цвет: шапка, её помпон или кайма, волосы, куртка, шарф, брюки и кожа.
PAINTED = "hat_color hat_trim hair_color top scarf legs skin".split()
#: Цвета на диодах.
PAINTS = {
    **lux.PAINTS, "burgundy": (125, 0, 28), "lime": (130, 255, 15), "olive": (85, 95, 4), "teal": (0, 130, 105),
    "sky": (50, 150, 255), "navy": (6, 20, 125), "beige": (200, 125, 62), "black": (30, 32, 52),
}
#: А у кожи и волос они свои: рыжий — не оранжевый, русый — не коричневый, как шкаф.
_OWN = {
    "skin": {"light": (255, 150, 70), "tan": (205, 95, 30), "dark": (112, 44, 12)},
    "hair_color": {
        "black": (38, 28, 40), "brown": (120, 45, 8), "gray": (110, 115, 130), "beige": (215, 130, 45),
        **dict.fromkeys(("blond", "blonde", "yellow", "gold"), (255, 160, 20)),
        **dict.fromkeys(("red", "orange"), (220, 60, 0))},
}
#: Сколько человек помним и сколько их видно разом: остальные ждут своей очереди войти в круг. На каждого — столько столбцов.
MOST, _SEEN, _CELL = 8, 4, 8
#: Так они зовутся в листе: имя короткое, и режиссёр, поправляя лист, повторит его буква в букву. Второе — о рисунках.
_POSED, _EXACT = "люди со снимка", "рисунки с картинки"
#: Одежда, в которой гуляют зимой: руки — в варежках.
_WARM = ("knitted", "pompom", "santa", "hood", "helmet")


def sheet(line: str, people: list) -> dict:
    """Лист лампы (:mod:`station_scene`) для снимка: что на нём и приметы каждого. Кто-то в зимнем — идёт снег."""
    if exact({"people": people}):
        return {"name": lux.titled(line), "who": _EXACT, "people": people}
    winter = any(one.get("hat") in _WARM or "scarf" in one for one in people)
    return {"name": lux.titled(line), "who": _POSED, "people": people, **({"weather": "snow"} if winter else {})}


def exact(sheet: dict) -> list:
    """Имена готовых рисунков в листе."""
    said = sheet.get("people")
    return [one for one in said if isinstance(one, str)] if isinstance(said, list) else []


def listed(said, ready: Container = ()) -> list:
    """Приметы каждого — только словами, которые понимает код: выдумала модель другое — такой приметы просто нет. ``ready`` —
    имена готовых рисунков: они остаются как есть."""
    return [one if isinstance(one, str) else _known(one) for one in said
            if isinstance(one, dict) or isinstance(one, str) and one in ready][:MOST] if isinstance(said, list) else []


def _known(one: dict) -> dict:
    words = {key: str(one.get(key) or "").strip().lower() for key in (*TRAITS, *PAINTED)}
    known = {"who": TRAITS["who"][0]}
    for key, allowed in TRAITS.items():  # «шапки нет» ясно и так, а короткие волосы — примета
        if words[key] in (allowed if key == "hair" else allowed[1:]):
            known[key] = words[key]
    for key in PAINTED:  # «light brown», «dark green»: оттенков код не различает
        paint = words[key].rpartition(" ")[2]
        if paint in PAINTS or paint in _OWN.get(key, ()):
            known[key] = paint
    return known


# ------------------------------------------------------------------ рисунок

#: Человек — на сетке в восемь столбцов. Ряды — от макушки: 0 — помпон, 3 — лоб, 4 — глаза, 6 — рот, 8 — шея.
#: s кожа · o глаз · m рот · t язык · h волосы · b борода · k резинка на косе · H шапка · T её кайма · P помпон и мех ·
#: c куртка · C рукав · n шарф · a рука · l брюки · f ботинок · g оправа · q тёмное стекло · G маска · y блик на ней
_FACE = (".ssssss.", ".sossos.", ".ssssss.", ".ssmmss.", "..ssss..")
_HAIR = {
    "none": ("..ssss..", ".ssssss."),
    "short": ("..hhhh..", ".hhhhhh.", ".hhhssh."),
    "curly": (".hh.hhh.", "hhhhhhhh", "hhhsshhh", "h......h", "h......h", "hh....hh", ".h....h."),
    "long": ("..hhhh..", ".hhhhhh.", "hhhsshhh", "h......h", "h......h", "h......h", "hh....hh", "hh....hh", "h......h"),
    "tail": ("..hhhh..", ".hhhhhhk", ".hhhsshh", ".......h", ".......h", ".......h"),
    "braids": ("..hhhh..", ".hhhhhh.", "hhhsshhh", "h......h", "h......h", "h......h", "k......k", "h......h"),
}
_TRESSES = {"woman": "long", "girl": "tail"}
_HATS = {
    "knitted": ("", "..HHHH..", ".HHHHHH.", ".TTTTTT."),
    "pompom": ("...PP...", "..HHHH..", ".HHHHHH.", ".TTTTTT."),
    "santa": ("...HHH..", "..HHHHH.", ".HHHHHHP", "PPPPPPPP"),
    "cap": ("", "..HHHH..", ".HHHHHH.", ".TTTTTTT"),
    "brimmed": ("..HHHH..", "..HHHH..", "..TTTT..", "HHHHHHHH"),
    "beret": ("", ".HHHHH..", "HHHHHHH.", ".hhhssh."),
    "hood": ("", "..HHHH..", ".HHHHHH.", "HPPPPPPH", "H......H", "H......H", "H......H", "HH....HH"),
    "helmet": ("..HHHH..", ".HHTTHH.", "HHHTTHHH", "HHHHHHHH", "H......H", "H......H"),
    "crown": ("", ".H.HH.H.", ".HHHHHH.", ".hhhssh."),
}
_EYES = {"glasses": (".goggog.",), "sunglasses": (".qqqqqq.", ".qgssqg."), "goggles": ("xGyGGyGx", ".GGGGGG.")}
_MOUTHS = {"smile": (".smssms.", "..smms.."), "open": ("..smms..", "..smms.."), "tongue": (".smmmms.",)}
_BEARDS = {"beard": (".b....b.", ".bbmmbb.", "..bbbb.."), "moustache": ("..bbbb..",)}
#: Рядов на туловище и на ноги. Ребёнок ниже, но голова у него та же: по ней и узнают.
_BODIES = {"man": (4, 2), "woman": (4, 2), "boy": (2, 1), "girl": (2, 1), "baby": (1, 1)}
#: Меньше рядов человеку мало: голова, плечи и ноги. Столько им и остаётся, когда внизу бежит надпись.
_LEAST = 10
#: Кожа светлее — на ней виден тёмный глаз, темнее — глаз светится сам.
_FAIR = 330


def _lay(grid: list, top: int, shape: tuple) -> None:
    """Положить рисунок поверх того, что уже есть; точка — пусто."""
    for row, line in zip(grid[top:], shape):
        for left, dot in enumerate(line):
            if dot != ".":
                row[left] = dot


def _head(grid: list, one: dict, shut: bool, tongue: bool) -> None:
    """Голова: лицо, волосы, шапка, борода и очки — в том порядке, в каком одно закрывает другое."""
    hat, hair = _HATS.get(one.get("hat", "")), _HAIR[one.get("hair") or _TRESSES.get(one["who"], "short")]
    _lay(grid, 3, _FACE)
    if hat:  # из-под неё видно только то, что ниже лба
        _lay(grid, 4, hair[3:])
        _lay(grid, 0, hat)
    else:
        _lay(grid, 1, hair)
    _lay(grid, 6, _MOUTHS.get(one.get("mouth", ""), ()))
    _lay(grid, 7, ("...tt...",) * tongue)
    _lay(grid, 5, _BEARDS.get(one.get("face", ""), ()))
    _lay(grid, 4, _EYES.get(one.get("eyes", ""), ()))
    if shut and one.get("eyes", "glasses") == "glasses":
        _lay(grid, 4, ("..s..s..",))


def _stood(one: dict, high: int, foot: int, shut: bool, tongue: bool) -> tuple:
    """Человек рядами букв и ряд, в котором у него руки: от земли они у всех на одной высоте, иначе большому не взяться с
    маленьким. ``high`` — сколько рядов от верха до земли, ``foot`` — какую ногу поднял."""
    who, neck, scarf = one["who"], one["who"] != "baby", "scarf" in one
    torso, legs = _BODIES[who]
    if who not in ("man", "woman"):  # и там, где места меньше, ребёнок ниже мамы
        high = min(high, max(_LEAST, high - 2))
    crown = 0 if _HATS.get(one.get("hat", ""), ("",))[0] else 1  # ряд помпона есть не у всех
    while 9 + neck + torso + legs - crown > high and torso + legs > 2:
        torso, legs = (torso, legs - 1) if legs > 1 else (torso - 1, legs)
    chest = 8 + neck
    ground = chest + torso + legs
    hands = max(chest, ground - 3)
    grid = [["."] * _CELL for _ in range(ground + 1)]
    _head(grid, one, shut, tongue)
    _lay(grid, 8, ("..nnnn.." if scarf else "...ss...",) * neck)
    for row in range(chest, chest + torso):
        _lay(grid, row, (".CccccC." if row < hands else "..cccc..",))
    _lay(grid, hands, ("aCccccCa" if hands == chest else "a......a",))
    _lay(grid, chest, (".....n..",) * (scarf * min(2, torso - 1)))
    _lay(grid, chest + torso, ("..llll..",) * (legs - 1) + ("..l..l..",))
    if _skirted(one):
        _lay(grid, max(hands + 1, ground - 2), (".cccccc.",))
    _lay(grid, ground, ("..f..f..",))
    if foot:
        raised = 2 if foot == 1 else 5
        grid[ground - 1][raised], grid[ground][raised] = "f", "."
    cut = max(0, len(grid) - high)
    return ["".join(row) for row in grid[cut:]], hands - cut


def _skirted(one: dict) -> bool:
    """Брюк на ней не видно — значит, платье или длинная куртка."""
    return one["who"] in ("woman", "girl") and "legs" not in one


def _paints(one: dict) -> dict:
    """Буква рисунка → цвет диодов."""
    def paint(key: str, otherwise: tuple) -> tuple:
        return {**PAINTS, **_OWN.get(key, {})}.get(one.get(key), otherwise)

    def darker(colour: tuple) -> tuple:
        return tuple(part // 2 for part in colour)

    skin, hair = paint("skin", _OWN["skin"]["light"]), paint("hair_color", _OWN["hair_color"]["brown"])
    hat, top, white, dark = paint("hat_color", PAINTS["red"]), paint("top", PAINTS["blue"]), PAINTS["white"], sum(skin) < _FAIR
    winter = "scarf" in one or one.get("hat") in _WARM
    warm = [paint(key, skin) for key in ("scarf", "hat_color") if winter and one.get(key, "black") != "black"]
    bare = _skirted(one) and not winter
    return {
        "s": skin, "o": (190, 190, 200) if dark else (0, 0, 0), "m": (255, 60, 50) if dark else (150, 12, 10),
        "t": (255, 30, 60), "h": hair, "b": hair if sum(hair) > 130 else (70, 40, 45), "k": PAINTS["pink"], "H": hat,
        "T": paint("hat_trim", darker(hat)), "P": white if one.get("hat") == "santa" else paint("hat_trim", white),
        "c": top, "C": darker(top), "n": paint("scarf", skin), "a": (warm or [skin])[0],
        "l": paint("legs", skin if bare else PAINTS["navy"]), "f": PAINTS["red" if bare else "brown"],
        "g": (110, 140, 190), "q": (6, 8, 40), "G": (255, 120, 0), "y": (255, 210, 90), "x": (0, 0, 0),
    }


def _rimmed(rows: list) -> list:
    """Чёрная кайма вокруг человека: со снегом и лесом за спиной он не сливается."""
    def near(top: int, left: int) -> bool:
        return any(dot != "." for row in rows[max(0, top - 1):top + 2] for dot in row[max(0, left - 1):left + 2])

    return ["".join("x" if dot == "." and near(top, left) else dot for left, dot in enumerate(row))
            for top, row in enumerate(rows)]


def _declared(name: str, one: dict, high: int, reach: tuple, looks: list) -> tuple:
    """Человек на языке лампы и его рост. ``looks`` — кадры: какая нога поднята, закрыты ли глаза, высунут ли язык;
    ``reach`` — на сколько точек дотянуться до соседей слева и справа."""
    (left, right), frames, paints = reach, [], _paints(one)
    for look in looks:
        rows, hands = _stood(one, high, *look)
        wide = ["." * left + row + "." * right for row in rows]
        wide[hands] = rows[hands][0] + "C" * left + rows[hands][1:-1] + "C" * right + rows[hands][-1]
        frames.append(_rimmed(wide))
    used = sorted({dot for rows in frames for row in rows for dot in row} - {"."})
    palette = "".join(f"  {letter} = rgb({', '.join(map(str, paints[letter]))})\n" for letter in used)
    shots = "".join(f'  frame look{number} {{\n  bitmap """\n' + "".join(f"  {row}\n" for row in rows) + '  """\n  }\n'
                    for number, rows in enumerate(frames))
    return f"palette {name} {{\n{palette}}}\nsprite {name} palette {name} {{\n{shots}}}\n", len(frames[0])


# ------------------------------------------------------------------ круг

#: Как они идут: точек в секунду и на сколько каждый подпрыгивает в свой черёд (``{i}`` — его номер). Остальное — шагом.
_WALK = 1.2, "step(0.9, fract(t * 0.2 - {i} * 0.25))"
_WALKS = {
    "run": (4, "abs(sin(t * 9 + {i}))"), "dance": (2, "1.4 * abs(sin(t * 4 + {i} * 1.6))"),
    "jump": (1.2, "2.5 * abs(sin(t * 3 + {i} * 1.6))"), "stand": (0, _WALK[1]), "sleep": (0, "0"),
}
#: Что на ком надето, если на снимке этого не видно. И кем становятся дети, когда взрослых рядом нет: лампа вся их.
_UNSEEN, _GROWN = ("blue", "green", "orange", "purple"), {"boy": "man", "girl": "woman"}
#: Рисунки сначала постоят, столько секунд: лампу как раз снимают в чат, и на снимке все целы.
_STILL_S = 4


def parade(stage: Stage, people: list, other: Optional[lux.Figure], does: str, floor: int) -> None:
    """Взялись за руки и идут по кругу: с какой стороны на лампу ни смотри, пройдёт каждый. Больше четверых — круг длиннее
    лампы: кто дошёл до края, уступает место следующему. ``other`` идёт с ними: собака, снеговик. Бывают среди ``people`` и
    готовые рисунки, а одни они — это :func:`_gallery`."""
    line = [*_dressed(people), *([other] if other else [])]
    if not any(isinstance(one, dict) for one in line):
        return _gallery(stage, line, does, floor)
    line *= 2 if len(line) < 3 else 1  # двое — с обеих сторон лампы
    rooms = {2: [16, 16], 3: [11, 11, 10]}.get(len(line), [_CELL] * len(line))
    pace, hop = _WALKS.get(does, _WALK)
    ring, left = max(ROUND, sum(rooms)), _CELL // 2
    for number, (one, room) in enumerate(zip(line, rooms)):
        name, high = f"person{number}", floor - 2 * (does == "jump")
        if isinstance(one, dict):
            wide = room if room < ROUND // 2 else _CELL  # до того, кто напротив, не дотянуться
            looks, frame = _played(one, pace, does, number)
            stage.sprites[name], tall = _declared(
                name, one, high, ((wide - _CELL) // 2, (wide - _CELL + 1) // 2), looks)
        else:
            drawing = lux.fitting(one, room, high)
            wide, frame = len(drawing.rows[0]) + 2, [lux.BLINK] * drawing.alive
            stage.sprites[name], tall = lux.declared(name, drawing), len(drawing.rows) + 1
        stage.layer(name, *_round(left + (room - wide) // 2, f"t * {pace}", ring),
                    f"y = {floor - tall} - {hop.format(i=number)}", *frame,
                    f"z = {9 if isinstance(one, dict) else 8}")  # погода — за спинами: снежинка закрыла бы пол-лица
        left += room


def _dressed(people: list) -> list:
    """Каждый — в своём, если на снимке не видно, в чём он, а дети без взрослых — в полный рост: лампа вся их. Готовый рисунок —
    как есть."""
    alone = not any(one["who"] in _GROWN.values() for one in people if isinstance(one, dict))
    found: list = []
    for number, one in enumerate(people):
        if isinstance(one, dict):
            grown = {"who": _GROWN.get(one["who"], one["who"])} if alone else {}
            one = {"top": _UNSEEN[number % len(_UNSEEN)], "hair": _TRESSES.get(one["who"], "short"), **one, **grown}
        found.append(one)
    return found


def _gallery(stage: Stage, figures: list, does: str, floor: int) -> None:
    """Готовые рисунки — рядом, самые крупные, какие умещаются, а влезают дважды — с обеих сторон лампы. Мельче становятся все
    разом: на картинке они одного масштаба. Без дела они и не подпрыгивают: шагать им нечем."""
    pace, hop = _WALKS.get(does, _WALK)
    hop = "" if hop == _WALK[1] else f" - {hop}"
    sizes = [one.sizes for one in figures]
    while max(map(len, sizes)) > 1 and (sum(len(one[-1].rows[0]) + 1 for one in sizes) > ROUND
                                        or max(len(one[-1].rows) for one in sizes) > floor - 2 * bool(hop)):
        sizes = [one[:-1] or one for one in sizes]
    line = [one[-1] for one in sizes]
    wide, high = sum(len(one.rows[0]) + 1 for one in line), max(len(one.rows) for one in line)
    times = 2 if 2 * wide <= ROUND else 1
    room, ring = max(0, ROUND // times - wide) // len(line), max(ROUND, wide)
    left, ground = (room + 1) // 2, floor - (floor - high) // 2 * (floor == TALL)
    for number, one in enumerate(line * times):
        name = f"drawn{number % len(line)}"
        stage.sprites[name] = lux.declared(name, one)
        stage.layer(name, *_round((left - 1) % ring, f"max(0, t - {_STILL_S}) * {pace}", ring),
                    f"y = {ground - len(one.rows) - 1}{hop.format(i=number)}", *[lux.BLINK] * one.alive, "z = 8")
        left += len(one.rows[0]) + 1 + room


def _round(start: int, gone: str, ring: int) -> list:
    """Строки слоя: где сейчас тот, кто идёт по кругу. Круг длиннее лампы — и на краю он тает."""
    way = f"fmod({start} + {gone}, {ring})"
    return [f"x = floor({way})"] + [f"visible = step({way}, {ROUND - 0.01})",
                                    f"alpha = min(1, min({way}, {ROUND} - {way}))"] * (ring > ROUND)


def _played(one: dict, pace: float, does: str, number: int) -> tuple:
    """Кадры человека и какой из них сейчас: шагает, моргает, а кто показывал язык — то покажет, то спрячет."""
    if does == "sleep":
        return [(0, True, False)], []
    feet, tongues = (1, 2) if pace else (0,), (False, True) if one.get("mouth") == "tongue" else (False,)
    now = [f"fmod(floor(t * {pace}), 2)"] * bool(pace) + [f"{len(feet)} * step(0.95, fract(t * 0.23 + {number} * 0.37))"]
    now += [f"{2 * len(feet)} * step(0.45, fract(t * 0.3 + {number} * 0.2))"] * (len(tongues) - 1)
    return ([(foot, shut, tongue) for tongue in tongues for shut in (False, True) for foot in feet],
            [f"frame = {' + '.join(now)}"])
