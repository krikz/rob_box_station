"""Пение CHIMERA на колонке: песенник, заказ программе, тулы модели, очередь динамика (#5027).

Программу пения тесты подменяют питоном. Настоящую проверяет ``test_program_takes_every_song``: путь к ней —
в ``CHIMERA_LIVE``, в CI её собирает задача ``chimera-live``.
"""

import array
import asyncio
import hashlib
import io
import itertools
import json
import os
import re
import sys
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_host as sh  # noqa: E402
import station_offline  # noqa: E402
import station_song as ss  # noqa: E402
import station_tune as st  # noqa: E402
from singing_kit import ON_LINUX, kit, put_program  # noqa: E402

SONGS = ss.load_songs(ROOT)

# ------------------------------------------------------------------ песенник


def test_notes_are_read():
    assert st.parse_notes("C4 F#5:.5 Bb3:1.5 r:2") == ((60, 1.0), (78, 0.5), (58, 1.5), (0, 2.0))
    for unreadable in ("H4", "C", "C4:", "c4", "r:x"):
        with pytest.raises(ValueError):
            st.parse_notes(unreadable)


@pytest.mark.parametrize("key", SONGS)
def test_songbook_is_singable(key):
    """Строка на фразу, длина в пределах, мелодия целиком в регистре своего голоса: вне его голос едва слышен."""
    song = SONGS[key]
    order = song.order()
    reach = [abs(midi + order["transpose"] - ss.VOICES[song.voice]) for midi, _beats in order["notes"] if midi]
    assert len(song.lines) == len(song.phrases)
    assert song.seconds() < ss.MAX_S
    assert max(reach) <= 9


def test_each_name_means_one_song():
    """Имя, под которым живут две песни, или имя из одних наполнителей («песня») увело бы просьбу к чужой."""
    owners: dict = {}
    for key, song in SONGS.items():
        for name in map(ss._bare, (song.title, *song.names)):
            assert name and owners.setdefault(name, key) == key


def test_order_takes_other_words_and_voice():
    """Свои слова и голос идут в заказ, а мелодия сдвигается к регистру этого голоса."""
    song = SONGS["yolochka"]
    usual, other = song.order(), song.order(["Ля-ля-ля"], "male")
    assert usual["body"] == song.voice and usual["lines"] == list(song.lines)
    assert other["body"] == "male" and other["lines"] == ["Ля-ля-ля"]
    assert usual["transpose"] - other["transpose"] == ss.VOICES[song.voice] - ss.VOICES["male"]


# ------------------------------------------------------------------ хор

#: Секунды и септимы в полутонах: рядом с солистом они режут слух.
HARSH = {1, 2, 10, 11}


def _length(notes) -> float:
    return sum(beats for _midi, beats in notes)


@pytest.mark.parametrize("key", SONGS)
def test_choir_fits_the_tune(key):
    """С теми же словами — нота на ноту мелодии, подпевка — длиной с куплет, битбокс укладывается в него целиком."""
    song = SONGS[key]
    verse = sum(map(_length, song.phrases))
    assert 3 <= len(song.choir) <= 4, "больше пяти голосов колонка вовремя не посчитает"
    for part in song.choir:
        if part.beat:
            assert verse % (len(part.beat.split()) / 4) == 0
        elif part.sings:
            assert _length(part.notes) == verse
        else:
            assert sum(1 for midi, _beats in part.notes if midi) in (0, sum(song.syllables()))


@pytest.mark.parametrize("key", SONGS)
def test_choir_is_heard_and_does_not_clash(key):
    """Каждый голос — в своём регистре, а второй голос не попадает с солистом ни в секунду, ни в септиму."""
    parts = SONGS[key].order(choir=True)["parts"]
    for part in parts:
        low, high = st.REACH[part["body"]]
        assert all(low <= round(midi) + part["transpose"] <= high for midi, _beats in part.get("notes", ()) if midi)
        if "lines" in part and not part.get("at"):
            pairs = zip(parts[0]["notes"], part["notes"])
            assert not HARSH & {round(abs(solo - second)) % 12 for (solo, _), (second, _) in pairs}


def test_choir_has_its_own_voices():
    """Голоса хора заданы вместе с его нотами: чужой голос солиста сдвинул бы песню из-под них."""
    song = SONGS["kalinka"]
    assert song.order(voice="child", choir=True) == song.order(choir=True)
    assert "parts" not in song.order()


@pytest.mark.parametrize("lines, beats", [
    ((), 16),
    (["Раз", "два", "три", "четыре", "пять"], 20),  # пятая строка — с начала мелодии
    (["Кот — и пёс"], 4),
    (["Раз", "два", "три", "…"], 12),  # знаки препинания — не строка
    (["Маленький кот, большой пёс, ещё два кота"], 8),  # тринадцать слогов в одну фразу не поместятся
])
def test_choir_sings_until_the_words_end(lines, beats):
    solo, second, hum, drums = SONGS["yolochka"].order(lines, choir=True)["parts"]
    assert solo["lines"] == second["lines"]
    assert " ".join(solo["lines"]) == " ".join(line for line in lines or SONGS["yolochka"].lines if line != "…")
    assert _length(hum["notes"]) == drums["at"] + drums["beats"] == beats
    assert len(hum["lyrics"].split()) == sum(1 for midi, _beats in hum["notes"] if midi)


