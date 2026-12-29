"""Картинки лампы: свет не ярче предела, надпись, цвет словами, комплект картинок и набор фигурок."""

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_lux as lux  # noqa: E402

KIT = ROOT / "assets" / "lamp"
BOOK = KIT / "figures.txt"
NUMBERS = lux.load_pictures(KIT / "numbers")
READY = [*lux.load_pictures(KIT), *NUMBERS]
FIGURES = list(lux.figures(BOOK))


# ------------------------------------------------------------------ сколько света


def test_load_counts_leds_not_pixels():
    assert lux.load(b"") == 0
    assert lux.load(bytes(1536)) == 0
    assert lux.load(b"\xff\0\0" * 512) == pytest.approx(1)
    assert lux.load(b"\xff" * 1536) == pytest.approx(3)


def _lit(program: str) -> tuple:
    return tuple(int(part) for part in re.search(r"color rgb\((\d+), (\d+), (\d+)\)", program).groups())


def _screen(*lit) -> bytes:
    """Кадр, на котором горят эти столбцы."""
    return bytes([90 if x in lit else 0 for _y in range(16) for x in range(32) for _rgb in range(3)])


@pytest.mark.parametrize("frames, alone", [
    ([_screen(*range(8, 24))], True), ([_screen(*range(7, 24))], False), ([_screen(0, 31)], True),
    ([_screen(*range(28, 32), *range(8))], True), ([_screen(*range(0, 8), *range(16, 24))], False),
    ([_screen(2, 3), _screen(19)], False),  # едет вокруг лампы — его увидят отовсюду
    ([_screen()], False),
])
def test_picture_is_on_one_side_only(frames, alone):
    assert lux.one_sided(frames) is alone


def test_picture_is_put_on_the_other_side_too():
    ring = """effect "Кольцо"
sprite dot {
  bitmap \"\"\"
  #
  \"\"\"
}
layer glow {
  use dot
  scale = 32
  color rgb(0, 40 * nx, 90)
  alpha = max(0, 1 - dist(x, y, 16, 8) / 8)
}
for k = 0; k < 6; k = k + 2 {
layer spark {
  use dot
  x = 16 + 5 * cos(k + t)
  y = 8
}
}"""
    both = lux.on_both_sides(ring)
    assert both.startswith(ring) and both.count("effect") == both.count("sprite dot") == 1
    assert "layer glow_too {\n  use dot\n  x = 16\n" in both and "x = (16 + 5 * cos(k + t)) + 16" in both
    assert "dist(((x + 16) % 32), y, 16, 8)" in both and "40 * ((x + 16) % 32 / 32)" in both
    assert both.count("for k = 0; k < 6; k = k + 2 {") == 2 and both.count("layer spark") == 2


@pytest.mark.parametrize("times, fits", [("k < 32; k = k + 1", True), ("k <= 32; k = k + 1", False),
                                         ("k < 64; k = k + 2", True), ("k > 0; k = k - 1", False)])
def test_other_side_needs_layers_too(times, fits):
    source = f'effect "x"\nfor k = 0; {times} {{\nlayer a {{\n  use dot\n}}\n}}'
    assert bool(lux.on_both_sides(source)) is fits


@pytest.mark.parametrize("rgb", [(255, 0, 0), (255, 255, 255), (255, 150, 60), (200, 220, 255), (0, 0, 40), (0, 0, 0)])
def test_whole_screen_of_one_colour_stays_under_the_limit(rgb):
    lit = _lit(lux.fill(rgb))
    assert lux.load(bytes(lit) * 512) <= lux.LOAD_MAX + 0.01
    assert all(abs(lit[place] * max(rgb) - rgb[place] * max(lit)) <= max(rgb) for place in range(3))  # цвет тот же
    if sum(rgb) <= lux.LOAD_MAX * 255:
        assert lit == rgb  # тусклее без нужды не делаем


