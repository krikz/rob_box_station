"""«Угадай мелодию»: колонка играет кусок песни и молчит, что это, а человек называет её без имени колонки.

Судит код (ADR-0148): песни и то, как их зовут в народе, — в ``assets/player/melodies.txt``. Звук — полминуты, которые
даёт послушать магазин Apple: сперва двенадцать секунд, не узнали — дальше с того же места. Пока гадают, следующая уже
качается: в машине сеть медленная."""
from __future__ import annotations

import audioop
import difflib
import random
import re
import subprocess
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Callable, NamedTuple, Optional

import station_media
import station_opus
import station_stream
from station_words import ORDERS, akin, numeral, same, words_of

if TYPE_CHECKING:
    from station_games import Said

LIST, PROGRAM = "assets/player/melodies.txt", "assets/player/player"
#: Отсчётов в секунду у голоса колонки: кусок песни звучит в той же очереди. Байт в секунде.
RATE, SECOND = 24000, 48000
#: Первый кусок и следующие, с; остаток короче — песню сначала. Короче стольких секунд отрывок — не отрывок.
FIRST_S, MORE_S, REST_S, LEAST_S = 12, 9, 4, 8
#: Столько песен подряд не скачалось — сети нет. Дольше стольких секунд одну не ждём.
TRIES, WAIT_S = 3, 30.0
#: Название вертится на языке: столько ждать его без имени колонки, с.
PATIENCE_S = 20.0

_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|пожалуйста|мне|нам|с тобой"
         r"|со мной|с нами|я буду|мы будем|включи|начни) )*")
_WHAT = r"(?:мелоди(?:я|и|ю|й)|песн(?:я|и|ю)|песен)"
_ASKS = re.compile(
    rf"{_FILL}(?:(?:(?:сыгра\w+|(?:по)?игра\w+)(?: (?:со мной|с нами|еще))* )?(?:во? )?(?:игру )?"
    rf"(?:у|от)гад(?:ай|айте|ывай|ывать|аем|ываем|аю|айку)(?: мне| нам)?(?: \w+)? {_WHAT}"
    rf"|загад(?:ай|айте|ывай)(?: мне| нам)?(?: \w+)? {_WHAT}|музыкальн\w+ викторин\w+"
    r"|викторин\w+ (?:про|по) (?:песн\w+|музык\w+))(?P<which>(?: \w+){0,4})")
#: Как называют полки списка.
_SHELVES = (("мультик", re.compile(r"мульт|детск|сказ|сказоч")),
            ("новогодн", re.compile(r"новогод|новый год|елк|рождеств|зимн")),
            ("сейчас", re.compile(r"современн|новы[ехй]|нынешн|модн|тренд|сейчас|свеж")),
            ("взросл", re.compile(r"взросл|стар|наш\w+ молодост|ретро|класси|рок")))

_BESIDE = frozenset(
    "а и ну или же это этот эта может быть наверное наверно думаю кажется по моему мой ответ я мы знаю вроде точно "
    "конечно там песня песню песенка песенку мелодия называется тогда пусть будет скорее всего нет не да ой вспомнил "
    "вспомнила такая из мультика мультфильма фильма группа поет певец певица ее его".split())
