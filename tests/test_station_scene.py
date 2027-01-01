"""Сценка для лампы: лист модели → программа, которую лампа примет, и герой на ней виден."""

import itertools
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_film  # noqa: E402
import station_lux as lux  # noqa: E402
import station_scene as scene  # noqa: E402
import station_stage as stage  # noqa: E402

KIT = ROOT / "assets" / "lamp"
BOOK = KIT / "figures.txt"
DIRECTOR = (KIT / "director.txt").read_text(encoding="utf-8")
ROBOT = {"paints": {"R": "ff2000", "W": "#a8aab8"}, "rows": [".RRR.", "RoRoR", "RRRRR", ".W.W."]}
#: Утюг, каким его рисует художник (``station_artist``): в наборе такого нет.
IRON = lux.figure_of("hero|утюг|0050ff a5a5a5|.BBB./BAAAB/AAAAA|0050ff a5a5a5|..BBBB./.BA..BB/BAAAAAB/AAAAAAA")

#: Что умеет язык лампы: docs/LUX.md прошивки mylamp.
WORDS = set("t x y nx ny pi k sin cos abs min max clamp mix smoothstep floor fract sqrt pow fmod step tri noise dist "
            "if rgb hsv temp humidity".split())
KEYS = set("use color x y scale rotation alpha smooth blend z frame visible enabled fade".split())