def test_tune_with_rests_inside_its_phrases_starts_over_too():
    """Фразы программа считает по паузам: у второго куплета свои ноты, иначе оба легли бы на первый."""
    phrases = (((60, 1), (0, 1), (62, 1), (0, 1)), ((64, 1), (0, 2), (65, 1)))
    tune = ss.Song(title="", names=(), mood="", bpm=120, voice="male", phrases=phrases, lines=("ла ла",) * 2,
                   choir=(st.Part(voice="female", notes=((57, 1), (59, 1), (60, 1), (62, 1))),))
    solo, second = tune.order(["ла ла"] * 3, choir=True)["parts"]
    assert [midi for midi, _beats in solo["notes"] if midi] == [60, 62, 64, 65, 60, 62]
    assert [midi for midi, _beats in second["notes"] if midi] == [57, 59, 60, 62, 57, 59]
    assert _length(solo["notes"]) == 12


#: Рифф: фразы по две-четыре беглые ноты, в первой — пауза.
RIFF = ss.Song(title="Рифф", names=(), mood="", bpm=240, voice="male", lines=("да ба дам", "да ба да ба", "да ба"), phrases=(
    ((60, 1), (0, 1), (63, 1), (65, 1), (0, 1)), ((60, 1), (63, 1), (66, 1), (65, 1)), ((63, 1), (60, 1))))


@pytest.mark.parametrize("lines, sung", [
    (["Кот ~ наш", "пришёл домой", "сам"], ["Кот ~ наш", "пришёл домой", "сам"]),  # поместились строка в строку
    (["Кот наш ходит по реке"], ["Кот наш", "ходит по", "реке"]),
    (["Мы пойдём к реке", "и — в лес с собакой ~"], ["Мы пойдём", "к реке и", "— в лес", "с собакой"]),
    (["My cat is walking home"], ["My cat is", "walking home"]),
])
def test_own_words_find_room_in_any_tune(lines, sung):
    """Сочинённые слова длиннее фраз идут подряд: слово целиком в одной фразе, предлог — со своим словом, паузу внутри
    фразы допевает нота перед ней."""
    order = RIFF.order(lines)
    assert order["lines"] == sung
    phrases = "".join("x" if midi else " " for midi, _beats in order["notes"]).split()
    assert len(phrases) == len(sung)
    assert _length(order["notes"]) == sum(_length(RIFF.phrases[i % 3]) for i in range(len(sung)))


def test_accompaniment_waits_for_the_last_voice_of_the_canon():
    solo, *canon, bell = SONGS["brother_jacob"].order(choir=True)["parts"]
    assert all(voice["notes"] == solo["notes"] for voice in canon)
    assert _length(bell["notes"]) == _length(solo["notes"]) + max(voice["at"] for voice in canon)


def test_voices_repeat_notes_together_or_not_at_all():
    """Повтор ноты программа сливает, когда слогов мало. Повтор одного голоса — чуть другая нота: не сольётся."""
    rows = [[(60, 1), (60, 1), (64, 1), (64, 1), (64, 1), (0, 0)],
            [(57, 1), (57, 1), (57, 1), (60, 1), (60, 1), (0, 0)]]
    assert st._same_steps(rows) == [[(60, 1), (60, 1), (64, 1), (64.01, 1), (64.01, 1), (0, 0)],
                                    [(57, 1), (57, 1), (57.01, 1), (60, 1), (60, 1), (0, 0)]]


@pytest.mark.parametrize("text", ["", "{}", '{"a": {}}', '{"a": []}', "[1]"])
def test_broken_songbook_is_one_error(tmp_path, text):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "songs.json").write_text(text, encoding="utf-8")
    if text == "{}":
        assert ss.load_songs(tmp_path) == {}
        return
    with pytest.raises(ValueError, match="песенник не читается"):
        ss.load_songs(tmp_path)


@pytest.mark.parametrize("key", SONGS)
def test_long_words_end_with_a_whole_verse(key):
    """Сочинённое сверх минуты кончается целым куплетом; то, что помещается, не трогаем."""
    song, lines = SONGS[key], ("Ля",) * 100

    def seconds(count: int) -> float:
        voices = song.order(lines[:count], choir=True)["parts"]
        return max(part.get("at", 0) + _length(part["notes"]) for part in voices if "lines" in part) * 60 / song.bpm

    short, verse = song.fitting(lines), len(song.phrases)
    assert short and len(short) % verse == 0
    assert seconds(len(short)) <= ss.MAX_S < seconds(len(short) + verse) + 2
    assert song.fitting(short) == short and song.fitting(song.lines) == song.lines


@pytest.mark.parametrize("line, sung", [
    ("0", "ноль"), ("15", "пятнадцать"), ("20", "двадцать"), ("21", "двадцать один"), ("100", "сто"),
    ("1000", "тысяча"), ("1999", "тысяча девятьсот девяносто девять"), ("2026", "две тысячи двадцать шесть"),
    ("007", "семь"),
    ("12345", "один два три четыре пять"),  # длинный номер — по цифрам
    ("Коту 5 лет, а псу 12", "Коту пять лет, а псу двенадцать"),
    ("Ля-ля", "Ля-ля"),
])
def test_numbers_are_sung_as_words(line, sung):
    """На цифры программа отказывает, а второй попытки у модели нет."""
    assert ss._spelled(line) == sung


