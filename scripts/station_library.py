"""Библиотека настоящих мелодий: тысячи тем, которые просят по имени (#5027).

Файл ``library/songs.db`` собирает из партитур и рингтонов ``scripts/music/melody_pack`` проекта робота, колонка его
только читает. В нём названия, ноты и аккорды. Слоги, второй голос, бас и битбокс раскладывает колонка — здесь.

Без этого файла колонка поёт песенник. В выпуск он не входит: ноты чужие, у каждого хозяина библиотека своя.
"""

from __future__ import annotations

import itertools
import re
import sqlite3
import unicodedata
import zlib
from contextlib import closing
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path

from station_tune import REACH, VOICES, Part, Song

#: Вид записи. Файл другого вида не читаем.
FORMAT = 1
#: Делений в четвертной доле: хватает и на триоли, и на тридцать вторые.
GRID = 24

# ------------------------------------------------------------------ имя на слух

#: Слова, которые в одном названии есть, а в другом нет: артикли, предлоги, «тема из фильма».
FILLERS = set("the a an of and in to from for by on at no op opus theme main title titles song music soundtrack ost "
              "movie film и в на из к с о по от для песня песенка тема мелодия музыка фильма мультфильма сериала "
              "игры".split())
_TONALITY = re.compile(r"\b(?:in )?[a-h](?:[ -]?(?:flat|sharp|b|#))? (?:minor|major|moll|dur)\b|"
                       r"\b(?:до|ре|ми|фа|соль|ля|си)(?:[ -](?:диез|бемоль))? (?:мажор|минор)\b")
_CYRILLIC = {ord(letter): sound.strip(".") for letter, sound in zip(
    "абвгдежзийклмнопрстуфхцчшщъыьэюяіїєґ",
    "a b v g d e j z i i k l m n o p r s t u f h ts ch sh sh . i . e iu ia i i e g".split())}
_SOUNDS = [(re.compile(spelling), sound) for spelling, sound in (
    ("shch|sch|sh", "6"), ("tch|ch(?![rl])", "4"), ("ck|ch|q", "k"), ("kh", "h"), ("d?zh|dg(?=e)|dj", "j"), ("ph", "f"),
    ("th", "t"), ("c(?=[eiy])", "s"), ("c", "k"), ("x", "ks"), ("w", "v"), ("^[yj](?=[eo])", ""), ("^o(?=lo4)", "e"),
    ("ee|y", "i"), ("oo|ou", "u"), (r"(.)\1+", r"\1"))]


def _sound(word: str) -> str:
    for spelling, sound in _SOUNDS:
        word = spelling.sub(sound, word)
    return word


def name_key(text: str) -> str:
    """Название на слух: «Подмосковные вечера» и «Podmoskovnye Vechera» — один ключ."""
    plain = unicodedata.normalize("NFKD", text.lower().replace("ё", "е").replace("й", "и"))
    plain = "".join(sign for sign in plain if not unicodedata.combining(sign))
    words = re.findall(r"\w+", re.sub(r"['’`]", "", _TONALITY.sub(" ", plain)))
    telling = [word for word in words if word not in FILLERS] or words
    return " ".join(filter(None, (_sound(word.translate(_CYRILLIC)) for word in telling)))


# ------------------------------------------------------------------ запись мелодии

#: Знак ноты — её высота MIDI, сдвинутая сюда: ниже — знаки паузы, «тянуть дальше» и конца фразы.
_PITCH = 28
_REST, _HOLD, _BREATH = "-", "+", "/"
#: Знак длины — число делений, сдвинутое сюда. Длиннее — «тянуть дальше».
_LENGTH, _LONGEST = 32, 94
_BODIES = {"m": "male", "f": "female", "c": "child"}
#: Мелодию короче поём дважды: один припев «Barbie Girl» — это семь секунд.
_BRIEF_S = 14.0


def pack_song(song: dict) -> str:
    """Мелодия строками. ``phrases`` — фразы нот ``(MIDI, доли)``, ``chords`` — буква трезвучия на каждые ``slot``
    долей после затакта ``pickup``: от «A» (до мажор) до «L», минорные — строчные."""
    signs, lengths = [], []
    for phrase in song["phrases"]:
        for midi, beats in phrase:
            left, sign = round(beats * GRID), chr(midi + _PITCH) if midi else _REST
            while left > 0:
                signs.append(sign)
                lengths.append(chr(_LENGTH + min(left, _LONGEST)))
                left, sign = left - _LONGEST, _HOLD
        signs.append(_BREATH)
    head = " ".join(f"{song[name]:g}" for name in ("bpm", "slot", "pickup"))
    return "\n".join((song["title"], song["author"], f"{song['voice'][0]}{song['style']} {head}",
                      "".join(signs[:-1]), "".join(lengths), song["chords"]))


