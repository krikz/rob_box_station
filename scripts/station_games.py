"""Игры голосом: загадки (``station_riddles``), города (``station_cities``), контакт (``station_contact``), данетки
(``station_danetki``), угадай животное и наоборот (``station_zoo``), угадай мелодию (``station_melody_game``), угадай
флаг (``station_flag_game``) и картинку (``station_picture_game``), кто кричит (``station_cry_game``), «верю — не верю»
(``station_belief``), сказка, где выбирают, что дальше (``station_story``), угадай число и наоборот,
камень-ножницы-бумага, кубик и монетка.

Правила держит код (ADR-0148): модель, загадав число, тут же называла его вслух («Пусть будет сорок семь. Загадал!»,
29.12), а «случайное» у неё всякий раз одно и то же. Ответа колонка ждёт без имени, а к броску и к победе на лампе —
картинка (``station_dice``).

Животное, города, число, загадка, кто кричит, «верю — не верю», камень-ножницы-бумага, кубик и монетка идут и без интернета:
ответы узнаёт своё ухо (:meth:`Games.expects`), а слова озвучены впрок (:meth:`Games.lines`, :meth:`Games.towns`,
:meth:`Games.stock`, :meth:`Games.claims`, :meth:`Games.voices`).
Картинки — тоже, если дома есть лампа (:meth:`Games.drawn`)."""
from __future__ import annotations

import random
import re
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_belief
import station_cities
import station_contact
import station_cry_game
import station_danetki
import station_flag_game
import station_melody_game
import station_picture_game
import station_riddles
import station_story
import station_zoo
from station_offline import PHRASES, ahead
from station_phrases import QUITS, RIGHTLY, WRONGLY, ways
from station_when import Phrase
from station_words import numeral, words_of

#: Столько игра ждёт следующего хода, а «ещё раз» после броска — ещё о нём.
FRESH_S = 300.0
#: «Горячо» — не дальше.
HOT = 3
LOW, HIGH, BIGGEST = 1, 100, 10 ** 6

_STOP = frozenset("сдаюсь сдаемся хватит надоело стоп конец закончим закончили".split())
_ASIDE = frozenset("а и ну или же это может быть наверное думаю число мое твое моя у меня я ты тогда пусть будет "
                   "скажем попробую версия ответ еще чуть немного намного чем оно выбираю беру теперь нет да не так "
                   "вот давай давайте скажи скажу говорю называю хочу надо наверно наверняка вроде кажется мне по моему мой "
                   "что если снова опять ладно хорошо ой неа неправильно неверно пожалуйста попробуем попробуй "
                   "вариант".split())
_MORE = frozenset("больше выше мало маловато побольше бери".split())
_LESS = frozenset("меньше ниже много многовато поменьше бери".split())
_YES = frozenset("да ага угу ура конечно угадал угадала верно точно правильно попал попала".split())
_FILL = r"(?:(?:а|и|ну|ка|же|ты|давай|давайте|мне|нам|пожалуйста|теперь|тогда|хочу|хотим|можешь|можно|еще) )*"
_AGAIN = re.compile(r"(?:(?:а|и|ну|давай|можно) )*(?:еще|снова|опять|заново|повтори|да|давай)"
                    r"(?: (?:раз|разок|давай|один|одну|пожалуйста))*")
_THROW = r"(?:(?:под)?брось(?:те)?|(?:под)?бросай|кинь(?:те)?|кидай|метни|(?:под)?бросить|кинуть)"
_DICE = re.compile(rf"{_FILL}(?P<throw>{_THROW} )?(?P<two>(?:2|пару|оба) )?(?:игральн\w+ )?"
                   r"(?:(?P<sides>\w+)гранн\w+ )?(?P<what>кубик(?:а|и|ов)?|кости|кость)(?: игральн\w+)?")
_COIN = re.compile(rf"{_FILL}(?:{_THROW} )?(?:монет(?:к[уаи]|у|а)|орел или решка)")
_ANY = re.compile(rf"{_FILL}(?:назови|скажи|выбери|придумай)(?: мне| нам)?"
                  r"(?: (?:любое|случайное|какое нибудь|наугад))+ число(?P<range> .+)?")
_PLAY = r"(?:сыгра\w+|поигра\w+|игра\w+)(?: со мной| с нами)?"
_GUESS = re.compile(rf"{_FILL}(?:загада(?:й|йте|ешь)(?: мне| нам)?(?: любое| какое нибудь)? число(?P<range> .+)?"
                    rf"|{_PLAY}(?: в)? (?:угад\w+|отгад\w+|числа)(?: число)?"
                    r"|я буду (?:угадывать|отгадывать)(?: число)?)")