# ------------------------------------------------------------------ просьба словами


class _Song(ss.Render):
    """Заказ без программы."""

    def __init__(self, seconds: float = 12.0) -> None:
        self.seconds, self.report, self.stopped = seconds, "посчитала", False

    def stop(self) -> None:
        self.stopped = True


class _Singer(ss.Singer):
    """Певец без программы: копит, что ей ушло, на ``refusal`` — отказывает."""

    def __init__(self, refusal: str = "") -> None:
        super().__init__(Path("программы нет"), SONGS)
        self.refusal, self.started, self.render = refusal, [], _Song()

    def _start(self, words, order):
        if self.refusal:
            raise ValueError(self.refusal)
        self.started.append((words, order))
        return self.render


@pytest.mark.parametrize("text, order", [
    ("спой ёлочку", ("yolochka", (), "", False)),
    ("спой рабочий вальс", ("dog_waltz", (), "", False)),  # так облако расслышало собачий (29.12)
    ("Спой нам, пожалуйста, калинку!", ("kalinka", (), "", False)),
    ("а ну-ка спой колыбельную детским голосом", ("lullaby", (), "child", False)),
    ("спой химерой песенку про чижика", ("chizhik", (), "", False)),
    ("исполни Jingle Bells мужским голосом", ("jingle_bells", (), "male", False)),
    ("спой хором ёлочку", ("yolochka", (), "", True)),
    ("Спойте калинку хором!", ("kalinka", (), "", True)),
    ("спой про кота", None),  # слова придумает модель
    ("спой хором про кота", None),
    ("спой ёлочку и калинку", None),
    ("спой токкату баха", None),  # нот нет: об этом скажет тул, а чужую песню вместо неё не поём
    ("спой колыбельную моцарта", None),
    ("спой гимн российской федерации хором", None),
    ("спой что-нибудь грустное", None),
    ("включи ёлочку", None),
    ("ёлочку", None),
    ("повтори калинку", None),  # «повтори» — и о словах, не только о песне
])
def test_song_asked_by_name(text, order):
    assert _Singer().asked(text) == order


@pytest.mark.parametrize("text, mood, choir", [
    ("спой", "", False),
    ("спой хором", "", True),
    ("спой другую песню", "", False),
    ("спой что-нибудь", "", False),
    ("спой новогоднюю", "новогодняя", False),
    ("спой нам что-нибудь новогоднее", "новогодняя", False),
    ("спой какую-нибудь народную хором", "народная", True),
])
def test_song_asked_by_mood(text, mood, choir):
    """Песню не назвали — подходит любая с таким настроением, кроме поздравления: оно к случаю."""
    for _ in range(30):
        key, *rest = _Singer().asked(text)
        assert mood in SONGS[key].mood and key != "birthday" and rest == [(), "", choir]


@pytest.mark.parametrize("mood", ["", "новогодняя", "русская народная"])
def test_next_song_is_another_one(mood):
    """24.12: на «новогоднюю» всякий раз звучала «Ёлочка»."""
    singer, heard = _Singer(), []
    for _ in range(30):
        heard.append(singer.pick(mood))
        singer.sing(heard[-1])
    assert all(one != other for one, other in zip(heard, heard[1:])) and len(set(heard)) > 2


# ------------------------------------------------------------------ песня вместо будильника


@pytest.mark.parametrize("named, key", [
    ("калинкой", "kalinka"), ("ёлочкой", "yolochka"), ("коробейниками", "korobeiniki"), ("берёзой", "birch"),
    ("чижиком-пыжиком", "chizhik"), ("братцем Яковом", "brother_jacob"), ("одой к радости", "ode_to_joy"),
    ("Jingle Bells", "jingle_bells"), ("Катю", ""), ("на работу", ""), ("громко", "")])
def test_song_named_in_any_case(named, key):
    assert _Singer().meant(named) == key


def test_song_that_wakes():
    """Названная — она сама, хором и с тихого. Не назвали, или номера уже нет в новой библиотеке, — весёлая, и всякий
    раз другая."""
    singer = _Singer()
    title, render = singer.wake("kalinka", 0.2)
    assert title == "«Калинка» хором" and render._gain == 0.2
    assert json.loads(singer.started[-1][1]) == json.loads(json.dumps(SONGS["kalinka"].order(choir=True)))
    for key in ("*", "777"):
        heard = [singer.wake(key, 0.5) and singer.last[0] for _ in range(20)]
        assert all("весёлая" in SONGS[one].mood for one in heard) and len(set(heard)) > 1


def test_song_that_wakes_grows_louder():
    """Плавно и до полной громкости; кусок звука, порванный посреди отсчёта, её не ломает."""
    pipe = io.BytesIO(array.array("h", [10000] * ss.RATE * 20).tobytes())
    song = _Song()
    stdout = types.SimpleNamespace(read1=lambda size: pipe.read(4001), read=pipe.read)
    song._proc = types.SimpleNamespace(stdout=stdout)
    song._listener = types.SimpleNamespace(join=lambda seconds: None)
    song.rise(0.2)
    wave = array.array("h", b"".join(iter(song.read, b"")))
    assert len(wave) == ss.RATE * 20 and wave[0] == 2000
    assert abs(wave[int(ss.RATE * ss.RISE_S / 2)] - 6000) < 100
    assert set(wave[int(ss.RATE * (ss.RISE_S + 0.1)):]) == {10000}
    assert max(later - sooner for sooner, later in zip(wave, wave[1:])) < 60  # ступеньки не слышно