def _phrases(signs: str, lengths: str) -> tuple:
    lengths, out = iter(lengths), []
    for line in signs.split(_BREATH):
        phrase = []
        for sign in line:
            beats = (ord(next(lengths)) - _LENGTH) / GRID
            if sign == _HOLD:
                midi, before = phrase.pop()
                phrase.append((midi, before + beats))
            else:
                phrase.append((0 if sign == _REST else ord(sign) - _PITCH, beats))
        out.append(tuple(phrase))
    return tuple(out)


def unpack_song(record: str, mood: str) -> Song:
    """Запись → песня колонки: слоги вместо слов и хор."""
    title, author, head, signs, lengths, chords = record.split("\n")
    kind, bpm, slot, pickup = head.split()
    phrases, voice, style = _phrases(signs, lengths), _BODIES[kind[0]], kind[1]
    bpm, slot, pickup = float(bpm), float(slot), float(pickup)
    lines = tuple(_scat(phrase, 60 / bpm, style) for phrase in phrases)
    song = Song(title=title, names=(), mood=mood, bpm=bpm, voice=voice, phrases=phrases, lines=lines, author=author,
                choir=_choir(phrases, [_triad(sign) for sign in chords], slot, pickup, voice, style))
    return replace(song, lines=lines * 2) if song.seconds() < _BRIEF_S else song


# ------------------------------------------------------------------ слоги

#: Нота короче — в беглой цепочке: слог на неё не выговорить, гласная тянется с прошлой ноты.
_QUICK_S = 0.13
#: Нота длиннее — звенит до конца.
_LONG_S = 0.42


def _scat(phrase: tuple, beat_s: float, style: str) -> str:
    """Слоги вместо слов, слог на ноту. Чужих слов в библиотеке нет, а сочинять свои на каждую мелодию некому."""
    short, middle, ring = ("ла", "ла", "лам") if style == "c" else ("да", "ба", "дам")
    out, notes = [], [(midi, beats * beat_s) for midi, beats in phrase]
    for i, (midi, seconds) in enumerate(notes):
        if not midi:
            continue
        linked = i > 0 and notes[i - 1][0] and out[-1] != "~"
        if linked and seconds < _QUICK_S and notes[i - 1][1] < _QUICK_S:
            out.append("~")
        elif seconds >= _LONG_S or i + 1 == len(notes) or not notes[i + 1][0]:
            out.append(ring)
        else:
            out.append(middle if linked and out[-1] == short else short)
    return " ".join(out)


# ------------------------------------------------------------------ хор

#: Самая низкая нота баса после сдвига к голосу солиста: ниже маленький динамик не играет.
_BASS_LOW = 40
_HUM_LOW = 52
_BEAT = "B . t . Pf . t ."


def _triad(sign: str) -> tuple:
    root, minor = ord(sign.upper()) - ord("A"), sign.islower()
    return root, (root + 4 - minor) % 12, (root + 7) % 12


def _from(low: int, tone: int, shift: int) -> int:
    """Нота этой ступени в октаве от ``low``, если всё сдвинуть на ``shift``."""
    return low + (tone + shift - low) % 12 - shift


def _second(phrases: tuple, chord_at, side: int) -> tuple:
    """Второй голос: звук аккорда в терции, кварте или сексте от солиста, к прошлой своей ноте поближе."""
    now, last, out = 0.0, 0, []
    for midi, beats in (note for phrase in phrases for note in phrase):
        if midi:
            near = [midi + side * gap for gap in (3, 4, 5, 8, 9, 7) if (midi + side * gap) % 12 in chord_at(now)]
            # пусто бывает в одном случае: нота в тритоне от основного тона мажора — остаётся он сам
            last = min(near or [midi + side * 6], key=lambda pitch: abs(pitch - last) if last else 0)
            out.append((last, beats))
        now += beats
    return tuple(out)


