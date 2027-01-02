"""«Угадай животное»: ребёнок загадал зверя, колонка отгадывает его вопросами на «да» и «нет». И наоборот — «загадай
животное»: загадала она, спрашивают дети.

Игра голосом для самых маленьких: хватает слов «да», «нет» и «не знаю». Отгадывает код (ADR-0148): модель сама и за
двадцать вопросов не нашла пингвина, а думала над каждым по две-три секунды. В таблице (``assets/zoo.txt``) звери,
вопросы и у кого как. Дети отвечают по-своему — «кит это рыба», — поэтому ответ никого не вычёркивает, а только меняет,
кто вероятнее. Не угадала — спросит, кто это был, и нового зверя запомнит. Загадав сама, она помнит, кого, а на вопросы
отвечает словами судьи — модели, которой сказано, кто это.

Первого января из машины четыре раза просили поиграть, а связи не было. Отгадывать колонка умеет и без неё: «да» и «нет»
узнаёт своё ухо (:meth:`Seek.expects`), а всё, что она скажет сама, озвучено впрок (:meth:`Zoo.lines`)."""
from __future__ import annotations

import json
import math
import random
import re
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

import station_deepseek
from station_keep import keep_json
from station_offline import PHRASES, ahead
from station_phrases import GO_ON, NO_MORE, QUITS, RIGHTLY, WRONGLY, ways
from station_words import ORDERS, alike, numeral, words_of

if TYPE_CHECKING:
    from station_games import Said

#: Над ответом думают, а то и советуются: столько после каждой фразы слушать без имени.
PATIENCE_S = 45.0
#: Сколько всего спрашивать — вместе с «это жираф?» — и сколько раз ошибиться, прежде чем сдаться.
ROUNDS, MISSES = 24, 4
#: С какой уверенностью называть зверя и во сколько раз чаще загадывают известных.
SURE, OFTEN = 0.6, 3.0
#: «+» — у зверя так, «-» — не так, «~» — бывает по-разному, «?» — колонка не знает; и как на это отвечают.
_ODDS = {"+": {"+": .86, "-": .05, "~": .09}, "-": {"+": .05, "-": .86, "~": .09},
         "~": {"+": .42, "-": .38, "~": .2}, "?": {"+": .33, "-": .33, "~": .33}}
_NOISE = {mark: sum(share * math.log2(share) for share in row.values()) for mark, row in _ODDS.items()}

#: Что говорит судья, когда загадала колонка.
YES, NO, SOME, PAST = "да", "нет", "иногда", "мимо"
RULES = f"""Игра: ведущий загадал животное, а дети вопросами выясняют, какое. Ты судья: тебе говорят, кто загадан, и слова
ребёнка, как их услышало распознавание речи. Ответь одним словом:
{YES} — обычно у этого животного так;
{NO} — обычно не так;
{SOME} — и так и так бывает одинаково часто: «кошка чёрная?»;
{PAST} — это не вопрос о животном и не догадка: дети говорят между собой или о другом."""
NAMING = f"""Ребёнок загадал животное и назвал его, а распознавание речи могло ослышаться: «белый мит ведь» — это белый
медведь. Ответь только именем животного: именительный падеж, единственное число, без пояснений. Назвали не животное и не
сказочного зверя — ответь «{NO}»."""


#: Слова вокруг сути вопроса: «а оно вообще умеет летать?».
_AROUND = frozenset("а и ну или ли же оно он она они его ее у него нее них это этот эта есть умеет может вообще животное "
                    "зверь в во на по из какая какое какой нибудь что очень такое такой ведь еще правда тоже".split())


def _gist(line: list) -> list:
    """Суть вопроса: «у него есть рога» — «рога»."""
    return sorted(word for word in line if word not in _AROUND)


