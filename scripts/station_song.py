"""Пение CHIMERA на колонке: песенник, заказ программе и тулы модели (#5027).

Голос считает программа ``assets/chimera/chimera-live`` (исходники — ``tools/chimera_live``): это модель горла, а не
записи, поэтому она споёт любые слова и без сети. Заказ ей — на вход, звук — из трубы, пока считается остальное.

Шифу 23.12: «Если технически химеру можем то ставим на колонке чтоб она нам пела».
"""

from __future__ import annotations

import hashlib
import itertools
import json
import queue
import random
import re
import subprocess
import textwrap
import threading
from dataclasses import dataclass
from os.path import commonprefix
from pathlib import Path

import station_chimera

#: Частота звука программы.
RATE = 16000
#: Длиннее не поём: пока колонка поёт, она никого не слышит.
MAX_S = 60.0
#: Голос → середина его удобного регистра, MIDI. Мелодия сдвигается к ней целиком: вне регистра голос почти не слышен.
VOICES = {"male": 56.0, "female": 67.5, "child": 72.0}
#: Уровень голоса программа делит на корень из числа голосов. Наш солист громче остальных, и без этой прибавки хор
#: выходил на 4 дБ тише одного голоса.
CHOIR_GAIN = 1.5

# ------------------------------------------------------------------ песенник

_NOTE = re.compile(r"(?:([A-G])([#b]?)(\d)|r)(?::(\d*\.?\d+))?")
_STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SIGNS = {"": 0, "#": 1, "b": -1}


def parse_notes(text: str) -> tuple:
    """«E5:.5 Bb4 r:2» → ``((76, 0.5), (70, 1.0), (0, 2.0))``: нота MIDI и длина в долях, ``r`` — пауза."""
    notes = []
    for word in text.split():
        match = _NOTE.fullmatch(word)
        if match is None:
            raise ValueError(f"нота не читается: {word!r}")
        step, sign, octave, beats = match.groups()
        midi = 12 * (int(octave) + 1) + _STEPS[step] + _SIGNS[sign] if step else 0
        notes.append((midi, float(beats or 1)))
    return tuple(notes)


@dataclass(frozen=True)
class Part:
    """Голос хора рядом с солистом. Без ``sings`` и ``beat`` поёт слова песни, слог в слог с ним."""

    voice: str
    gain: float = 1.0
    notes: tuple = ()  # со словами песни — высота на каждую звучащую ноту мелодии, с ``sings`` — свой ритм
    sings: str = ""  # слог подпевки: «дум», «у»
    octave: int = 0  # на сколько октав выше мелодии
    after: float = 0.0  # на сколько долей позже солиста: канон
    beat: str = ""  # битбокс: удары через шестнадцатую


