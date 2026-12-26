"""Мелодия на колонке: ноты песенника, голоса хора и заказ программе пения (#5027)."""

from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass
from pathlib import Path

#: Длиннее не поём: пока колонка поёт, слышит она только своё имя.
MAX_S = 60.0
#: Голос → середина его удобного регистра, MIDI. Мелодия сдвигается к ней целиком: вне регистра голос почти не слышен.
VOICES = {"male": 56.0, "female": 67.5, "child": 72.0}
#: Где какой голос ещё слышен из маленького динамика, MIDI.
REACH = {"male": (39, 67), "female": (54, 79), "child": (65, 79)}
#: Уровень голоса программа делит на корень из числа голосов. Наш солист громче остальных, и без этой прибавки хор
#: выходил на 4 дБ тише одного голоса.
CHOIR_GAIN = 1.5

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
        """Свои слова не длиннее предела: лишние куплеты долой, а в одном куплете — лишние строки. Второй попытки у
        модели нет, а спеть короче лучше, чем отказать."""
        lines, verse = tuple(lines), len(self.phrases)
        while len(lines) > 1 and (_length(self._sung(lines)[0]) + self._canon()) * 60 / self.bpm > MAX_S - 2:
            lines = lines[:(len(lines) - 1) // verse * verse or -1]
        return lines

    def order(self, lines=(), voice: str = "", choir: bool = False) -> dict:
        """Заказ программе: слова и голос — свои, если не названы другие. У хора голоса всегда свои."""
        body, (notes, lines) = voice if voice and not choir else self.voice, self._sung(lines)
        sung = [midi for phrase in self.phrases for midi, _ in phrase if midi]
        solo = {"body": body, "transpose": round(VOICES[body] - (min(sung) + max(sung)) / 2), "notes": notes,
                "lines": lines, "lang": self.lang}
        return {"bpm": self.bpm, "parts": self._parts(solo)} if choir else {"bpm": self.bpm, **solo}

    def _sung(self, lines) -> tuple:
        """Что поёт солист: ``(ноты, строки)``. Чужие слова ложатся строка на фразу. А если в какую-то фразу строка не
        поместится — подряд: сколько слогов, на столько нот и фраз."""
        lines = [line for line in lines if _syllables(line)]
        if not lines:
            return _in_a_row(self._first(len(self.lines))), list(self.lines)
        phrases = list(map(_legato, self.phrases))
        rooms = [_room(phrase, 60 / self.bpm) for phrase in phrases]
        if not _fit(lines, rooms):
            lines = _dealt(_WORD.findall(" ".join(lines).replace("~", " ")), self.syllables(), rooms)
        return _in_a_row(itertools.islice(itertools.cycle(phrases), len(lines))), lines

    def _parts(self, solo: dict) -> list:
        """Хор: солист, голоса с теми же словами, подпевки и битбокс — пока не кончатся слова."""
        end = _length(solo["notes"]) + self._canon()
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

    def _first(self, count: int) -> tuple:
        """Столько фраз подряд, лишние — с начала мелодии. Начать её заново программа умеет и сама, но фразы она
        считает по паузам, а паузы бывают и внутри фразы."""
        return tuple(itertools.islice(itertools.cycle(self.phrases), count))


# ------------------------------------------------------------------ чужие слова

#: Нота не короче берёт и два слога. Последнюю программа делит неохотно: ей нужно вдвое больше.
_TWO_S = 0.4
#: Слог на глаз: гласная кириллицы, гласные латиницы подряд, буква любой другой азбуки.
_SOUND = r"(?:[аеёиоуыэюя]|[aeiouy]+|[^\W\d_a-zа-яё])"
_SYLLABLE = re.compile(rf"{_SOUND}|~", re.IGNORECASE)
#: Слово хоть с одним слогом. Предлог без гласной и тире — вместе со следующим.
_WORD = re.compile(rf"(?:(?!{_SOUND}).)*{_SOUND}\S*", re.IGNORECASE)


def _syllables(line: str) -> int:
    return len(_SYLLABLE.findall(line))


def _legato(phrase: tuple) -> tuple:
    """Фраза без пауз внутри, их допевает нота перед паузой: слово паузой не рвут."""
    last, out = max(i for i, (midi, _) in enumerate(phrase) if midi), []
    for i, (midi, beats) in enumerate(phrase):
        if midi or i > last or not out or not out[-1][0]:
            out.append((midi, beats))
        else:
            out[-1] = (out[-1][0], out[-1][1] + beats)
    return tuple(out)


def _room(phrase: tuple, beat_s: float) -> int:
    """Сколько слогов фраза возьмёт самое большее."""
    *before, last = [beats * beat_s for midi, beats in phrase if midi]
    return 1 + len(before) + sum(long >= _TWO_S for long in (*before, last / 2))


def _fit(lines: list, rooms: list) -> bool:
    return all(_syllables(line) <= room for line, room in zip(lines, itertools.cycle(rooms)))


def _dealt(words: list, notes: list, rooms: list) -> list:
    """Слова подряд по фразам, во фразе слогов — сколько нот: ``notes``, по кругу. Фраз берём столько, чтобы слова
    поместились."""
    ends = list(itertools.accumulate(map(_syllables, words)))
    for count in range(1, len(words) + 1):
        sung = list(itertools.islice(itertools.accumulate(itertools.cycle(notes)), count))
        lines, first = [], 0
        for left, total in zip(range(count - 1, -1, -1), sung):
            # фразе — самое малое слово, и по слову — оставшимся
            last = min(range(first + 1, len(words) - left + 1),
                       key=lambda k: abs(ends[k - 1] - ends[-1] * total / sung[-1]))
            lines.append(" ".join(map(str.strip, words[first:last])))
            first = last
        if sung[-1] >= ends[-1] and _fit(lines, rooms):
            break
    return lines


# ------------------------------------------------------------------ голоса


def _length(notes) -> float:
    """Сколько долей."""
    return sum(beats for _, beats in notes)


def _in_a_row(phrases) -> list:
    """Фразы одна за другой. Между ними пауза в ноль долей — вдох."""
    return [note for phrase in phrases for note in (*phrase, (0, 0))]


def _along(melody: list, pitches: tuple) -> list:
    """Второй голос: своя высота на каждой ноте куплета. Без высот — та же мелодия."""
    own = itertools.cycle([midi for midi, _ in pitches if midi] or [midi for midi, _ in melody if midi])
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