def test_dimmed_picture_can_be_dimmed_again():
    once = lux.limited(lux.fill((255, 255, 255)), 0.5)
    twice = lux.limited(once, 0.25)
    assert re.findall(r"layer (igor_limit\d)", twice) == ["igor_limit0", "igor_limit1"]
    assert "rgb(128, 128, 128)" in once and "rgb(64, 64, 64)" in twice
    assert twice.count("blend = multiply") == 2


# ------------------------------------------------------------------ надпись


@pytest.mark.parametrize("text, shown, big", [
    ("ура", "УРА", 2), ("Дом!", "ДОМ!", 2), ("Привет", "ПРИВЕТ", 1), ("Алёна", "АЛЕНА", 1), ("12:30 — 5", "", 0),
])
def test_short_text_turns_around_the_lamp_whole(text, shown, big):
    program = lux.ticker(text)
    if big:
        assert f'text words "{shown}"' in program and f"scale = {big}\n" in program
        assert program.count("layer ") == 1
    else:
        assert program.count("layer ") == 7  # девять знаков вокруг лампы не помещаются: бегут по одному


def test_long_text_runs_letter_by_letter():
    program = lux.ticker("С новым годом, дорогая Алёна! 🎄 " * 4)
    signs = dict(re.findall(r'text (sign\d+) "(.)"', program))
    layers = re.findall(r"use (sign\d+)\n.*\n  x = 32 \+ (\d+) - fmod", program)
    shown = {int(place) // 4: signs[name] for name, place in layers}
    line = "".join(shown.get(place, " ") for place in range(max(shown) + 1))
    assert line == "С НОВЫМ ГОДОМ, ДОРОГАЯ АЛЕНА! С НОВЫМ ГОДОМ, ДОР"
    assert len(line) == lux.TEXT_MAX and program.count("layer ") <= 64


@pytest.mark.parametrize("text", ["", "   ", "🎄🎄", "你好", "«»"])
def test_nothing_to_write(text):
    assert lux.ticker(text) == ""


def test_quote_marks_do_not_break_the_program():
    assert 'text words "ПРИВЕТ"' in lux.ticker('"привет"')


# ------------------------------------------------------------------ картинка с телефона


def _shot(*rows: str, wide: int = 16) -> bytes:
    """Кадр 16 рядов: ``r`` — красная точка, ``n`` — почти чёрная, остальные белые."""
    paints = {"r": (200, 0, 0), "n": (20, 24, 9)}
    return bytes(part for row in rows for dot in row.ljust(wide) for part in paints.get(dot, (255, 255, 255)))


def test_photo_stands_on_both_sides_of_the_lamp():
    program = lux.photo('Кот "Пират"', 16, [_shot("rn", *[""] * 15)])
    assert program.startswith('effect "Кот  Пират"') and "enabled = 0" in program
    assert re.search(r'bitmap """\n  A\.B{14}\n(  B{16}\n){15}  """', program), "тёмное на лампе не горит"
    assert "A = rgb(165, 0, 0)" in program and "B = rgb(255, 255, 255)" in program, "у диодов нет гаммы"
    assert re.findall(r"  x = (\d+)", program) == ["0", "16"] and "frame =" not in program


@pytest.mark.parametrize("seconds, pace", [(1, "3"), (0, "1"), (0.05, "15"), (60, "1")])
def test_moving_photo_goes_round_the_lamp(seconds, pace):
    program = lux.photo("", 32, [_shot(*["r"] * 16, wide=32)] * 3, seconds)
    assert program.startswith('effect "Картинка"') and program.count("frame shot") == 3
    assert re.findall(r"  x = (\d+)", program) == ["0"] and f"frame = floor(fmod(t * {pace}, 3))" in program


@pytest.mark.parametrize("wide, shots", [
    (16, []), (16, [b""]), (20, [bytes(960)]), (32, [bytes(768)]), (16, [bytes(768)] * 25),
    (16, [bytes(part for dot in range(256) for part in (dot, 255, 0))])])
def test_photo_of_another_kind_is_refused(wide, shots):
    with pytest.raises(ValueError):
        lux.photo("x", wide, shots)


# ------------------------------------------------------------------ цвет словами


@pytest.mark.parametrize("said, name, rgb", [
    ("красный", "красным", (255, 0, 0)), ("Красной", "красным", (255, 0, 0)), ("синюю", "синим", (0, 0, 255)),
    ("жёлтый", "жёлтым", (255, 200, 0)), ("желтым", "жёлтым", (255, 200, 0)), ("белый", "белым", (255, 255, 255)),
    ("тёплый белый", "тёплым белым", (255, 150, 60)), ("холодным белым", "холодным белым", (200, 220, 255)),
    ("тёплый", "тёплым белым", (255, 150, 60)), ("потеплее", "тёплым белым", (255, 150, 60)),
    ("холодный", "холодным белым", (200, 220, 255)),
    ("тёмно-синий", "тёмно-синим", (0, 0, 89)), ("светло-зелёный", "светло-зелёным", (115, 255, 115)),
    ("ярко красный", "ярко-красным", (255, 0, 0)), ("ff8000", "этим цветом", (255, 128, 0)),
    ("#00FF7f", "этим цветом", (0, 255, 127)),
])
def test_colour_by_words(said, name, rgb):
    assert lux.colour(said) == (rgb, name)


@pytest.mark.parametrize("said", [
    "", "голубь", "синий кит", "красный и белый", "тёплый красный", "белый тёплый", "тепло", "теплица", "тёмно",
    "золото", "зелень", "сини", "ff80",
])
def test_not_a_colour(said):
    assert lux.colour(said) is None


# ------------------------------------------------------------------ картинки из комплекта


def test_every_ready_picture_is_signed():
    assert len(READY) >= 18
    for picture in READY:
        first = picture.source.partition("\n")[0]
        assert re.fullmatch(r"// [А-ЯЁ][^|]* \| [^|]+", first), first
        assert picture.names and all(picture.names), picture.name
        assert 'effect "' in picture.source


def test_numbers_are_drawn_frame_by_frame():
    """Ряды у каждого кадра одной ширины: сбитый ряд лампа приняла бы и показала криво."""
    assert {picture.name for picture in NUMBERS} == {"Лунная походка", "Танец с гробом", "Шесть-семь"}
    for picture in NUMBERS:
        for bitmap in re.findall(r'bitmap """\n(.*?)\n\s*"""', picture.source, re.S):
            assert len({len(row.strip()) for row in bitmap.splitlines()}) == 1, picture.name


def test_one_name_means_one_picture():
    owners = {}
    for picture in READY:
        for name in {name.lower() for name in (picture.name, *picture.names)}:
            assert name not in owners, f"«{name}» — и {owners[name]}, и {picture.name}"
            owners[name] = picture.name


@pytest.mark.parametrize("words, name", [
    ("жираф ест листья", "Жираф ест листья"), ("  два   слова ", "Два слова"), ("а | б", "А б"), ("", ""),
    ("ю" * 200, "Ю" + "ю" * (lux.NAME_MAX - 1)),
])
def test_picture_title(words, name):
    assert lux.titled(words) == name


def test_kept_picture_reads_back_and_replaces_its_namesake(tmp_path):
    folder = tmp_path / "saved"
    lux.keep_picture(folder, "Жираф", "жирафа, который ест | листья", 'effect "Жираф"\nlayer a {\n}')
    lux.keep_picture(folder, "Кит", "кита", 'effect "Кит"')
    lux.keep_picture(folder, "жираф", "жирафа", 'effect "Жираф второй"')
    kept = {picture.name: picture for picture in lux.load_pictures(folder)}
    assert sorted(kept) == ["Кит", "жираф"]
    assert kept["жираф"].names == ("жирафа",)
    assert 'effect "Жираф второй"' in kept["жираф"].source
    assert not list(folder.glob("*.new"))


# ------------------------------------------------------------------ набор фигурок


def test_every_figure_can_be_drawn():
    assert len(FIGURES) > 1400 and len({figure.slug for figure in FIGURES}) == len(FIGURES)
    for figure in FIGURES:
        assert re.fullmatch(r"[a-z0-9_]+", figure.slug), figure.slug
        assert figure.names and all(name.strip() for name in figure.names), figure.slug
        assert 1 <= len(figure.sizes) <= 4, figure.slug
        areas = [len(drawing.rows) * len(drawing.rows[0]) for drawing in figure.sizes]
        assert areas == sorted(areas) and len(figure.big.rows) <= 14, figure.slug
        for drawing in figure.sizes:
            paints = {chr(65 + place) for place in range(len(drawing.colours))}
            assert len({len(row) for row in [*drawing.rows, *drawing.step]}) == 1, figure.slug
            assert len(drawing.rows[0]) <= 16 and len(drawing.step) in (0, len(drawing.rows)), figure.slug
            assert set("".join([*drawing.rows, *drawing.step])) <= paints | set(".ox"), figure.slug
            assert 0 < len(paints) <= 26, figure.slug


def test_painter_is_told_the_truth_about_figures():
    told = re.findall(r"fig_(\w+) (\d+×\d+)", (KIT / "painter.txt").read_text(encoding="utf-8"))
    sizes = {figure.slug: lux.boxed(figure.small) for figure in FIGURES}
    assert len(told) >= 20
    for name, size in told:
        assert size == sizes[name], name


@pytest.mark.parametrize("what, slug", [
    ("льва", "lion"), ("большую ракету", "rocket"), ("дракона", "dragon"), ("ёлку", "evergreen_tree"),
    ("елку", "evergreen_tree"), ("большой палец вверх", "thumbs_up"), ("палец вверх", "thumbs_up"),
    ("белого медведя", "polar_bear"), ("картинку с жирафом", "giraffe"), ("мне один трактор", "tractor"),
    ("лыжника", "skier"), ("скорую помощь", "ambulance"), ("бегемота", "hippopotamus"), ("мотоцикл", "motorcycle"),
])
def test_figure_by_name_in_any_form(what, slug):
    assert lux.figure_called(BOOK, what).slug == slug


@pytest.mark.parametrize("what", ["", "квадратуру круга", "мне", "жирафа, который ест листья", "так, чтобы он прыгал"])
def test_no_such_figure(what):
    assert lux.figure_called(BOOK, what) is None


@pytest.mark.parametrize("scene, slugs", [
    ("дракон над белым медведем", ["dragon", "polar_bear"]),
    ("голубой кит и зелёная черепаха", ["whale", "turtle"]),
    ("две красивые ракеты и луна", ["rocket", "full_moon"]),
    ("что-нибудь уютное", []),
    ("так чтобы он прыгал с трамплина", []),  # «так» — не «тако»
])
def test_everyone_named_in_the_scene(scene, slugs):
    assert [figure.slug for figure in lux.figures_in(BOOK, scene)] == slugs


def test_program_gets_only_the_figures_it_uses():
    source = 'effect "Двое"\n' + "".join(f"layer {name} {{\n  use fig_{who}\n}}\n" for name, who in (
        ("a", "dragon"), ("b", "dragon"), ("c", "lion")))
    ready = lux.equipped(source, BOOK)
    assert [line for line in source.splitlines() if line not in ready.splitlines()] == []
    assert sorted(re.findall(r"^sprite (\w+)", ready, re.M)) == ["fig_dragon", "fig_lion"]
    assert lux.equipped(ready, BOOK) == ready  # второй раз не кладём
    assert lux.equipped('effect "Пусто"', BOOK) == 'effect "Пусто"'


def test_unknown_figure_is_left_to_the_lamp_to_reject():
    source = 'effect "Кто"\nlayer a {\n  use fig_no_such_beast\n}'
    assert lux.equipped(source, BOOK) == source


def _sprite(program: str, name: str) -> tuple:
    """Палитра и кадры спрайта из программы: ``({буква: цвет}, [[ряд, …], …])``."""
    palette = dict(re.findall(r"^  (\w) = rgb\((.*?)\)", re.search(
        rf"^palette {name} \{{\n(.*?)^\}}", program, re.M | re.S)[1], re.M))
    body = re.search(rf"^sprite {name} palette {name} \{{\n(.*?)^\}}", program, re.M | re.S)[1]
    return palette, [frame.split() for frame in re.findall(r'bitmap """\n(.*?)"""', body, re.S)]


def _use(name: str) -> str:
    return lux.equipped(f'effect "А"\nlayer a {{\n  use {name}\n}}', BOOK)


def test_figure_has_a_black_rim_everywhere_but_below():
    _, frames = _sprite(_use("fig_dog"), "fig_dog")
    rows, inner = frames[0], lux.figure_by_slug(BOOK, "dog").small.rows
    assert len(rows) == len(inner) + 1 and {len(row) for row in rows} == {len(inner[0]) + 2}
    for top, row in enumerate(inner):
        for left, dot in enumerate(row):
            if dot != ".":
                assert rows[top + 1][left + 1] == dot
                near = "".join(line[left:left + 3] for line in rows[top:top + 3])
                assert "." not in near, (top, left)


def test_the_living_blink_by_themselves():
    program = _use("big_cat")
    palette, (looks, shut, step) = _sprite(program, "big_cat")
    assert palette["o"] == palette["x"] == "0, 0, 0"
    assert any("o" in row for row in looks) and not any("o" in row for row in shut)
    assert looks[:9] == step[:9] and looks != step  # шагает одними лапами
    assert f"use big_cat\n  {lux.BLINK}\n" in program
    own = lux.equipped('effect "А"\nlayer a {\n  use big_cat\n  frame = 1\n}', BOOK)
    assert own.count("frame = ") == 1  # модель решила сама
    assert "frame" not in _use("big_birthday_cake")  # а торту моргать нечем


def _eyed(*rows: str, body: tuple = (110, 60, 20)) -> list:
    """Рисунок модели, как его увидят: A — тело, B — белое."""
    return lux.bright_eyed(lux.Drawing([body, (240, 240, 255)], list(rows))).rows


def test_eyes_are_lit_on_the_dark():
    """28.12 дети про глаза на тёмном герое: «выколотые». Погасший огонёк — дырка, а не глаз."""
    assert _eyed("AAAAA", "AoAoA", "AAAAA") == ["AAAAA", "AwAwA", "AAAAA"]  # из одной точки — светится
    assert _eyed("AAAAA", "AooAA", "AooAA") == ["AAAAA", "AwwAA", "AowAA"]  # крупный — белок, а зрачок смотрит влево
    assert _eyed("AAAA", "AooA", "AAAA") == ["AAAA", "AowA", "AAAA"]


def test_eyes_that_are_seen_anyway_stay():
    assert _eyed("AAAAA", "AoAoA", "AAAAA", body=(255, 200, 0)) == ["AAAAA", "AoAoA", "AAAAA"]  # на светлом видно
    assert _eyed("ABBBA", "ABoBA", "ABBBA") == ["ABBBA", "ABoBA", "ABBBA"]  # белок уже нарисован
    assert _eyed("AAAAAA", "oooooo", "AAAAAA") == ["AAAAAA", "oooooo", "AAAAAA"]  # это очки или маска


def test_the_whole_eye_is_closed():
    """Веко закрывает и белок, а живой — и тот, у кого в глазах одни белки."""
    drawing = lux.bright_eyed(lux.Drawing([(110, 60, 20)], ["AAAAA", "AooAo", "AooAA"]))
    assert drawing.rows == ["AAAAA", "AwwAw", "AowAA"] and drawing.alive
    program = lux.declared("hero", drawing)
    paints, frames = _sprite(program, "hero")
    assert "w = rgb(225, 225, 235)" in program and set("".join(frames[1])) <= {"A", "x", "."}
    assert lux.Drawing([(110, 60, 20)], ["AwA"]).alive and not lux.Drawing([(110, 60, 20)], ["AxA"]).alive


def test_figure_turns_and_changes_colour():
    _, left = _sprite(_use("fig_tractor"), "fig_tractor")
    palette, right = _sprite(_use("fig_tractor_blue_right"), "fig_tractor_blue_right")
    assert right[0] == [row[::-1] for row in left[0]]
    dots = "".join(right[0])
    main = max((letter for letter in palette if letter.isupper()), key=dots.count)
    red, green, blue = map(int, palette[main].split(", "))
    assert blue > 2 * max(red, green)
    # Имя может само кончаться на right: это не поворот
    assert "sprite fig_backhand_index_pointing_right " in _use("fig_backhand_index_pointing_right")


def test_every_colour_a_figure_can_be_asked_for():
    for paint, rgb in lux.PAINTS.items():
        palette, _ = _sprite(_use(f"fig_cat_{paint}"), f"fig_cat_{paint}")
        assert ", ".join(map(str, rgb)) in palette.values(), paint


@pytest.mark.parametrize("width, height, rows", [(16, 15, 14), (14, 14, 9), (12, 10, 9), (9, 9, 7), (3, 3, 7)])
def test_the_largest_drawing_that_fits(width, height, rows):
    assert len(lux.fitting(lux.figure_by_slug(BOOK, "robot"), width, height).rows) == rows


@pytest.mark.parametrize("slug, frame", [("cat", 2), ("automobile", 1)])
def test_second_frame_is_a_step(slug, frame):
    """У живых между ними ещё закрытые глаза."""
    drawing = lux.figure_by_slug(BOOK, slug).small
    assert lux.stepping(drawing, 3) == f"frame = {frame} * step(0.5, fract(t * 3))"
    assert len(_sprite(lux.declared("hero", drawing), "hero")[1]) == frame + 1


@pytest.mark.parametrize("slug, copies", [("rocket", 2), ("dragon", 2), ("fish", 2), ("flag_ru", 2)])
def test_figure_walks_around_the_lamp(slug, copies):
    figure = lux.figure_by_slug(BOOK, slug)
    program = lux.figure_show(figure)
    assert f"use big_{slug}\n" in program and f"for k = 0; k < {copies}; k = k + 1" in program
    assert program.count(f"sprite big_{slug} ") == 1


def test_figure_stands_on_the_screen_whole():
    for figure in FIGURES:
        program = lux.figure_show(figure)
        top, sway = map(float, re.search(r"y = (-?[\d.]+) \+ sin\(t \* 1.6 \+ k \* 2\) \* ([\d.]+)", program).groups())
        assert top - sway >= 0 and top + sway + len(figure.big.rows) + 1 <= 16, figure.slug


# ------------------------------------------------------------------ разговор с моделью


def test_painter_is_shown_programs_and_not_our_labels():
    shown = lux.painter(KIT)
    assert shown.startswith("Ты — художник лампы")
    for name in ("tramplin.lux", "drakon.lux", "zakat.lux", "groza.lux", "kolobok.lux"):
        first, _, program = (KIT / name).read_text(encoding="utf-8").partition("\n")
        assert program.strip() in shown and first not in shown


@pytest.mark.parametrize("answer, code", [
    ('effect "А"\nclock {\n}', 'effect "А"\nclock {\n}'),
    ('Вот программа:\n```lux\neffect "А"\nclock {\n}\n```\nГотово!', 'effect "А"\nclock {\n}'),
    ('Конечно!\neffect "А"\nclock {\n}\n', 'effect "А"\nclock {\n}'),
    ("Не могу это нарисовать.", ""), ("", ""), ("```\nпусто\n```", ""),
])
def test_program_in_the_answer(answer, code):
    assert lux.code_of(answer) == code


@pytest.mark.parametrize("source, name", [
    ('effect "жираф ест листья"\n', "Жираф ест листья"), ('effect "Giraffe"\n', ""), ('effect ""\n', ""),
    ("clock {\n}", ""),
])
def test_title_the_model_gave(source, name):
    assert lux.title_in(source) == name


def test_lamp_faults_go_back_to_the_model():
    told = lux.complaint([{"line": 3, "column": 5, "message": "unknown function tan"}, {"message": "oops"}])
    assert "строка 3, столбец 5: unknown function tan" in told and "oops" in told
