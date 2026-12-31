"""Полка подкастов: что на ней лежит и подбирается ли по смыслу, без сети и модели."""
import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_media as media  # noqa: E402
import station_shelf as ss  # noqa: E402

REAL = ss.Shelf(ROOT / "assets" / "player")
#: Номер у Apple → слова о передаче, как они записаны.
WORDS = {int(line.split("|")[1]): line.split("|")[4] for line in (
    ROOT / "assets" / "player" / ss.SHELF).read_text(encoding="utf-8").splitlines() if not line.startswith("#")}
STYLES = set("уроки лекция беседа рассказ сказки новости юмор спектакль музыка звуки медитация".split())


def test_shelf_is_in_order():
    """Строка с ошибкой уронила бы полку целиком, а имя с латиницей колонка прочла бы по буквам."""
    rows = REAL.rows
    assert len(rows) > 1000 and len({row.apple for row in rows}) == len(rows)
    for row in rows:
        assert row.link.startswith("http") and row.who in ("дети", "все", "взрослые") and row.style in STYLES, row
        assert 3 <= row.stars <= 5 and 2 < len(row.name) <= 60 and 10 < len(row.about) <= 95 and row.tag, row
        assert not re.search(r"[|\n«»]", row.name) and re.search("[а-яё0-9]", row.name.lower()), row
    assert (ROOT / "assets" / "player" / ss.SHELF).stat().st_size < 600_000  # на флешке колонки тесно


@pytest.mark.parametrize("asked, about", [
    ("китайский язык", "китайск"), ("изучение китайского языка", "китайск"), ("разговорный английский", "английск"),
    ("космос", "космо|вселенн|звезд|астроном"), ("древний рим", "рим"), ("рыбалка", "рыб"), ("джаз", "джаз"),
    ("воспитание детей", "дет|родител|воспит"), ("история россии", "росси|русск"), ("чтобы посмеяться", "юмор"),
    ("искусственный интеллект", "интеллект|ии|нейросет"), ("про собак", "собак|псин|пёс|животн"),
])
def test_subject_is_found_by_its_meaning(asked, about):
    """Из журнала колонки и такое, о чём спросят ещё: первые три — о том, что просили."""
    found = REAL.pick(asked)[:3]
    assert len(found) >= 2
    for row in found:
        assert re.search(about, f"{row.name} {row.about} {WORDS[row.apple]} {row.style}".lower()), row


def test_lessons_come_first_when_a_language_is_to_be_learnt():
    assert {row.style for row in REAL.pick("изучение китайского языка")[:3]} == {"уроки"}
    assert "уроки" not in {row.style for row in REAL.pick("про китай")[:2]}


@pytest.mark.parametrize("asked", [
    "для детей", "сказку для ребёнка", "про космос для детей", "что-нибудь дочке", "сказки"])
def test_children_get_what_is_made_for_them(asked):
    found = REAL.pick(asked)[:6]
    assert len(found) >= 3 and {row.who for row in found} == {ss.CHILDREN}


@pytest.mark.parametrize("asked", ["космос", "", "история", "что-нибудь в дорогу", "воспитание детей"])
def test_children_shows_do_not_push_into_others(asked):
    assert ss.CHILDREN not in {row.who for row in REAL.pick(asked)[:6]}


@pytest.mark.parametrize("asked", ["квантовая хромодинамика решёток", "ыыы", "кухонный разговор с соседом Петровичем"])
def test_unknown_subject_is_left_to_the_search(asked):
    assert REAL.pick(asked) == []


def test_advice_without_a_subject_is_varied_and_does_not_repeat():
    random.seed(1)
    first = REAL.pick("посоветуй что-нибудь интересное")[:3]
    again = REAL.pick("", {row.apple for row in first})[:20]
    assert {row.stars for row in first} == {5} and len({row.tag for row in first}) == 3
    assert not {row.apple for row in first} & {row.apple for row in again}


def test_show_called_by_its_name(tmp_path):
    (tmp_path / ss.SHELF).write_text(
        "# полка\nПросто космос|36|https://a/36|о космосе|космос,звёзды|все|лекция|4\n"
        "Дом и сад|37|https://a/37|о саде|сад,дача|все|беседа|4\nДом и сад|38|https://a/38|о саде|сад|все|беседа|3\n",
        encoding="utf-8")
    shelf = ss.Shelf(tmp_path)
    assert shelf.shows("просто космос", False) == [media.Show(media.PODCAST, "Просто космос", "https://a/36", "", 36)]
    assert shelf.shows("космос", False) == [] and len(shelf.shows("космос", True)) == 1
    assert [row.apple for row in shelf.pick("сад")] == [37]  # одна и та же, выложенная дважды, — один раз


def test_old_installation_has_no_shelf(tmp_path):
    assert ss.Shelf(tmp_path).pick("космос") == []