def _checked(program: str) -> str:
    """Программа, к которой у лампы не будет вопросов: рисунки на месте, скобки закрыты, чужих слов нет."""
    assert program.count("(") == program.count(")") and program.count("{") == program.count("}")
    assert re.match(r'effect "[^"\n]+"\n', program)
    drawn = set(re.findall(r"^\s*(?:sprite|text) (\w+)", program, re.M))
    for used in re.findall(r"^\s*use (\w+)$", program, re.M):
        assert used in drawn, used
    for name, paints, body in re.findall(r"^sprite (\w+) palette (\w+) \{\n(.*?)^\}", program, re.M | re.S):
        palette = re.search(rf"^palette {paints} \{{\n(.*?)^\}}", program, re.M | re.S)[1]
        frames = [frame.split() for frame in re.findall(r'bitmap """\n(.*?)"""', body, re.S)]
        assert len({(len(rows), len(row)) for rows in frames for row in rows}) == 1, name
        assert set("".join(itertools.chain(*frames))) <= set(re.findall(r"^  (\w) =", palette, re.M)) | {"."}, name
    layers_only = re.sub(r"(?m)^text .*$", "", re.sub(r"(?ms)^(?:sprite|palette) .*?^\}", "", program))
    for key, value in re.findall(r"^ +(\w+)(?: = | )(.*)$", layers_only, re.M):
        if key in ("use", "blend"):
            continue
        assert key in KEYS, f"{key} {value}"
        words = set(re.findall(r"[a-z]\w*", value))
        assert words <= WORDS, f"{key} = {value}"
    layers = 0
    for times, body in re.findall(r"^for k = 0; k < (\d+); k = k \+ \d+ \{\n(.*?)^\}$", program, re.M | re.S):
        step = int(re.search(rf"k < {times}; k = k \+ (\d+)", program[:program.index(body)].rsplit("for ", 1)[1])[1])
        layers += -(-int(times) // step) * body.count("layer ")
    single = re.sub(r"(?ms)^for k = .*?^\}$", "", program)
    assert layers + single.count("layer ") <= stage.LAYERS
    return program


def _played(**sheet) -> str:
    return _checked(scene.compose({"name": "Проба", **sheet}, BOOK))


# ------------------------------------------------------------------ всё, что можно попросить


@pytest.mark.parametrize("place", stage.PLACES)
def test_every_place_with_a_hero_and_without(place):
    assert "sprite hero" in _played(who="собака", does="run", place=place, look="right")
    for light in stage.LIGHTS:
        assert "layer" in _played(place=place, light=light, weather="snow")


@pytest.mark.parametrize("does", scene.DOES)
def test_every_deed(does):
    for look in ("left", "right"):
        assert ("sprite turn0_0" if does == "grow" else "sprite hero") in _played(who="кошка", does=does, look=look)
        _played(who="кошка", does=does, look=look, second="рыба", place="field")
        _played(who="робот", does=does, look=look, art=ROBOT)


@pytest.mark.parametrize("gives", scene.GIVES)
def test_everything_a_hero_gives_off(gives):
    for look in ("left", "right"):
        _played(who="дракон", gives=gives, look=look)
        _played(who="дракон", gives=gives, look=look, second="замок", place="forest", weather="stars")


def _tall(program: str) -> int:
    """Во сколько рядов нарисован герой."""
    return len(re.search(r'sprite hero.*?bitmap """\n(.*?)"""', program, re.S)[1].split())


def test_narrow_hero_stands_full_height_beside_the_stream():
    """Статуя-фонтан узкая: струйке места хватает и рядом с ней во весь рост, а не в одиннадцать рядов."""
    slim, wide = (lux.figure_of(f"shaded|статуя|ffaa00|{'/'.join(['A' * across] * 9)}|ffaa00|{'/'.join(['A' * across] * 14)}")
                  for across in (6, 12))
    heights = [_tall(_checked(scene.compose({"name": "Фонтан", "who": "статуя", "gives": "stream"}, BOOK,
                                            {"статуя": figure}))) for figure in (slim, wide)]
    assert heights == [15, 10], "вместе с каймой"
    placed = _checked(scene.compose({"name": "Фонтан", "who": "статуя", "gives": "stream", "place": "field"}, BOOK,
                                    {"статуя": slim}))
    assert _tall(placed) == 10, "а в поле он мельче: место нужно траве"


def test_stream_comes_from_the_middle_and_water_from_the_top():
    """Струйка — из середины статуи, а вода из шланга и хобота — сверху: 31.12 они били из макушки."""
    def starts(gives: str) -> float:
        program = _played(who="слон", gives=gives, look="left")
        return float(re.search(r"\) \+ (\S+) - (?:7|15) \* fract", program)[1])

    assert starts("stream") > 5 > starts("water")


@pytest.mark.parametrize("weather", stage.WEATHER)
def test_every_weather(weather):
    _played(who="дом", place="field", weather=weather)


@pytest.mark.parametrize("show", stage.SHOWS)
def test_every_light_show(show):
    for paints in (None, ["blue"], ["red", "white", "gold"], "white blue red", ["temp"], ["humidity", "red"]):
        assert "layer" in _played(show=show, paints=paints)


@pytest.mark.parametrize("show", ["lava", "waves", "glow", "waterfall", "equalizer", "spiral", "rings", "heartbeat"])
def test_colour_follows_the_sensor(show):
    """27.12: «лава-лампа, синхронизируйся с датчиком температуры» — и колонка назвала температуру."""
    assert "temp()" in _played(show=show, paints=["temp"]) and "humidity()" in _played(show=show, paints=["humidity"])
    assert "temp()" not in _played(show=show)


def test_wax_of_the_lava_lamp_is_everywhere_around():
    """Шесть капель на весь круг: с любой стороны видно две-три, и на стыке они не обрезаны."""
    drops = re.findall(r"dist\(x, y, ([\d.]+) \+", _played(show="lava"))
    assert len(drops) == 6 and [round(float(drop)) for drop in drops] == [3, 8, 13, 19, 24, 29]


def test_explosion_is_not_a_firework_and_is_not_too_much_for_the_lamp():
    """28.12: на «ядерный взрыв» выходил салют. Полей во весь экран — два, шум — один: больше лампа не успевает."""
    program = _played(show="explosion")
    fields = [layer for layer in _layers_of(program, "dot") if layer.get("scale") == "32"]
    assert len(fields) == 2 and len(set(re.findall(r"noise\([^)]*\)", program))) == 1 and "pow(clamp" in program
    blue = _played(show="explosion", paints=["blue"])
    assert blue != program and "hsv" not in blue


@pytest.mark.parametrize("show", stage.SHOWS)
def test_light_is_the_background_of_a_hero(show):
    """29.12: «Майкл Джексон на фоне ядерного взрыва» — трижды вышел один Джексон, а колонка говорила «и взрыв»."""
    program = _played(who="кошка", does="dance", show=show)
    if show in stage.FOR_A_HERO:  # погода и танцпол для героя уже есть
        assert program == _played(who="кошка", does="dance", **{stage.FOR_A_HERO[show]: show})
        return
    depths = [float(depth) for depth in re.findall(r"^  z = (-?[\d.]+)$", program, re.M)]
    light, hero = [depth for depth in depths if depth < -25], [depth for depth in depths if depth > -25]
    assert len(light) >= 2 and hero == [4, 4], depths  # весь свет — позади неба, земли и героя, и сверху притушен
    assert light[-1] == max(light) and "alpha = 0.3" in program


def test_explosion_stands_behind_the_shoulder_of_a_hero_and_he_stands_on_its_ground():
    alone, program = _played(show="explosion"), _played(who="танцор", does="stand", show="explosion")
    assert "abs(x % 16 - 7.5)" in alone and "abs((x + 9.5) % 16 - 7.5)" in program  # гриб — в столбце 14, герой — в 7
    hero, tall = _layers_of(program, "hero")[0], len(lux.fitting(lux.figure_called(BOOK, "танцор"), 16, 12).rows)
    assert float(hero["y"].split()[0]) + tall + 1 == 15  # «+ 0.6 * sin…» — он покачивается
    for scenery in ({"place": "city"}, {"sky": "moon"}, {"weather": "rain"}):  # заслонять некому — посередине
        assert "abs(x % 16 - 7.5)" in _played(show="explosion", **scenery)


def test_place_that_fills_the_screen_and_a_background_are_too_much():
    for place in stage.SOLID:
        with pytest.raises(scene.SheetError, match=place):
            _played(who="рыба", place=place, show="explosion")
    for place in set(stage.PLACES) - set(stage.SOLID):  # над любым другим местом фон виден
        assert "abs(x % 16 - 7.5)" in _played(place=place, show="explosion", light="night")


@pytest.mark.parametrize("show", stage.SHOWS)
def test_the_richest_sheet_with_a_background_fits_the_lamp_or_the_model_is_told(show):
    """Слоёв у лампы 64. Не влезло — модели сказано, что убрать, а не программа, от которой лампа откажется."""
    rich = {"place": "city", "weather": "storm", "sky": "moon", "light": "night", "text": "ура"}
    try:
        _played(who="дракон", does="dance", gives="fire", second="замок", show=show, **rich)
    except scene.SheetError as problem:
        assert "не поместится" in str(problem) and show in ("stars", "fireworks", "confetti", "rain")


def test_shows_can_be_turned_on_by_name():
    ready = scene.shows(BOOK)
    others = [lux.words_of(name) for picture in lux.load_pictures(KIT) for name in (picture.name, *picture.names)]
    assert len(ready) == len(stage.CALLED)
    for names, source in ready:
        assert _checked(source).startswith(f'effect "{names[0]}"')
        assert not [name for name in names if any(lux.alike(lux.words_of(name), other) for other in others)]


@pytest.mark.parametrize("what", stage.SKY)
def test_everything_in_the_sky(what):
    assert "sprite prop_" in _played(place="mountains", sky=what)


@pytest.mark.parametrize("where", scene.WHERE)
def test_every_place_of_the_second(where):
    for look in ("left", "right"):
        assert "sprite second" in _played(who="кошка", second="дом", where=where, look=look)


def test_the_richest_sheet_fits_the_lamp():
    """Гроза, луна, надпись, двое и искры: искрам — сколько слоёв осталось."""
    for gives, place in [("fire", place) for place in stage.PLACES] + [(gives, "underwater") for gives in scene.GIVES]:
        rich = {"place": place, "weather": "storm", "sky": "moon", "light": "night", "text": "ура"}
        _played(who="дракон", does="dance", gives=gives, second="замок", **rich)
        _played(who="яйцо", then=["цыпленок", "курица", "петух", "феникс"], **rich)


# ------------------------------------------------------------------ расстановка


def _boxes(program: str, moment: str = "0") -> dict:
    """Где кто стоит, когда ничего не движется: имя → (слева, сверху, ширина, высота)."""
    found = {}
    for body in re.findall(r"layer \w+ \{\n(.*?)\n\}", program, re.S):
        name = re.search(r"use (\w+)", body)[1]
        rows = re.search(rf'sprite {name} palette.*?"""\n(.*?)"""', program, re.S)
        if rows:
            left, top = (re.search(rf"^  {axis} = (?:k \+ )?(-?[\d.]+)", body, re.M) for axis in "xy")
            lines = rows[1].split()
            if left and top:
                found[name.replace("_right", "")] = float(left[1]), float(top[1]), len(lines[0]), len(lines)
    return found


@pytest.mark.parametrize("look, first", [("right", "hero"), ("left", "second")])
def test_two_stand_side_by_side(look, first):
    """Рыба не закрывает кота: видимые точки двоих не пересекаются и помещаются с одной стороны лампы."""
    boxes = _boxes(_played(who="кошка", second="рыба", look=look))
    left, right = (boxes[name] for name in (first, "second" if first == "hero" else "hero"))
    assert left[0] + left[2] - 1 <= right[0] + 1  # кайма у каждого — по точке
    assert left[0] + 1 >= 0 and right[0] + right[2] - 1 <= stage.WIDE


@pytest.mark.parametrize("hero, mate", list(itertools.combinations(
    ("кошка", "собака", "волк", "заяц", "медведь", "девочка", "Дед Мороз", "Снегурочка", "робот", "рыцарь"), 2)))
def test_any_two_are_seen_from_one_side(hero, mate):
    """Оба целиком, и между ними — чёрная полоска."""
    boxes = _boxes(_played(who=hero, second=mate, look="right"))
    left, right = boxes["hero"], boxes["second"]
    assert left[0] + 1 >= 0 and left[0] + left[2] - 1 < right[0] + 1 and right[0] + right[2] - 1 <= stage.WIDE
    assert left[1] + left[3] == right[1] + right[3]  # стоят на одной земле


def _frames(program: str, name: str) -> list:
    """Какие рисунки показывает тот, кто на сцене."""
    return re.findall(rf"use {name}\n(?:  .*\n)*?  frame = (.*)", program)


def test_who_walks_moves_its_legs():
    blink = lux.BLINK.partition("= ")[2]
    assert _frames(_played(who="кошка", does="walk"), "hero") == ["2 * step(0.5, fract(t * 1.6))"]
    assert _frames(_played(who="кошка"), "hero") == [blink]
    assert _frames(_played(who="кошка", does="sleep"), "hero") == ["1"]
    skates = _played(who="кошка", does="ride", second="машина", where="on")  # едет машина, а кошка сидит
    assert _frames(skates, "hero") == [blink] and _frames(skates, "second") == ["1 * step(0.5, fract(t * 4))"]


def test_what_lives_without_moving():
    """Пламя свечи дрожит всегда, а колёса у стоящей машины не крутятся."""
    assert _frames(_played(who="свеча"), "hero") == ["1 * step(0.5, fract(t * 2))"]
    assert _frames(_played(who="машина"), "hero") == []
    assert _frames(_played(who="машина", does="ride"), "hero") == ["1 * step(0.5, fract(t * 4))"]


@pytest.mark.parametrize("sheet", [
    {}, {"does": "ride", "second": "санки", "where": "on", "place": "snow"}, {"place": "snow", "does": "walk"},
    {"second": "Снегурочка", "place": "snow"}, {"place": "space"}, {"does": "dance", "place": "disco"}])
@pytest.mark.parametrize("look", ["left", "right"])
def test_moon_is_not_hidden_behind_the_hero(sheet, look):
    """26.12: «добавь луну» — и её закрыл мешок Деда Мороза."""
    program = _played(who="Дед Мороз", sky="moon", look=look, **sheet)
    boxes = _boxes(program)
    moon = next(box for name, box in boxes.items() if name.startswith("prop_crescent_moon"))
    lowest = min(top for name, (_, top, *_) in boxes.items() if name in ("hero", "second"))
    assert moon[1] == 0 and lowest >= 3


def test_faster_and_slower():
    usual, fast, slow = (_played(who="машина", does="ride", place="road", text="ура", **more)
                         for more in ({}, {"speed": "fast"}, {"speed": "slow"}))
    assert "fract((t * 1.8) * 4)" in fast and "fract((t * 0.5) * 4)" in slow and "fract(t * 4)" in usual
    assert re.search(r"use words\n.*?\n}", fast, re.S)[0] == re.search(r"use words\n.*?\n}", usual, re.S)[0]


def test_the_living_turn_round_and_things_spin():
    dancer, ball = (_played(who=who, does="spin") for who in ("балерина", "мяч"))
    assert "rotation" not in dancer and "use hero_right" in dancer and "rotation = t * 3" in ball


def test_hero_rides_on_top():
    boxes = _boxes(_played(who="кошка", does="ride", second="скейтборд", where="on", place="road"))
    hero, board = boxes["hero"], boxes["second"]
    assert hero[1] >= 0 and hero[1] + hero[3] <= board[1] + 3 and board[1] + board[3] == 13


def test_tall_one_stands_behind_the_board():
    tall = {"paints": {"R": "ff2000"}, "rows": ["RRRRR"] * 13}
    program = _played(who="пират", art=tall, second="корабль", where="on", place="sea")
    depth = {name: float(re.search(rf"use {name}\n.*?z = ([\d.]+)", program, re.S)[1]) for name in ("hero", "second")}
    assert _boxes(program)["hero"][1] == 0 and depth["second"] > depth["hero"]


def test_alone_on_black_the_hero_is_large():
    alone, busy = (_boxes(_played(who="робот", **rest))["hero"] for rest in (
        {}, {"second": "гитара", "place": "disco"}))
    assert alone[3] >= 14 > busy[3] + 3
    assert alone[1] >= 0 and alone[1] + alone[3] <= stage.TALL


@pytest.mark.parametrize("count", [2, 3, 4, 5])
def test_as_many_as_asked(count):
    program = _played(who="слон", count=count, paint="pink", place="field")
    hero = re.search(r"for k = 0; k < (\d+); k = k \+ 1 \{\nlayer \w+ \{\n  use hero\n  x = k \* ([\d.]+)", program)
    assert int(hero[1]) == count and float(hero[2]) * count == pytest.approx(stage.ROUND, abs=0.1)


def _depths(program: str) -> dict:
    """Кто выше: рисунок → z его слоя."""
    return {name: float(layers[0]["z"]) for name in re.findall(r"^\s*use (\w+)$", program, re.M)
            if (layers := _layers_of(program, name)) and "z" in layers[0]}


def test_round_dance_goes_round_the_tree():
    """28.12: «хоровод вокруг ёлки» — три девочки стояли на ёлке."""
    program = _played(who="девочка", does="circle", place="snow", look="right")
    girl, boy = (_layers_of(program, name)[0] for name in ("hero_right", "hero1_right"))
    assert girl["x"] == "k * 16 + 0 + t * 2.2" and boy["x"] == "k * 16 + 8 + t * 2.2"  # по кругу и через одного
    assert "k = 0; k < 32; k = k + 16" in program and program == _played(
        who="мальчик", does="circle", second="новогодняя ёлка", place="snow", look="right")
    tree = _boxes(program)["second"]
    assert tree[1] < float(girl["y"].split()[0]) - 3 and _depths(program)["second"] < 0  # видна поверх голов
    assert tree[0] + tree[2] / 2 == stage.WIDE / 2


def test_round_dance_of_anybody_round_anything():
    program = _played(who="заяц", does="circle", second="морковь", place="field")
    assert _layers_of(program, "hero")[0]["x"] == "k * 8 + 0 - t * 2.2" and "hero1" not in program
    wide = {"paints": {"R": "ff2000"}, "rows": ["RRRRRRRRRRR"] * 11}
    with pytest.raises(scene.SheetError, match="не шире 8 точек"):
        _played(who="монстрик", does="circle", art=wide)


def test_there_is_one_new_year_tree():
    """У новогодней ёлки стоят, а сама она и та, вокруг которой водят хоровод, второй не просят."""
    beside = _played(who="Дед Мороз", second="подарок", where="ahead", place="holiday")
    assert len(_layers_of(beside, "prop_christmas_tree_14")) == 1 and _depths(beside)["prop_christmas_tree_14"] < 0
    for sheet in ({"who": "новогодняя ёлка"}, {"who": "кошка", "second": "новогодняя ёлка"},
                  {"who": "заяц", "does": "circle"}):
        assert "prop_christmas_tree" not in _played(place="holiday", **sheet)


def test_tower_is_not_lost_among_the_houses():
    """28.12: «бой курантов» — башня в семь точек среди горящих окон."""
    alone = _boxes(_played(who="куранты", place="city", light="night"))["hero"]
    assert alone[3] >= 14 and "sprite prop" not in _played(who="куранты", place="city")


def test_hero_wears_what_was_asked_for():
    bare, dressed = (_played(who="кошка", place="holiday", **more) for more in ({}, {"wears": "santa"}))
    assert "rgb(255, 20, 0)" in dressed[dressed.index("sprite hero") - 900:] and dressed != bare
    assert _played(who="кошка", place="holiday", wears="сапоги") == bare  # такого надеть не умеем
    assert "sprite hero" in _played(who="робот", art=ROBOT, wears="crown", does="dance")


def test_words_stand_on_black():
    short, long = _played(who="сердце", text="мама"), _played(place="garden", text="С восьмым марта, бабушка!")
    assert 'text words "МАМА"' in short and "x = k + 0\n  y = 11" in short
    assert 'text words "С ВОСЬМЫМ МАРТА, БАБУШКА"' in long and "x = 16 - fmod(t * 7" in long
    assert "color rgb(0, 0, 0)\n  alpha = step(10, y)\n  z = 8.5" in long
    assert _boxes(short)["hero"][1] + _boxes(short)["hero"][3] <= 10
    assert "text" not in _played(who="сердце", text="你好")


def test_flag_is_not_mirrored():
    assert "sprite flag " in _played(who="флаг США", look="right")


@pytest.mark.parametrize("sheet, digit", [
    ({"who": "пятёрка", "look": "right"}, "hero"), ({"who": "пятёрка", "does": "dance"}, "hero"),
    ({"who": "пятёрка", "wears": "crown", "look": "right"}, "hero"), ({"who": "пятёрка", "count": 2}, "hero"),
    ({"who": "щенок", "look": "right", "does": "jump", "second": "пятёрка"}, "second")])
def test_a_five_is_a_five_whichever_way_it_looks(sheet, digit):
    """Лампа отражает тех, кто смотрит вправо, а отражённая пятёрка — уже не пятёрка."""
    program = _played(**sheet)
    assert f"sprite {digit} palette" in program and f"sprite {digit}_right" not in program
    assert ("sprite hero_right" in program) == (digit == "second")  # щенок по-прежнему смотрит вправо


def test_digits_are_found_by_what_people_call_them():
    for said, slug in (("пятёрку", "digit_five"), ("5", "digit_five"), ("цифру семь", "digit_seven"),
                       ("оценку четыре", "digit_four")):
        assert lux.figure_called(BOOK, said).slug == slug
    assert [one.slug for one in lux.figures_in(BOOK, "щенка с пятёркой")] == ["dog", "digit_five"]
    assert [one.slug for one in lux.figures_in(BOOK, "пять котов")] == ["cat"]  # «пять» здесь — сколько


def test_jump_with_a_flip_brings_its_own_ramp():
    program = _played(who="сноубордист", does="flip", look="right", place="beach")
    assert "use ramp" in program and "prop_palm" not in program and "rotation = 2 * pi" in program
    assert "rotation = -2 * pi" in _played(who="сноубордист", does="flip", look="left")


# ------------------------------------------------------------------ движение


def _layers_of(program: str, name: str) -> list:
    """Слои, в которых этот рисунок: свойство → выражение."""
    bodies = re.findall(rf"layer \w+ \{{\n  use {name}\n(.*?)\n\}}", program, re.S)
    return [dict(re.findall(r"^  (\w+) = (.*)$", body, re.M)) for body in bodies]


@pytest.mark.parametrize("does", ["walk", "run", "ride", "swim", "fly"])
@pytest.mark.parametrize("look, way", [("right", "+"), ("left", "-")])
def test_who_moves_goes_round_the_lamp(does, look, way):
    """27.12: «пусть танк едет по лампе» — а он стоял, и мимо бежала трава, по которой не видно, что бежит она."""
    program = _played(who="танк", does=does, look=look, gives="shot", place="field")
    going = f" {way} t * {stage.AROUND[does]:g}"
    hero, *_ = _layers_of(program, "hero_right" if look == "right" else "hero")
    assert hero["x"].endswith(going)
    assert all(going in layer["x"] for name in ("flash", "dot") for layer in _layers_of(program, name)
               if layer.get("z") in ("6", "7"))  # и выстрел — вместе с ним
    grass = next(layer for layer in _layers_of(program, "dot") if "scale" in layer)
    assert "t" not in re.findall(r"[a-z]+", grass["alpha"])  # а трава стоит
    standing = _played(who="танк", does="stand", look=look, gives="shot")
    assert "t * " not in _layers_of(standing, "hero_right" if look == "right" else "hero")[0]["x"]


def test_cat_walks_on_the_roof_and_not_with_the_house():
    walker, rider = (_played(who="кошка", does=does, second=second, where="on", look="right")
                     for does, second in (("walk", "дом"), ("ride", "скейтборд")))
    both = [[layer["x"] for name in ("second_right", "hero_right") for layer in _layers_of(program, name)]
            for program in (walker, rider)]
    assert not any("t * " in x for x in both[0]) and all("+ t * 5" in x for x in both[1])


def test_what_is_eaten_is_small_and_before_the_mouth():
    """27.12: петух клевал зёрнышко, стоя на колосе размером с себя."""
    boxes = _boxes(_played(who="петух", does="eat", second="зёрнышко", where="below", look="left", place="field"))
    assert boxes["second"][3] <= 5 and boxes["second"][0] < boxes["hero"][0]


def test_apple_falls_on_the_head_and_not_through_it():
    program = _played(who="яблоко", does="fall", second="мальчик", where="below", place="field")
    low = float(re.match(r"min\((-?[\d.]+), ", _layers_of(program, "hero")[0]["y"])[1])
    boxes = _boxes(program)
    height = len(re.search(r'sprite hero palette.*?"""\n(.*?)"""', program, re.S)[1].split())
    assert boxes["second"][1] - 1 <= low + height <= boxes["second"][1] + 3


# ------------------------------------------------------------------ превращения


def _seen_at(program: str, share: float) -> list:
    """Кто на сцене в эту долю круга."""
    names = dict.fromkeys(re.findall(r"use (turn\d_\d)$", program, re.M))
    found = []
    for name in names:
        born, gone = (float(edge) for edge in re.fullmatch(
            r"step\(([\d.]+), fract\(t \* [\d.]+\)\) \* step\(fract\(t \* [\d.]+\), ([\d.]+)\)",
            _layers_of(program, name)[0]["visible"]).groups())
        found += [name] * (born <= share <= gone)
    return found


def test_hero_turns_into_the_next_one():
    """27.12: «как из семечка вырастает дерево» — семечко, росток, дерево: по одному, по очереди и без пропусков."""
    program = _played(who="семечко", then=["росток", "дерево"], place="field")
    order = [_seen_at(program, step / 60 + 0.001) for step in range(60)]
    assert all(len(seen) == 1 for seen in order)
    turns = [seen[0] for seen in order]
    assert [name for name, _ in itertools.groupby(turn[:5] for turn in turns)] == ["turn0", "turn1", "turn2"]
    heights = [len(re.search(rf'sprite {name} palette.*?"""\n(.*?)"""', program, re.S)[1].split())
               for name in dict.fromkeys(turns)]
    assert heights[-1] == max(heights) >= 13 and heights[0] == min(heights)
    assert "use dot" in program  # рождается в искрах


def test_grows_alone_from_small_to_large():
    program = _played(who="дерево", does="grow", place="field")
    assert [_seen_at(program, share) for share in (0.1, 0.3, 0.9)] == [["turn0_0"], ["turn0_1"], ["turn0_2"]]


def test_chain_of_turns_is_understood_as_the_model_writes_it():
    chain = _played(who="гусеница", then=["кокон", "бабочка"])
    assert _played(who="гусеница", then="кокон, бабочка") == _played(who="гусеница", then="кокон → бабочка") == chain
    assert _played(who="кошка", then=[]) == _played(who="кошка") and "second" not in _played(
        who="гусеница", then="бабочка", second="цветок")
    with pytest.raises(scene.SheetError, match="«бармаглот» нет"):
        _played(who="гусеница", then=["бармаглот"])


def test_drawings_of_the_crowd_do_not_overlap():
    """Своих героев модель рисует крупно: четверо таких стояли друг на друге."""
    wide = {"paints": {"R": "ff2000"}, "rows": ["RRRRRRRRRRR"] * 11}
    with pytest.raises(scene.SheetError, match="не шире 8 точек, а у тебя 11"):
        _played(who="монстрик", count=4, does="dance", art=wide)
    assert "use hero" in _played(who="монстрик", count=4, does="dance", art=ROBOT)


def test_own_drawing_leaves_room_for_the_second():
    """27.12: яблоко должно было упасть на Ньютона, а его закрыл сам Ньютон — нарисованный во всю лампу."""
    tall = {"paints": {"R": "ff2000"}, "rows": ["RRRRRRRRRRR"] * 13}
    for where, fits in (("above", "не выше 7 рядов"), ("ahead", "не шире 8 точек")):
        with pytest.raises(scene.SheetError, match=fits):
            _played(who="Ньютон", second="яблоко", where=where, art=tall, place="field")
    small = {"paints": {"R": "ff2000"}, "rows": ["RRRRRRR"] * 7}
    for where in ("above", "ahead"):
        assert "sprite second" in _played(who="Ньютон", second="яблоко", where=where, art=small, place="field")


# ------------------------------------------------------------------ фрактал


def test_fractal_is_the_real_one():
    """27.12 «множество Мандельброта» вышло шумом. Настоящее симметрично сверху вниз, внутри темно, а последний кадр
    ведёт обратно к первому."""
    program = _played(show="fractal")
    drawn = program[program.index("sprite fractal"):]
    frames = [frame.split() for frame in re.findall(r'bitmap """\n(.*?)"""', drawn, re.S)]
    assert len(frames) == 14 and {(len(rows), len(row)) for rows in frames for row in rows} == {(16, 16)}
    assert all(rows == rows[::-1] for rows in frames)
    first = frames[0]
    assert first[7][11] == first[0][0] == "N" and set("ABCDEFGH") <= set("".join(first))  # свечение гаснет к краю
    assert sum(row.count("N") for row in frames[-1]) < sum(row.count("N") for row in first)


def test_fractal_is_painted_as_asked():
    def edge(paints) -> list:
        brightest = re.search(r"A = rgb\((.*?)\)", _played(show="fractal", paints=paints))[1]
        return [int(part) for part in brightest.split(",")]

    assert max(edge(None)) == edge(None)[0] and max(edge(["blue"])) == edge(["blue"])[2]


def test_rainbow_is_only_one_too():
    """27.12: единорог на радуге — и вторая радуга над ним, а сам он от этого вдвое меньше."""
    sheet = {"who": "единорог", "second": "радуга", "where": "on"}
    assert _played(**sheet, sky="rainbow") == _played(**sheet)


def test_sun_is_only_one():
    program = _played(place="mountains", light="sunset", sky="sun")
    assert "use disc" in program and "prop_sun" not in program


# ------------------------------------------------------------------ лист


@pytest.mark.parametrize("answer", ['{"who": "кот"}', 'Вот:\n```json\n{"who": "кот"}\n```\nГотово', ' {"who": "кот"} '])
def test_sheet_in_the_answer(answer):
    assert scene.read(answer) == {"who": "кот"}


@pytest.mark.parametrize("answer", ["", "Не могу.", "{who: кот}", "[1, 2]", '{"who": "кот"'])
def test_no_sheet_in_the_answer(answer):
    with pytest.raises(scene.SheetError):
        scene.read(answer)


def test_words_the_code_does_not_know_are_skipped():
    program = _played(who="кошка", does="телепортируется", place="night", weather=None, gives=7, light="", sky=["moon"],
                      count="много", paint="серо-буро-малиновый", where="там")
    assert program == _played(who="кошка")


@pytest.mark.parametrize("sheet, trouble", [
    ({}, "Лист пустой"),
    ({"who": "бармаглот"}, "Фигурки «бармаглот» нет"),
    ({"who": "кошка", "second": "квадратура"}, "Фигурки «квадратура» нет"),
    ({"who": "кто-то", "art": {"paints": {}, "rows": ["AA"]}}, "от 4 до 15 рядов"),
    ({"who": "кто-то", "art": {"paints": {"A": "red"}, "rows": ["AAAA"] * 5}}, "Краска «A»"),
    ({"who": "кто-то", "art": {"paints": {"A": "ff0000"}, "rows": ["AABB"] * 5}}, "нет краски для букв: B"),
])
def test_sheet_that_cannot_be_played(sheet, trouble):
    with pytest.raises(scene.SheetError, match=re.escape(trouble)):
        scene.compose(sheet, BOOK)


def test_own_drawing_is_repaired_where_it_is_clear():
    """Ряды разной длины, решётка перед цветом, пробел вместо точки — это не повод рисовать заново."""
    drawing = {"paints": {"R": "#ff2000", "o": "000000"}, "rows": [".RRR", "RoRoR", "R RRR", ".R.R", ""]}
    program = _played(who="Робот", art=drawing)
    assert "A = rgb(255, 32, 0)" in program and "frame shut" in program


def test_name_is_safe_for_the_program():
    assert scene.compose({"name": 'Кот "Барсик"\n}', "who": "кошка"}, BOOK).startswith("effect \"Кот  Барсик  }\"\n")


# ------------------------------------------------------------------ герои, которых нет в наборе


@pytest.mark.parametrize("does", scene.DOES)
def test_hero_from_the_artist_does_everything_the_others_do(does):
    drawn = {"утюг": IRON}
    for sheet in ({"who": "утюг"}, {"who": "утюг", "second": "футболка", "place": "floor"},
                  {"who": "кошка", "second": "утюг"}, {"who": "утюг", "then": ["робот", "утюг"]},
                  {"who": "утюг", "wears": "crown", "count": 3}):
        _checked(scene.compose({"name": "Утюг", "does": does, **sheet}, BOOK, drawn))
    with pytest.raises(scene.Stranger, match="«утюг» нет"):
        scene.compose({"who": "утюг", "does": does}, BOOK)


@pytest.mark.parametrize("sheet, lost", [
    ({"who": "утюг", "draw": {"утюг": "steam iron"}}, {"утюг": "steam iron"}),
    ({"who": "Соник", "draw": {"ёжик Соник": "blue hedgehog"}}, {"Соник": "blue hedgehog"}),
    ({"who": "кошка", "second": "пылесос", "draw": {"Пылесос": "vacuum"}}, {"пылесос": "vacuum"}),
    ({"who": "утюг", "second": "сорочка", "draw": {"сорочка": "shirt", "утюг": "iron"}},
     {"утюг": "iron", "сорочка": "shirt"}),
    ({"who": "икринка", "then": ["головастик", "лягушка"], "draw": {"икринка": "frog egg", "головастик": "tadpole"}},
     {"икринка": "frog egg", "головастик": "tadpole"}),
    ({"who": "утюг"}, {"утюг": ""}), ({"who": "утюг", "draw": "steam iron"}, {"утюг": ""}),
    ({"who": "утюг", "art": ROBOT, "draw": {"утюг": "steam iron"}}, {}),  # нарисовала сама
    ({"who": "кошка", "draw": {"кошка": "cat"}}, {}), ({"show": "explosion"}, {}), ({"place": "sea"}, {})])
def test_who_is_a_stranger(sheet, lost):
    assert scene.strangers(sheet, BOOK) == lost


def test_nickname_in_the_book_is_not_the_hero_himself():
    """Супергерой в синем откликается и на «Бэтмена», но описали Бэтмена художнику — значит, нужен он сам."""
    assert scene.strangers({"who": "Бэтмен"}, BOOK) == {}
    sheet = {"who": "Бэтмен", "draw": {"Бэтмен": "Batman, black cowl"}}
    assert scene.strangers(sheet, BOOK) == {"Бэтмен": "Batman, black cowl"}
    own = scene.compose({"name": "Бэтмен", **sheet}, BOOK, {"Бэтмен": IRON})
    assert own != scene.compose({"name": "Бэтмен", **sheet}, BOOK), "а не нарисовал — сойдёт и супергерой"


# ------------------------------------------------------------------ вместо героя — мультик хореографа

#: Шаг: ноги накрест, лист как от хореографа.
STEPS = {"poses": [{"leg1": [5, 5.4], "leg2": [6.8, 7]}, {"leg1": [6.8, 7], "leg2": [5, 5.4]}], "moves": "forward"}
ACT = {"who": "кошка Мурка", "does": "танцует гангнам-стайл", "find": "gangnam style dance"}
MURKA = {"name": "Мурка танцует", "who": "кошка", "second": "рыба", "does": "dance", "act": {**ACT, **STEPS}}


def _filmed(steps: dict = STEPS, **sheet) -> str:
    sheet = {**MURKA, **sheet}
    film = station_film.shoot(station_film.read(steps), **scene.screen_of(sheet, BOOK))
    return _checked(scene.compose(sheet, BOOK, film=film))


@pytest.mark.parametrize("place", ["", *stage.PLACES])
def test_film_takes_the_place_of_both_heroes_everywhere(place):
    program = _filmed(place=place, weather="snow", sky="moon")
    assert "sprite puppet " in program and "sprite hero" not in program and "sprite second" not in program
    [layer] = _layers_of(program, "puppet")
    assert re.fullmatch(r"k \+ fmod\(\d+ \* floor\(t \* [\d.]+\), 32\)", layer["x"]), "идёт по кругу, и с обеих сторон"


@pytest.mark.parametrize("gives", scene.GIVES)
def test_film_gives_off_everything_a_hero_does(gives):
    assert _filmed(gives=gives).count("layer") > _filmed().count("layer")


def test_film_stands_on_the_ground_and_over_the_words():
    assert scene.screen_of(MURKA, BOOK) == {"tall": 16, "rim": False, "shade": False}
    ground = scene.screen_of({**MURKA, "place": "field"}, BOOK)
    assert ground["rim"] and ground["shade"] and ground["tall"] < 16
    [shadow] = _layers_of(_filmed(place="field"), "shade")
    assert shadow["y"] == str(ground["tall"]) and "sprite shade" not in _filmed()
    over_words = {"tall": scene._WORDS_TOP - 1, "rim": True, "shade": False}
    assert scene.screen_of({**MURKA, "text": "ура", "place": "field"}, BOOK) == over_words
    assert scene.screen_of({**MURKA, "text": "♥"}, BOOK)["tall"] == 16, "надписи не выйдет"
    assert scene.screen_of({**MURKA, "weather": "stars"}, BOOK)["rim"]


@pytest.mark.parametrize("show", stage.SHOWS)
def test_light_is_the_background_of_a_film_too(show):
    """«Майкл танцует на фоне взрыва»: танец ставит хореограф, а взрыв — у куклы за плечом."""
    program, screen = _filmed(show=show), scene.screen_of({**MURKA, "show": show}, BOOK)
    assert "sprite puppet " in program and screen["rim"] and program.count("layer ") > 1, "свет и кукла вместе"
    if show == "explosion":
        assert "abs((x + 9.5) % 16 - 7.5)" in program and screen["tall"] == 15
        suit = {**STEPS, "look": {"top": "black", "pants": "black"}}
        assert scene._BACKLIGHT not in _filmed(suit, show=show), "взрыв светит сам, а подсветка закрыла бы его"


def test_black_suit_is_seen_against_the_light():
    """29.12: носильщики в чёрных костюмах на тёмной лампе — головы и ящик в воздухе."""
    suit = {**STEPS, "look": {"top": "black", "pants": "black"}}
    assert scene._BACKLIGHT in _filmed(suit) and scene._BACKLIGHT not in _filmed()
    assert scene._BACKLIGHT not in _filmed(suit, light="sunset", place="sea"), "там и так светло"


def test_film_goes_faster_when_asked():
    [usual], [fast] = (_layers_of(_filmed(speed=speed), "puppet") for speed in ("", "fast"))
    assert fast["frame"] == usual["frame"].replace("fract(t ", "fract((t * 1.8) ") != usual["frame"]


def test_poses_are_not_sent_back_but_stay():
    before = {"asked": "как мурка танцует", "sheet": MURKA}
    for order in (scene.order_for("добавь луну", before), scene.again_for(before)):
        assert json.dumps(ACT, ensure_ascii=False) in order and '"poses"' not in order and "хореограф" in order
    moon = {"who": "кошка", "does": "dance", "sky": "moon"}
    assert scene.kept(moon, before) == {**moon, "act": MURKA["act"]}, "модель о движении забыла"
    for other in ({**moon, "act": ACT}, {**moon, "does": "sleep"}, {**moon, "who": "собака"}, {"place": "sea"}):
        assert scene.kept(other, before) == other
    assert scene.fresh({**MURKA, "act": ACT}, before)["act"] == ACT, "лист тот же, а танец поставят заново"


@pytest.mark.parametrize("act", [None, "гангнам", [], {}, {"who": 5}])
def test_act_the_model_wrote_wrong_is_no_act(act):
    assert set(scene.ordered({**MURKA, "act": act})) <= {"who"}


@pytest.mark.parametrize("who, told", [
    ("кошка Мурка", "кошка Мурка, их двое"), ("кошка Мурка, их двое", "кошка Мурка, их двое"), ("два кота", "два кота"),
    ("", "их двое")])
def test_choreographer_is_told_there_are_two(who, told):
    """«Пусть их будет двое» режиссёр пишет в ``count`` — и танцевала по-прежнему одна."""
    assert scene.ordered({"count": 2, "act": {**ACT, "who": who}})["who"] == told
    assert scene.ordered({"count": 1, "act": ACT}) == scene.ordered({"act": ACT}) == ACT


# ------------------------------------------------------------------ поправка к прошлой картинке


def test_order_tells_what_is_on_the_lamp():
    assert scene.order_for("кота") == "Нарисуй: кота."
    before = {"asked": "сноубордиста", "sheet": {"name": "Сноубордист", "who": "сноубордист"}}
    order = scene.order_for("так чтобы он прыгал с трамплина", before)
    assert "по просьбе «сноубордиста»" in order and '"who": "сноубордист"' in order
    assert order.endswith("Нарисуй: так чтобы он прыгал с трамплина.")
    assert "готовая картинка «Снеговик»" in scene.order_for("добавь снег", {"name": "Снеговик", "preset": "snowman"})


def test_own_drawing_is_not_sent_back_but_stays():
    before = {"asked": "робота", "sheet": {"name": "Робот", "who": "Робот", "art": ROBOT}}
    assert '"rows"' not in scene.order_for("пусть танцует", before)
    assert scene.kept({"who": "Робот", "does": "dance"}, before) == {"who": "Робот", "does": "dance", "art": ROBOT}
    assert "art" not in scene.kept({"who": "кошка"}, before)
    fixed = {"who": "Робот", "art": {"rows": []}}
    assert scene.kept(fixed, before) == fixed and scene.kept({"who": "кошка"}, None) == {"who": "кошка"}
    handed = {"who": "Робот", "draw": {"Робот": "robot"}}
    assert scene.kept(handed, before) == handed, "отдала художнику — своего рисунка не нужно"


def test_model_knows_who_was_drawn_here_and_by_whom():
    order = scene.order_for("утюг", None, ["ёжик Соник", "маяк"])
    assert "есть: ёжик Соник, маяк." in order and order.endswith("Нарисуй: утюг.")
    sheet = {"name": "Утюг", "who": "утюг", "draw": {"утюг": "steam iron"}}
    assert "нарисовал художник" in scene.order_for("добавь луну", {"asked": "утюг", "sheet": sheet})
    again = scene.again_for({"asked": "утюг", "sheet": sheet})
    assert "нарисует заново" in again and "steam iron" in again
    assert scene.fresh(sheet, {"asked": "утюг", "sheet": sheet}) == sheet, "лист тот же, а герой будет новый"


# ------------------------------------------------------------------ «ерунда получилась, перерисуй»


def test_redrawing_shows_the_model_what_was_not_liked():
    """27.12 человек пять раз сказал «перерисуй» и пять раз увидел почти ту же картинку."""
    ride = {"name": "Танк едет", "who": "танк", "does": "ride"}
    before = {"asked": "танк", "added": ["пусть едет"], "tried": [{"name": "Танк", "who": "танк"}], "sheet": ride}
    order = scene.again_for(before)
    assert order.startswith("Нарисуй: танк. Человек уточнил: пусть едет.") and "не понравилось" in order
    assert order.index('"name": "Танк"') < order.index('"name": "Танк едет"')
    with pytest.raises(scene.SheetError, match="уже был"):
        scene.fresh({**ride, "name": "Танк мчится"}, before)
    assert scene.fresh({**ride, "gives": "shot"}, before)["gives"] == "shot"
    assert scene.fresh({"lux": True}, {**before, "sheet": {"lux": True}}) == {"lux": True}  # узор — всякий раз новый
    assert "«Снеговик»" in scene.again_for({"name": "Снеговик", "preset": "snowman"})


def test_redrawing_does_not_send_the_dots_back():
    order = scene.again_for({"asked": "робота", "sheet": {"name": "Робот", "who": "Робот", "art": ROBOT}})
    assert "рисовал сам" in order and '"rows"' not in order


# ------------------------------------------------------------------ одна голова, крупно

#: Голова, какой её рисует художник: пять размеров, последний — во все ряды лампы.
HEAD = lux.figure_of("hero|пони крупно|" + "|".join(
    f"ffffff ff0000|{'/'.join(['B' * wide, 'A' * (wide - 2) + 'oB', *['A' * wide] * (high - 2)])}"
    for high, wide in ((6, 7), (9, 10), (11, 12), (14, 14), (16, 14))))
PONY = {"name": "Пони", "who": "пони", "close": True, "draw": {"пони с гривой": "white pony, side view, red mane"}}


def test_sheet_of_a_head_is_without_everything_else():
    extra = {"does": "fly", "second": "облако", "place": "field", "sky": "rainbow", "gives": "sparks", "wears": "santa",
             "photo": {"пони": "Пони"}, "weather": "snow"}
    sheet = scene.closer({**PONY, **extra})
    assert sheet == {"name": "Пони", "who": "пони крупно", "close": True, "weather": "snow",
                     "draw": {"пони крупно": "white pony, side view, red mane"}}
    assert scene.strangers(sheet, BOOK) == {"пони крупно": "white pony, side view, red mane"}
    told = scene.order_for("добавь снег", {"name": "Пони", "asked": "пони", "sheet": sheet}, ["пони крупно", "утюг"])
    assert '"who": "пони", "close": true' in told and "крупно" not in told and "есть: утюг." in told


@pytest.mark.parametrize("sheet", [
    {"who": "кошка", "does": "jump"}, {"who": "кошка", "close": False}, {"name": "Закат", "place": "sea", "close": True},
    {"who": "семья", "people": [{"who": "man"}, {"who": "woman"}], "close": True}])
def test_sheet_without_a_head(sheet):
    assert scene.closer(sheet) == {key: said for key, said in sheet.items() if key != "close"}


def test_head_fills_the_lamp_and_looks_both_ways():
    program = _checked(scene.compose(scene.closer(PONY), BOOK, {"пони крупно": HEAD}))
    whole = [name for name, box in _boxes(program).items() if box[3] == stage.TALL + 1]
    assert whole == ["hero"] and "sprite hero_right" in program and "sprite hero " in program
    assert program.count("visible = ") == 2 and set(_frames(program, "hero")) == {lux.BLINK.partition("= ")[2]}
    lettered = _checked(scene.compose({**scene.closer(PONY), "text": "Привет"}, BOOK, {"пони крупно": HEAD}))
    assert _boxes(lettered)["hero"][3] == 10, "над надписью — поменьше"


def test_round_face_hangs_in_the_middle():
    """У кошачьей морды шеи нет: внизу и вверху — поровну черного."""
    wide = HEAD._replace(sizes=[lux.Drawing([(255, 90, 0)], ["A" * 14] * 9)])
    top, high = (_boxes(scene.compose(scene.closer(PONY), BOOK, {"пони крупно": wide}))["hero"][place] for place in (1, 3))
    assert 2 <= top <= 5 and top + high < stage.TALL


# ------------------------------------------------------------------ указания режиссёру


def _told(field: str) -> str:
    """Что в указаниях сказано о поле листа."""
    return re.search(rf"^{field}(?:, \w+)? — (.*?)(?=^\w+(?:, \w+)? — |^[А-Я]{{3}})", DIRECTOR, re.M | re.S)[1]


@pytest.mark.parametrize("field, known", [
    ("does", scene.DOES), ("gives", scene.GIVES), ("where", scene.WHERE), ("place", stage.PLACES),
    ("light", stage.LIGHTS), ("weather", stage.WEATHER), ("sky", stage.SKY), ("show", stage.SHOWS),
    ("paint", lux.PAINTS), ("speed", scene.SPEEDS),
])
def test_director_is_told_every_word_the_code_knows(field, known):
    words = set(re.findall(r"[a-z_]+", _told(field)))
    assert set(known) <= words, set(known) - words
    assert words - set(known) <= {"paints", "paint", "second", *stage.SENSORS}, words - set(known)


def test_every_figure_the_director_is_offered_is_there():
    offered = DIRECTOR[DIRECTOR.index("ФИГУРКИ\n"):DIRECTOR.index("ПРИМЕРЫ\n")].partition("\n")[2]
    names = [name.strip(" .\n") for line in re.split(r"(?m)^[А-ЯЁ][^:\n]*: ", offered) for name in line.replace(
        "\n", " ").split(",")]
    names = [name for name in names if name and not name.startswith("флаг России и")]
    assert len(names) > 300 and len(names) == len(set(names))
    for letter in {name[0].lower() for name in names}:  # по букве за раз: сличать все со всеми — двадцать секунд
        same = [name for name in names if name[0].lower() == letter]
        found = lux.figures_called(BOOK, [lux.words_of(name) for name in same])
        assert [name for number, name in enumerate(same) if number not in found] == []


def test_examples_can_be_played():
    told = DIRECTOR[DIRECTOR.index("ПРИМЕРЫ\n"):].splitlines()
    examples = [json.loads(line) for line in told if line.startswith("{")]
    assert len(examples) >= 7
    looks = {}
    for sheet in examples:
        lost = scene.strangers(sheet, BOOK)
        looks.update(lost)
        _checked(scene.compose(sheet, BOOK, dict.fromkeys(lost, IRON)))
    assert len(looks) >= 3 and all(re.fullmatch(r"[ -~]{20,160}", look) for look in looks.values()), looks
    acts = [sheet["act"] for sheet in examples if "act" in sheet]
    assert acts and all(set(act) == {"who", "does", "find"} for act in acts), acts
    assert all(re.fullmatch(r"[a-z -]{8,80}", act["find"]) for act in acts), "поиск — по-английски"


def test_model_draws_with_letters_when_there_is_no_artist():
    told = (KIT / "art.txt").read_text(encoding="utf-8")
    sheet = json.loads(told[told.index('{"name"'):])
    assert "art" in sheet and scene.strangers(sheet, BOOK) == {}
    _checked(scene.compose(sheet, BOOK))
    assert '"art"' not in DIRECTOR, "о своём рисунке — только когда он понадобился"