@dataclass(frozen=True)
class Song:
    """Мелодия песенника со своими словами."""

    title: str
    names: tuple  # как её просят: «ёлочку», «про ёлочку»
    mood: str  # прилагательные через запятую: по ним песню выбирают, когда названия не назвали
    bpm: float
    voice: str
    phrases: tuple  # фразы мелодии, между ними голос берёт дыхание
    lines: tuple  # строка на фразу, слог на ноту; отдельный «~» тянет гласную на следующую ноту
    lang: str = "en"  # как читать латиницу
    hint: str = ""  # что модели знать о словах
    choir: tuple = ()  # голоса рядом с солистом
    author: str = ""

    def syllables(self) -> list:
        """Сколько слогов помещается в каждую строку."""
        return [sum(1 for midi, _ in phrase if midi) for phrase in self.phrases]

    def seconds(self) -> float:
        """Длина одного куплета."""
        return sum(beats for phrase in self.phrases for _, beats in phrase) * 60 / self.bpm

    def fitting(self, lines) -> tuple:
        """Свои слова не длиннее предела: лишние куплеты долой. Второй попытки у модели нет, а спеть короче лучше, чем
        отказать."""
        lines, verse = tuple(lines), len(self.phrases)
        while len(lines) > verse and (self._words_end(lines) + self._canon()) * 60 / self.bpm > MAX_S - 2:
            lines = lines[:(len(lines) - 1) // verse * verse]
        return lines

    def order(self, lines=(), voice: str = "", choir: bool = False) -> dict:
        """Заказ программе: слова и голос — свои, если не названы другие. У хора голоса всегда свои."""
        body = voice if voice and not choir else self.voice
        sung = [midi for phrase in self.phrases for midi, _ in phrase if midi]
        solo = {"body": body, "transpose": round(VOICES[body] - (min(sung) + max(sung)) / 2),
                "notes": _in_a_row(self.phrases), "lines": list(lines or self.lines), "lang": self.lang}
        return {"bpm": self.bpm, "parts": self._parts(solo)} if choir else {"bpm": self.bpm, **solo}

    def _parts(self, solo: dict) -> list:
        """Хор: солист, голоса с теми же словами, подпевки и битбокс — пока не кончатся слова."""
        end = self._words_end(solo["lines"]) + self._canon()
        singing = [part for part in self.choir if not (part.sings or part.beat)]
        rows = _same_steps([solo["notes"], *(_along(solo["notes"], part.notes) for part in singing)])
        parts = [{**solo, "gain": 1.0, "notes": rows[0]}]
        for part, notes in zip(singing, rows[1:]):
            parts.append({**solo, "body": part.voice, "gain": part.gain, "at": part.after, "notes": notes,
                          "transpose": solo["transpose"] + 12 * part.octave})
        for part in self.choir:
            if part.sings:
                notes = _over_and_over(part.notes, end)
                parts.append({"body": part.voice, "gain": part.gain, "transpose": solo["transpose"], "notes": notes,
                              "lyrics": " ".join(part.sings for midi, _ in notes if midi)})
            elif part.beat:
                parts.append({"body": part.voice, "gain": part.gain, "beat": part.beat, "at": part.after,
                              "beats": end - part.after})
        return [{**part, "gain": round(CHOIR_GAIN * part["gain"], 3)} for part in parts]

    def _canon(self) -> float:
        """На сколько долей позже солиста кончает последний голос с теми же словами."""
        return max((part.after for part in self.choir if not part.beat), default=0)

    def _words_end(self, lines) -> float:
        """Доля, на которой кончаются слова: лишние строки программа поёт с начала мелодии, а нехватку раздаёт по
        фразам, по слову самое малое."""
        lengths = [sum(beats for _, beats in phrase) for phrase in self.phrases]
        words = [len(re.findall(r"\S*[\w~]\S*", line)) for line in lines]
        verses, rest = divmod(max(sum(map(bool, words)), min(len(lengths), sum(words))), len(lengths))
        return verses * sum(lengths) + sum(lengths[:rest])


def _in_a_row(phrases) -> list:
    """Фразы одна за другой. Между ними пауза в ноль долей — вдох."""
    return [note for phrase in phrases for note in (*phrase, (0, 0))]


def _along(melody: list, pitches: tuple) -> list:
    """Второй голос: своя высота на каждой ноте мелодии. Без высот — та же мелодия."""
    own = iter([midi for midi, _ in pitches if midi] or [midi for midi, _ in melody if midi])
    return [(next(own) if midi else 0, beats) for midi, beats in melody]


def _same_steps(rows: list) -> list:
    """Голоса с общими словами. Когда слогов меньше, чем нот, программа сливает повторённую ноту с предыдущей, и голоса
    с повторами в разных местах разошлись бы в словах. Поэтому повтор, который есть не у всех, сдвинут на сотую
    полутона: на слух та же нота, для программы — другая."""
    out = [[row[0]] for row in rows]
    for i in range(1, len(rows[0])):
        together = all(row[i][0] == row[i - 1][0] for row in rows)
        for row, notes in zip(rows, out):
            midi, beats = row[i]
            before = notes[-1][0]
            if together:
                midi = before
            elif midi == row[i - 1][0] == before:
                midi += 0.01
            notes.append((midi, beats))
    return out


def _over_and_over(notes: tuple, end: float) -> list:
    """Подпевка куплет за куплетом, ровно до доли ``end``."""
    out, now = [], 0.0
    for midi, beats in itertools.cycle(notes):
        if end - now < 1e-6:
            return out
        out.append((midi, min(beats, end - now)))
        now += beats


def _part(part: dict) -> Part:
    return Part(**{**part, "notes": tuple(_in_a_row(map(parse_notes, part.get("notes", ()))))})


def load_songs(base: Path) -> dict:
    """Песенник ``assets/songs.json``: ключ → :class:`Song`. Битый — ``ValueError``."""
    try:
        book = json.loads((base / "assets" / "songs.json").read_text(encoding="utf-8"))
        return {key: Song(title=song["title"], names=tuple(song["names"]), mood=song["mood"], bpm=float(song["bpm"]),
                          voice=song["voice"], phrases=tuple(parse_notes(line) for line in song["notes"]),
                          lines=tuple(song["lines"]), lang=song.get("lang", "en"), hint=song.get("hint", ""),
                          choir=tuple(_part(part) for part in song["choir"]), author=song.get("author", ""))
                for key, song in book.items()}
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"песенник не читается: {exc!r}") from exc