_STOP = frozenset("хватит стоп надоело достаточно конец закончим закончили довольно".split())
_BESIDE_STOP = _BESIDE | frozenset("все больше буду хочу спасибо играть".split())
_GIVE_UP = frozenset("сдаюсь сдаемся ответ следующая следующую другую другая пропусти".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни помоги намек".split())
_MORE = frozenset("повтори еще раз снова дальше послушать слушать послушаем играй кусок кусочек давай".split())

_BEGIN = ("Слушай! Узнаешь песню — говори.", "Играю кусочек. Угадывай песню!")
_ASK = ("Что за песня?", "Как она называется?", "Узнаёшь песню?")
_RIGHT = ("Верно! Это {}.", "Точно, это {}!", "Правильно! Это {}.")
_NEXT = ("Слушай следующую.", "А теперь такая.", "Дальше вот эта.")
_MISS = ("Нет, не она. Слушай дальше.", "Не угадал. Вот ещё кусок.")


class Song(NamedTuple):
    """Строка списка. ``number`` — номер записи у Apple, ``store`` — в каком магазине, ``names`` — как ещё её зовут."""

    shelf: str
    store: str
    number: str
    title: str
    by: str
    names: tuple

    def told(self) -> str:
        return f"«{self.title}»" + (f", {self.by}" if self.by else "")


def songs(book: Path) -> list:
    """Список. Строка «= мультики» начинает полку, ``us:1820264150`` — номер в американском магазине."""
    shelf, found = "", []
    for line in book.read_text(encoding="utf-8").splitlines():
        if line.startswith("="):
            shelf = line.strip("= ").lower()
        elif line.strip() and not line.startswith("#"):
            number, title, by, names = (part.strip() for part in line.split("|"))
            store, _, number = number.rpartition(":")
            names = tuple(filter(None, map(str.strip, names.split(","))))
            found.append(Song(shelf, store or "ru", number, title, by, names))
    return found


def asked(text: str) -> Optional[str]:
    """Просят ли сыграть — и какую полку: «мультик», а не сказали — пусто. ``None`` — просят не об этом."""
    found = _ASKS.fullmatch(" ".join(words_of(text)))
    if found is None:
        return None
    return next((shelf for shelf, said in _SHELVES if said.search(found["which"] or found[0])), "")


def loader(program: str, log: Callable[[str], None], *, catalogue=station_media,
           run=subprocess.run) -> Callable[[Song], bytes]:
    """Чем добывать песню: ``program`` разбирает сжатый звук (``station_stream``). Отдаёт s16le моно 24 кГц, громкостью
    как голос."""

    def load(song: Song) -> bytes:
        with catalogue.fetch(catalogue.track(song.number, song.store)) as answer:
            packed = answer.read()
        try:
            blocks = run([program], input=packed, capture_output=True, timeout=WAIT_S).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise station_media.Gone(f"{song.told()}: {type(exc).__name__}") from exc
        step, head = station_stream.BLOCK, station_stream.HEAD
        sound = b"".join(blocks[at + head:at + step] for at in range(0, len(blocks), step))
        sound, _ = audioop.ratecv(sound, 2, 1, station_stream.RATE, RATE, None) if sound else (b"", None)
        if len(sound) < LEAST_S * SECOND:
            raise station_media.Gone(f"{song.told()}: звука на {len(sound) // SECOND} с")
        log(f"🎵 {song.told()}: {len(packed) // 1024} КБ, {len(sound) // SECOND} с")
        return station_opus.even(sound)

    return load


def _near(one: str, other: str) -> bool:
    """Одно слово: в другой форме или чуть иначе расслышанное — «мармиладный»."""
    return same(one, other) or akin(one, other) or (
        len(one) > 4 and difflib.SequenceMatcher(None, one, other).ratio() > 0.8)


def _says(bare: list, name: str) -> bool:
    """Звучит ли в ответе это имя: короткие слова не в счёт, а из строчки песни одно можно и забыть."""
    words = [word for word in words_of(name) if word not in _BESIDE] or words_of(name)
    strong = [word for word in words if len(word) > 3] or words
    missed = sum(not any(_near(word, said) for said in bare) for word in strong)
    return bool(strong) and missed <= (len(strong) > 3)


class Melodies:
    """Песня за песней, пока не скажут «хватит»."""

    over, called, patience = False, "в угадай мелодию", PATIENCE_S

    def __init__(self, found: list, reply, load: Callable[[Song], bytes], log: Callable[[str], None],
                 choose=random.choice) -> None:
        """``reply`` — :class:`station_games.Reply`, ``load`` — :func:`loader`."""
        self._left, self._reply, self._load, self._log, self._choose = list(found), reply, load, log, choose
        self._crew = ThreadPoolExecutor(1, "мелодия")
        self._song: Optional[Song] = None
        self._sound: Optional[Future] = None
        self._then: tuple = (None, None)  # следующая и её звук
        self._at = self._misses = self._hints = self.solved = self.played = 0
        self._singer = False

    def begin(self):
        return self._next(random.choice(_BEGIN))

    # ------------------------------------------------------------------ звук

    def _draw(self) -> tuple:
        """Вытянуть песню и начать качать."""
        if not self._left:
            return None, None
        song = self._choose(self._left)
        self._left.remove(song)
        return song, self._crew.submit(self._load, song)

    def piece(self) -> bytes:
        """Очередной кусок песни; звать в своём потоке. Не скачалась — другая: этой ещё никто не слышал. Не вышло и с
        ними — ``station_media.Offline``."""
        for left in reversed(range(TRIES)):
            try:
                sound = self._sound.result(WAIT_S * 2)
                break
            except Exception as exc:  # noqa: BLE001 — что бы ни случилось с этой, есть другие
                self._log(f"🎵 не скачалась: {type(exc).__name__}: {exc}")
                fresh = self._draw() if left and not self._at else (None, None)
                if fresh[0] is None:
                    self.over = True
                    raise station_media.Offline("песни не качаются") from exc
                self._song, self._sound = fresh
        self._at = 0 if len(sound) - self._at < REST_S * SECOND else self._at
        size = (FIRST_S if self._at == 0 else MORE_S) * SECOND
        start, self._at = self._at, min(len(sound), self._at + size)
        if self._then == (None, None):
            self._then = self._draw()
        return _soft(sound[start:self._at])

    def _listen(self, said: str):
        return self._reply(said, asks=True, plays=self.piece, then=random.choice(_ASK))

    def _next(self, said: str):
        self._song, self._sound = self._then if self._then[0] else self._draw()
        self._then = None, None
        if self._song is None:
            return self._end(f"{said.partition('.')[0]}. Песни кончились. ")
        self.played += 1
        self._at = self._misses = self._hints = 0
        self._singer = False
        return self._listen(said)

    # ------------------------------------------------------------------ ответы

    def take(self, said: "Said"):
        """Песня, певец, «подскажи», «ещё раз», «сдаюсь», «хватит» — или ``None``: сказали о другом."""
        words, bare = said.words, [word for word in words_of(said.text) if word not in _BESIDE]
        if bare and len(bare) < 9 and any(_says(bare, name) for name in (self._song.title, *self._song.names)):
            self.solved += 1
            return self._next(f"{random.choice(_RIGHT).format(self._song.told())} {random.choice(_NEXT)}")
        if words & _STOP and words <= _STOP | _BESIDE_STOP:
            self.played -= not self._misses  # последняя, на которую не отвечали, не в счёт
            return self._end(f"Это {self._song.told()}. ")
        gives_up = words & _GIVE_UP and words <= _GIVE_UP | _BESIDE | _MORE
        if gives_up or words >= {"не", "знаю"} or words >= {"не", "знаем"}:
            return self._told()
        if self._misses and words and words <= {"нет", "не"}:
            return self._told()
        if words & _HINT:
            return self._reply(self._hint(), asks=True)
        if words & _MORE and words <= _MORE | _BESIDE:
            return self._listen("Слушай.")
        if said.aside or not bare or len(bare) > 6 or bare[0] in ORDERS:
            return None
        singers = re.split(r" и |, | & ", self._song.by) if self._song.by and not self._singer else ()
        if any(_says(bare, one) for one in singers):
            self._singer = True
            return self._reply(f"Верно, {self._song.by}! А песня как называется?", asks=True)
        return self._missed()

    def _missed(self):
        self._misses += 1
        if self._misses > 2:
            return self._told("Нет. ")
        return self._listen(random.choice(_MISS) if self._misses == 1 else f"Нет. {self._hint()} Слушай дальше.")

    def _told(self, before: str = ""):
        return self._next(f"{before}Это {self._song.told()}. {random.choice(_NEXT)}")

    def _hint(self) -> str:
        """Сперва — кто поёт, потом первая буква и сколько слов, а дальше — предложить сдаться."""
        self._hints += 1
        words = words_of(self._song.title)
        if self._hints == 1 and self._song.by:
            return f"Поёт {self._song.by}."
        if self._hints < 3 and re.match("[а-я]", words[0]):
            count = f", слов — {numeral(len(words))}" if len(words) > 1 else ""
            return f"Начинается на букву «{words[0][0].upper()}»{count}."
        return "Могу сказать: скажи «сдаюсь»."

    def _end(self, before: str):
        self.over = True
        self._crew.shutdown(wait=False, cancel_futures=True)
        if not self.solved:
            return self._reply(f"{before}Хорошо, хватит песен.")
        played, solved = numeral(self.played, she=True), numeral(self.solved, she=True)
        return self._reply(f"{before}Песен было {played}, угадано — {solved}.",
                           "won" if self.solved * 2 > self.played else "")


def _soft(sound: bytes, steps: int = 20) -> bytes:
    """Края куска — плавно, по десятой секунды: обрыв посреди ноты щёлкает."""
    size = SECOND // 10 // steps // 2 * 2
    if len(sound) < 4 * steps * size:
        return sound
    rise = [audioop.mul(sound[at * size:(at + 1) * size], 2, at / steps) for at in range(steps)]
    tail = sound[-steps * size:]
    fall = [audioop.mul(tail[at * size:(at + 1) * size], 2, 1 - at / steps) for at in range(steps)]
    return b"".join((*rise, sound[steps * size:-steps * size], *fall))


def maker(base: Path, log: Callable[[str], None]) -> Optional[Callable]:
    """Начать игру: полка списка, :class:`station_games.Reply` и чем тянуть → :class:`Melodies`. Нет списка —
    ``None``."""
    book = base / LIST
    if not book.exists():
        return None

    def begin(shelf: str, reply, choose) -> Melodies:
        found = songs(book)
        chosen = [song for song in found if song.shelf.startswith(shelf)] or found
        return Melodies(chosen, reply, loader(str(base / PROGRAM), log), log, choose)

    return begin
