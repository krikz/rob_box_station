"""Пение CHIMERA на колонке: песенник, библиотека мелодий, заказ программе и тулы модели (#5027).

Голос считает программа ``assets/chimera/chimera-live`` (исходники — ``tools/chimera_live``): это модель горла, а не
записи, поэтому она споёт любые слова и без сети. Заказ ей — на вход, звук — из трубы, пока считается остальное.

Шифу 23.12: «Если технически химеру можем то ставим на колонке чтоб она нам пела».
"""

from __future__ import annotations

import hashlib
import json
import queue
import random
import re
import subprocess
import textwrap
import threading
import time
from pathlib import Path

from station_library import Library, open_library
from station_tune import MAX_S, VOICES, Song, load_songs
from station_words import TENS, UNITS, akin, alike, words_of

#: Частота звука программы.
RATE = 16000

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
#: Только что спела, и говорят о том же: «ещё одну», «давай другую» — и «ещё раз», «на бис» без слова «спой».
_ONE_MORE = re.compile(r"(?:(?:а|и|ну|ка|давай|теперь|можно|хочу|хотим) )*(?:еще|другую|следующую|новую)"
                       r"(?: (?:одну|другую|песню|песенку|что нибудь|какую нибудь|давай|пожалуйста))*")
_ENCORE = re.compile(r"(?:(?:а|и|ну|ка|давай|теперь|можно|хочу|хотим|на) )*"
                     r"(?:бис|еще раз|еще разок|снова|опять|заново|повтори(?:те)?)"
                     r"(?: (?:ее|эту|ту же|хором|пожалуйста))*")
#: Столько после песни они ещё о ней.
NEAR_S = 600.0
_ANY = re.compile(r"\b(?:что|чего|какую|какое) (?:нибудь|угодно|хочешь|то|либо)\b")
#: Имена, под которыми живут разные песни: автор назван — сверяем и его («Колыбельная» Брамса — не Моцарта).
_GENRES = {"колыбельная", "колыбельную", "lullaby"}
#: Такая песня — к случаю: сама собой не выпадает.
_OCCASION = "поздравительная"
#: Какой песней будить, если её не назвали, и за сколько секунд она набирает полную громкость.
_WAKING, RISE_S = "весёлая", 15.0


def _bare(text: str) -> str:
    """Название без наполнителей по краям: «ну-ка песню про Ёлочку!» → «про елочку»."""
    words = words_of(text)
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


def _related(one: str, other: str) -> bool:
    return any(akin(word, near) for word in words_of(one) for near in words_of(other))


_HUNDREDS = "сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()
_THOUSANDS = ("тысяча, две тысячи, три тысячи, четыре тысячи, пять тысяч, шесть тысяч, семь тысяч, восемь тысяч, "
              "девять тысяч").split(", ")


