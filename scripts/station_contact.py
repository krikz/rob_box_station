"""«Играем в контакт»: колонка загадала слово и открывает его по букве — за каждый контакт игроков.

Игра голосом, без экрана, для двоих и больше: в машине, в очереди, на диване. Первая буква известна всем. Один объясняет
остальным любое другое слово на неё, не называя его; кто понял, кричит «контакт»; колонка считает до трёх, и слово
говорят хором. Одно и то же — открывает следующую букву. Колонка мешает: бывает, сама догадается, о чём речь, и тогда
объяснять нужно другое. Слово, буквы и правила держит код (ADR-0148), модель нужна только догадываться."""
from __future__ import annotations

import random
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import station_deepseek
from station_name import distance
from station_offline import PHRASES
from station_words import ORDERS, numeral, same, words_of

if TYPE_CHECKING:
    from station_games import Said

#: Слово придумывают и по минуте: столько после каждой фразы слушать без имени.
PATIENCE_S = 90.0
#: Как часто колонка догадывается сама. Первое объяснение и то, что после её догадки, не трогает: игра — у людей.
GUESSES = 0.35

RULES = """Игра «Контакт». Один игрок объясняет другим слово, не называя его. Догадайся, о каком слове речь. Это одно
нарицательное существительное, которое знает ребёнок; на какие буквы оно начинается, сказано в вопросе. Ответь одним
словом в именительном падеже. Не догадался — ответь «нет».
Если сказано, как услышали ответ, — слово сказали хором, и распознавание ослышалось, чаще всего в первых буквах: «рыб»
вместо «гриб». Назови слово, которое и подходит к объяснению, и созвучно услышанному; такого нет — ответь «нет»."""

_FILL = (r"(?:(?:а|и|ну|ка|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|раз|снова|пожалуйста|со мной"
         r"|с нами|в игру) )*")
_ASKS = re.compile(
    rf"{_FILL}(?:сыграем|сыграй|поиграем|поиграй|играем|играть|сыграть|поиграть|игра)"
    r"(?: со мной| с нами| еще| раз| в игру)* (?:в )?(?:контакты?|контакте|вконтакте)(?: со мной| с нами| пожалуйста)*")