# ------------------------------------------------------------------ ещё раз


@pytest.mark.parametrize("text, order", [
    ("спой ещё раз", ("kalinka", ("Кот",), "male", False)),
    ("спой эту же хором", ("kalinka", ("Кот",), "male", True)),
    ("повтори песню детским голосом", ("kalinka", ("Кот",), "child", False)),
    ("спой её ещё раз", ("kalinka", ("Кот",), "male", False)),
    ("спой ещё раз ёлочку", ("yolochka", (), "", False)),
])
def test_once_more(text, order):
    singer = _Singer()
    assert singer.asked("спой ещё раз") is None  # повторять нечего
    singer.sing("kalinka", ["Кот"], "male")
    assert singer.asked(text) == order


@pytest.mark.parametrize("text, another", [
    ("ещё одну", True), ("давай другую", True), ("а ещё песню", True), ("ещё", True), ("следующую песню", True),
    ("ещё раз", False), ("на бис", False), ("повтори", False), ("ну давай ещё раз", False)])
def test_right_after_a_song_it_is_about_songs(text, another):
    """29.12: «спой новогоднюю песню» — спела; «ещё одну» — и рассказала анекдот."""
    singer = _Singer()
    assert singer.asked(text) is None  # ещё ничего не пела
    first = singer.asked("спой новогоднюю песню хором")
    singer.sing(*first)
    key, words, _voice, choir = singer.asked(text)
    assert (key != first[0]) == another and choir and words == () and "новогодняя" in SONGS[key].mood


@pytest.mark.parametrize("between", ["расскажи анекдот", "спой токкату баха", "который час"])
def test_after_other_talk_one_more_is_not_a_song(between):
    singer = _Singer()
    singer.sing("kalinka")
    assert singer.asked(between) is None and singer.asked("ещё одну") is None


def test_one_more_is_not_about_yesterday(monkeypatch):
    singer = _Singer()
    singer.sing("kalinka")
    monkeypatch.setattr(ss.time, "monotonic", lambda now=time.monotonic(): now + ss.NEAR_S + 60)
    assert singer.asked("ещё одну") is None


@pytest.mark.parametrize("piece, original, by, key", [
    ("Jingle Bells (Джингл белс)", "", "", "jingle_bells"),
    ("Калинка — русская народная песня", "", "", "kalinka"),
    ("Рождественский гимн", "Silent Night", "", "silent_night"),
    ("Колыбельная", "", "", "lullaby"),
    ("Колыбельная", "", "Иоганнес Брамс", "lullaby"),
    ("Колыбельная", "", "Моцарт", ""),
    ("Токката и фуга ре минор", "Toccata and Fugue in D minor", "Бах", ""),
    ("Гимн России", "", "Александров", ""),
    ("Кабы не было зимы", "", "", ""),
    ("Имперский марш", "The Imperial March", "Джон Уильямс", ""),
])
def test_only_the_named_song_is_found(piece, original, by, key):
    """24.12 вместо токкаты Баха звучали «Коробейники», вместо гимна — «Ода к радости»."""
    assert _Singer().find(piece, original, by) == key


@pytest.mark.parametrize("piece, by, mood", [
    ("Новогодняя песня", "", "новогодняя"),
    ("Русская народная", "народная", "народная"),
])
def test_kind_of_a_song_instead_of_its_title(piece, by, mood):
    """«Спой новогоднюю» модель кладёт и в название."""
    singer = _Singer()
    assert all(mood in SONGS[singer.choose(piece, by=by)].mood for _ in range(20))


# ------------------------------------------------------------------ заказ программе


def program(body: str) -> list:
    """Подмена программы пения: читает заказ, дальше — как велено в ``body``."""
    return [sys.executable, "-X", "utf8", "-c", "\n".join((
        "import sys, time",
        "order = sys.stdin.buffer.read().decode('utf-8')",
        "say = lambda text: print(text, file=sys.stderr, flush=True)",
        "sound = lambda data: (sys.stdout.buffer.write(data), sys.stdout.buffer.flush())",
        body))]


ENDLESS = "say('{\"seconds\": 30}')\nwhile True:\n    sound(bytes(3200))\n    time.sleep(0.01)"


def test_render_gives_the_whole_sound_and_the_report():
    render = ss.Render(program("say('{\"seconds\": 2.5}')\nsound(order.encode() * 50000)\nsay('посчитала')"), "ля")
    assert render.seconds == 2.5
    assert b"".join(iter(render.read, b"")) == "ля".encode() * 50000
    assert render.report == "посчитала"


def test_refusal_is_told_in_the_words_of_the_program():
    with pytest.raises(ValueError, match="числа нужно писать словами"):
        ss.Render(program("say('числа нужно писать словами')\nsys.exit(2)"), "7 гномов")
    # отказалась, не дочитав заказ: труба порвалась, но причина уже сказана
    hasty = [sys.executable, "-X", "utf8", "-c", "import sys; print('не возьмусь', file=sys.stderr); sys.exit(2)"]
    with pytest.raises(ValueError, match="не возьмусь"):
        ss.Render(hasty, "ля" * 1_000_000)


