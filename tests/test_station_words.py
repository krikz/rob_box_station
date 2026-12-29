"""Слова просьбы: одно имя в разных падежах — одно, а похожие слова — разные."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_words import akin, alike, same, stem, without_labels, words_of  # noqa: E402

SAME = (
    "лев льва, щенок щенка, щенок щенком, замок замком, волна волнах, гном гнома, гном гномом, альбом альбома, "
    "альбом альбомом, попугай попугая, попугай попугаем, супергерой супергероем, дракон драконами, белый белым, "
    "белый белому, медведь медведем, ёлка ёлками, дом домом, дом дома, сом сома, гром громом, шлем шлемом, "
    "дождь дождём, корабль кораблём, месяц месяцем, луна луной, луна луну, мышь мышью, зима зим, лошадь лошадью, "
    "дерево деревом, дерево деревьями, солнце солнцем, кот котом, кот котами, котик котики, огонь огнём, огонь огнем, "
    "день дня, лёд льдом, червяк червяком, крем кремом, собачка собачек, остров острова, остров острове, "
    "муравей муравья, белка белок, пёс пса, змей змея, змея змеи, цветок цветком, огонёк огонька, снег снегом, "
    "птица птицами, ракета ракетой, море морем, море моря, мяч мячом, девочка девочки, мальчик мальчиком, "
    "пальма пальмами, заяц зайца, заяц зайцем, боец бойцу")
OTHER = (
    "гора герой, череп черепаха, дева два, лес лось, кот кит, гром гора, дом дама, шлем шляпа, гном ген, "
    "мак мука, сом сам, море мороз, роза рожа, рама ром, крем кран, нос нас, мяч меч, сон сын, "
    "краб корабль, слон салон, лом лимон, хлеб хлам")


def _pairs(text: str) -> list:
    return [tuple(words_of(pair)) for pair in text.split(", ")]


@pytest.mark.parametrize("name, said", _pairs(SAME))
def test_one_word_in_any_case(name, said):
    assert same(name, said) and same(said, name)


@pytest.mark.parametrize("name, said", _pairs(OTHER))
def test_words_that_only_look_alike(name, said):
    assert not same(name, said) and not same(said, name)


def test_names_are_compared_word_by_word():
    assert alike(words_of("Белый медведь"), words_of("белого медведя"))
    assert not alike(words_of("белый медведь"), words_of("медведь"))
    assert not alike(words_of("белый медведь"), words_of("медведь белый"))


def test_words_and_their_stems():
    assert words_of("Ну-ка, Ёлочка: №5!") == ["ну", "ка", "елочка", "5"]
    assert [stem(word) for word in words_of("большую маленького мышь")] == ["болш", "маленк", "мыш"]


def test_a_label_of_the_core_is_not_speech():
    """29.12, «а осла?»: модель ответила меткой прошлого хода."""
    assert without_labels("[ответ действием: осёл не в списке — говорю сам]") == ""
    assert without_labels("Мяу! [ответ действием: сделано] Вот так.") == "Мяу! Вот так."
    assert without_labels("Мяу! Вот так.") == "Мяу! Вот так."


def test_kindred_words_share_a_beginning():
    assert akin("новогоднюю", "новогодняя") and akin("кот", "кот")
    assert not akin("кот", "кит") and not akin("нового", "новогодняя")
