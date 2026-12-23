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
import re
import subprocess
import threading
from dataclasses import dataclass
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
    mood: str
    bpm: float
    voice: str
    phrases: tuple  # фразы мелодии, между ними голос берёт дыхание
    lines: tuple  # строка на фразу, слог на ноту; отдельный «~» тянет гласную на следующую ноту
    lang: str = "en"  # как читать латиницу
    hint: str = ""  # что модели знать о словах
    choir: tuple = ()  # голоса рядом с солистом

    def syllables(self) -> list:
        """Сколько слогов помещается в каждую строку."""
        return [sum(1 for midi, _ in phrase if midi) for phrase in self.phrases]

    def seconds(self) -> float:
        """Длина одного куплета."""
        return sum(beats for phrase in self.phrases for _, beats in phrase) * 60 / self.bpm

    def order(self, lines=(), voice: str = "", choir: bool = False) -> dict:
        """Заказ программе: слова и голос — свои, если не названы другие. У хора голоса всегда свои."""
        body = voice if voice and not choir else self.voice
        sung = [midi for phrase in self.phrases for midi, _ in phrase if midi]
        solo = {"body": body, "transpose": round(VOICES[body] - (min(sung) + max(sung)) / 2),
                "notes": _in_a_row(self.phrases), "lines": list(lines or self.lines), "lang": self.lang}
        return {"bpm": self.bpm, "parts": self._parts(solo)} if choir else {"bpm": self.bpm, **solo}

    def _parts(self, solo: dict) -> list:
        """Хор: солист, голоса с теми же словами, подпевки и битбокс — пока не кончатся слова."""
        end = self._words_end(solo["lines"]) + max((part.after for part in self.choir if not part.beat), default=0)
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

    def _words_end(self, lines: list) -> float:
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
                          choir=tuple(_part(part) for part in song["choir"]))
                for key, song in book.items()}
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError(f"песенник не читается: {exc!r}") from exc


# ------------------------------------------------------------------ просьба словами

_VERBS = {"спой", "спойте", "напой", "пропой", "исполни"}
_AROUND = {"а", "ну", "ка", "давай", "теперь", "пожалуйста", "мне", "нам", "песню", "песенку", "химерой", "голосом"}
_BODIES = {"мужским": "male", "женским": "female", "детским": "child"}
_CHOIR = "хором"


def _words(text: str) -> list:
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


def song_command(text: str, songs: dict) -> "tuple[str, str, bool] | None":
    """«Спой нам ёлочку детским голосом» → ключ песни, голос и хором ли. Остальное («спой про кота») решает модель:
    слова ей придётся сочинить."""
    words = _words(text)
    if not _VERBS & set(words):
        return None
    voice = next((_BODIES[word] for word in words if word in _BODIES), "")
    asked = [word for word in words if word not in _VERBS | _AROUND | set(_BODIES) | {_CHOIR}]
    key = next((key for key, song in songs.items() if asked in map(_words, song.names)), None)
    return key and (key, voice, _CHOIR in words)


# ------------------------------------------------------------------ программа

#: Программа обязана сразу ответить, берётся ли за заказ (на колонке — 0,03 с).
START_S = 3.0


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
    """Голос CHIMERA: песенник и программа, которая его поёт."""

    def __init__(self, program: Path, songs: dict) -> None:
        self.program, self.songs = program, songs

    def sing(self, key: str, lines=(), voice: str = "", choir: bool = False) -> "tuple[str, Render]":
        """Начать считать песню: её название и заказ в работе. Не споёт — ``ValueError`` с причиной."""
        if key not in self.songs:
            raise ValueError(f"такой мелодии нет: {key!r}")
        song = self.songs[key]
        order = json.dumps(song.order(lines, _body(voice), choir), ensure_ascii=False)
        return f"«{song.title}»" + " хором" * choir, self._start(["sing"], order)

    def say(self, text: str, voice: str = "") -> "tuple[str, Render]":
        """Начать считать речь CHIMERA."""
        return f"Химера говорит: {text}", self._start(["say", _body(voice) or "male"], text)

    def _start(self, words: list, order: str) -> Render:
        # nice: ход модели и разговор важнее песни
        render = Render(["nice", "-n", "10", str(self.program), *words], order)
        if render.seconds > MAX_S:
            render.stop()
            raise ValueError(f"выходит {render.seconds:.0f} с, а предел {MAX_S:.0f}: нужно короче")
        return render


def _body(voice: str) -> str:
    if voice and voice not in VOICES:
        raise ValueError(f"голоса {voice!r} нет, есть {', '.join(VOICES)}")
    return voice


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
    f"it. Asked to sing («спой», «напой»), call the `{SING_TOOL}` tool and never recite song words in your speech "
    "voice instead. A song that is not in the tool's list you cannot sing: say so and offer to sing one from the list, "
    "with words about what the person asked. You sing alone or, when asked («хором»), as a whole choir. While you sing "
    "you hear nobody: the button on top stops the song. Singing is not playing music: «включи песню» still means a "
    f"recording you do not have. «Скажи Химерой», «голосом Химеры» — the `{SAY_TOOL}` tool; to imitate a creature — "
    f"`{SOUND_TOOL}`.\n")


