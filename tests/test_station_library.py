"""Библиотека мелодий колонки: имя на слух, запись, слоги, хор и поиск (#5027).

Настоящий файл собирает проект робота, а в репозитории его нет: ноты чужие. Тесты пишут себе маленький. Программу
пения проверяет ``test_program_takes_every_melody``: путь к ней — в ``CHIMERA_LIVE``.
"""

import itertools
import json
import os
import sqlite3
import sys
import types
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_library as sl  # noqa: E402
import station_song as ss  # noqa: E402
import station_tune as st  # noqa: E402
from singing_kit import ON_LINUX, kit  # noqa: E402

SONGS = ss.load_songs(ROOT)
#: Двенадцать четвертей: три такта на четыре или четыре на три.
SCALE = tuple((midi, 1) for midi in (60, 62, 64, 65, 67, 65, 64, 62, 60, 64, 62, 60))


def _tune(title: str, author: str = "", **own) -> dict:
    """Мелодия, какой её отдаёт сборщик."""
    return {"title": title, "author": author, "people": [author], "names": [], "mood": "рок", "voice": "male",
            "style": "b", "bpm": 120, "slot": 4, "pickup": 0, "phrases": (SCALE, SCALE), "chords": "AFHAFH", **own}


#: Маленькая библиотека, от самой известной пьесы. Номер пьесы — её место, счёт с единицы.
BOOK = (
    _tune("Вальс номер два", "Дмитрий Шостакович", names=["Вальс", "Second Waltz"], mood="классическая, вальс"),
    _tune("One", "Metallica", people=["Metallica", "Металлика"]),
    _tune("One", "U2"),
    _tune("Walls", "Kings of Leon"),
    _tune("Smells Like Teen Spirit", "Nirvana"),
    _tune("Star Wars", "John Williams", people=["John Williams", "Джон Уильямс"], names=["Звёздные войны"],
          mood="из кино"),
    _tune("Angels", "Robbie Williams", mood="поп"),
    _tune("Барыня", mood="народная"),
    _tune("Калинка", mood="народная"),
    *(_tune("Ноктюрн", who, mood="классическая") for who in ("Chopin", "Edvard Grieg", "John Field", "Erik Satie")),
    _tune("Engel", "Rammstein"),
    _tune("Havah Nagilah", mood="народная"),
    _tune("Симфония 40", "Моцарт", mood="классическая"),
)


def _put(base: Path, songs=BOOK) -> Path:
    """Положить библиотеку туда, где её ищет колонка."""
    path = base / "library" / "songs.db"
    path.parent.mkdir()
    sl.write_library(path, list(songs), "\n".join(map(sl.pack_song, songs)).encode("utf-8"))
    return path


@pytest.fixture(scope="module")
def library(tmp_path_factory) -> sl.Library:
    base = tmp_path_factory.mktemp("station")
    _put(base)
    return sl.open_library(base, pytest.fail)


def _song(**own) -> ss.Song:
    return sl.unpack_song(sl.pack_song(_tune("", **own)), "")


def _length(notes) -> float:
    return sum(beats for _midi, beats in notes)


# ------------------------------------------------------------------ имя на слух


@pytest.mark.parametrize("one, other", [
    ("Подмосковные вечера", "Podmoskovnye Vechera"),
    ("Чайковский", "Tchaikovsky"),
    ("Металлика", "Metallica"),
    ("Für Elise", "fur elise!"),
    ("The Final Countdown", "Final Countdown"),
    ("Тема из фильма «Шерлок Холмс»", "Шерлок Холмс"),
    ("Токката ре минор", "Toccata in D minor"),
])
def test_name_is_known_by_ear(one, other):
    assert sl.name_key(one) == sl.name_key(other) != ""


def test_name_of_fillers_is_still_a_name():
    """Пьеса «Песня» — это не пустое имя, а вот знаки препинания — пустое."""
    assert sl.name_key("Песня") and not sl.name_key("«…»")


# ------------------------------------------------------------------ запись мелодии