_THINK = re.compile(rf"(?!.*загадк){_FILL}(?:(?:я )?(?:загадала?|загадаю|задумала?|задумаю) число(?P<range> .+)?"
                    r"|я (?:загадала?|загадаю|задумала?|задумаю)(?: (?:а )?(?:ты )?(?:у|от)гад\w+)?"
                    r"|(?:угадай|отгадай)(?: мое| какое)? число(?: я загадала?| которое я загадала?)?"
                    r"|(?:ты )?(?:угадывай|отгадывай)(?: ты| число)*)")
_RPS = re.compile(rf"{_FILL}(?:{_PLAY} )?(?:в )?(?:камень ножницы(?: и)? бумаг[ау]|цуефа|цу е фа)")
_MENU = re.compile(rf"{_FILL}(?:играем|играть|поиграем|поиграй|поиграть|сыграем|сыграть)"
                   r"(?: со мной| с нами| во что нибудь)*"
                   r"|(?:включи|запусти|открой)(?: мне| нам| какую нибудь| любую)* игр[уы]"
                   r"|(?:во что|в какие игры) (?:(?:мы|ты|можем|будем|умеешь|можно) )*(?:игра|поигра|сыгра)\w+"
                   r"|какие (?:ты )?(?:знаешь |умеешь )?игры(?: ты)?(?: знаешь| умеешь| есть)?")
_SIDES = {"четырех": 4, "шести": 6, "восьми": 8, "десяти": 10, "двенадцати": 12, "двадцати": 20}
#: Кого бьёт — и как об этом сказать.
_HANDS = {"камень": ("ножницы", "Камень тупит ножницы"), "ножницы": ("бумага", "Ножницы режут бумагу"),
          "бумага": ("камень", "Бумага накрывает камень")}
_ENDS = {0: "нуля", 1: "одного", 5: "пяти", 9: "девяти", 10: "десяти", 20: "двадцати", 50: "пятидесяти", 100: "ста",
         1000: "тысячи"}
#: Что говорят эти игры. Без интернета число звучит отдельно, «Это сорок два», — и одна запись годится всем.
_THOUGHT = ("Загадал число {}. Угадывай!", "Есть! Оно {}. Какое?")
_UP, _DOWN = ("Больше.", "Моё больше.", "Нет, бери выше."), ("Меньше.", "Моё меньше.", "Нет, бери ниже.")
_HOT_UP, _HOT_DOWN = "Горячо! Чуть больше.", "Горячо! Чуть меньше."
_EVEN, _ODD, _OPEN, _SHARP = "Оно чётное.", "Оно нечётное.", "Открываю секрет.", "Вот это чутьё!"
_HOW, _WHERE, _MINE = "Отвечай «больше», «меньше» или «да».", "Больше или меньше?", "Угадал?"
_GIVEN_UP = "Хорошо, сдаюсь: не угадал."
_ODDLY = "Так не бывает: ответы не сходятся. Признавайся, какое оно!"
_SHOW, _WHICH, _CHOSE = "Раз, два, три! Я уже выбрал. А у тебя что?", "Камень, ножницы или бумага?", "Ещё раз? Я уже выбрал."
_FELL, _SIDE_UP = ("Выпало {}.", "На кубике — {}."), ("Решка!", "Орёл!")
_SHORT_MENU = ("Пока интернета нет, можно так: твоё животное, города, число, загадка, правда или выдумка, чей это голос, "
               "камень-ножницы-бумага, кубик, монетка. Во что?")
#: И чего ждут в ответ.
_ON_GUESS = ways(hint="подскажи|подсказку", stop=f"сдаюсь|не знаю|{QUITS}")
_ON_THINK = ways(more="(/мое/бери) (больше/выше)|побольше|мало|маловато",
                 less="(/мое/бери) (меньше/ниже)|поменьше|много|многовато",
                 yes=RIGHTLY, no=WRONGLY, stop=QUITS)
_ON_HANDS = (*((hand, hand) for hand in _HANDS), *ways(again="еще раз|давай", no="нет|не хочу", stop=QUITS))
_ON_MENU = ways(beast="(/угадай) животное|зверя", town="(/в/давай в/играть в) города", number="(/загадай/угадай) число",
                riddle="(/загадай) загадку|загадки",
                hands="(/в) камень ножницы (/бумага)", dice="(/брось) кубик", coin="(/брось) монетку",
                picture="(/угадай) картинку|(/в) картинки", belief="(/в) верю не верю|правда или (выдумка/неправда)",
                voice="(/угадай) кто кричит|(/угадай) чей (/это) голос|(/в) голоса", stop=QUITS)