class Zoo:
    """Таблица зверей и память о тех, которых назвали дети, — ``zoo.json`` рядом с настройками."""

    def __init__(self, base: Path, log: Callable[[str], None] = print, judged: Optional[Callable[[str], str]] = None,
                 named: Optional[Callable[[str], str]] = None) -> None:
        """``judged`` и ``named`` — ответ модели по :data:`RULES` и по :data:`NAMING`."""
        self._log, self._path = log, base / "zoo.json"
        self._judged = judged or station_deepseek.asker(RULES, timeout=8, temperature=0.0, max_tokens=8)
        self._named = named or station_deepseek.asker(NAMING, timeout=8, temperature=0.0, max_tokens=12)
        self.names: dict = {}  # имя → как ещё зовут
        self.known: list = []  # кого загадывают чаще: первая часть таблицы
        self.questions: list = []  # вопрос, имя → знак; «-» не записан
        self._asks: list = []  # те же вопросы, как их задают дети: слова и знаки
        #: Прозвучит ли это сейчас: без интернета — только озвученное впрок.
        self.ready: Callable[[str], bool] = lambda text: True
        try:
            self._load((base / "assets" / "zoo.txt").read_text(encoding="utf-8"))
        except OSError as exc:  # выпуск постарше: играет модель
            log(f"🐾 зверей нет: {exc}")
        self.often, self._table = set(self.known), dict.fromkeys(self.names)
        try:
            self._learned = {str(name): dict(told) for name, told in
                             json.loads(self._path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            self._learned = {}
        for name, told in self._learned.items():
            self._add(name, told)

    def _load(self, text: str) -> None:
        beasts, *asks = text.split("\n? ")
        for part, block in enumerate(beasts.split("\n\n")):
            for line in filter(None, block.splitlines()):
                name, *others = (one.strip() for one in line.split(","))
                if line[0] != "#":
                    self.names[name] = tuple(others)
                    self.known += [name] * (not part)
        for block in asks:
            question, *lines = block.strip().splitlines()
            marks = {name.strip(): line[0] for line in lines if line[0] in "+~" for name in line[2:].split(",")}
            self.questions.append((question, marks))
            for asks in (question, *(one for line in lines if line[0] == "=" for one in line[2:].split(","))):
                self._asks.append((_gist(words_of(asks)), marks))

    def _add(self, name: str, told: dict) -> None:
        if name in self.names:
            return
        self.names[name] = ()
        self.often.add(name)
        for question, marks in self.questions:
            mark = told.get(question, "?")
            if mark != "-":
                marks[name] = mark if mark in _ODDS else "?"

    def learn(self, name: str, told: dict) -> None:
        """Новый зверь и что о нём ответили: вопрос → знак."""
        self._add(name, told)
        self._learned = dict([*self._learned.items()][-99:] + [(name, told)])
        try:
            keep_json(self._path, self._learned)
        except OSError as exc:  # не записалось — помнит до перезапуска
            self._log(f"🐾 {self._path.name} не записан: {exc}")

    def lines(self) -> dict:
        """Всё, что колонка говорит в игре сама, по предложениям: ключ → текст. Озвучено — играет и без интернета."""
        told = [*_TOLD, *_MORE, *_MISSED, *(f"Вопросов — {numeral(number)}." for number in range(1, ROUNDS + 1)),
                *(question for question, _marks in self.questions), *(f"Это {name}?" for name in self.names)]
        return ahead(AHEAD, told)

    def voiced(self) -> bool:
        """Озвучена ли игра впрок: слова ложатся по порядку, и хватает последнего."""
        return self.ready(f"Это {next(reversed(self._table))}?")

    def called(self) -> tuple:
        """Как зверей называют вслух: ``((имя, слово), …)``."""
        return tuple((name, " ".join(words_of(one))) for name, others in self.names.items() for one in (name, *others))

    def find(self, line: list) -> str:
        """Кого назвали, в любом падеже: «бегемотика», «белого медведя». Никого — пусто."""
        return next((name for name, others in self.names.items()
                     if any(alike(line, words_of(one)) for one in (name, *others))), "") if line else ""

    def odds(self, told: dict, out: set) -> dict:
        """Кто насколько вероятен, если ответили так: номер вопроса → знак. ``out`` — названные мимо."""
        found = {}
        for name in self.names:
            if name not in out and (name in self._table or self.ready(f"Это {name}?")):  # кого назвали дети, может ещё не звучать
                found[name] = OFTEN if name in self.often else 1.0
                for number, mark in told.items():
                    found[name] *= _ODDS[self.questions[number][1].get(name, "-")][mark]
        whole = sum(found.values()) or 1.0
        return {name: chance / whole for name, chance in found.items()}

    def best(self, odds: dict, past: list, luck=random) -> Optional[int]:
        """Вопрос, ответ на который скажет больше всего. Таких несколько — любой, чтобы партии не повторялись."""
        gains = {}
        for number, (_question, marks) in enumerate(self.questions):
            if number in past:
                continue
            share = {"+": 0.0, "~": 0.0, "?": 0.0}
            for name, mark in marks.items():
                share[mark] += odds.get(name, 0.0)
            share["-"] = 1.0 - sum(share.values())
            told = [sum(part * _ODDS[mark][answer] for mark, part in share.items()) for answer in "+-~"]
            gains[number] = (sum(part * _NOISE[mark] for mark, part in share.items())
                             - sum(part * math.log2(part) for part in told))
        top = max(gains.values(), default=0.0)
        near = 0.06 if past else 0.1  # а начинать — каждый раз с другого
        return luck.choice([number for number, gain in gains.items() if gain >= top - near]) if gains else None

    def knows(self, name: str, line: list) -> str:
        """Ответ из таблицы — сразу, без модели: «он летает?», «у него есть рога?». Такого в ней нет — пусто."""
        gist = _gist(line)
        marks = next((marks for words, marks in self._asks if gist and alike(gist, words)), None)
        return "" if marks is None or "не" in line else {"+": YES, "-": NO, "~": SOME}.get(marks.get(name, "-"), "")

    def judge(self, name: str, question: str) -> str:
        """Что ответить про загаданного; связи нет — пусто. Звать из своего потока."""
        line = self._ask(self._judged, f"Загадан: {name}. Ребёнок говорит: «{question}»")
        return line[0] if line and line[0] in (YES, NO, SOME, PAST) else ""

    def call(self, heard: str) -> str:
        """Имя зверя по тому, что расслышало облако: «утка нос» — утконос. «Нет» — это не зверь, пусто — нет связи."""
        line = self._ask(self._named, f"Ребёнок сказал: «{heard}»")
        return " ".join(line) if line and len(line) < 4 and "".join(line).isalpha() else ""

    @staticmethod
    def _ask(think, question: str) -> list:
        try:
            return words_of(think(question)) if think else []
        except Exception:  # noqa: BLE001 — сеть, модель: попросим повторить
            return []


_FILL = (r"(?:(?:а|и|ну|ка|же|давай|давайте|хочу|хотим|может|можем|теперь|лучше|тогда|еще|раз|снова|пожалуйста|мне|нам|ты"
         r"|со мной|с нами|с тобой|игра|(?:(?:по)?игра|сыгра)(?:ем|й|йте|ть)|в|во|игру) )*")
_BEAST = (r"(?:(?:мое|моего|любое|любого|как(?:ое|ого) (?:нибудь|то)|одно|одного|новое|нового|другое|другого|свое) )*"
          r"(?:животн(?:ое|ых|ого)|звер(?:я|ей|ька|ушку|юшку))")
_ITS_TURN = r"(?: (?:а |и |теперь )?(?:ты )?(?:(?:у|от)гад\w+|спрашива\w+|задавай вопросы))"
#: «Угадай животное», «давай я загадаю зверя, а ты отгадаешь».
_SEEK = re.compile(
    rf"{_FILL}(?:(?:у|от)гад(?:ай|айте|ывай|ывайте|аешь|аете) {_BEAST}"
    rf"|(?:я|мы) (?:(?:буду|будем) загадывать|загадаю|загадаем|загадыва\w+) {_BEAST}{_ITS_TURN}?)"
    r"(?: пожалуйста| еще| раз)*")
#: «Загадал зверя, спрашивай», «угадай, кого я загадал»: зверь уже есть. «Сказал» — так «загадал» расслышало облако 1.01.
_READY_MADE = re.compile(
    rf"(?!.*\bты загада){_FILL}(?:(?:у|от)гад(?:ай|айте|ывай|ывайте|аешь|аете) (?:кого (?:\w+ )?загада\w+(?: \w+)?|кто я)"
    rf"|(?:\w+ )?загада(?:л|ла|ли) {_BEAST}{_ITS_TURN}?"
    rf"|(?:\w+ )?(?:загада|сказа)(?:л|ла|ли) (?:{_BEAST} )?(?:а |и |теперь )?(?:ты )?спрашива\w+)"
    r"(?: пожалуйста| еще| раз)*")
#: «Загадай животное», «загадай зверя, а мы будем угадывать».
_HIDE = re.compile(rf"{_FILL}загад(?:ай|айте|ывай|ывайте|аешь|ываешь) (?:(?:мне|нам|детям|еще) )*{_BEAST}"
                   r"(?: пожалуйста| еще| (?:а )?(?:я|мы|дети) (?:(?:буд\w+|попробу\w+) )?(?:у|от)гад\w+)*")

_STOP = frozenset("хватит стоп надоело достаточно конец закончим закончили довольно".split())
_GIVE_UP = frozenset("сдаюсь сдаемся сдаешься сдавайся".split())
_HINT = frozenset("подскажи подскажите подсказку подсказка намекни намек помоги".split())
_AGAIN = frozenset("повтори повторить прослушал прослушала спрашивай продолжай продолжим продолжаем".split())
_BACK = frozenset("ошибся ошиблась ошиблись перепутал перепутала передумал передумала неправильно".split())
_READY = frozenset("да ага угу загадал загадала загадали готов готова готовы готово все есть придумал придумала давай "
                   "спрашивай начинай поехали уже конечно можно".split())
_WAIT = frozenset("подожди подождите погоди погодите сейчас минутку секунду думаю подумать нет неа не щас".split())
_TRUE = frozenset("да ага угу ого конечно точно верно правильно есть умеет может угадал угадала всегда именно ура "
                  "молодец".split())
#: Одинокое «нет» и «неа» детским голосом облако слышит и так: «нэт», «нэ а», «мя».
_FALSE = frozenset("нет не неа никогда нету мимо неправильно неверно нэт нэ нэа нат нить нач анет ме мя".split())
_HALF = frozenset("иногда бывает бывают редко немного немножко чуть почти когда смотря наверное наверно вроде быть".split())
_MORE_YES = frozenset("да ага угу давай еще конечно хочу хотим загадывай загадай следующее другое новое одно дальше ладно "
                      "можно ну а и раз разок одну загадал загадала готов готова готово".split())
_MORE_NO = frozenset("нет не неа хватит стоп надоело потом достаточно конец закончим закончили довольно".split())
#: Слова вокруг зверя: «это был бегемотик», «нет, я загадывал жирафа».
_BESIDE = frozenset("а и ну или же это этот эта был была было у меня я мы мой моя мое загадал загадала загадали загадывал "
                    "загадывала он она оно наверное может быть думаю ой ура вот просто обычный обычная животное зверь "
                    "нет не да".split())
#: На такое «да» и «нет» не ответишь.
_OPEN = re.compile(r"(?:(?:а|и|ну|так|но|это) )*(?:кто|что|чем|чего|где|куда|откуда|когда|почему|зачем|как|сколько|какой"
                   r"|какая|какое|какие|какого)(?! (?:то|нибудь|либо|бы|будто|раз)\b)")

#: Так зовутся слова игры, озвученные впрок.
AHEAD = "zoo-"
_BEGIN = "Загадай животное, только вслух не говори! Я буду спрашивать, а ты отвечай: да, нет или не знаю. Загадал?"
_RULE, _NEXT_ONE = "Отвечай: да, нет или не знаю.", "Загадывай нового зверя. Готово?"
_ALOUD, _WAITS = "Ой, ты сказал вслух! Загадай другого, потихоньку. Готово?", "Жду. Загадаешь — скажи «готово»."
_WARM, _BACK_TO, _SAY_IT = "Кажется, догадываюсь.", "Хорошо, ещё раз.", "Можно ответить: да, нет или не знаю."
_WON, _GAVE_UP, _MISSED_ALL, _WHO = "Ура, угадал!", "Сдаюсь!", "Мимо. Сдаюсь!", "Кто это был?"
_SECRET, _KNEW, _NOT_A_BEAST = "Хорошо, пусть будет секрет.", "Знаю такого, а не догадался.", "Такого зверя я не знаю."
_WHO_AGAIN, BYE = "Связь подвела. Скажи ещё раз: кто это был?", "Хорошо, в другой раз."
_TOLD = (_BEGIN, _RULE, _NEXT_ONE, _ALOUD, _WAITS, _WARM, _BACK_TO, _SAY_IT, _WON, _GAVE_UP, _MISSED_ALL, _WHO, _SECRET, _KNEW,
         _NOT_A_BEAST, _WHO_AGAIN, BYE)


#: Чего ждут: загадали ли, ответа на вопрос, угадала ли, играть ли ещё.
_ON_READY = ways(go="""да|ага|угу|(/да/все/уже/я/да я) (загадал/загадала)|(/да/все/уже/мы/да мы) загадали|(/да/все) (готово/готов/готова)
                    |(/я) (придумал/придумала)|(/да/давай/готово) спрашивай|поехали|(/да) давай""",
                 wait="""(/еще) (подожди/погоди)|(/погоди/подожди) сейчас|нет|неа|(/нет) еще нет|нет еще|(/погоди/подожди/еще/я еще) думаю
                    |дай подумать""", stop=QUITS)
_ON_QUESTION = ways(yes="""да|ага|угу|да да|ну да|(/да) конечно|конечно да|(/да) есть|(/да) у (него/нее) есть|(/да) умеет|(/да) точно
                        |правильно|(вроде/наверное) да""",
                    no="""нет|неа|нет нет|ну нет|(/нет) нету|(/нет) у (него/нее) (нет/нету)|(/нет) не умеет|нет конечно|конечно нет
                        |(/нет) никогда|(вроде/наверное) нет""",
                    half="иногда|бывает|редко|немножко|чуть чуть|наверное|может быть|не совсем|не очень|(/нет) не всегда",
                    unknown="не знаю|я не знаю|не помню|мы не знаем", again="повтори",
                    back="ошибся|я ошибся|я ошиблась|перепутал", give="сдавайся", stop=QUITS)
_ON_GUESS = ways(yes=f"{RIGHTLY}|да это (он/она)|молодец|молодец угадал",
                 no=f"{WRONGLY}|(/нет) не (он/она)|нет не это|нет это не (он/она)|мимо", stop=QUITS)
_ON_MORE = ways(yes=GO_ON, no=NO_MORE)
_SECRETS = ways(secret="секрет|это секрет|не скажу")

_MORE = ("Ещё раз?", "Сыграем ещё?")
_MISSED = ("Мимо! ", "Эх, не угадал. ", "Хм, нет так нет. ")
_NOT_SO = ("Спроси так, чтобы я мог ответить «да» или «нет».", "На такое не отвечаю. Спроси, чтобы вышло «да» или «нет».")
_LOST = ("Связь подвела. Повтори вопрос.", "Связь плохая, не разобрал. Ещё раз?")
_SOMETIMES = ("Бывает и так, и так.", "Иногда.")


def asked(text: str) -> Optional[Callable]:
    """Во что зовут: :class:`Seek` — отгадывает колонка, :class:`Hide` — загадывает. ``None`` — зовут не сюда."""
    line = " ".join(words_of(text))
    if _READY_MADE.fullmatch(line):
        return partial(Seek, ready=True)
    return Seek if _SEEK.fullmatch(line) else Hide if _HIDE.fullmatch(line) else None


def answer_of(line: list, question: str) -> str:
    """Что ответили: «+» — да, «-» — нет, «~» — бывает, «?» — не знают. Пусто — это не ответ."""
    words = set(line)
    if words & {"незнаю", "понятия"} or "не" in words and words & {"знаю", "знаем", "помню", "уверен", "уверена"}:
        return "?"
    if words & _HALF and not words & {"да", "нет"} or "не" in words and words & {"всегда", "все", "очень", "совсем"}:
        return "~"
    if words & _FALSE:
        return "-"
    return "+" if words & _TRUE or words and words <= set(words_of(question)) else ""


class _Party:
    """Общее у обеих игр: зверь за зверем, пока не скажут «хватит»."""

    over, called, patience = False, "в угадай животное", PATIENCE_S
    #: С этого начинают просьбу, а не ход.
    orders = ORDERS - {"давай", "подожди"}

    def __init__(self, zoo: Zoo, reply, luck=random) -> None:
        """``reply`` — :class:`station_games.Reply`."""
        self._zoo, self._reply, self._luck = zoo, reply, luck
        self.given = self.solved = 0
        self._offered = False  # спросили «ещё раз?»

    def begin(self):
        self.given, self._offered = self.given + 1, False
        return self._start(self.given == 1)

    def take(self, said: "Said"):
        """Ход — или ``None``: сказали о другом."""
        words, line = said.words, words_of(said.text)
        helps = words & (_HINT | _GIVE_UP | _AGAIN)
        if not line or said.aside and not helps:
            return None
        if self._offered:
            return (self._end() if words & _MORE_NO and len(line) < 5 else
                    self.begin() if words & _MORE_YES and words <= _MORE_YES else None)
        if line[0] in (ORDERS if said.called else self.orders) and not helps:
            return None
        if words & _STOP and len(line) < 5:
            return self._end()
        return self._turn(line, [word for word in line if word not in _BESIDE], said)

    def expects(self) -> tuple:
        """Что сейчас могут ответить: ``((смысл, фраза), …)``."""
        return _ON_MORE if self._offered else self._answers()

    def _answers(self) -> tuple:
        return ()

    def stumped(self):
        """Ответа не разобрать и со второго раза. ``None`` — слушать дальше."""
        return None

    def _more(self, told: str, name: str = "", brief: str = ""):
        """``brief`` — то же без имён: их впрок не озвучивают."""
        self._offered = True
        more = self._luck.choice(_MORE)
        return self._reply(f"{told} {more}", f"figure {name}" if name else "", asks=True, brief=f"{brief} {more}" if brief else "")

    def _end(self):
        self.over = True
        score = f"Зверей было {numeral(self.given)}, угадано — {numeral(self.solved)}." if self.given > 1 else ""
        return self._reply(score or BYE, "won" * (self.solved > 1), brief=BYE)

    def _say(self, words: str):
        return self._reply(words, asks=True)


class Seek(_Party):
    """Колонка отгадывает. Дальше слушает тот, кто в ``_next``."""

    def __init__(self, zoo: Zoo, reply, luck=random, ready: bool = False) -> None:
        """``ready`` — зверя уже загадали: спрашивать сразу."""
        super().__init__(zoo, reply, luck)
        self._has_one = ready

    def _answers(self) -> tuple:
        if self._next == self._heard_who:
            return (*self._zoo.called(), *_SECRETS)
        return {self._ready: _ON_READY, self._judged: _ON_GUESS}.get(self._next, _ON_QUESTION)

    def stumped(self):
        """Кто это был, своим ухом не разобрать: в таблице такого нет."""
        naming = self._next == self._heard_who and not self._offered
        return self._more(_NOT_A_BEAST, brief=_NOT_A_BEAST) if naming else None

    def _start(self, first: bool):
        self._told: dict = {}  # номер вопроса → знак
        self._past: list = []  # о чём уже спросили
        self._out: set = set()
        self._rounds, self._guess, self._warm, self._next = 0, "", False, self._ready
        if first and self._has_one:
            return self._ask(f"{_RULE} ")
        return self._say(_BEGIN if first else _NEXT_ONE)

    def _turn(self, line: list, bare: list, said: "Said"):
        if said.words & _GIVE_UP:
            return self._give_up(_GAVE_UP)
        named = self._zoo.find(bare)
        if named and self._next == self._ready:
            return self._say(_ALOUD)
        return self._confessed(named) if named and named != self._guess else self._next(line, bare, said)

    def _ready(self, line: list, bare: list, said: "Said"):
        """Ждали, пока загадают."""
        if said.words & _WAIT:
            return self._say(_WAITS)
        return self._ask() if said.words & _READY or len(line) < 3 else None  # «загадал» слышится и как «захадал»

    def _ask(self, before: str = ""):
        """Следующий вопрос — или догадка, если колонка почти уверена."""
        odds = self._zoo.odds(self._told, self._out)
        name, number = max(odds, key=odds.get), self._zoo.best(odds, self._past, self._luck)
        self._rounds += 1
        if odds[name] >= SURE or number is None or self._rounds > ROUNDS - MISSES:
            self._guess, self._next = name, self._judged
            return self._say(f"{before}Это {name}?")
        if not (before or self._warm) and odds[name] > SURE / 2 and self._rounds > 4:
            before, self._warm = f"{_WARM} ", True
        self._past.append(number)
        self._guess, self._next = "", self._answered
        return self._say(before + self._question())

    def _question(self) -> str:
        return self._zoo.questions[self._past[-1]][0]

    def _answered(self, line: list, bare: list, said: "Said"):
        """Ждали «да» или «нет»."""
        if said.words & _AGAIN:
            return self._say(self._question())
        if said.words & _BACK and len(self._past) > 1:
            self._past.pop()
            self._told.pop(self._past[-1], None)
            return self._say(f"{_BACK_TO} {self._question()}")
        mark = answer_of(line, self._question())
        if not mark:
            return self._say(f"{_SAY_IT} {self._question()}") if len(line) < 6 else None
        if mark != "?":
            self._told[self._past[-1]] = mark
        return self._ask()

    def _judged(self, line: list, bare: list, said: "Said"):
        """Ждали, угадала ли."""
        question = f"Это {self._guess}?"
        mark = answer_of(line, question)
        if mark == "+":
            self.solved += 1
            count = f"Вопросов — {numeral(self._rounds)}."
            return self._more(f"{_WON} Это {self._guess}. {count}", self._guess, f"{_WON} {count}")
        if not mark:
            return self._say(question) if len(line) < 6 else None
        self._out.add(self._guess)
        if len(self._out) >= MISSES or self._rounds >= ROUNDS:
            return self._give_up(_MISSED_ALL)
        return self._ask(self._luck.choice(_MISSED))

    def _give_up(self, before: str):
        self._guess, self._next = "", self._heard_who
        return self._say(f"{before} {_WHO}")

    def _heard_who(self, line: list, bare: list, said: "Said"):
        """Ждали, кто это был. Такого в таблице нет."""
        if not bare or said.words & {"скажу", "секрет"}:
            return self._more(_SECRET, brief=_SECRET)
        heard = " ".join(bare)
        return self._reply("", asks=True, later=lambda: self._new(self._zoo.call(heard))) if len(bare) < 5 else None

    def _new(self, name: str):
        """Имя, как его поняла модель: знакомый, новый или вовсе не зверь."""
        if not name:
            return self._say(_WHO_AGAIN)
        known = self._zoo.find(words_of(name))
        if known:
            return self._confessed(known)
        if name == NO:
            return self._more(_NOT_A_BEAST, brief=_NOT_A_BEAST)
        self._zoo.learn(name, {self._zoo.questions[number][0]: mark for number, mark in self._told.items()})
        return self._more(f"{name.capitalize()}! Такого я не знал. Запомню, в другой раз угадаю.", name)

    def _confessed(self, name: str):
        """Это был знакомый зверь. О нём ответили не так, как думала колонка, — скажет."""
        denied = (self._zoo.questions[number] for number, mark in self._told.items() if mark == "-")
        odd = next((question for question, marks in denied if marks.get(name) == "+"), "")
        thought = f" А я думал: {odd[0].lower()}{odd[1:-1]}." if odd else ""
        return self._more(f"{name.capitalize()}! {_KNEW}{thought}", name, _KNEW)


class Hide(_Party):
    """Загадала колонка."""

    orders = ORDERS - frozenset("кто что где когда какая какой какое какие как куда откуда чей кого кому чего чему чем "
                                "почему зачем сколько можно давай умеешь".split())

    def __init__(self, zoo: Zoo, reply, luck=random) -> None:
        super().__init__(zoo, reply, luck)
        self.name, self._left, self._hints, self._asked = "", [], [], 0

    def _start(self, first: bool):
        self._left = self._left or list(self._zoo.known)
        self.name = self._luck.choice(self._left)
        self._left.remove(self.name)
        own = sorted(((len(marks), question) for question, marks in self._zoo.questions if marks.get(self.name) == "+"),
                     reverse=True)
        #: Сперва то, что есть у многих, потом — только у него.
        self._hints = [f"{question[:-1]}." for _many, question in own[-4:]] + [f"Начинается на «{self.name[0].upper()}»."]
        self._asked = 0
        return self._say("Загадал животное! Спрашивай, а я отвечу: да или нет. Угадаешь, кто это?" if first else
                         "Загадал нового зверя. Спрашивай!")

    def _turn(self, line: list, bare: list, said: "Said"):
        if said.words & _GIVE_UP:
            return self._more(f"Это {self.name}!", self.name)
        if said.words & _HINT:
            return self._say(self._hints.pop(0) if self._hints else "Подсказки кончились. Скажи «сдаюсь» — и назову.")
        named = self._zoo.find(bare)
        if named == self.name:
            self.solved += 1
            return self._more(f"Верно, это {self.name}! Вопросов — {numeral(self._asked + 1)}.", self.name)
        if _OPEN.match(" ".join(line)) and len(line) < 7:
            return self._say(self._luck.choice(_NOT_SO))
        known, question = self._zoo.knows(self.name, line), said.text
        if known and not named or not _gist(line):  # «это…» — ещё думает
            return self._answer(known or PAST)
        return self._reply("", asks=True, later=lambda: self._answer(self._zoo.judge(self.name, question), named))

    def _answer(self, told: str, named: str = ""):
        """Ответ — словами. Дети переговариваются — молчим. ``named`` — назвали другого зверя."""
        if told == PAST and not named:
            return self._reply("", asks=True)
        if not told:
            return self._say(self._luck.choice(_LOST))
        self._asked += 1
        if named:  # «медведь?» — а загадан белый
            return self._say("Тепло! А кто именно?" if told == YES else f"Нет, это не {named}.")
        return self._say(self._luck.choice({YES: PHRASES["game_yes"], NO: PHRASES["game_no"]}.get(told, _SOMETIMES)))