_STOP = frozenset("хватит надоело стоп конец закончим закончили довольно достаточно сдаюсь сдаемся".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни помоги".split())
_LETTERS = re.compile(r"\b(?:как(?:ая|ие|ую|ой) (?:\w+ ){0,3}букв\w*|(?:напомни|повтори)\w* (?:\w+ )?букв\w*"
                      r"|что открыто)\b")
_HOW = re.compile(r"\b(?:как (?:в (?:это|нее|него) )?играть|(?:какие|напомни|расскажи) правила"
                  r"|не понимаю правил\w*)\b")
#: Никто не понял объяснения.
_LOST = re.compile(r"\b(?:не (?:понял|поняла|поняли|понятно|понимаю|знаем|знаю)|никто|друго[ей](?: слово)?|непонятно"
                   r"|дальше)\b")
#: Хором сказали разное, а колонка расслышала одно.
_APART = re.compile(r"\b(?:не совпал\w*|разн(?:ое|ые)|не контакт|нет контакта|нечестно|не засчитывай)\b")
_YES = frozenset("да ага угадал верно точно правильно угу".split())
_NO = frozenset("нет не неа неправильно мимо неверно".split())
#: С этого начинают просьбу, а не объяснение: «включи музыку». Объясняют и так: «кто зимой спит», «когда темно».
_ORDERS = ORDERS - frozenset(
    "кто что где когда какая какой какое какие как куда откуда чей кого кому чего чему чем которая которое который "
    "которые почему зачем давай привет открой закрой верни брось".split())
#: Слова вокруг названного: «это самолёт?», «раз, два, три, самокат!».
_BESIDE = frozenset("а и ну или это эта этот твое твой ты загадал загадала слово наверное может быть есть мы я думаю "
                    "ой ура о да нет не ли же в на раз один одно 1 2 3 два три".split())


def asked(text: str) -> bool:
    return bool(_ASKS.fullmatch(" ".join(words_of(text))))


def guesser() -> Callable[..., str]:
    """Какое слово на эти буквы объясняют; ``heard`` — и как его услышало облако. Не догадалась — пусто. Звать из своего
    потока."""
    think = station_deepseek.asker(RULES, timeout=6, temperature=0.3, max_tokens=20)

    def guess(clue: str, letters: str, heard: str = "") -> str:
        told = f" Услышали: «{heard}»." if heard else ""
        try:
            line = words_of(think(f"Слово начинается на «{letters}». Объясняют: «{clue}».{told}"))
        except Exception:  # noqa: BLE001 — сеть, модель: не догадалась — и ладно
            return ""
        return line[0] if len(line) == 1 and len(line[0]) > 2 and line[0].startswith(letters.lower()) else ""

    return guess if think else lambda clue, letters, heard="": ""


#: Гласные, которые хором не различить: «голова» — «алава», «рысь» — «рись».
_SOUNDS = {**dict.fromkeys("аоя", "а"), **dict.fromkeys("иыеэ", "и"), **dict.fromkeys("ую", "у")}


def alike(heard: str, word: str, fits: bool) -> bool:
    """Могло ли слово, сказанное хором, так послышаться: «рега» — «река», «алава» — «голова», «кайф» — «карта». Двое
    говорят вразнобой, и согласные путаются, а первый гласный слышен. ``fits`` — услышанное начинается как надо: тогда
    оно скорее само по себе, «санки» — не «самокат»."""
    first, other = (next((_SOUNDS[letter] for letter in one if letter in _SOUNDS), "") for one in (heard, word))
    return first == other and distance(heard, word) <= (2 if fits else -(-3 * len(word) // 5))


def _is_shout(word: str) -> bool:
    return word.startswith(("контак", "вконтак")) or len(word) > 5 and distance(word, "контакт") < 2


def shouted(line: list) -> bool:
    """Крикнули «контакт» — или то, чем его услышало облако: «контракт», «в контакте»."""
    return any(map(_is_shout, line))


class _Soon:
    """Догадка в своём потоке: пока колонка считает до трёх, она и готова."""

    def __init__(self, guess: Callable[[], str]) -> None:
        self._word, self._guess = "", guess
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self._word = self._guess()

    def word(self, wait: float = 0.1) -> str:
        """Слово — или пусто, если не догадалась или ещё думает."""
        self._thread.join(wait)
        return self._word


class Contact:
    """Партия. Дальше слушает тот, кто в ``_next``: он ждёт объяснения, крика «контакт», ответа на догадку колонки или
    слова хором."""

    over, called, patience = False, "в контакт", PATIENCE_S

    def __init__(self, path: Path, reply, guess: Callable[..., str], luck=random, brief: bool = False) -> None:
        """``path`` — слова с подсказками; ``reply`` — :class:`station_games.Reply`; ``guess`` — :func:`guesser`;
        ``brief`` — правила уже знают."""
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if "=" in line and line[0] != "#"]
        self.shown, self._hint = (part.strip() for part in luck.choice(lines).split("=", 1))
        self._reply, self._guess, self._luck, self._brief = reply, guess, luck, brief
        self._word, self._open, self._contacts, self._misses = words_of(self.shown)[0], 1, 0, 0
        self._next, self._about, self._mine = self._explained, "", ""
        #: Что, судя по объяснению, скажут хором.
        self._expected = _Soon(str)
        #: Можно ли мешать; закрыть ли букву, если признаются, что слова были разные.
        self._may_guess = self._may_close = False
        self._used: list = []

    @property
    def letters(self) -> str:
        return self._word[:self._open].upper()

    def begin(self):
        if self._brief:
            return self._say(f"Загадал новое. Первая буква — «{self.letters}». Объясняйте!")
        return self._say(
            f"Загадал слово на «{self.letters}»! Один объясняет остальным любое слово на «{self.letters}», не называя "
            "его. Кто понял, кричит «контакт»: я считаю до трёх, и говорите его хором. Совпало — открою ещё букву!")

    def take(self, said: "Said"):
        """Ход — или ``None``: сказали о другом. Пустой ответ — услышала, но играют пока без неё."""
        line = words_of(said.text)
        text, bare = " ".join(line), [word for word in line if word not in _BESIDE]
        if not line or said.aside and not shouted(line):
            return None
        if line[0] in (ORDERS if said.called else _ORDERS) - _HINT and not _LETTERS.search(text):
            return None
        if said.words & _STOP and len(line) < 6:
            self.over = True
            return self._reply(f"Я загадал слово «{self.shown}». {self._score()}", "won" * (self._contacts > 2))
        if said.words & _HINT:
            return self._say(f"Моё слово: {self._hint}. Начинается на «{self.letters}».")
        if _HOW.search(text):
            return self._say(f"Один объясняет слово на «{self.letters}», но не называет его. Понял — кричи «контакт»: "
                             "сосчитаю до трёх, и скажете его хором. Сказали разное, а я не заметил, — признавайтесь: "
                             "«не совпало». А догадались, какое слово моё, — говорите сразу.")
        if _LETTERS.search(text):
            return self._say(f"Открыто «{self.letters}».")
        if len(bare) < 3 and any(self._is(word, self._word) for word in bare):
            return self._won()
        close, self._may_close = self._may_close, False
        if close and _APART.search(text):
            self._open, self._contacts = self._open - 1, self._contacts - 1
            return self._explain(f"Спасибо за честность! Закрываю букву, снова «{self.letters}».")
        return self._next(line, bare, said)

    # ------------------------------------------------------------------ кто слушает дальше

    def _explained(self, line: list, bare: list, said: "Said"):
        """Ждали объяснения."""
        if shouted(line):  # крикнули вслед за объяснением — или объяснили, пока она не слышала
            clue = [word for word in line if not _is_shout(word)]
            self._about = " ".join(clue) if len(clue) > 2 else ""
            return self._count()
        if len(bare) < 2:
            lone = bool(bare) and self._fits(bare[0])
            return self._say("Нет, у меня другое слово.") if lone else self._quiet()
        self._about, self._next = said.text, self._awaited
        if self._may_guess and self._luck.random() < GUESSES:
            self._may_guess = False
            return self._reply("", asks=True, later=self._interfere)
        first, self._may_guess = not (self._contacts or self._used), True
        return self._say("Кто понял? Кричите «контакт»!") if first else self._quiet()

    def _interfere(self):
        """Колонка догадывается сама. Слово уже было или оно и загадано — молчит."""
        word = self._guess(self._about, self.letters)
        if not word or self._is(word, self._word) or self._was(word):
            return self._quiet()
        self._mine, self._next = word, self._doubted
        return self._say(self._luck.choice((f"Стойте, я догадался! Это «{word}»?", f"А я знаю! Это «{word}»?")))

    def _doubted(self, line: list, bare: list, said: "Said"):
        """Ждали, верно ли она догадалась."""
        if shouted(line):
            return self._count()
        if said.words & _NO:
            self._next = self._awaited
            return self._say("Эх, мимо. Кто понял?")
        if said.words & _YES:
            self._used.append(self._mine)
            return self._explain(f"Ха! Тогда другое слово на «{self.letters}».")
        return self._quiet()

    def _awaited(self, line: list, bare: list, said: "Said"):
        """Ждали «контакт»."""
        if shouted(line):
            return self._count()
        if _LOST.search(" ".join(line)) or said.words & _NO and len(line) < 4:
            return self._explain(f"Тогда другое слово на «{self.letters}».")
        self._about = f"{self._about} {said.text}"
        return self._quiet()

    def _chorus(self, line: list, bare: list, said: "Said"):
        """Ждали слово хором."""
        if len(bare) > 3 and not all(map(self._fits, bare)):  # не стали ждать и объясняют дальше
            return self._explained(line, bare, said)
        named: list = []
        for word in filter(self._fits, bare):
            if not any(self._is(word, one) for one in named):
                named.append(word)
        if _APART.search(" ".join(line)) or len(named) > 1:
            return self._explain(f"Слова разные — не считается. Ещё объяснение на «{self.letters}»!")
        heard, expected = named[0] if named else "".join(bare), self._expected.word()
        if heard and expected and alike(heard, expected, bool(named)):
            return self._same(expected)  # «рега» — это «река»
        if named:
            return self._same(heard)
        if heard and self._about:
            return self._reply("", asks=True, later=lambda: self._misheard(heard))
        return self._missed()

    def _misheard(self, heard: str):
        """Первые буквы хором теряются: «голова» пришла как «алава». Что это было, подскажет объяснение."""
        word = self._guess(self._about, self.letters, heard)
        return self._same(word) if word and alike(heard, word, False) else self._missed()

    def _missed(self):
        self._misses += 1
        if self._misses < 2:
            again = self._luck.choice(PHRASES["game_count"])
            return self._say(f"Не расслышал слова на «{self.letters}». Ещё раз хором! {again}", hot=True)
        return self._explain(f"Не слышу. Объясните другое слово на «{self.letters}».")

    def _same(self, word: str):
        """Сказали одно и то же."""
        if self._is(word, self._word):
            return self._won()
        if self._was(word):
            return self._explain(f"Слово «{word}» уже было. Ещё на «{self.letters}»!")
        self._used.append(word)
        self._open, self._contacts, self._may_close = self._open + 1, self._contacts + 1, True
        if self._open == len(self._word):
            self.over = True
            return self._reply(f"Есть контакт! И всё слово открыто: «{self.shown}». {self._score()}", "won")
        return self._explain(f"Есть контакт: «{word}»! Открываю букву. Теперь у вас «{self.letters}».")

    # ------------------------------------------------------------------ слова

    def _won(self):
        self.over = True
        return self._reply(f"Да! Я загадал слово «{self.shown}». Победа ваша! {self._score()}", "won")

    def _count(self):
        self._next, self._misses = self._chorus, 0
        about, letters = self._about, self.letters
        self._expected = _Soon(lambda: self._guess(about, letters) if about else "")
        return self._say(self._luck.choice(PHRASES["game_count"]), hot=True)

    def _explain(self, words: str):
        self._next, self._about = self._explained, ""
        return self._say(words)

    def _say(self, words: str, hot: bool = False):
        return self._reply(words, f"letter {self.letters[-1]}", asks=True, hot=hot)

    def _quiet(self):
        return self._reply("", asks=True)

    def _fits(self, word: str) -> bool:
        return len(word) > 2 and word.startswith(self.letters.lower())

    def _was(self, word: str) -> bool:
        return any(self._is(word, one) for one in self._used)

    @staticmethod
    def _is(word: str, other: str) -> bool:
        return word == other or len(word) > 3 and same(word, other)

    def _score(self) -> str:
        return f"Контактов — {numeral(self._contacts)}." if self._contacts else "Сыграем ещё?"