def _choir(phrases: tuple, chords: list, slot: float, pickup: float, voice: str, style: str) -> tuple:
    """Рядом с солистом: второй голос, бас и то, что держит ход, — битбокс, «па» вальса или гудение."""
    sung = [midi for phrase in phrases for midi, _ in phrase if midi]
    shift = round(VOICES[voice] - (min(sung) + max(sung)) / 2)
    verse = sum(beats for phrase in phrases for _, beats in phrase)

    def chord_at(beat: float) -> tuple:
        return chords[min(max(int((beat - pickup) // slot), 0), len(chords) - 1)]

    def under(notes: list) -> tuple:
        """Подпевка длиной с куплет: затакт молчит."""
        out, now = [(0, pickup)] if pickup else [], pickup
        for midi, beats in notes:
            if verse - now > 1e-6:
                out.append((midi, min(beats, verse - now)))
            now += beats
        return tuple(out)

    bass = []
    for i, (root, _third, fifth) in enumerate(chords):
        again = i % 2 and chords[i - 1][0] == root and style != "c"
        bass.append((_from(_BASS_LOW, fifth if again else root, shift), slot))
    second = _second(phrases, chord_at, 1 if voice == "male" else -1)
    heights = [midi + shift for midi, _ in second]
    singer = min(("female", "male"), key=lambda body: max(REACH[body][0] - min(heights),
                                                          max(heights) - REACH[body][1], 0))
    parts = [Part(voice=singer, gain=0.6, notes=second),
             Part(voice="male", gain=2.0, sings="у" if style == "c" else "дум", notes=under(bass))]
    if style == "b":
        parts.append(Part(voice="male", gain=1.3, beat=_BEAT, after=pickup))
    elif style == "w":
        third = slot / 3
        pah = [note for _root, tone, _fifth in chords
               for note in ((0, third), *[(_from(_HUM_LOW, tone, shift), third)] * 2)]
        parts.append(Part(voice="male", gain=0.45, sings="па", notes=under(pah)))
    else:
        parts.append(Part(voice="male", gain=0.6, sings="у",
                          notes=under([(_from(_HUM_LOW, tone, shift), slot) for _root, tone, _fifth in chords])))
    return tuple(parts)


# ------------------------------------------------------------------ файл

_TABLES = """
CREATE TABLE meta (name TEXT PRIMARY KEY, value) WITHOUT ROWID;
CREATE TABLE moods (id INTEGER PRIMARY KEY, words TEXT);
CREATE TABLE songs (id INTEGER PRIMARY KEY, mood INTEGER, data BLOB);
CREATE TABLE names (name TEXT PRIMARY KEY, songs TEXT) WITHOUT ROWID;
CREATE TABLE authors (name TEXT PRIMARY KEY, songs TEXT) WITHOUT ROWID;
"""


def write_library(path: Path, songs: list, dictionary: bytes) -> None:
    """Файл библиотеки. Песни — от самой известной: номер песни и есть её место, под одним именем первой идёт
    меньшая. У каждой, кроме полей :func:`pack_song`, — ``mood``, ``names`` и ``people``: как зовут автора."""
    names, authors, moods = {}, {}, {}
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(_TABLES)
        for number, song in enumerate(songs, 1):
            for key in dict.fromkeys(filter(None, map(name_key, (song["title"], *song["names"])))):
                names.setdefault(key, []).append(str(number))
            for key in dict.fromkeys(filter(None, map(name_key, song["people"]))):
                authors.setdefault(key, []).append(str(number))
            packer = zlib.compressobj(9, zlib.DEFLATED, -15, 9, zdict=dictionary)
            data = packer.compress(pack_song(song).encode("utf-8")) + packer.flush()
            db.execute("INSERT INTO songs VALUES (?, ?, ?)", (number, moods.setdefault(song["mood"], len(moods)), data))
        for table, rows in (("names", names), ("authors", authors)):
            db.executemany(f"INSERT INTO {table} VALUES (?, ?)", ((key, " ".join(who)) for key, who in rows.items()))
        db.executemany("INSERT INTO moods VALUES (?, ?)", ((number, words) for words, number in moods.items()))
        db.executemany("INSERT INTO meta VALUES (?, ?)", (("format", FORMAT), ("dictionary", dictionary)))
    with closing(sqlite3.connect(path)) as db:
        db.execute("VACUUM")


# ------------------------------------------------------------------ поиск


def _alike(one: str, other: str) -> bool:
    """Одна ли это фамилия, на слух: «раммштайн» и «ramstein». Правок — не больше одной на четыре буквы."""
    longest = max(len(one), len(other))
    if one[0] != other[0] or longest // 4 < abs(len(one) - len(other)):
        return False
    steps = SequenceMatcher(None, one, other, autojunk=False).get_opcodes()
    return longest // 4 >= sum(max(i2 - i1, j2 - j1) for step, i1, i2, j1, j2 in steps if step != "equal")


#: Падежи фамилии на слух: «из Баха», «Нирваны», «Чайковского», «Пугачёвой», «Битлов».
_CASES = (("a", ""), ("i", "a"), ("ogo", "i"), ("ogo", "oi"), ("oi", "a"), ("ov", "i"))


def _nominative(word: str) -> set:
    """Само слово и то, чем оно могло быть в именительном падеже."""
    return {word} | {word[:-len(ending)] + plain for ending, plain in _CASES if word.endswith(ending)}


def _shared(one: set, other: set) -> float:
    """Какая часть названия совпала, если все слова одного есть в другом. Иначе — 0."""
    if not (one <= other or other <= one):
        return 0.0
    return sum(map(len, one & other)) / sum(map(len, one | other))


class Library:
    """Готовый файл. Открываем его на каждую просьбу: в памяти — только словарь сжатия и жанры."""

    #: Под одним именем столько пьес или больше: это «вальс» или «соната», и без верного автора ни одну не назвать.
    _MANY = 4
    #: Имя не длиннее — не примета: «One» и «Hello» есть у многих.
    _SHORT = 5
    #: Какой части названия хватит, чтобы узнать пьесу: когда автор тот самый и когда он неизвестен.
    _HALF, _MOST = 0.4, 0.7
    #: Сколько похожих имён смотрим, когда автор не помог.
    _CLOSE = 20
    #: Имени короче описка не прощается: «Give Light» — не «Gimme Light».
    _LONG = 11
    #: Народ — не автор: у библиотеки песню записал кто угодно.
    _FOLK = re.compile("tradition|folk|народн", re.I)
    #: Из скольких самых известных выбираем, когда просят «что-нибудь».
    _CHOICE = 40

    def __init__(self, path: Path) -> None:
        self._uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
        with self._open() as db:
            meta = dict(db.execute("SELECT name, value FROM meta"))
            if meta.get("format") != FORMAT:
                raise ValueError(f"вид файла {meta.get('format')}, а нужен {FORMAT}")
            self._dictionary = meta["dictionary"]
            #: номер жанра → слова о мелодии: «классическая», «новогодняя, народная»
            self.moods = dict(db.execute("SELECT id, words FROM moods"))
            self._genres = {name_key(word) for words in self.moods.values() for word in words.split(", ")}
            self.size = db.execute("SELECT count(*) FROM songs").fetchone()[0]

    def _open(self):
        return closing(sqlite3.connect(self._uri, uri=True))

    def _read(self, db, number: int) -> tuple:
        row = db.execute("SELECT mood, data FROM songs WHERE id = ?", (number,)).fetchone()
        if row is None:
            raise ValueError(f"мелодии с номером {number} в библиотеке нет")
        mood, data = row
        text = zlib.decompressobj(-15, zdict=self._dictionary).decompress(data).decode("utf-8")
        return text, self.moods[mood]

    def song(self, number: int) -> Song:
        with self._open() as db:
            return unpack_song(*self._read(db, number))

    def _author(self, db, number: int) -> str:
        return self._read(db, number)[0].split("\n", 2)[1]

    def find(self, names, by: str = "") -> int:
        """Номер пьесы, которую назвали. Одно имя у нескольких — та, чей автор назван, а без него самая известная.
        Имя, известное не целиком, годится, если совпала большая его часть; с опиской — если совпали все слова.
        Сомневаемся — 0."""
        keys = list(dict.fromkeys(filter(None, map(name_key, names))))
        by = "" if self._FOLK.search(by) else by
        if not by and self._genres.intersection(keys):
            return 0  # «спой вальс» — не название, а какой угодно вальс
        with self._open() as db:
            named = self._named(db, keys)
            works = self._works(db, by) if by else set()

            def theirs(enough: float) -> int:
                """Пьеса названного автора."""
                return next((number for share, _, numbers in named if share >= enough
                             for number in numbers if number in works), 0)

            def anyones(enough: float) -> int:
                """Пьеса без оглядки на автора. Назван другой — нужно имя подлиннее: «One» есть у многих."""
                return next((numbers[0] for share, name, numbers in named[:self._CLOSE] if share >= enough and (
                    not by or len(numbers) < self._MANY and (share == 1 and len(name) > self._SHORT
                                                             or not self._author(db, numbers[0])))), 0)

            known = theirs(self._MOST) or anyones(1) or theirs(self._HALF) or anyones(self._MOST)
            return known or next((number for key in keys for number in self._slipped(db, key)
                                  if not by or number in works or not self._author(db, number)), 0)

    def _slipped(self, db, key: str) -> list:
        """Пьесы, в чьих именах описка: «Hava Nagila» записана как «Havah Nagilah». Слов столько же, и каждое — почти то
        же самое, а число — в точности: «Соната 14» — не «Соната 15»."""
        words = key.split()
        if len(words) < 2 or len(key) < self._LONG:
            return []
        rows = db.execute("SELECT name, songs FROM names WHERE name >= ? AND name < ?", (key[0], chr(ord(key[0]) + 1)))
        near = [songs for name, songs in rows if len(other := name.split()) == len(words) and all(
            one == two or not (one + two).isdigit() and _alike(one, two) for one, two in zip(words, other))]
        return sorted(int(number) for songs in near for number in songs.split())

    def _named(self, db, keys: list) -> list:
        """Имена, похожие на названные: ``(какая часть совпала, имя, номера пьес)``. Точные — первыми."""
        exact, near = [], []
        for key in keys:
            exact += [(1, key, songs) for songs, in db.execute("SELECT songs FROM names WHERE name = ?", (key,))]
            words = set(key.split())
            telling = sorted((word for word in words if len(word) > 3), key=len)[-4:]
            if telling:
                some = " OR ".join(["instr(name, ?)"] * len(telling))
                rows = db.execute(f"SELECT name, songs FROM names WHERE {some}", telling)
                near += [(_shared(words, set(name.split())), name, songs) for name, songs in rows if name != key]
        rows = [(share, name, [int(number) for number in songs.split()]) for share, name, songs in exact + near
                if share >= self._HALF]
        return rows[:len(exact)] + sorted(rows[len(exact):], key=lambda row: (-row[0], row[2]))

    def popular(self, moods: list, by: str = "") -> list:
        """Номера самых известных пьес этих жанров (номера из :attr:`moods`), а назван автор — только его."""
        marks = ", ".join("?" * len(moods))
        with self._open() as db:
            works = self._works(db, by) if by else None
            rows = db.execute(f"SELECT id FROM songs WHERE mood IN ({marks}) ORDER BY id", moods)
            fits = (number for number, in rows if works is None or number in works)
            return list(itertools.islice(fits, self._CHOICE))

    def is_author(self, name: str, by: str = "") -> bool:
        """Назвали не пьесу, а того, кто её написал: «Queen» — да, «Dancing Queen» — нет. ``by`` — кого назвали
        автором: это должен быть он же."""
        asked = [_nominative(word) for word in name_key(name).split()]
        with self._open() as db:
            his = {number for known, songs in db.execute("SELECT name, songs FROM authors")
                   if asked and all(forms.intersection(known.split()) for forms in asked) for number in songs.split()}
            return bool(his if not by else his & set(map(str, self._works(db, by))))

    def _works(self, db, by: str) -> set:
        """Пьесы автора. Назван целиком — его и берём, иначе ищем по фамилии, потом по любому слову имени: «Баха» —
        это Бах, а не Baha Men. Нет и такого — берём похожего. «John Williams» — не Robbie Williams."""
        asked = [_nominative(word) for word in name_key(by).split()]
        if not asked:
            return set()

        def whole(name: list) -> bool:
            return all(forms.intersection(name) for forms in asked)

        def namesake(name: list) -> bool:
            """Имя начинается так же — или его не назвали."""
            return min(len(asked), len(name)) < 2 or name[0][0] == min(asked[0])[0]

        rows = [(name.split(), songs) for name, songs in db.execute("SELECT name, songs FROM authors")]
        surnames = set().union(*asked)
        for suits in (lambda name: name[-1] in surnames and whole(name),
                      lambda name: name[-1] in surnames and namesake(name),
                      whole,
                      lambda name: namesake(name) and any(_alike(name[-1], word) for word in asked[-1])):
            works = {int(number) for name, songs in rows if suits(name) for number in songs.split()}
            if works:
                return works
        return set()


def open_library(base: Path, log) -> "Library | None":
    """Библиотека, если хозяин её положил. Битая — строка в логе, и колонка поёт песенник."""
    path = base / "library" / "songs.db"
    try:
        return Library(path) if path.is_file() else None
    except (sqlite3.Error, KeyError, ValueError) as exc:
        log(f"🎵 библиотека мелодий не читается: {exc!r}")
        return None