def _tune_line(key: str, song: Song) -> str:
    lines = "-".join(map(str, song.syllables()))
    return (f"{key} — «{song.title}», {song.mood}, {song.seconds():.0f} s, syllables per line {lines}"
            + (f" ({song.hint})" if song.hint else ""))


def tool_table(songs: dict) -> list:
    """Имя, описание и параметры каждого тула — в каталог ядра."""
    voice = {"type": "string", "enum": list(VOICES), "description": "Whose voice. Omit for the usual one."}
    sing = ("Sing a song aloud with your own voice CHIMERA. Call it whenever the person asks you to sing. Pick a tune "
            "that fits the mood and either leave `words` out (the tune's own words) or write new ones — when the "
            "person asks for a song about something or somebody. Words: one line per phrase of the tune, as many "
            "syllables as the tune has (one more or one less is fine), numbers spelled out; a separate «~» holds the "
            f"syllable before it for one more note; more lines than phrases — the tune starts over; {MAX_S:.0f} "
            "seconds at most. The song begins by itself after your reply, so reply with one short phrase («Сейчас "
            "спою») and do not repeat the words. Tunes: "
            + "; ".join(_tune_line(*item) for item in songs.items()) + ".")
    say = ("Say a phrase with the voice CHIMERA: creaky, not quite human, hard to make out — that is the fun of it. "
           "Only when the person asks for this voice («скажи Химерой, что…», «голосом Химеры»); otherwise just speak. "
           "After the tool do not repeat the phrase.")
    sound = ("Play the cry of a creature, made by CHIMERA. Call it when the person asks you to imitate one («изобрази "
             "слона», «порычи»). It sounds at once; add one short phrase or nothing.")
    return [
        (SING_TOOL, sing, {"type": "object", "required": ["tune"], "properties": {
            "tune": {"type": "string", "enum": list(songs)},
            "words": {"type": "array", "items": {"type": "string"},
                      "description": "Your own words, a line per phrase of the tune. Omit to sing the tune's own."},
            "voice": voice,
            "choir": {"type": "boolean", "description": "Several voices at once: a second voice or a canon, a bass, "
                      "humming, a beatbox. Only when the person asks for a choir («хором», «на голоса»). Its voices "
                      "are set, `voice` does not change them."}}}),
        (SAY_TOOL, say, {"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string", "description": "What to say, numbers spelled out."}, "voice": voice}}),
        (SOUND_TOOL, sound, {"type": "object", "required": ["creature"], "properties": {
            "creature": {"type": "string", "enum": list(CREATURES)}}}),
    ]


def _refuse(why: str) -> tuple:
    return False, {"status": "rejected", "detail": why}


def install_tools(stand, singer: Singer, base: Path, log) -> None:
    """Обработчики тулов. Динамик — ``stand.rbx_live``: песня считается сразу, а звучит после реплики модели."""

    def perform(start) -> tuple:
        live = getattr(stand, "rbx_live", None)
        if live is None:
            return _refuse("динамика нет")
        if live.performing():
            return _refuse("уже пою, вторая песня — когда закончится эта")
        try:
            title, render = start()
        except (OSError, ValueError) as exc:
            log(f"🎵 не возьмусь: {exc}")
            return _refuse(str(exc))
        live.hold(title, render)
        log(f"🎵 {title}, {render.seconds:.0f} с — считаю")
        return True, {"status": "started", "title": title, "seconds": round(render.seconds),
                      "note": "зазвучит само после твоей реплики; скажи одну короткую фразу и не повторяй слов"}

    def sing(args: dict) -> tuple:
        words = args.get("words") or []
        lines = words.splitlines() if isinstance(words, str) else [str(line) for line in words]
        return perform(lambda: singer.sing(str(args.get("tune") or ""), [line for line in lines if line.strip()],
                                           str(args.get("voice") or ""), args.get("choir") is True))

    def say(args: dict) -> tuple:
        return perform(lambda: singer.say(str(args.get("text") or ""), str(args.get("voice") or "")))

    def sound(args: dict) -> tuple:
        live = getattr(stand, "rbx_live", None)
        if live is None:
            return _refuse("динамика нет")
        try:
            path, _ = station_chimera.clip_file(base, CREATURES.get(str(args.get("creature")), ""))
        except ValueError as exc:
            log(f"CHIMERA не играет: {exc}")
            return _refuse("такого звука нет")
        live.clip(path)
        return True, {"status": "playing", "note": "звук уже идёт; одна короткая фраза или ничего"}

    stand.tools._t_sing, stand.tools._t_chimera_say, stand.tools._t_creature_sound = sing, say, sound