def test_silent_program_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(ss, "START_S", 0.2)
    began = time.monotonic()
    with pytest.raises(ValueError, match="молчит"):
        ss.Render(program("time.sleep(30)"), "")
    assert time.monotonic() - began < 5
    with pytest.raises(ValueError, match="молчит"):  # вышла, не сказав ни слова
        monkeypatch.setattr(ss, "START_S", 10)
        ss.Render(program("sys.exit(0)"), "")


def test_stopped_render_ends_the_sound():
    render = ss.Render(program(ENDLESS), "")
    assert render.read()
    render.stop()
    assert render._proc.poll() is not None
    assert len(b"".join(iter(render.read, b""))) < 2**20  # остаток трубы — и конец
    render.stop()  # второй раз — ничего


# ------------------------------------------------------------------ певец из комплекта

def test_manifest_names_the_program_of_the_kit():
    """Байты программы в комплекте — те, что в манифесте: иначе колонка петь не возьмётся."""
    entry = json.loads((ROOT / "assets" / "chimera.json").read_text(encoding="utf-8"))["program"]
    data = (ROOT / "assets" / "chimera" / entry["file"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry["sha256"]
    assert data[:4] == b"\x7fELF" and data[18:20] == b"\xb7\x00", "программа колонки — ELF для aarch64"


@ON_LINUX
def test_singer_orders_songs_and_speech(tmp_path):
    program_file, lines = kit(tmp_path), []

    def told(suffix):
        return Path(f"{program_file}{suffix}").read_text(encoding="utf-8")

    singer = ss.open_singer(tmp_path, lines.append)
    assert singer and f"песен в песеннике: {len(SONGS)}" in lines[-1]
    title, render = singer.sing("yolochka", ["Ля-ля"], "male")
    assert title == "«Ёлочка»" and b"".join(iter(render.read, b"")) == b"sound"
    assert told(".args").split() == ["sing"]
    assert json.loads(told(".order")) == json.loads(json.dumps(SONGS["yolochka"].order(["Ля-ля"], "male")))
    title, render = singer.sing("yolochka", choir=True)
    assert title == "«Ёлочка» хором" and render.read() == b"sound"
    assert json.loads(told(".order")) == json.loads(json.dumps(SONGS["yolochka"].order(choir=True)))
    title, render = singer.say("Доброе утро")
    assert "Доброе утро" in title and render.read() == b"sound"
    assert told(".args").split() == ["say", "male"] and told(".order") == "Доброе утро"


@ON_LINUX
def test_singer_refuses_what_it_cannot_sing(tmp_path):
    kit(tmp_path, seconds=75)
    singer = ss.open_singer(tmp_path, print)
    with pytest.raises(ValueError, match="выходит 75 с, а предел 60"):
        singer.sing("yolochka")
    with pytest.raises(ValueError, match="такой мелодии нет"):
        singer.sing("katyusha")
    assert singer.last is None and singer.sung == []  # не прозвучало — повторять нечего


def _lost(program_file: Path) -> None:
    program_file.unlink()


def _spoiled(program_file: Path) -> None:
    program_file.write_bytes(program_file.read_bytes() + b"#")


def _foreign(program_file: Path) -> None:
    """Программа цела, но на этом процессоре не запускается."""
    put_program(program_file, b"\x7fELF" + bytes(64))


def _crashing(program_file: Path) -> None:
    put_program(program_file, b"#!/bin/sh\nexit 1\n")


def _songless(program_file: Path) -> None:
    (program_file.parents[1] / "songs.json").write_text("{", encoding="utf-8")


@ON_LINUX
@pytest.mark.parametrize("spoil", [_lost, _spoiled, _foreign, _crashing, _songless])
def test_broken_kit_does_not_sing(tmp_path, spoil):
    """Нет программы, не тот хеш, не запускается, битый песенник — певца нет, причина в логе."""
    lines: list = []
    spoil(kit(tmp_path))
    assert ss.open_singer(tmp_path, lines.append) is None
    assert len(lines) == 1 and lines[0].startswith("🎵 пения нет: ")


@pytest.mark.skipif(not os.environ.get("CHIMERA_LIVE"), reason="нет CHIMERA_LIVE — собранной tools/chimera_live")
@pytest.mark.parametrize("key", SONGS)
def test_program_takes_every_song(key):
    """Каждую строку — ровно слог на ноту, песню целиком и хором: настоящая программа отказывает, если слоги не сошлись.
    Хор кончает вместе с солистом, канон — на свои доли позже."""
    song = SONGS[key]
    whole = song.order()

    def seconds(order: dict) -> float:
        render = ss.Render([os.environ["CHIMERA_LIVE"], "sing"], json.dumps(order, ensure_ascii=False))
        render.stop()
        return render.seconds

    tune = {name: whole[name] for name in ("bpm", "body", "transpose", "lang")}
    for notes, words in zip(song.phrases, song.lines):
        assert seconds({**tune, "notes": notes, "lyrics": words}) > 0
    late = max(part.after for part in song.choir if not part.beat) * 60 / song.bpm
    for lines in ((), song.lines + song.lines[:1], ["Ля-ля"], ["Кот — и пёс"]):
        alone, together = seconds(song.order(lines)), seconds(song.order(lines, choir=True))
        assert 0 < alone <= together <= ss.MAX_S
        assert together - alone == pytest.approx(late, abs=60 / song.bpm + 0.3)  # фраза может кончаться паузой в долю


# ------------------------------------------------------------------ тулы модели


class _Stage:
    """Динамик, каким его видят тулы."""

    def __init__(self) -> None:
        self.held = None

    def performing(self):
        return self.held is not None

    def hold(self, title, render):
        self.held = (title, render)


def _tools(singer=None, live=True, log=lambda line: None):
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    if live:
        stand.rbx_live = _Stage()
    ss.install_tools(stand, singer or _Singer(), log)
    return stand


@pytest.mark.parametrize("words, lines", [
    (None, ()),
    (["Кот наш ходит", " ", "по дорожке"], ("Кот наш ходит", "по дорожке")),
    ("Кот наш ходит\n\nпо дорожке", ("Кот наш ходит", "по дорожке")),
])
def test_sing_tool_starts_the_song(words, lines):
    singer = _Singer()
    stand = _tools(singer)
    assert stand.tools._t_sing({"piece": "", "tune": "kalinka", "words": words, "voice": "male"})[0]
    assert singer.last == ("kalinka", lines, "male", False)
    assert stand.rbx_live.held == ("«Калинка»", singer.render)


@pytest.mark.parametrize("args, said", [
    ({"piece": "Калинка"}, "«Калинка»."),
    ({"piece": "Калинка", "choir": True}, "«Калинка», хором."),
    ({"piece": "песня про кота", "tune": "kalinka", "words": ["Кот"]}, "Мотив — «Калинка», слова мои."),
    ({"piece": "", "tune": "kalinka", "words": ["Кот"], "choir": True}, "Мотив — «Калинка», слова мои, поём хором."),
    ({"piece": "С днём рождения", "words": ["С днём рожденья, Маша"]}, "«С днём рождения»."),
])
def test_speaker_announces_the_song_itself(args, said):
    """24.12: песня готова за секунду, а пояснений модели перед ней ждали десять."""
    ok, answer = _tools().tools._t_sing(args)
    assert ok and answer["status"] == "done" and answer["say"].endswith(said)


@pytest.mark.parametrize("args", [
    {"piece": "Токката и фуга ре минор", "by": "Бах"},
    {"piece": "Колыбельная", "by": "Моцарт"},
    {"piece": "Кабы не было зимы", "mood": "новогодняя"},
    {"piece": "Новогодняя", "by": "Дискотека Авария"},
    {"piece": "Come As You Are", "by": "Nirvana", "tune": "kalinka", "words": ["Приходи"]},
])
def test_song_without_notes_is_refused_honestly(args):
    """Нот нет — так и говорим, и зовём спеть то, что есть; похожую песню вместо названной не поём."""
    singer = _Singer()
    stand = _tools(singer)
    moods = {song.title: song.mood for song in SONGS.values()}
    for _ in range(20):  # предлагаем случайные
        ok, answer = stand.tools._t_sing(args)
        refused, *offered = re.findall("«(.+?)»", answer["say"])
        assert ok and refused == args["piece"] and answer["say"].startswith(f"Нот «{refused}» у меня нет. Есть «")
        assert len(set(offered)) == 3 and refused not in offered
        assert all(args.get("mood", "") in moods[title] for title in offered)
    assert stand.rbx_live.held is None and singer.started == []


def test_song_without_notes_can_be_turned_on():
    """28.12 «Coffin Dance» просили пять раз: нот нет, а что саму песню можно включить, колонка не сказала."""
    singer = _Singer()
    singer.plays = True
    said = _tools(singer).tools._t_sing({"piece": "Coffin Dance"})[1]["say"]
    assert said.startswith("Нот «Coffin Dance» у меня нет, но саму песню включить могу") and "«включи её»" in said


def test_say_tool_speaks_with_the_same_throat():
    singer = _Singer()
    stand = _tools(singer)
    assert stand.tools._t_chimera_say({"text": "Мне 5 лет", "voice": "робот"}) == (True, {"status": "done"})
    assert singer.started == [(["say", "male"], "Мне пять лет")] and stand.rbx_live.held[1] is singer.render


def test_second_song_waits_for_the_first():
    singer = _Singer()
    stand = _tools(singer)
    stand.tools._t_sing({"piece": "Калинка"})
    assert stand.tools._t_sing({"piece": "Берёза"})[1]["say"].startswith("Вторую песню спою")
    assert stand.tools._t_chimera_say({"text": "Привет"})[0] is False
    assert len(singer.started) == 1 and singer.last[0] == "kalinka"


def test_refused_song_is_not_silence():
    """Программа отказала: человеку — фраза колонки, в лог — причина словами программы."""
    lines: list = []
    stand = _tools(_Singer(refusal="в строке 2 слогов 5, а нот 8"), log=lines.append)
    ok, answer = stand.tools._t_sing({"piece": "", "tune": "birch", "words": ["раз", "два"]})
    assert ok and answer == {"status": "done", "say": "Спеть это не получилось. Попроси другими словами."}
    assert lines == ["🎵 не возьмусь: в строке 2 слогов 5, а нот 8"] and stand.rbx_live.held is None


def test_no_speaker_no_song():
    """Стенд без динамика (сухой прогон): тулы отказывают, программа не запускается."""
    singer = _Singer()
    stand = _tools(singer, live=False)
    for tool in ss.TOOLS:
        assert getattr(stand.tools, f"_t_{tool}")({"tune": "birch", "text": "а"})[0] is False
    assert singer.started == []


def test_tool_table_shows_the_songbook():
    """Модель пишет слова по каталогу мелодий: в нём каждая с числом слогов в строках. А фразу о песне говорит
    колонка: ``sing`` — действие, второго круга у модели нет."""
    table = {name: rest for name, *rest in ss.tool_table(SONGS)}
    assert tuple(table) == ss.TOOLS
    text, parameters, *ends = table["sing"]
    assert ends == ["action.local", "say"]
    assert parameters["properties"]["tune"]["enum"] == list(SONGS)
    assert "yolochka — «Ёлочка»" in text and "syllables per line 8-6-8-6" in text
    assert all(map(_Singer().pick, parameters["properties"]["mood"]["enum"]))


def test_device_facts_promise_singing_only_with_the_tool(monkeypatch):
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "dom", "ip": "10.1.1.13"})
    assert ss.SINGING_FACTS in sh.device_facts({"sing", "chimera_say"})
    assert "Химера" not in sh.device_facts({"search_web"})