# ------------------------------------------------------------------ просьба словами

_VERBS = set("спой спойте спеть споешь споете споем напой напойте пропой пропойте исполни исполните".split())
#: Наполнители просьбы: по краям названия они не его часть.
_AROUND = set("а и ну ка но только ли же давай теперь пожалуйста прошу можешь сможешь мне нам ты вы песня песню песни "
              "песенка песенку химерой голосом еще раз снова опять заново последнюю повтори повторите одну другую "
              "другое любую".split())
_BODIES = {"мужским": "male", "женским": "female", "детским": "child"}
_CHOIR = "хором"
#: «Спой ещё раз», «эту же хором» — о последней песне.
_AGAIN = re.compile(r"\b(?:еще раз|снова|опять|заново|последнюю|(?:эту|ту) же|повтори(?:те)?)\b")
_THAT = {"эту", "ту", "ее", "же", "самую"}
_ANY = re.compile(r"\b(?:что|чего|какую|какое) (?:нибудь|угодно|хочешь|то|либо)\b")
#: Имена, под которыми живут разные песни: автор назван — сверяем и его («Колыбельная» Брамса — не Моцарта).
_GENRES = {"колыбельная", "колыбельную", "lullaby"}
#: Такая песня — к случаю: сама собой не выпадает.
_OCCASION = "поздравительная"


def _words(text: str) -> list:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


def _bare(text: str) -> str:
    """Название без наполнителей по краям: «ну-ка песню про Ёлочку!» → «про елочку»."""
    words = _words(text)
    while words and words[0] in _AROUND:
        del words[0]
    while words and words[-1] in _AROUND:
        del words[-1]
    return " ".join(words)


def _spellings(text: str) -> set:
    """Под какими именами искать названное: «Jingle Bells (Джингл белс)», «Калинка — русская народная»."""
    parts = [text, *re.split(r"[/()]", text)]
    heads = [re.split(r"[,:;]| [-–—] ", part)[0] for part in parts]
    return {_bare(part) for part in parts + heads} - {""}


def _akin(one: str, other: str) -> bool:
    """Одно слово в разных формах: «новогоднюю» и «новогодняя»."""
    return len(commonprefix((one, other))) >= max(3, max(len(one), len(other)) - 2)


def _related(one: str, other: str) -> bool:
    return any(_akin(word, near) for word in _words(one) for near in _words(other))


_UNITS = ("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать "
          "четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать").split()
_TENS = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
_HUNDREDS = "сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()
_THOUSANDS = ("тысяча, две тысячи, три тысячи, четыре тысячи, пять тысяч, шесть тысяч, семь тысяч, восемь тысяч, "
              "девять тысяч").split(", ")


