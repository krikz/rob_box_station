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
READY = lux.load_pictures(KIT)
FIGURES = list(lux.figures(BOOK))


# ------------------------------------------------------------------ сколько света


def test_load_counts_leds_not_pixels():
    assert lux.load(b"") == 0
    assert lux.load(bytes(1536)) == 0
    assert lux.load(b"\xff\0\0" * 512) == pytest.approx(1)
    assert lux.load(b"\xff" * 1536) == pytest.approx(3)


def _lit(program: str) -> tuple:
    return tuple(int(part) for part in re.search(r"color rgb\((\d+), (\d+), (\d+)\)", program).groups())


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
        assert f'effect "' in picture.source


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
        paints = {chr(65 + place) for place in range(len(figure.colours))}
        assert re.fullmatch(r"[a-z0-9_]+", figure.slug), figure.slug
        assert figure.names and all(name.strip() for name in figure.names), figure.slug
        assert len({len(row) for row in figure.rows}) == 1, figure.slug
        assert len(figure.rows) <= 16 and len(figure.rows[0]) <= 16, figure.slug
        assert set("".join(figure.rows)) <= paints | {"."}, figure.slug
        assert 0 < len(paints) <= 26, figure.slug


def test_painter_is_told_the_truth_about_figures():
    told = re.findall(r"fig_(\w+) (\d+)×(\d+)", (KIT / "painter.txt").read_text(encoding="utf-8"))
    sizes = {figure.slug: (len(figure.rows[0]), len(figure.rows)) for figure in FIGURES}
    assert len(told) >= 20
    for name, width, height in told:
        assert (int(width), int(height)) == sizes[name], name


@pytest.mark.parametrize("what, slug", [
    ("льва", "lion"), ("большую ракету", "rocket"), ("дракона", "dragon"), ("ёлку", "evergreen_tree"),
    ("елку", "evergreen_tree"), ("большой палец вверх", "thumbs_up"), ("палец вверх", "thumbs_up"),
    ("белого медведя", "polar_bear"), ("картинку с жирафом", "giraffe"), ("мне один трактор", "tractor"),
])
def test_figure_by_name_in_any_form(what, slug):
    assert lux.figure_called(BOOK, what).slug == slug


@pytest.mark.parametrize("what", ["", "квадратуру круга", "мне", "жирафа, который ест листья"])
def test_no_such_figure(what):
    assert lux.figure_called(BOOK, what) is None


@pytest.mark.parametrize("scene, slugs", [
    ("дракон над белым медведем", ["dragon", "polar_bear"]),
    ("голубой кит и зелёная черепаха", ["whale", "turtle"]),
    ("две красивые ракеты и луна", ["rocket", "full_moon"]),
    ("что-нибудь уютное", []),
])
def test_everyone_named_in_the_scene(scene, slugs):
    assert [figure.slug for figure in lux.figures_in(BOOK, scene)] == slugs


def test_program_gets_only_the_figures_it_uses():
    source = 'effect "Двое"\n' + "".join(f"layer {name} {{\n  use fig_{who}\n}}\n" for name, who in (
        ("a", "dragon"), ("b", "dragon"), ("c", "lion")))
    ready = lux.equipped(source, BOOK)
    assert ready.startswith(source)
    assert sorted(re.findall(r"^sprite (\w+)", ready, re.M)) == ["fig_dragon", "fig_lion"]
    assert lux.equipped(ready, BOOK) == ready  # второй раз не кладём
    assert lux.equipped('effect "Пусто"', BOOK) == 'effect "Пусто"'


def test_unknown_figure_is_left_to_the_lamp_to_reject():
    source = 'effect "Кто"\nlayer a {\n  use fig_no_such_beast\n}'
    assert lux.equipped(source, BOOK) == source


@pytest.mark.parametrize("slug, scale, copies", [("rocket", 2, 2), ("dragon", 1, 2), ("fish", 2, 1)])
def test_figure_walks_around_the_lamp(slug, scale, copies):
    figure = next(figure for figure in FIGURES if figure.slug == slug)
    program = lux.figure_show(figure)
    assert f"use fig_{slug}\n  scale = {scale}\n" in program
    assert f"for k = 0; k < {copies}; k = k + 1" in program
    assert program.count(f"sprite fig_{slug} ") == 1


def test_figure_stands_in_the_middle_of_the_height():
    for figure in FIGURES:
        program = lux.figure_show(figure)
        scale = int(re.search(rf"use fig_{figure.slug}\n  scale = (\d)", program)[1])
        top = float(re.search(r"y = (-?[\d.]+) \+ sin\(t \* 1.6", program)[1])
        assert top >= 0 and top + scale * len(figure.rows) <= 16, figure.slug


# ------------------------------------------------------------------ разговор с моделью


def test_painter_is_shown_programs_and_not_our_labels():
    text = lux.painter(KIT)
    assert text.startswith("Ты — художник лампы")
    samples = [(KIT / name).read_text(encoding="utf-8") for name in ("kotik.lux", "more.lux", "les.lux")]
    for sample in samples:
        first, _, program = sample.partition("\n")
        assert program.strip() in text and first not in text


def test_order_names_the_figures_that_fit():
    lion = lux.figure_called(BOOK, "льва")
    assert lux.order_for("ночь", []) == "Нарисуй: ночь."
    assert lux.order_for("льва", [lion]) == (
        "Нарисуй: льва.\nГотовые фигурки к этой просьбе: лев — fig_lion, 7×10. Рисуй ими.")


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
    assert told.endswith("Исправь и верни программу целиком.")