# ------------------------------------------------------------------ динамик


class _Mic:
    def __init__(self) -> None:
        self.muted, self.muted_since, self.flushed = False, 0.0, 0

    def flush(self) -> None:
        self.flushed += 1


def _speaker(monkeypatch, tmp_path) -> Path:
    """Подмена ``aplay``: сыгранное — в файле, частота — в его имени."""
    code = ("import sys\nwith open(sys.argv[1], 'wb', buffering=0) as out:\n"
            "    while data := sys.stdin.buffer.read1(4096):\n        out.write(data)")
    monkeypatch.setattr(sh, "aplay_cmd", lambda rate: [sys.executable, "-c", code, str(tmp_path / f"{rate}.raw")])
    return tmp_path / f"{ss.RATE}.raw"


def _voice() -> sh.Voice:
    voice = object.__new__(sh.Voice)
    voice.proc, voice.cut = None, False
    return voice


def test_song_sounds_to_the_last_sample(monkeypatch, tmp_path):
    played, voice, mic, muted = _speaker(monkeypatch, tmp_path), _voice(), _Mic(), []
    render = ss.Render(program("say('{\"seconds\": 6}')\nfor i in range(200):\n    sound(bytes([i]) * 1000)"), "")

    asyncio.run(voice.play_render(render, mic, lambda: muted.append(mic.muted)))

    assert played.read_bytes() == b"".join(bytes([i]) * 1000 for i in range(200))
    assert muted == [True], "пока колонка поёт, свой голос в распознавание не идёт"
    assert not mic.muted and mic.flushed == 1 and voice.render is None