#: Что об играх знает модель: в слова играет она, а где тайна или случай — код.
GAME_FACTS = (
    "- GAMES: words, quizzes and riddles the person sets you play yourself, gladly and by the rules. Those with a "
    "secret, a chance or a judge in them are your code's: «давай играть в города», «играем в контакт» (for two and "
    "more: they explain words to each other, you open your secret word letter by letter), «загадай данетку» (you tell "
    "a strange story, they find out by yes-or-no questions what happened), «угадай животное» (they think of one, you "
    "ask and guess), «загадай животное» (you think of one, they ask), «угадай мелодию» (you play a piece of a song, "
    "they name it), «угадай, кто кричит» (you give the cry of an animal, they name it), «загадай загадку», «верю — не "
    "верю» (you say something surprising, they say whether it is true), «загадай число» (they guess), «угадай моё число» "
    "(you guess), «камень, ножницы, бумага», «брось кубик», «подбрось монетку», «расскажи сказку с выбором» (they "
    "choose what happens next). Asked for one of these fifteen in other words, tell the person these exact words, and "
    "never make up a riddle, think of a number or an animal or throw a die yourself: all you say is heard.\n")
#: А это — только с лампой.
LAMP_FACTS = (
    "- Two more games are your code's, with the lamp: «угадай картинку» — the lamp opens a picture bit by bit, the person "
    "says what it is; «угадай флаг» — it shows a flag, they name the country. Asked for one in other words, tell them "
    "these exact words.\n")


#: Меньше стольких фраз — ответов немного: «да», «нет», «не знаю».
FEW = 90
#: Думают и дольше, чем колонка ждёт ответа без имени: верный она узнает ещё столько, с (:meth:`Games.late`).
LATE_S = 90.0


class Reply(NamedTuple):
    """Что сказать, что показать на лампе (``dice 3 5``, ``coin 1``, ``won``, ``figure заяц``, ``letter А``,
    ``flag jp``, ``picture слон|ракета`` — слон за занавесом, а до него ракета, прошлая отгадка, ``about У осьминога три
    сердца.`` — о ком речь) и ждать ли ответа без имени. Пусто — сказать нечего: играют между собой, слушаем дальше.
    ``scene`` — слов ещё нет: сцену сказки (:mod:`station_story`) пишут; ``later`` — ход ещё думают, он вернёт
    :class:`Reply`; ``plays`` — что сыграть после слов: звук ещё качается, а за ним — вопрос ``then``. Всё это ждать — в
    своём потоке.
    ``hot`` — ответят вплотную: «раз, два, три!». ``brief`` — то же словами, озвученными впрок: на случай, когда сети
    нет."""

    say: str
    show: str = ""
    asks: bool = False
    scene: Optional[Callable] = None
    later: Optional[Callable] = None
    plays: Optional[Callable] = None
    then: str = ""
    hot: bool = False
    brief: str = ""


class Said:
    """Ход игрока: слова и числа в нём, и нет ли лишних — «поставь таймер на пять минут» — не ход."""

    def __init__(self, text: str, aside: bool = False, called: bool = False) -> None:
        """``aside`` — после прошлого хода говорили о другом, ``called`` — сначала назвали колонку по имени."""
        self.text, self.words, self.numbers, self.aside = text, set(words_of(text)), numbers_in(text), aside
        self.called = called
        self.beside = {word.said for word in Phrase(text).words if not word.said.isdigit()}

    def only(self, *known: frozenset) -> bool:
        return bool(self.words) and self.beside <= _ASIDE.union(*known)


class Guess:
    """Загадала колонка, угадывает человек."""

    over, called = False, "в угадай число"

    def __init__(self, low: int, high: int, secret: int) -> None:
        self.low, self.high, self.secret, self.tries = low, high, secret, 0
        self.late = frozenset(map(str, range(low, high + 1))) if high - low <= HIGH else frozenset()

    def begin(self) -> Reply:
        return Reply(random.choice(_THOUGHT).format(_span(self.low, self.high)), asks=True)

    def expects(self) -> tuple:
        """Числа, которые могут назвать, — если их не тысяча."""
        if self.high - self.low > HIGH:
            return ()
        return (*((str(number), numeral(number)) for number in range(self.low, self.high + 1)), *_ON_GUESS)

    def take(self, said: Said) -> Optional[Reply]:
        if said.words & _STOP or said.words >= {"не", "знаю"}:
            self.over = True
            return Reply(f"Это было {numeral(self.secret)}.", brief=f"{_OPEN} Это {numeral(self.secret)}.")
        if said.words & {"подскажи", "подсказку", "подсказка"}:
            return Reply(_EVEN if self.secret % 2 == 0 else _ODD, asks=True)
        if len(said.numbers) != 1 or not said.only():
            return None
        number, self.tries = said.numbers[0], self.tries + 1
        if number == self.secret:
            self.over = True
            praise = f"{_SHARP} " if self.tries < 5 else ""
            right = f"Верно! Это {numeral(number)}."
            return Reply(f"{right} {praise}Попыток — {numeral(self.tries)}.", "won", brief=right)
        more = number < self.secret
        if abs(number - self.secret) <= HOT:
            return Reply(_HOT_UP if more else _HOT_DOWN, asks=True)
        return Reply(random.choice(_UP if more else _DOWN), asks=True)