def _in_words(number: str) -> str:
    """«1999» → «тысяча девятьсот девяносто девять». Длиннее четырёх цифр — по одной."""
    if len(number) > 4:
        return " ".join(UNITS[int(digit)] for digit in number)
    left, words = int(number), []
    for size, names in ((1000, _THOUSANDS), (100, _HUNDREDS)):
        if left >= size:
            words.append(names[left // size - 1])
            left %= size
    if left >= 20:
        words.append(TENS[left // 10 - 2])
        left %= 10
    if left or not words:
        words.append(UNITS[left])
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
        #: громкость сейчас: растёт до полной, если песню попросили начать тише (:meth:`rise`)
        self._gain = 1.0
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
        return data if self._gain == 1.0 else self._quieter(data)

    def rise(self, gain: float) -> None:
        """Начать с этой громкости и прибавлять, пока не станет полной: песня будит, а не пугает."""
        self._gain, self._step = gain, (1.0 - gain) / (2 * RATE * RISE_S)

    def _quieter(self, data: bytes) -> bytes:
        import audioop  # noqa: PLC0415  (в 3.12 ещё есть, как и в station_host)

        data += self._proc.stdout.read(len(data) % 2)  # отсчёт мог прийти половиной
        out = []
        for start in range(0, len(data), RATE // 10):  # шаг — 50 мс: ступенек не слышно
            piece = data[start:start + RATE // 10]
            out.append(audioop.mul(piece, 2, self._gain))
            self._gain = min(1.0, self._gain + len(piece) * self._step)
        return b"".join(out)

    def stop(self) -> None:
        if self._proc.poll() is not None:
            return
        self._proc.terminate()
        try:
            self._proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            self._proc.kill()


class Singer:
    """Голос CHIMERA: песенник, библиотека мелодий, программа, которая их поёт, и память о спетом."""

    def __init__(self, program: Path, songs: dict, library: "Library | None" = None) -> None:
        self.program, self.songs, self.library = program, songs, library
        #: последний заказ для «ещё раз»: песня, свои слова, голос, хором ли
        self.last: "tuple | None" = None
        #: спетые песни без повторов, последняя — в конце
        self.sung: list = []
        #: умеет ли колонка включить саму песню: нот нет — предложит её
        self.plays = False
        #: когда спела — пока не заговорили о другом — и какую просили: «новогоднюю»
        self._near, self._kind = float("-inf"), ""

    def song(self, key: str) -> Song:
        """Песня по ключу. У мелодии из библиотеки ключ — её номер."""
        if key in self.songs:
            return self.songs[key]
        if self.library is None or not key.isdigit():
            raise ValueError(f"такой мелодии нет: {key!r}")
        return self.library.song(int(key))

    def find(self, piece: str, original: str = "", by: str = "") -> str:
        """Песня, которую назвали: своя, со словами, а нет — из библиотеки. Никакой нет — «». Похожую не подставляем:
        24.12 вместо токкаты Баха звучали «Коробейники»."""
        number = self._in_book(piece, original, by) or self.library and self.library.find((piece, original), by)
        return str(number or "")

    def _in_book(self, piece: str, original: str = "", by: str = "") -> str:
        asked = _spellings(piece) | _spellings(original)
        for key, song in self.songs.items():
            same = asked & {_bare(name) for name in (song.title, *song.names)}
            if same and not (same <= _GENRES and by and not _related(by, song.author)):
                return key
        return ""

    def _fits(self, mood: str = "", by: str = "") -> tuple:
        """Песни, к которым подходят и автор, и каждое слово просьбы: ``(свои, самые известные из библиотеки)``. Без
        слов — все, кроме песен к случаю."""
        asked = _bare(mood).split()

        def suits(words: str) -> bool:
            if not asked:
                return _OCCASION not in words
            return all(any(akin(word, one) for one in words_of(words)) for word in asked)

        own = [key for key, song in self.songs.items() if suits(song.mood) and (not by or _related(by, song.author))]
        if self.library is None:
            return own, []
        moods = [number for number, words in self.library.moods.items() if suits(words)]
        return own, [str(number) for number in self.library.popular(moods, by)]

    def pick(self, mood: str = "", by: str = "") -> str:
        """Случайная из подходящих, кроме недавно спетых (24.12: «новогоднюю» — всякий раз «Ёлочка»). Своя, со словами,
        и мелодия из библиотеки выпадают поровну, хотя мелодий много больше."""
        fits = self._fits(mood, by)
        known = {key for keys in fits for key in keys}
        recent = [key for key in reversed(self.sung) if key in known][:len(known) // 2]
        fresh = [[key for key in keys if key not in recent] for keys in fits]
        return random.choice(random.choice(list(filter(None, fresh)))) if known else ""

    def choose(self, piece: str = "", original: str = "", by: str = "", mood: str = "", tune: str = "",
               own: bool = False) -> str:
        """Песня по словам модели. Названную — только её саму, нет такой — «». ``own`` — слова сочинены: «песня про
        кота» тогда не название, а повод взять любую мелодию."""
        key = self.find(piece, original, by)
        if key:
            return key
        if original or piece and (by or not own):
            named = piece or original
            whose = self.library and self.library.is_author(named, by)  # «из Моцарта» модель отдаёт и названием
            return self.pick(named, by) or (self.pick("", named) if whose else "")
        if by and not own:  # «что-нибудь из Нирваны»
            return self.pick(mood, by) or self.pick("", by)
        return tune if tune in self.songs else self.pick(mood) or self.pick()

    def meant(self, named: str) -> str:
        """Песня по словам в любом падеже: «калинкой», «тихой ночью» — своя, «новогодней» — любая такая. Не понятно —
        «»."""
        words = words_of(named)
        own = (key for key, song in self.songs.items()
               if any(alike(words, words_of(name)) for name in (song.title, *song.names)))
        return next(own, "") or self.pick(named)

    def wake(self, key: str, gain: float) -> "tuple[str, Render]":
        """Начать считать песню, которая будит: хором, с громкости ``gain`` и всё громче. Не назвали какую или её больше
        нет (библиотеку сменили) — весёлая, и всякий раз другая."""
        try:
            self.song(key)
        except ValueError:
            key = self.pick(_WAKING) or self.pick()
        title, render = self.sing(key, choir=True)
        render.rise(gain)
        return title, render

    def asked(self, text: str) -> "tuple | None":
        """Просьба, понятная без модели: «спой ёлочку хором», «что-нибудь новогоднее», «ещё раз» → заказ для
        :meth:`sing`. Остальное («спой про кота») решает модель: слова ей придётся сочинить."""
        said = " ".join(words_of(text))
        words, near = set(said.split()), time.monotonic() - self._near < NEAR_S
        self._near = float("-inf")  # споёт — отметит снова
        voice, choir = next((_BODIES[word] for word in _BODIES if word in words), ""), _CHOIR in words
        if near and self.last and _ENCORE.fullmatch(said):
            return (*self.last[:2], self.last[2], choir or self.last[3])
        if near and self.last and _ONE_MORE.fullmatch(said):
            key = self.pick(self._kind) or self.pick()
            return key, (), "", self.last[3]
        if not (words & _VERBS or words & {"повтори", "повторите"} and words & {"песню", "песенку"}):
            return None
        aside = _VERBS | set(_BODIES) | {_CHOIR}
        rest = _bare(" ".join(word for word in _ANY.sub(" ", said).split() if word not in aside))
        if _AGAIN.search(said) and set(rest.split()) <= _THAT:
            return self.last and (*self.last[:2], voice or self.last[2], choir or self.last[3])
        key = self._in_book(rest) or self.pick(rest)
        if key:
            self._kind = "" if self._in_book(rest) else rest
        return (key, (), voice, choir) if key else None

    def missing(self, piece: str, mood: str = "") -> str:
        """Честный ответ вместо чужой песни — и что спеть можем."""
        name = textwrap.shorten(re.sub(r"[«»\"“”]", "", piece), 80, placeholder="…")
        others = sum(self._fits(mood), []) or sum(self._fits(), [])
        titles = []
        for key in random.sample(others, len(others)):
            title = self.song(key).title
            # колыбельной Моцарта нет, а «Колыбельная» Брамса есть: её одноимённую не предлагаем
            if _bare(title) not in map(_bare, (piece, *titles)):
                titles.append(title)
            if len(titles) == 3:
                break
        others = ", ".join(f"«{title}»" for title in titles)
        if self.plays:  # 28.12 «Coffin Dance» просили пять раз подряд — и спеть, и включить
            return f"Нот «{name}» у меня нет, но саму песню включить могу: скажи «включи её». А спеть — {others}."
        return f"Нот «{name}» у меня нет. Есть {others}."

    def sing(self, key: str, lines=(), voice: str = "", choir: bool = False) -> "tuple[str, Render]":
        """Начать считать песню: её название и заказ в работе. Не споёт — ``ValueError`` с причиной."""
        song = self.song(key)
        lines = song.fitting(map(_spelled, lines))
        render = self._start(["sing"], json.dumps(song.order(lines, voice, choir), ensure_ascii=False))
        self.last, self._near = (key, lines, voice, choir), time.monotonic()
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
    meta = json.loads((base / "assets" / "chimera.json").read_text(encoding="utf-8"))["program"]
    path = base / "assets" / "chimera" / meta["file"]
    if not path.is_file():
        raise ValueError("программы пения нет в комплекте")
    if hashlib.sha256(path.read_bytes()).hexdigest() != meta["sha256"]:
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
        singer = Singer(_program(base), load_songs(base), open_library(base, log))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"🎵 пения нет: {exc}")
        return None
    log(f"🎵 CHIMERA готова петь, песен в песеннике: {len(singer.songs)}"
        + (f", мелодий в библиотеке: {singer.library.size}" if singer.library else ""))
    return singer


# ------------------------------------------------------------------ тулы модели

SING_TOOL = "sing"
SAY_TOOL = "chimera_say"
TOOLS = (SING_TOOL, SAY_TOOL)

#: С этих слов просят Химеру сказать. Без них тула у модели нет.
SAY_WORDS = ("химер", "скрипуч")

SINGING_FACTS = (
    "- SINGING: you have a singing voice of your own, «Химера» (CHIMERA) — a simulated throat that sings right on this "
    "speaker, without the internet. It is meant to sound odd and creaky, your owner loves it so: never apologise for "
    f"it. Asked to sing («спой», «напой»), call the `{SING_TOOL}` tool at once and say nothing yourself: the speaker "
    "announces the song, and when it has no notes for the one the person named, it says so and offers others. Never "
    "recite song words in your speech voice instead, and never sing another song in place of the named one. You sing "
    "alone or, when asked («хором»), as a whole choir. Singing is not playing music: «включи песню» means the "
    "recording, not your voice. «Поздравь …» asks for your warm words, not for a song: the birthday song is only for a "
    "birthday, never for the New Year. "
    f"«Скажи Химерой», «голосом Химеры» — the `{SAY_TOOL}` tool.\n")


def _tune_line(key: str, song: Song) -> str:
    lines = "-".join(map(str, song.syllables()))
    return (f"{key} — «{song.title}», {song.mood}, {song.seconds():.0f} s, syllables per line {lines}"
            + (f" ({song.hint})" if song.hint else ""))


def _library_line(library: "Library | None") -> str:
    """Что модели знать о библиотеке мелодий."""
    if library is None:
        return ""
    return (f"It has the notes of {library.size} well-known pieces: classics, film, series, cartoon and game themes, pop "
            "and rock hits, carols, folk songs and anthems of many countries — and sings them without words («да-ба-дам»)"
            ", because it only has their notes. Your own `words` go to such a tune too: name it in `piece`, any lines "
            "will fit. ")


def tool_table(songs: dict, library: "Library | None" = None) -> list:
    """Тулы в каталог ядра: имя, описание, параметры, класс и поле исхода с фразой колонки. Класс — действие: второго
    круга у модели нет, иначе готовая за секунду песня ждала бы её пояснений ещё десять (24.12)."""
    text = {"type": "string"}
    voice = {**text, "enum": list(VOICES), "description": "Whose voice. Omit for the usual one."}
    known = [song.mood for song in songs.values()] + list(library.moods.values() if library else ())
    moods = sorted({word for words in known for word in words.split(", ")} - {""})
    sing = ("Sing a song aloud with your own voice CHIMERA. Call it whenever the person asks you to sing, and say "
            "nothing yourself: the speaker finds the notes, announces the song and sings, or tells the person honestly "
            "that it has no notes for it. " + _library_line(library) +
            "Pass the song the person NAMED, never a similar one instead. `words` — only "
            "when the person asks to make a song up or to sing about something or somebody: write them to one of the "
            "tunes below, a line per phrase of the tune, as many syllables as the tune has (one more or one less is "
            "fine), numbers spelled out; a separate «~» holds the syllable before it for one more note; more lines "
            f"than phrases — the tune starts over; {MAX_S:.0f} seconds at most. Tunes: "
            + "; ".join(_tune_line(*item) for item in songs.items()) + ".")
    say = ("Say a phrase with the voice CHIMERA: creaky, not quite human, hard to make out — that is the fun of it. "
           "Only when the person asks for this voice («скажи Химерой, что…», «голосом Химеры»); otherwise just speak. "
           "Do not repeat the phrase in your own voice.")
    return [
        (SING_TOOL, sing, {"type": "object", "properties": {  # свои слова она поёт и без имени песни
            "piece": {**text, "description": "Real title of the song the person named, slips of speech recognition put "
                      "right («джингл бэлс» — Jingle Bells, «братья марио» — Super Mario Bros). Omit when they named "
                      "none («спой что-нибудь», «новогоднюю», «про кота»)."},
            "original": {**text, "description": "The same title in its original language, if it is another one."},
            "by": {**text, "description": "Composer or performer of the named song, if you know, spelled in Latin "
                   "letters (Tchaikovsky, Nirvana). Alone, without `piece`, — any song of theirs."},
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


def install_tools(stand, singer: Singer, log) -> None:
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
            asked = named["piece"] or named["original"] or named["by"]
            log(f"🎵 нот нет: «{asked}»")
            return _told(singer.missing(asked, named["mood"]))
        choir = args.get("choir") is True
        trouble = perform(live, lambda: singer.sing(key, lines, _voice(args), choir))
        return _told(trouble or _announced(singer.song(key), bool(lines), choir))

    def say(live, args: dict) -> tuple:
        trouble = perform(live, lambda: singer.say(str(args.get("text") or ""), _voice(args)))
        return _refuse(trouble) if trouble else (True, {"status": "done"})

    for name, tool in zip(TOOLS, (sing, say)):
        setattr(stand.tools, f"_t_{name}", on_stage(tool))


def _voice(args: dict) -> str:
    """Голос из просьбы модели; незнакомый — обычный: из-за голоса песню не срывать."""
    voice = str(args.get("voice") or "")
    return voice if voice in VOICES else ""