def _in_words(number: str) -> str:
    """«1999» → «тысяча девятьсот девяносто девять». Длиннее четырёх цифр — по одной."""
    if len(number) > 4:
        return " ".join(_UNITS[int(digit)] for digit in number)
    left, words = int(number), []
    for size, names in ((1000, _THOUSANDS), (100, _HUNDREDS)):
        if left >= size:
            words.append(names[left // size - 1])
            left %= size
    if left >= 20:
        words.append(_TENS[left // 10 - 2])
        left %= 10
    if left or not words:
        words.append(_UNITS[left])
    return " ".join(words)


def _spelled(line: str) -> str:
    """Числа словами: на цифры программа отказывает, а второй попытки у модели нет."""
    return re.sub(r"[0-9]+", lambda number: _in_words(number[0]), line)


# ------------------------------------------------------------------ программа

#: Программа обязана сразу ответить, берётся ли за заказ (на колонке — 0,03 с). Ядро ждёт тул 3 с.
START_S = 2.0


class Render:
    """Заказ в работе: программа считает, готовый звук ждёт в трубе. Не взялась — ``ValueError`` её же словами."""

    def __init__(self, argv: list, order: str) -> None:
        #: последние слова программы: отчёт о счёте или причина сбоя
        self.report = ""
        self._proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        said: queue.Queue = queue.Queue()
        self._listener = threading.Thread(target=self._listen, args=(said,), daemon=True)
        self._listener.start()
        try:
            self._proc.stdin.write(order.encode("utf-8"))
            self._proc.stdin.close()
        except OSError:
            pass  # отказалась, не дочитав: причину она уже сказала
        answer = "программа пения молчит"
        try:
            answer = said.get(timeout=START_S) or answer
            self.seconds = float(json.loads(answer)["seconds"])
        except (queue.Empty, ValueError, TypeError, KeyError):
            self.stop()
            raise ValueError(answer) from None

    def _listen(self, said: queue.Queue) -> None:
        for line in self._proc.stderr:
            self.report = line.decode("utf-8", "replace").strip()
            said.put(self.report)
        said.put("")

    @property
    def patience(self) -> float:
        """Сколько ждать первого звука. На свободной колонке это доли секунды, но разговору песня уступает."""
        return 10 + self.seconds

    def read(self) -> bytes:
        """Следующий кусок звука (s16le, моно); пусто — песня кончилась или её остановили."""
        data = self._proc.stdout.read1(65536)
        if not data:
            self._listener.join(1.0)  # последние слова программы уже в трубе, а в ``report`` ещё могли не лечь
        return data

    def stop(self) -> None:
        if self._proc.poll() is not None:
            return
        self._proc.terminate()
        try:
            self._proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            self._proc.kill()


class Singer:
    """Голос CHIMERA: песенник, программа, которая его поёт, и память о спетом."""

    def __init__(self, program: Path, songs: dict) -> None:
        self.program, self.songs = program, songs
        #: последний заказ для «ещё раз»: песня, свои слова, голос, хором ли
        self.last: "tuple | None" = None
        #: спетые песни без повторов, последняя — в конце
        self.sung: list = []

    def find(self, piece: str, original: str = "", by: str = "") -> str:
        """Песня песенника, которую назвали; такой нет — «». Похожую не подставляем: 24.12 вместо токкаты Баха звучали
        «Коробейники»."""
        asked = _spellings(piece) | _spellings(original)
        for key, song in self.songs.items():
            same = asked & {_bare(name) for name in (song.title, *song.names)}
            if same and not (same <= _GENRES and by and not _related(by, song.author)):
                return key
        return ""

    def _fits(self, mood: str = "") -> list:
        """Песни, к которым подходит каждое слово просьбы. Без слов — все, кроме песен к случаю."""
        asked = _bare(mood).split()
        if not asked:
            return [key for key, song in self.songs.items() if _OCCASION not in song.mood]
        return [key for key, song in self.songs.items()
                if all(any(_akin(word, one) for one in _words(song.mood)) for word in asked)]

    def pick(self, mood: str = "", by: str = "") -> str:
        """Случайная из подходящих, кроме недавно спетых (24.12: «новогоднюю» — всякий раз «Ёлочка»)."""
        fits = [key for key in self._fits(mood) if not by or _related(by, self.songs[key].author)]
        recent = [key for key in reversed(self.sung) if key in fits][:len(fits) // 2]
        return random.choice([key for key in fits if key not in recent]) if fits else ""

    def choose(self, piece: str = "", original: str = "", by: str = "", mood: str = "", tune: str = "",
               own: bool = False) -> str:
        """Песня по словам модели. Названную — только её саму, нет такой — «». ``own`` — слова сочинены: «песня про
        кота» тогда не название, а повод взять любую мелодию."""
        key = self.find(piece, original, by)
        if key:
            return key
        if original or piece and (by or not own):
            return self.pick(piece or original, by)
        return tune if tune in self.songs else self.pick(mood) or self.pick()

    def asked(self, text: str) -> "tuple | None":
        """Просьба, понятная без модели: «спой ёлочку хором», «что-нибудь новогоднее», «ещё раз» → заказ для
        :meth:`sing`. Остальное («спой про кота») решает модель: слова ей придётся сочинить."""
        said = " ".join(_words(text))
        words = set(said.split())
        if not (words & _VERBS or words & {"повтори", "повторите"} and words & {"песню", "песенку"}):
            return None
        voice, choir = next((_BODIES[word] for word in _BODIES if word in words), ""), _CHOIR in words
        aside = _VERBS | set(_BODIES) | {_CHOIR}
        rest = _bare(" ".join(word for word in _ANY.sub(" ", said).split() if word not in aside))
        if _AGAIN.search(said) and set(rest.split()) <= _THAT:
            return self.last and (*self.last[:2], voice or self.last[2], choir or self.last[3])
        key = self.find(rest) or self.pick(rest)
        return (key, (), voice, choir) if key else None

    def missing(self, piece: str, mood: str = "") -> str:
        """Честный ответ вместо чужой песни — и что спеть можем."""
        name = textwrap.shorten(re.sub(r"[«»\"“”]", "", piece), 80, placeholder="…")
        # колыбельной Моцарта нет, а «Колыбельная» Брамса есть: её одноимённую не предлагаем
        others = {song.title for song in map(self.songs.get, self._fits(mood) or self._fits())
                  if _bare(song.title) != _bare(piece)}
        titles = [f"«{title}»" for title in random.sample(sorted(others), min(3, len(others)))]
        return f"Нот «{name}» у меня нет. Есть {', '.join(titles)}."

    def sing(self, key: str, lines=(), voice: str = "", choir: bool = False) -> "tuple[str, Render]":
        """Начать считать песню: её название и заказ в работе. Не споёт — ``ValueError`` с причиной."""
        if key not in self.songs:
            raise ValueError(f"такой мелодии нет: {key!r}")
        song = self.songs[key]
        lines = song.fitting(map(_spelled, lines))
        render = self._start(["sing"], json.dumps(song.order(lines, voice, choir), ensure_ascii=False))
        self.last = key, lines, voice, choir
        self.sung = [other for other in self.sung if other != key] + [key]
        return f"«{song.title}»" + " хором" * choir, render

    def say(self, text: str, voice: str = "") -> "tuple[str, Render]":
        """Начать считать речь CHIMERA."""
        return f"Химера говорит: {text}", self._start(["say", voice or "male"], _spelled(text))

    def _start(self, words: list, order: str) -> Render:
        # nice: ход модели и разговор важнее песни
        render = Render(["nice", "-n", "10", str(self.program), *words], order)
        if render.seconds > MAX_S:
            render.stop()
            raise ValueError(f"выходит {render.seconds:.0f} с, а предел {MAX_S:.0f}: нужно короче")
        return render


def _program(base: Path) -> Path:
    """Программа из комплекта колонки: тот самый файл, и на этом процессоре он запускается."""
    meta = station_chimera.load_profile(base).get("program") or {}
    path = base / "assets" / station_chimera.CLIPS_DIR / str(meta.get("file"))
    if not path.is_file():
        raise ValueError("программы пения нет в комплекте")
    if hashlib.sha256(path.read_bytes()).hexdigest() != meta.get("sha256"):
        raise ValueError("SHA256 программы пения не совпал с манифестом")
    path.chmod(0o755)  # обновление кладёт файлы без права запуска
    # без заказа программа называет свои команды и выходит с кодом 2
    code = subprocess.run([str(path)], stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode
    if code != 2:
        raise ValueError(f"программа пения не запускается: код {code}")
    return path


def open_singer(base: Path, log) -> "Singer | None":
    """Певец, если комплект цел. Нет — причина в логе, и ни модель, ни код о пении не говорят."""
    try:
        singer = Singer(_program(base), load_songs(base))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"🎵 пения нет: {exc}")
        return None
    log(f"🎵 CHIMERA готова петь, песен в песеннике: {len(singer.songs)}")
    return singer


# ------------------------------------------------------------------ тулы модели

SING_TOOL = "sing"
SAY_TOOL = "chimera_say"
SOUND_TOOL = "creature_sound"
TOOLS = (SING_TOOL, SAY_TOOL, SOUND_TOOL)

#: Кого изображает готовый клип комплекта.
CREATURES = {"птица": "bird.wav", "тюлень": "seal.wav", "слон": "elephant.wav", "аллигатор": "alligator.wav",
             "рык": "growl.wav"}

SINGING_FACTS = (
    "- SINGING: you have a singing voice of your own, «Химера» (CHIMERA) — a simulated throat that sings right on this "
    "speaker, without the internet. It is meant to sound odd and creaky, your owner loves it so: never apologise for "
    f"it. Asked to sing («спой», «напой»), call the `{SING_TOOL}` tool at once and say nothing yourself: the speaker "
    "announces the song, and when it has no notes for the one the person named, it says so and offers others. Never "
    "recite song words in your speech voice instead, and never sing another song in place of the named one. You sing "
    "alone or, when asked («хором»), as a whole choir. While you sing you hear nobody: the button on top stops the "
    "song. Singing is not playing music: «включи песню» still means a recording you do not have. «Скажи Химерой», "
    f"«голосом Химеры» — the `{SAY_TOOL}` tool; to imitate a creature — `{SOUND_TOOL}`.\n")


def _tune_line(key: str, song: Song) -> str:
    lines = "-".join(map(str, song.syllables()))
    return (f"{key} — «{song.title}», {song.mood}, {song.seconds():.0f} s, syllables per line {lines}"
            + (f" ({song.hint})" if song.hint else ""))


def tool_table(songs: dict) -> list:
    """Тулы в каталог ядра: имя, описание, параметры, класс и поле исхода с фразой колонки. Класс — действие: второго
    круга у модели нет, иначе готовая за секунду песня ждала бы её пояснений ещё десять (24.12)."""
    text = {"type": "string"}
    voice = {**text, "enum": list(VOICES), "description": "Whose voice. Omit for the usual one."}
    moods = sorted({word for song in songs.values() for word in song.mood.split(", ")})
    sing = ("Sing a song aloud with your own voice CHIMERA. Call it whenever the person asks you to sing, and say "
            "nothing yourself: the speaker finds the notes, announces the song and sings, or tells the person honestly "
            "that it has no notes for it. Pass the song the person NAMED, never a similar one instead. `words` — only "
            "when the person asks to make a song up or to sing about something or somebody: write them to one of the "
            "tunes below, a line per phrase of the tune, as many syllables as the tune has (one more or one less is "
            "fine), numbers spelled out; a separate «~» holds the syllable before it for one more note; more lines "
            f"than phrases — the tune starts over; {MAX_S:.0f} seconds at most. Tunes: "
            + "; ".join(_tune_line(*item) for item in songs.items()) + ".")
    say = ("Say a phrase with the voice CHIMERA: creaky, not quite human, hard to make out — that is the fun of it. "
           "Only when the person asks for this voice («скажи Химерой, что…», «голосом Химеры»); otherwise just speak. "
           "Do not repeat the phrase in your own voice.")
    sound = ("Play the cry of a creature, made by CHIMERA. Call it when the person asks you to imitate one («изобрази "
             "слона», «порычи»). It sounds at once, no words needed.")
    return [
        (SING_TOOL, sing, {"type": "object", "required": ["piece"], "properties": {
            "piece": {**text, "description": "Real title of the song the person named, slips of speech recognition put "
                      "right («джингл бэлс» — Jingle Bells, «братья марио» — Super Mario Bros). Empty when they named "
                      "none («спой что-нибудь», «новогоднюю», «про кота»)."},
            "original": {**text, "description": "The same title in its original language, if it is another one."},
            "by": {**text, "description": "Composer or performer of the named song, if you know."},
            "mood": {**text, "enum": moods, "description": "What kind of song, when none is named."},
            "words": {"type": "array", "items": text,
                      "description": "Your own words, a line per phrase of the tune. Omit to sing the song's own."},
            "tune": {**text, "enum": list(songs), "description": "The tune you wrote `words` to."},
            "voice": voice,
            "choir": {"type": "boolean", "description": "Several voices at once: a second voice or a canon, a bass, "
                      "humming, a beatbox. Only when the person asks for a choir («хором», «на голоса»). Its voices "
                      "are set, `voice` does not change them."}}}, "action.local", "say"),
        (SAY_TOOL, say, {"type": "object", "required": ["text"], "properties": {
            "text": {**text, "description": "What to say, numbers spelled out."}, "voice": voice}}, "action.local", ""),
        (SOUND_TOOL, sound, {"type": "object", "required": ["creature"], "properties": {
            "creature": {**text, "enum": list(CREATURES)}}}, "action.local", ""),
    ]


def _announced(song: Song, own: bool, choir: bool) -> str:
    """Что колонка говорит перед песней. Поздравление с чужим именем — та же песня, а не «слова мои»."""
    if own and not song.hint:
        return f"Мотив — «{song.title}», слова мои" + ", поём хором" * choir + "."
    words = random.choice(("Сейчас будет {}.", "Слушай: {}.", "Итак, {}."))
    return words.format(f"«{song.title}»" + ", хором" * choir)


def _told(say: str) -> tuple:
    """Человеку отвечает эта фраза, а не модель."""
    return True, {"status": "done", "say": say}


def _refuse(why: str) -> tuple:
    return False, {"status": "rejected", "detail": why}


def install_tools(stand, singer: Singer, base: Path, log) -> None:
    """Обработчики тулов. Динамик — ``stand.rbx_live``: песня считается сразу, а звучит после слов колонки."""

    def on_stage(tool):
        """Стенд без динамика (сухой прогон) не поёт."""
        def call(args: dict) -> tuple:
            live = getattr(stand, "rbx_live", None)
            return _refuse("динамика нет") if live is None else tool(live, args)
        return call

    def perform(live, start) -> str:
        """Начать считать и отдать динамику. Пусто — пошло, иначе — что ответить человеку."""
        if live.performing():
            return "Вторую песню спою, когда попросишь ещё раз."
        try:
            title, render = start()
        except (OSError, ValueError) as exc:
            log(f"🎵 не возьмусь: {exc}")
            return "Спеть это не получилось. Попроси другими словами."
        live.hold(title, render)
        log(f"🎵 {title}, {render.seconds:.0f} с — считаю")
        return ""

    def sing(live, args: dict) -> tuple:
        named = {name: str(args.get(name) or "").strip() for name in ("piece", "original", "by", "mood", "tune")}
        words = args.get("words") or []
        lines = [line for line in (words.splitlines() if isinstance(words, str) else map(str, words)) if line.strip()]
        key = singer.choose(**named, own=bool(lines))
        if not key:
            asked = named["piece"] or named["original"]
            log(f"🎵 нот нет: «{asked}»")
            return _told(singer.missing(asked, named["mood"]))
        choir = args.get("choir") is True
        trouble = perform(live, lambda: singer.sing(key, lines, _voice(args), choir))
        return _told(trouble or _announced(singer.songs[key], bool(lines), choir))

    def say(live, args: dict) -> tuple:
        trouble = perform(live, lambda: singer.say(str(args.get("text") or ""), _voice(args)))
        return _refuse(trouble) if trouble else (True, {"status": "done"})

    def sound(live, args: dict) -> tuple:
        try:
            path, _ = station_chimera.clip_file(base, CREATURES.get(str(args.get("creature")), ""))
        except ValueError as exc:
            log(f"CHIMERA не играет: {exc}")
            return _refuse("такого звука нет")
        live.clip(path)
        return True, {"status": "done"}

    for name, tool in zip(TOOLS, (sing, say, sound)):
        setattr(stand.tools, f"_t_{name}", on_stage(tool))


def _voice(args: dict) -> str:
    """Голос из просьбы модели; незнакомый — обычный: из-за голоса песню не срывать."""
    voice = str(args.get("voice") or "")
    return voice if voice in VOICES else ""