class Think:
    """Загадал человек, угадывает колонка — делит пополам."""

    over, called = False, "в угадай число"

    def __init__(self, low: int, high: int) -> None:
        self.low, self.high, self.tries = low, high, 0

    def begin(self) -> Reply:
        return self._next(f"{_HOW} ")

    def expects(self) -> tuple:
        return _ON_THINK

    def _next(self, before: str = "") -> Reply:
        self.tries, self.number = self.tries + 1, (self.low + self.high) // 2
        told = numeral(self.number)
        return Reply(f"{before}{told.capitalize()}?", asks=True, brief=f"{before}Это {told}. {_MINE}")

    def take(self, said: Said) -> Optional[Reply]:
        if said.words & _STOP:
            self.over = True
            return Reply(_GIVEN_UP)
        if not said.only(_MORE, _LESS, _YES):
            return None
        more, less = bool(said.words & (_MORE - _LESS)), bool(said.words & (_LESS - _MORE))
        if more == less:
            if "не" in said.words or not said.words & _YES:
                return Reply(_WHERE, asks=True)
            return self._won(self.number)
        if more:
            self.low = self.number + 1
        else:
            self.high = self.number - 1
        if self.low > self.high:
            self.over = True
            return Reply(_ODDLY)
        if self.low == self.high:  # остаётся одно — спрашивать не о чем
            self.tries += 1
            return self._won(self.low)
        return self._next()

    def _won(self, number: int) -> Reply:
        self.over = True
        count = f"Попыток — {numeral(self.tries)}."
        return Reply(f"Ура, угадал: это {numeral(number)}! {count}", "won", brief=f"Ура, угадал! {count}")


class Hands:
    """Камень, ножницы, бумага: колонка выбирает раньше, чем человек скажет своё."""

    over, called = False, "в камень-ножницы-бумагу"

    def __init__(self, choose: Callable[[list], str]) -> None:
        self._choose, self.mine, self.theirs = choose, 0, 0
        self.hand = choose(list(_HANDS))

    def begin(self) -> Reply:
        return Reply(_SHOW, asks=True)

    def expects(self) -> tuple:
        return _ON_HANDS

    def take(self, said: Said) -> Optional[Reply]:
        if said.words & _STOP or said.words and said.words <= {"нет", "не", "хочу", "буду", "больше", "спасибо"}:
            self.over = True
            return Reply(self._score(), "won" if self.theirs > self.mine else "", brief=station_zoo.BYE)
        named = [hand for hand in _HANDS if any(word.startswith(hand[:5]) for word in said.words)]
        if len(named) != 1 or not said.only(frozenset(word for word in said.words if word.startswith(named[0][:5]))):
            again = said.words and said.words <= {"да", "давай", "еще", "раз", "ну"}
            return Reply(_WHICH, asks=True) if again else None
        their, mine, self.hand = named[0], self.hand, self._choose(list(_HANDS))
        if their == mine:
            return Reply(f"И у меня {mine}. Ничья! {_CHOSE}", asks=True)
        won = _HANDS[their][0] == mine
        self.theirs, self.mine = self.theirs + won, self.mine + (not won)
        told = f"У меня {mine}. {_point(their if won else mine, won)}"
        return Reply(f"{told} {self._score()} {_CHOSE}", asks=True, brief=f"{told} {_CHOSE}")

    def _score(self) -> str:
        ahead = "" if self.mine == self.theirs else ", впереди я" if self.mine > self.theirs else ", впереди ты"
        most, least = max(self.mine, self.theirs), min(self.mine, self.theirs)
        return f"Счёт: {numeral(most)} — {numeral(least)}{ahead}."


class Menu:
    """«Давай поиграем»: спросить, во что."""

    over, called = False, ""

    def __init__(self, lamp: bool = False) -> None:
        self._lamp = lamp

    def begin(self) -> Reply:
        shown = ", показать на лампе картинку или флаг" * self._lamp
        return Reply(f"Давай! Могу угадать твоё животное, загадать своё, а ещё — число, загадку, мелодию, данетку или голос "
                     f"зверя{shown}, "
                     "рассказать сказку, где выбираешь ты, сыграть в города, в контакт, в «верю — не верю» или в "
                     "камень-ножницы-бумагу, бросить кубик или монетку. Во что?", asks=True, brief=_SHORT_MENU)

    def expects(self) -> tuple:
        return _ON_MENU

    def take(self, said: Said) -> Optional[Reply]:
        return None