@pytest.mark.parametrize("phrases", [
    (SCALE, SCALE[:5]),
    (((60, 1 / 3), (62, 1 / 3), (64, 1 / 3), (0, 0.5), (65, 0.125)), ((0, 2), (67, 10.5))),  # триоль, паузы, долгая
    (((21, 1), (108, 1)),),  # от края до края рояля
])
def test_melody_is_read_as_it_was_written(phrases):
    tune = _tune("Тема", "Автор", voice="female", bpm=97.5, phrases=phrases)
    song = sl.unpack_song(sl.pack_song(tune), "джаз, грустная")
    assert (song.title, song.author, song.mood, song.voice, song.bpm) == (
        "Тема", "Автор", "джаз, грустная", "female", 97.5)
    assert [[(midi, pytest.approx(beats)) for midi, beats in phrase] for phrase in phrases] == list(
        map(list, song.phrases))


@pytest.mark.parametrize("bpm, times", [(120, 2), (60, 1)])
def test_short_tune_is_sung_twice(bpm, times):
    """Припев на семь секунд — не песня. Паузы внутри фразы повтору не мешают."""
    song = _song(bpm=bpm, phrases=(((60, 1), (0, 1), (62, 6)), ((64, 3), (0, 1), (65, 4))))
    order = song.order()
    assert _length(order["notes"]) == 16 * times
    assert sum(len(line.split()) for line in order["lines"]) == 4 * times


# ------------------------------------------------------------------ слоги


@pytest.mark.parametrize("phrase, style, words", [
    (SCALE[:5], "b", "да ба да ба дам"),
    (SCALE[:5], "c", "ла ла ла ла лам"),  # гудению идёт «ла»
    (((60, 2), (62, 1), (64, 1), (0, 1), (65, 1), (67, 1)), "b", "дам да дам да дам"),  # долгая и перед паузой звенят
    (((60, .25), (62, .25), (64, .25), (65, .25), (67, 2)), "b", "да ~ да ~ дам"),  # беглым — слог на две ноты
    (((60, 1), (62, .25), (64, 1)), "b", "да ба дам"),  # одна короткая — ещё не беглая цепочка
])
def test_syllable_for_every_note(phrase, style, words):
    assert sl._scat(phrase, 0.4, style) == words


# ------------------------------------------------------------------ хор

#: Чей голос ведёт и что под ним: битбокс, вальс, гудение.
KINDS = list(itertools.product(st.VOICES, "bwc"))
#: Аккорды буквами библиотеки и их звуки: до мажор, ля минор, фа мажор, соль мажор.
TRIADS = {"A": {0, 4, 7}, "j": {9, 0, 4}, "F": {5, 9, 0}, "H": {7, 11, 2}}
#: Секунды и септимы в полутонах: рядом с солистом они режут слух.
HARSH = {1, 2, 10, 11}