@pytest.mark.parametrize("sounding", [True, False])
def test_button_breaks_the_song(monkeypatch, tmp_path, sounding):
    """Кнопка обрывает песню сразу — и когда она звучит, и пока считается; сбоем это не считается."""
    _speaker(monkeypatch, tmp_path)
    voice, mic = _voice(), _Mic()
    render = ss.Render(program(ENDLESS if sounding else "say('{\"seconds\": 30}')\ntime.sleep(30)"), "")

    async def run() -> float:
        heard = asyncio.Event()
        task = asyncio.create_task(voice.play_render(render, mic, heard.set))
        await (heard.wait() if sounding else asyncio.sleep(0.2))
        began = time.monotonic()
        voice.stop()
        await task
        return time.monotonic() - began

    assert asyncio.run(run()) < 5
    assert render._proc.poll() is not None and not mic.muted
    assert (voice.proc is not None and voice.proc.poll() is not None) is sounding


def test_program_that_broke_is_an_error_with_a_reason(monkeypatch, tmp_path):
    _speaker(monkeypatch, tmp_path)
    render = ss.Render(program("say('{\"seconds\": 6}')\nsay('память кончилась')\nsys.exit(1)"), "")
    with pytest.raises(RuntimeError, match="память кончилась"):
        asyncio.run(_voice().play_render(render))


# ------------------------------------------------------------------ очередь динамика


class _Ring:
    def __init__(self) -> None:
        self.state, self.states = "off", []

    def set(self, state: str) -> None:
        self.state = state
        self.states.append(state)

    def flash(self, state: str, seconds: float) -> None:
        self.states.append(state)

    def idle(self) -> None:
        self.set("off")

    def shown(self) -> list:
        return [state for state, _ in itertools.groupby(self.states)]


class _Player:
    """Проигрыватель: помнит, что звучало; ``broken`` — программа пения падает до звука."""

    proc, hushed = None, False

    def __init__(self, broken: bool = False) -> None:
        self.heard, self.broken, self.wait = [], broken, 0.0

    async def say(self, line, mic, on_sound, voice, **_more):
        on_sound()
        self.heard.append(line)
        return 0.1

    async def play_render(self, render, mic, on_sound):
        await asyncio.sleep(self.wait)
        if self.broken:
            raise RuntimeError("горло")
        on_sound()
        self.heard.append(render)

    async def play_pcm(self, pcm, mic, on_sound=None):
        self.heard.append(pcm)

    def stop(self) -> None:
        self.heard.append("стоп")