#: Чем отвечают на «во что?».
_CHOSEN = (("голос", "угадай кто кричит"), ("крич", "угадай кто кричит"), ("картин", "угадай картинку"),
           ("мелоди", "угадай мелодию"), ("песн", "угадай мелодию"), ("загадай живот", "загадай животное"),
           ("свое", "загадай животное"), ("живот", "угадай животное"), ("звер", "угадай животное"), ("мое", "я загадал число"),
           ("твое", "загадай число"), ("числ", "загадай число"), ("угад", "загадай число"),
           ("камен", "камень ножницы бумага"), ("ножниц", "камень ножницы бумага"), ("кубик", "брось кубик"),
           ("монет", "брось монетку"), ("загадк", "загадай загадку"), ("город", "играем в города"),
           ("контакт", "играем в контакт"), ("данетк", "загадай данетку"),
           ("верю", "верю не верю"), ("правд", "верю не верю"))
#: «Сказку» — тоже на это, но не про загадки: её начинают раньше прочих просьб (:meth:`Games.tale`).
_TALE_CHOSEN = re.compile(rf"{_FILL}(?:(?:расскажи|рассказать) )?сказк[ауи](?: где .*| с выбором)?")
#: А «флаг Бразилии» после «во что?» — не игра, а просьба к лампе.
_FLAG_CHOSEN = re.compile(rf"{_FILL}(?:(?:во?|про|на) )?(?:(?:показать|покажи|угадай|угадывать|угадаем) )?флаг[иа]?"
                          r"(?: на лампе)?")