@pytest.mark.parametrize("voice, style", KINDS)
def test_choir_sings_the_chords(voice, style):
    """Хор берёт звуки аккорда, который звучит под этой нотой, молчит в затакте и кончает вместе с куплетом."""
    slot, chords = (3, "AjFHAjFH") if style == "w" else (4, "AjFHFA")
    phrases = (((67, 1), *SCALE), (*SCALE[:-1], (60, 0.5)))
    song = _song(voice=voice, style=style, slot=slot, chords=chords, pickup=1, phrases=phrases)
    solo = [note for phrase in phrases for note in phrase]
    second, *under = song.choir

    def chord(beat: float) -> set:
        return TRIADS[chords[max(int((beat - 1) // slot), 0)]]

    for part in (part for part in song.choir if part.notes):
        starts = itertools.accumulate((beats for _midi, beats in part.notes), initial=0)
        assert all(midi % 12 in chord(beat) for beat, (midi, _beats) in zip(starts, part.notes) if midi)
        assert _length(part.notes) == pytest.approx(_length(solo))
    assert not HARSH & {abs(mine - other) % 12 for (mine, _), (other, _) in zip(solo, second.notes)}
    assert [part.sings or part.beat[:1] for part in under] == {
        "b": ["дум", "B"], "w": ["дум", "па"], "c": ["у", "у"]}[style]
    assert all(part.after == 1 if part.beat else part.notes[0] == (0, 1) for part in under)


@pytest.mark.parametrize("voice, style", KINDS)
def test_every_voice_is_heard_in_any_key(voice, style):
    for up in range(12):
        phrase = tuple((midi + up, beats) for midi, beats in SCALE)
        chords = "".join(chr(ord("A") + (ord(sign) - ord("A") + up) % 12) for sign in "AFHAFH")
        song = _song(voice=voice, style=style, phrases=(phrase, phrase), chords=chords)
        for part in song.order(choir=True)["parts"]:
            low, high = st.REACH[part["body"]]
            assert all(low <= round(midi) + part["transpose"] <= high for midi, _ in part.get("notes", ()) if midi)


def test_bass_steps_to_the_fifth_when_the_chord_stays():
    """Аккорд держится два такта — бас не топчется на одной ноте."""
    _second, bass, _drums = _song(chords="AAFFHA").choir
    assert [midi % 12 for midi, _beats in bass.notes] == [0, 7, 5, 0, 7, 0]


@pytest.mark.skipif(not os.environ.get("CHIMERA_LIVE"), reason="нет CHIMERA_LIVE — собранной tools/chimera_live")
@pytest.mark.parametrize("voice, style", KINDS)
def test_program_takes_every_melody(voice, style):
    """Один и хором, без слов и со своими: беглые ноты, паузы внутри фразы, затакт. Хор кончает вместе с солистом."""
    phrases = (((67, 1), *SCALE), ((60, 1), (0, 1), *(((62, 0.25), (64, 0.25)) * 6), (0, 0.5), (65, 6.5)))
    song = _song(voice=voice, style=style, phrases=phrases, pickup=1, slot=3 if style == "w" else 4)

    def seconds(order: dict) -> float:
        render = ss.Render([os.environ["CHIMERA_LIVE"], "sing"], json.dumps(order, ensure_ascii=False))
        render.stop()
        return render.seconds

    alone, together = seconds(song.order()), seconds(song.order(choir=True))
    assert 2 * song.seconds() <= alone + 1 and alone == pytest.approx(together, abs=0.5)
    words = ["Кот наш ходит по дорожке, тихо стелется туман, и поёт он нам негромко", "Рыбка плавает в реке"]
    assert seconds(song.order(words)) == pytest.approx(seconds(song.order(words, choir=True)), abs=0.5)


# ------------------------------------------------------------------ поиск


@pytest.mark.parametrize("piece, by, number", [
    ("One", "Metallica", 2),
    ("One", "U2", 3),
    ("One", "", 2),  # без автора — самая известная
    ("One", "Elton John", 0),  # такое имя есть у многих, и у Элтона Джона — своё
    ("Звёздные войны", "", 6),
    ("Zvezdnye Voiny", "Джон Уильямс", 6),
    ("Star Wars", "Hans Zimmer", 6),  # имя приметное: это модель перепутала автора
    ("Teen Spirit", "Nirvana", 5),  # половина имени, но автор тот самый
    ("Teen Spirit", "", 0),
    ("Smells Like Spirit", "", 5),  # без автора — большая часть имени
    ("Вальс", "", 0),  # не название, а какой угодно вальс
    ("Вальс", "Шостакович", 1),  # на слух и «Walls» — «вальс»
    ("Вальс", "Штраус", 0),
    ("Барыня", "Осипов", 8),  # чья она, библиотека не знает
    ("Ноктюрн", "Grieg", 11),
    ("Ноктюрн", "Рахманинов", 0),
    ("Кабы не было зимы", "", 0),
    ("", "Nirvana", 0),
    ("Хава нагила", "", 15),  # в имени описка
    ("Hava Nagila", "Traditional", 15),
    ("Smells Like Teen Spirits", "народная", 5),  # народ — не автор
    ("Smells Like Teen Spirits", "Elton John", 0),  # описка, да ещё и автор другой
    ("Симфония 41", "", 0),  # число — не описка
    ("Энгель", "", 14),
    ("Энгели", "", 0),  # одному слову описка не прощается
])
def test_piece_is_found_by_its_name(library, piece, by, number):
    assert library.find((piece, ""), by) == number


def test_piece_is_found_by_either_of_its_names(library):
    """Модель называет пьесу дважды: как сказал человек и как она зовётся на самом деле."""
    assert library.find(("Песня про войны в космосе", "Star Wars"), "") == 6


@pytest.mark.parametrize("by, numbers", [
    ("Nirvana", [5]),
    ("John Williams", [6]),
    ("Робби Williams", [7]),  # имя записано иначе — хватит его первой буквы
    ("Williams", [6, 7]),
    ("Frederic Chopin", [10]),
    ("Рамштайн", [14]),
    ("Рахманинов", []),
])
def test_pieces_of_the_author(library, by, numbers):
    assert library.popular(list(library.moods), by) == numbers


#: По пьесе на каждого: похожие на слух, в падежах и однофамильцы.
AUTHORS = (("Johann Sebastian Bach", "Иоганн Себастьян Бах"), ("Baha Men",), ("ABBA", "АББА"),
           ("The Beatles", "Битлз", "Битлы"), ("Ludwig van Beethoven", "Бетховен"), ("Tchaikovsky", "Чайковский"),
           ("Big Tymers",), ("Air Supply",), ("Rammstein", "Рамштайн"))


@pytest.fixture(scope="module")
def authors(tmp_path_factory) -> sl.Library:
    base = tmp_path_factory.mktemp("authors")
    _put(base, [_tune(f"Пьеса {who[0]}", who[0], people=list(who)) for who in AUTHORS])
    return sl.open_library(base, pytest.fail)


@pytest.mark.parametrize("by, who", [
    ("Баха", ["Johann Sebastian Bach"]),  # падеж, а не группа Baha Men
    ("Baha Men", ["Baha Men"]),
    ("Иоганна Себастьяна Баха", ["Johann Sebastian Bach"]),
    ("Аббы", ["ABBA"]),
    ("Битлов", ["The Beatles"]),
    ("Чайковского", ["Tchaikovsky"]),
    ("Раммштайн", ["Rammstein"]),  # на слух пишут по-разному
    ("Ханс Циммер", []),  # похож на Big Tymers, но это другой человек
    ("Сплин", []),  # а это — на Air Supply
])
def test_author_is_known_in_any_case(authors, by, who):
    """Имя говорят живой речью: в падеже и как услышалось. Похожую чужую фамилию за него не принимаем."""
    assert [AUTHORS[number - 1][0] for number in authors.popular(list(authors.moods), by)] == who


def test_choice_is_among_the_most_known(tmp_path):
    _put(tmp_path, [_tune(f"Пьеса {number}", mood="джаз" if number % 2 else "рок") for number in range(200)])
    big = sl.open_library(tmp_path, pytest.fail)
    (jazz,) = (number for number, words in big.moods.items() if words == "джаз")
    assert big.popular([jazz]) == list(range(2, 82, 2)) and big.popular([]) == []


# ------------------------------------------------------------------ файл


def _sql(command: str):
    def spoil(path: Path) -> None:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(command)
    return spoil


@pytest.mark.parametrize("spoil", [
    lambda path: path.write_bytes(b""),
    lambda path: path.write_bytes(b"songs" * 1000),
    _sql("UPDATE meta SET value = value + 1 WHERE name = 'format'"),
    _sql("DELETE FROM meta WHERE name = 'dictionary'"),
    _sql("DROP TABLE songs"),
])
def test_broken_library_is_one_line_in_the_log(tmp_path, spoil):
    """Битый файл или файл другого вида: колонка поёт песенник, причина — в логе."""
    lines: list = []
    spoil(_put(tmp_path))
    assert sl.open_library(tmp_path, lines.append) is None
    assert len(lines) == 1 and lines[0].startswith("🎵 библиотека мелодий не читается: ")


def test_no_library_is_not_a_trouble(tmp_path):
    assert sl.open_library(tmp_path, pytest.fail) is None


@ON_LINUX
def test_singer_opens_the_library(tmp_path):
    lines: list = []
    kit(tmp_path)
    _put(tmp_path)
    singer = ss.open_singer(tmp_path, lines.append)
    assert singer.library.size == len(BOOK) and lines[-1].endswith(f"мелодий в библиотеке: {len(BOOK)}")


# ------------------------------------------------------------------ певец


@pytest.fixture
def singer(library) -> ss.Singer:
    return ss.Singer(Path("программы нет"), SONGS, library)


@pytest.mark.parametrize("piece, by, key", [
    ("Калинка", "", "kalinka"),  # в песеннике она со словами
    ("Smells Like Teen Spirit", "Nirvana", "5"),
    ("Кабы не было зимы", "", ""),
])
def test_songbook_goes_first(singer, piece, by, key):
    assert singer.find(piece, "", by) == key


@pytest.mark.parametrize("asked, keys", [
    ({"by": "Nirvana"}, {"5"}),
    ({"by": "Nirvana", "mood": "новогодняя"}, {"5"}),  # новогодних у них нет, споём какую есть
    ({"by": "Рахманинов"}, {""}),
    ({"mood": "из кино"}, {"6"}),
    ({"piece": "Рок"}, {"2", "3", "4", "5", "14"}),  # «спой рок» — не название
    ({"piece": "Ноктюрн", "by": "Рахманинов"}, {""}),
    ({"piece": "Nirvana"}, {"5"}),  # 29.12 «что-нибудь из Моцарта»: модель отдала автора названием
    ({"piece": "Нирвана", "by": "Nirvana"}, {"5"}),
    ({"piece": "Nirvana Live"}, {""}),  # а это уже не он
    ({"piece": "Nirvana", "by": "Рахманинов"}, {""}),  # и это: у Рахманинова такой пьесы нет
])
def test_any_song_of_a_kind(singer, asked, keys):
    assert {singer.choose(**asked) for _ in range(200)} == keys


def test_own_songs_and_the_library_fall_out_equally(singer):
    """Мелодий много больше, чем песен со словами: без этого песенник не выпал бы никогда."""
    folk = [singer.pick("народная") for _ in range(400)]
    assert 100 < sum(key in SONGS for key in folk) < 300 and {"8", "9"} < set(folk)


def test_offer_names_what_the_library_has(singer):
    """Кино в песеннике нет: предложить можно только то, что в библиотеке."""
    assert singer.missing("Титаник", "из кино") == "Нот «Титаник» у меня нет. Есть «Star Wars»."


def test_unknown_key_is_refused(singer):
    with pytest.raises(ValueError, match="такой мелодии нет"):
        singer.song("katyusha")


def test_tool_sings_from_the_library_and_repeats(singer, monkeypatch):
    held, orders = [], []
    monkeypatch.setattr(singer, "_start", lambda words, order: (
        orders.append(json.loads(order)) or types.SimpleNamespace(seconds=12.0)))
    stage = types.SimpleNamespace(performing=lambda: False, hold=lambda title, render: held.append(title))
    stand = types.SimpleNamespace(tools=types.SimpleNamespace(), rbx_live=stage)
    ss.install_tools(stand, singer, lambda line: None)
    ok, answer = stand.tools._t_sing({"piece": "Smells Like Teen Spirit", "by": "Nirvana", "choir": True})
    assert ok and answer["say"].endswith("«Smells Like Teen Spirit», хором.")
    assert held == ["«Smells Like Teen Spirit» хором"] and len(orders[0]["parts"]) == 4
    assert singer.asked("спой ещё раз") == ("5", (), "", True)


def test_model_knows_about_the_library(library):
    """Без файла модель о тысячах мелодий не говорит."""
    (_name, text, parameters, *_), *_ = ss.tool_table(SONGS, library)
    (_name, plain, own, *_), *_ = ss.tool_table(SONGS)
    assert f"{len(BOOK)} well-known pieces" in text and "well-known" not in plain
    kinds = parameters["properties"]["mood"]["enum"]
    assert {"рок", "из кино", "вальс"} <= set(kinds) and set(own["properties"]["mood"]["enum"]) < set(kinds)