def _on_stage(monkeypatch, tmp_path, scenario, player=None, singer=None):
    """Прогнать ``scenario(live)`` на настоящем ``LiveOut`` с подменой проигрывателя и кольца."""
    monkeypatch.setattr(sh, "OFFLINE_DIR", tmp_path / "offline")
    monkeypatch.setattr(sh, "play_click", lambda: None)
    applied = types.SimpleNamespace(applied=None)
    stand = types.SimpleNamespace(
        rbx_singer=singer, ports=types.SimpleNamespace(stage=lambda *args, **kw: None),
        speech=types.SimpleNamespace(say=lambda *args, **kw: None),
        session=types.SimpleNamespace(snapshot=types.SimpleNamespace(voice=applied)))
    player, ring = player or _Player(), _Ring()

    async def run():
        live = sh.LiveOut(stand, player, None, ring)
        try:
            return await asyncio.wait_for(scenario(live), 10)
        finally:
            live.close()

    return asyncio.run(run()), player.heard, ring.shown()


def test_song_waits_for_the_words(monkeypatch, tmp_path):
    """Тул заказал песню посреди хода: звучит она после реплики модели, а до конца хода — ни звука."""
    song = _Song()

    async def scenario(live):
        live.hold("«Калинка»", song)
        await asyncio.sleep(0.05)
        assert live.performing() and live.busy() and live._voice.heard == []
        live.speak("Сейчас спою")
        await live.drain()
        return live.performing() or live.busy()

    after, heard, shown = _on_stage(monkeypatch, tmp_path, scenario)
    assert heard == ["Сейчас спою", song] and not after
    assert shown == ["speak", "think", "speak", "off"]  # пока песня считается, кольцо думает


@pytest.mark.parametrize("queued", [False, True])
def test_button_drops_the_song_before_it_sounds(monkeypatch, tmp_path, queued):
    song, player = _Song(), _Player()

    async def scenario(live):
        live.hold("«Калинка»", song)
        if queued:
            live._queue_held()  # ход кончился, но проигрыватель до песни ещё не дошёл
        live.stop()
        await live.drain()
        return live.performing() or live.busy()

    after, heard, _shown = _on_stage(monkeypatch, tmp_path, scenario, player)
    assert song.stopped and heard == ["стоп"] and not after


def test_failed_song_is_not_silence(monkeypatch, tmp_path):
    """Программа упала до первого звука — колонка говорит об этом заранее записанной фразой."""
    (tmp_path / "offline").mkdir()
    for number in range(len(station_offline.PHRASES["sing_fail"])):
        name = "sing_fail" if number == 0 else f"sing_fail.{number}"
        (tmp_path / "offline" / f"{name}.raw").write_bytes("голос сел".encode())

    async def scenario(live):
        live.hold("«Калинка»", _Song())
        await live.drain()
        return live.performing()

    after, heard, shown = _on_stage(monkeypatch, tmp_path, scenario, _Player(broken=True))
    assert heard == ["голос сел".encode()] and "error" in shown and not after


# ------------------------------------------------------------------ прямая команда


class _Bluetooth:
    """Bluetooth ни одной из этих фраз не берёт."""

    async def handle(self, phrase):
        return None


def _ask(monkeypatch, tmp_path, text, singer, deeds=None):
    monkeypatch.setattr(sh, "remember_deed", lambda stand, *told: (deeds if deeds is not None else []).append(told))

    async def scenario(live):
        return await sh.code_command(f"{sh.WAKE_WORDS[0]}, {text}", live, None, None, _Bluetooth(), None)

    return _on_stage(monkeypatch, tmp_path, scenario, singer=singer)


@pytest.mark.parametrize("text, order", [
    ("спой ёлочку детским голосом", ("yolochka", (), "child", False)),
    ("спой хором ёлочку", ("yolochka", (), "", True)),
])
def test_known_song_needs_no_model(monkeypatch, tmp_path, text, order):
    """«Спой ёлочку» код исполняет сам: фраза «сейчас спою», а за ней песня."""
    singer, deeds = _Singer(), []
    done, heard, _shown = _ask(monkeypatch, tmp_path, text, singer, deeds)
    assert done and singer.last == order
    assert [(asked, tool) for asked, tool, *_ in deeds] == [(text, "sing")]  # модель о песне знает
    assert heard[0] in station_offline.PHRASES["sing"] and heard[1:] == [singer.render]


def test_refused_song_is_told_aloud(monkeypatch, tmp_path):
    done, heard, _shown = _ask(monkeypatch, tmp_path, "спой ёлочку", _Singer(refusal="программа пения молчит"))
    assert done and len(heard) == 1 and heard[0] in station_offline.PHRASES["sing_fail"]


@pytest.mark.parametrize("text, singer", [("спой про кота", _Singer()), ("спой токкату баха", _Singer()),
                                          ("спой ёлочку", None)])
def test_other_songs_go_to_the_model(monkeypatch, tmp_path, text, singer):
    """Слова про кота сочиняет модель, незнакомое название узнаёт она же; нет программы пения — тоже отвечает она."""
    done, heard, _shown = _ask(monkeypatch, tmp_path, text, singer)
    assert not done and heard == []