class Games:
    """Одна игра за раз. :meth:`answered` — ход в ней: такой ни с чем не спутать, спрашивать первой; :meth:`asked` —
    новая игра или бросок."""

    def __init__(self, log: Callable[[str], None], clock: Callable[[], float] = time.monotonic,
                 luck: Optional[random.Random] = None, riddles=None, cities: Optional[Path] = None,
                 contact: Optional[Path] = None, guess: Callable[..., str] = lambda clue, letters, heard="": "",
                 danetki=None, judge: Callable[..., str] = lambda case, before, question: "",
                 flags: Optional[Path] = None, lamp: Callable[[], bool] = lambda: False,
                 story: Optional[Callable] = None, melodies: Optional[Callable] = None,
                 zoo: Optional[station_zoo.Zoo] = None, pictures: Optional[Path] = None, facts=None,
                 calls: Optional[Path] = None, cries: tuple = ()) -> None:
        """``riddles`` — книжка загадок (``station_book.Book``), ``cities`` — список городов, ``contact`` — слова для
        «Контакта», а ``guess`` — :func:`station_contact.guesser`, ``danetki`` — книжка данеток, а ``judge`` —
        :func:`station_danetki.judge`; нет их — играет модель. ``flags`` — флаги лампы, ``lamp`` — есть ли она дома.
        ``story`` — начать сказку с выбором: про кого и :class:`Reply` → :class:`station_story.Story`. ``melodies`` —
        начать «угадай мелодию» (:func:`station_melody_game.maker`), ``zoo`` — звери: угадывать их и загадывать,
        ``pictures`` — что рисует лампа в «угадай картинку», ``facts`` — книжка для «верю — не верю», ``calls`` — кто
        кричит в «угадай, кто кричит», а ``cries`` — сами крики."""
        self._log, self._clock, self._luck, self._riddles = log, clock, luck or random.SystemRandom(), riddles
        self._cities = cities if cities and cities.exists() else None
        self._contact, self._guess = contact if contact and contact.exists() else None, guess
        self._danetki, self._judge = danetki, judge
        #: Правила «Контакта» уже рассказаны.
        self._knows_contact = False
        self._flags, self._lamp, self._story = flags if flags and flags.exists() else None, lamp, story
        self._pictures, self._facts = pictures if pictures and pictures.exists() else None, facts
        self._calls, self._cries = calls if cries and calls and calls.exists() else None, cries
        self._melodies, self._zoo = melodies, zoo if zoo and zoo.questions else None
        #: Началась игра: во что — в дневник (``station_diary``).
        self.played: Callable[[str], object] = lambda name: None
        #: Идёт ли игра и как начать такую же — «ещё раз»: после партии или броска.
        self._game, self._again, self._at = None, None, float("-inf")
        self._asks = self._aside = False
        #: Просила ли колонка повторить ответ: следующие слова — почти наверняка он, и верить им можно больше.
        self.repeated = False
        self._bumps = 0  # сколько раз после хода что-то звучало, а слов в этом нет
        #: Прозвучит ли эта загадка сейчас: без интернета — только озвученная. И что делать, когда загадана ещё одна.
        self.ready: Callable[[str], bool] = lambda text: True
        self.riddled: Callable[[], None] = lambda: None
        self.claimed: Callable[[], None] = lambda: None  # то же — с «верю — не верю»
        #: Нет ли интернета сейчас, пока ждут ответа.
        self.lost: Callable[[], bool] = lambda: False

    def asking(self) -> bool:
        """Ждут ли ответа без имени. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    def on(self) -> bool:
        """Идёт ли партия: о ней вспоминали недавно."""
        return bool(self._game) and not self._game.over and self._near()

    def patience(self) -> float:
        """Сколько в этой игре ждать слов без имени, с: над сказкой и над «Контактом» думают дольше. 0 — как обычно."""
        return 0.0 if self._game is None or self._game.over else getattr(self._game, "patience", 0.0)

    def expects(self) -> tuple:
        """Что сейчас могут ответить, если это известно заранее: ``((смысл, фраза), …)`` — «да», «нет», «не знаю». Такое
        колонка узнаёт на слух сама (:func:`station_phrases.picked`): и без интернета, и быстрее."""
        if isinstance(self._game, Menu) and not self.lost():  # интернет есть — на «во что?» отвечают чем угодно: «данетку»
            return ()
        return self._game.expects() if self.on() and hasattr(self._game, "expects") else ()

    def late(self) -> tuple:
        """Что ждут и тогда, когда срок ответа без имени вышел: отгадку загадки, число. Пока над ними думают, рядом говорят и о
        другом — прочие слова уже не ход."""
        mine = getattr(self._game, "late", ()) if self.on() and self._clock() - self._at < LATE_S else ()
        return tuple(row for row in self.expects() if row[0] in mine) if mine else ()

    def puzzled(self) -> bool:
        """Ответа не разобрать: переспросить ли. После каждого хода — один раз: в машине шумит, и «не расслышал» на каждый
        шорох хуже молчания."""
        first, self.repeated = not self.repeated, True
        return first

    def deafened(self) -> bool:
        """Снова звук без единой буквы. В третий раз — сказать: то ли шумно, то ли отвечают слишком тихо, а молчащую колонку
        считают глухой. После каждого хода — один раз."""
        self._bumps += 1
        return self._bumps == 3

    def trusting(self) -> bool:
        """Верить ли следующим словам больше обычного: колонка просила повторить, и ответов ждут немного. Имён зверей почти
        триста, там похожее найдётся на что угодно: «чебурашка» — это «курочка»."""
        return self.repeated and len(self.expects()) < FEW

    def stumped(self) -> Optional[Reply]:
        """И повторённого не разобрать. Кто это был, без интернета узнать не у кого: играем дальше. ``None`` — слушать ещё."""
        told = self._game.stumped() if self.on() and hasattr(self._game, "stumped") else None
        return told and self._told(told)

    def lines(self) -> dict:
        """Слова игр, которым интернет не нужен, — озвучить впрок: ключ → предложение."""
        return {**(self._zoo.lines() if self._zoo else {}), **ahead(station_zoo.AHEAD, _spoken())}

    def towns(self) -> dict:
        """Города и всё, что в этой игре говорят, — озвучить впрок."""
        return station_cities.lines(self._cities) if self._cities else {}

    def drawn(self) -> dict:
        """Слова «угадай картинку» — озвучить впрок. Играют в неё с лампой: нет её дома — незачем."""
        return station_picture_game.lines(self._pictures) if self._pictures and self._lamp() else {}

    def stock(self) -> dict:
        """Загадки впрок; загадали одну — запас другой."""
        return station_riddles.stock(self._riddles) if self._riddles and self._riddles.entries else {}

    def voices(self) -> dict:
        """Слова «угадай, кто кричит» — озвучить впрок; сами крики лежат готовыми."""
        return station_cry_game.lines(self._calls) if self._calls else {}

    def claims(self) -> dict:
        """И удивительное для «верю — не верю»: сказали одно — запас другой."""
        return station_belief.stock(self._facts) if self._facts and self._facts.entries else {}

    def unknown(self, meant: str) -> Optional[Reply]:
        """Ответили ясно, но такого ответа колонка не ждала: в загадке это мимо. ``None`` — для этой игры оно ничего не значит."""
        told = self._game.unknown(meant) if self.on() and hasattr(self._game, "unknown") else None
        return told and self._told(told)

    def tale(self, text: str) -> Optional[Reply]:
        """Начать сказку с выбором. ``None`` — просят не её или придумывать некому."""
        topic = station_story.asked(text)
        if topic is None and isinstance(self._game, Menu) and self._near():
            topic = "" if _TALE_CHOSEN.fullmatch(" ".join(words_of(text))) else None
        if topic is None or not self._story:
            return None
        return self._start(lambda: self._deal(self._story(topic, Reply)))

    def answered(self, text: str, called: bool = False) -> Optional[Reply]:
        """Ход в начатой игре или ``None``: фраза не о ней. Поговорили о другом — «хватит» уже о том. ``called`` —
        сначала назвали колонку по имени."""
        if self._game and self._game.over:  # сказка кончилась, когда прозвучала, а не когда ответили
            self._game = None
        if self._game is None or not self._near():
            return None
        said = Said(text, self._aside, called)
        reply = None if self._aside and said.words & _STOP else self._game.take(said)
        self._aside = reply is None
        if reply is None:
            return None
        self._game = None if self._game.over else self._game
        return self._told(reply)

    def asked(self, text: str) -> Optional[Reply]:
        """Начать игру или бросить. ``None`` — просят не об этом. Интернета нет, а слова этой игры ещё не озвучены — так и
        сказать: замолчать посреди неё хуже."""
        if self._zoo:
            self._zoo.ready = self.ready
        move = self._asked(text)
        if move is None or self.ready("") or self._voiced():
            return move
        self.drop()
        self._log("🎲 …а слова этой игры ещё не озвучены")
        return Reply(self._luck.choice([*filter(self.ready, PHRASES["not_learnt"])] or PHRASES["not_learnt"]))

    def _voiced(self) -> bool:
        """Озвучена ли начатая игра впрок: слова ложатся по порядку, и хватает последнего."""
        if isinstance(self._game, station_zoo.Seek):
            return self._zoo.voiced()
        if isinstance(self._game, station_cities.Cities):
            return self.ready(station_cities.starter(self._cities))
        if isinstance(self._game, station_cry_game.Cries):
            return self.ready([*self.voices().values()][-1])
        if isinstance(self._game, station_picture_game.Pictures):
            return station_picture_game.voiced(self._pictures, self.ready)
        if isinstance(self._game, station_belief.Belief):
            return self.ready([*station_belief.spoken().values()][-1])
        lines = station_riddles.spoken(self._riddles) if isinstance(self._game, station_riddles.Riddles) else ahead("", _spoken())
        return self.ready([*lines.values()][-1])

    def _asked(self, text: str) -> Optional[Reply]:
        said, near = re.sub(r"\bцифр[ауы]\b", "число от 0 до 9", " ".join(words_of(text))), self._near()
        again, self._again = self._again, self._game and self._again
        if near and again and self._game is None and _AGAIN.fullmatch(said):
            return self._start(again)
        if near and isinstance(self._game, Menu) and len(said.split()) < 5:
            flag = "угадай флаг" if _FLAG_CHOSEN.fullmatch(said) else ""
            said = flag or next((order for word, order in _CHOSEN if word in said), said)
        beast = self._zoo and station_zoo.asked(said)  # раньше числа: «я загадал животное, угадай»
        if beast:
            return self._start(lambda: self._deal(beast(self._zoo, Reply, self._luck)))
        dice = _DICE.fullmatch(Phrase(said).line)
        if dice and (dice["throw"] or dice["what"].startswith("кубик")):
            sides = _SIDES.get(dice["sides"] or "шести", 6)
            many = 2 if dice["two"] or dice["what"] in ("кости", "кубики") else 1
            return self._start(lambda: self._dice(many, sides))
        if _COIN.fullmatch(said):
            return self._start(self._coin)
        number, guess, think = _ANY.fullmatch(said), _GUESS.fullmatch(said), _THINK.fullmatch(said)
        if number:
            low, high = _range(number["range"])
            return self._start(lambda: Reply(f"{numeral(self._luck.randint(low, high)).capitalize()}."))
        if guess:
            low, high = _range(guess["range"])
            return self._start(lambda: self._deal(Guess(low, high, self._luck.randint(low, high))))
        if think:
            return self._start(lambda: self._deal(Think(*_range(think["range"]))))
        if _RPS.fullmatch(said):
            return self._start(lambda: self._deal(Hands(self._luck.choice)))
        if self._cities and station_cities.asked(said):
            return self._start(lambda: self._deal(station_cities.Cities(self._cities, Reply, self._luck.choice, self.ready)))
        if self._contact and station_contact.asked(said):
            return self._start(self._in_contact)
        if self._danetki and self._danetki.entries and station_danetki.asked(said):
            return self._start(lambda: self._deal(
                station_danetki.Danetki(self._danetki, Reply, self._judge, self._luck)))
        if self._flags and station_flag_game.asked(said):
            return self._start(lambda: self._deal(station_flag_game.Flags(self._flags, Reply, self._luck.choice)))
        if self._pictures and station_picture_game.asked(said):
            return self._start(lambda: self._deal(station_picture_game.Pictures(
                self._pictures, Reply, self._luck.choice, self.ready, self._clock)))
        if self._calls and station_cry_game.asked(said):
            return self._start(lambda: self._deal(station_cry_game.Cries(
                self._calls, self._cries, Reply, self._luck.choice, self.ready, clock=self._clock)))
        shelf = station_melody_game.asked(said) if self._melodies else None
        if shelf is not None:
            return self._start(lambda: self._deal(self._melodies(shelf, Reply, self._luck.choice)))
        topic = station_riddles.topic_of(said) if self._riddles and self._riddles.entries else None
        if topic is not None:
            self._again = None
            return self._told(self._deal(station_riddles.Riddles(self._riddles, topic, Reply, self.ready, self.riddled)))
        if self._facts and self._facts.entries and station_belief.asked(said):
            self._again = None
            return self._told(self._deal(station_belief.Belief(self._facts, Reply, self.ready, self.claimed)))
        lamp = bool(self._flags and self._pictures and self._lamp())
        return self._start(lambda: self._deal(Menu(lamp))) if _MENU.fullmatch(said) else None

    def drop(self) -> None:
        """Играть дальше нечем: лампа, на которой флаги, не отвечает."""
        self._game = self._again = None
        self._asks = False

    def _near(self) -> bool:
        return self._clock() - self._at < FRESH_S

    def _start(self, begin: Callable[[], Reply]) -> Reply:
        self._game, self._again = None, begin
        return self._told(begin())

    def _deal(self, game) -> Reply:
        """Сесть за игру. ``called`` — во что играем: «в города»."""
        self._game = game
        self.played(game.called)
        return game.begin()

    def _told(self, reply: Reply) -> Reply:
        if reply.later:
            think = reply.later
            reply = reply._replace(later=lambda: self._told(think()))
        self._at, self._asks, self._aside, self.repeated, self._bumps = self._clock(), reply.asks, False, False, 0
        quiet = "сцена сказки" if reply.scene else "думаю над ходом" if reply.later else "играют — слушаю дальше"
        self._log(f"🎲 {reply.say or quiet}")
        return reply

    def _in_contact(self) -> Reply:
        brief, self._knows_contact = self._knows_contact, True
        return self._deal(station_contact.Contact(self._contact, Reply, self._guess, self._luck, brief))

    def _dice(self, many: int, sides: int) -> Reply:
        thrown = [self._luck.randint(1, sides) for _ in range(many)]
        show = " ".join(map(str, ("dice", *thrown))) if sides == 6 else ""
        if many == 1:
            return Reply(random.choice(_FELL).format(numeral(thrown[0])), show)
        both = f"Всего — {numeral(sum(thrown))}."
        return Reply(f"{numeral(thrown[0]).capitalize()} и {numeral(thrown[1])}. {both}", show, brief=both)

    def _coin(self) -> Reply:
        eagle = self._luck.random() < 0.5
        return Reply(_SIDE_UP[eagle], f"coin {int(eagle)}")


def _span(low: int, high: int) -> str:
    return f"от {_ENDS.get(low, low)} до {_ENDS.get(high, high)}"


def _point(hand: str, yours: bool) -> str:
    """Чьё очко и почему: победила ``hand``."""
    return f"{_HANDS[hand][1]} — очко {'твоё' if yours else 'моё'}."


def _spoken() -> list:
    """Всё, что говорят число, камень-ножницы-бумага, кубик, монетка и «во что поиграем» без интернета."""
    return [
        *(form.format(_span(LOW, high)) for form in _THOUGHT for high in (10, HIGH)),
        *(f"Это {numeral(number)}." for number in range(LOW, HIGH + 1)),
        *(f"Попыток — {numeral(tries)}." for tries in range(1, 21)),
        *_UP, *_DOWN, _HOT_UP, _HOT_DOWN, _EVEN, _ODD, _OPEN, _SHARP, "Верно!",
        _HOW, _WHERE, _MINE, _GIVEN_UP, _ODDLY, "Ура, угадал!",
        _SHOW, _WHICH, _CHOSE, "Ничья!", station_zoo.BYE, *(f"{who} меня {hand}." for who in ("У", "И у") for hand in _HANDS),
        *(_point(hand, yours) for hand in _HANDS for yours in (True, False)),
        *(form.format(numeral(side)) for form in _FELL for side in range(1, 7)),
        *(f"Всего — {numeral(both)}." for both in range(2, 13)), *_SIDE_UP, _SHORT_MENU]


def numbers_in(text: str) -> list:
    """Числа из фразы. «Сто двадцать» — одно, а «6 и 7» — два."""
    found, last = [], None
    for word in Phrase(text).words:
        if word.said.isdigit():
            hundred = last and last.said == "100" and text[last.end:word.start].isspace() and int(word.said) < 100
            found[-1:] = [100 + int(word.said)] if hundred else [*found[-1:], int(word.said)]
        last = word
    return found


def _range(words: Optional[str]) -> tuple:
    """«От одного до десяти» → ``(1, 10)``; не сказали или непонятно — от одного до ста."""
    numbers = numbers_in(re.sub(r"\bтысяч[аи]?\b", "1000", re.sub(r"\bста\b", "сто", words or "")))
    numbers = [LOW, *numbers] if len(numbers) == 1 else numbers
    return tuple(numbers) if len(numbers) == 2 and 0 <= numbers[0] < numbers[1] <= BIGGEST else (LOW, HIGH)
