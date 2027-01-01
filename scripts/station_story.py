"""«Расскажи сказку с выбором»: сцену придумывает модель, а что дальше, решает ребёнок — и сказка идёт за ним.

Одной модели это не давалось: на «а я буду выбирать, что дальше» она рассказывала до конца и ни о чём не спрашивала
(1.01.2027). Теперь код считает сцены, помнит, что уже было и кто каким голосом говорит, и понимает ответ (ADR-0148).
Пока сцена звучит, пишутся оба продолжения, и выбранное начинается сразу. На лампе — то, о чём сцена."""
from __future__ import annotations

import json
import random
import re
import threading
from typing import TYPE_CHECKING, Callable, NamedTuple, Optional

import station_deepseek
from station_words import ORDERS, same, words_of

if TYPE_CHECKING:
    from station_games import Said

#: Сцен в сказке; после последней не спрашивают. Столько ждать ответа: ребёнок думает дольше взрослого.
SCENES, PATIENCE_S = 5, 25.0
#: Длиннее — не ответ, а разговор рядом.
ANSWER_WORDS, TOPIC_WORDS = 14, 10

RULES = """Ты рассказываешь ребёнку сказку, в которой он сам выбирает, что будет дальше. Пишешь по одной сцене. Ответ — один
JSON, без пояснений:
{"picture": "лиса с фонарём у входа в пещеру", "heroes": [{"name": "Лиса", "gender": "female"}], "lines": ["Тропинка
привела Лису к горе.", "Лиса: Кто здесь живёт?"], "question": "Куда пойдёт Лиса: в пещеру или к реке?", "options": ["в
пещеру", "к реке"]}

lines — три–пять строк, вместе не больше шестидесяти слов. Слова героя — отдельная строка: его имя, двоеточие, реплика.
Строку без имени читает рассказчик, слов героев он не пересказывает. heroes — все, кто говорит в этой сцене; gender — male
или female.
question — один короткий вопрос ребёнку, в нём те же два пути, что в options; путь — два–четыре слова. Пути непохожие, и оба
манят.
picture — что нарисовать к сцене: кто (не имя, а «котёнок»), что он делает и где, до восьми слов.

Ребёнок выбрал — продолжай с этого места и так, чтобы выбор что-то менял. Предложил своё — пусть так и будет. Сказанного не
повторяй, прежних героев не теряй; имя у героя одно на всю сказку и перед его словами всегда оно. Сказка добрая и смешная:
страшное — чуть-чуть и не всерьёз, никто не умирает. Слова простые: всё прочтут вслух. Ни кавычек, ни скобок, ни тире в
начале строки, числа — словами.
В последней сцене всё хорошо кончается: question — пустая строка, options — пустой список."""

#: Про кого рассказать, если ребёнку всё равно.
TOPICS = ("ёжика, который нашёл карту", "паровозик, который хотел к морю", "лисёнка и потерянную звезду",
          "девочку и говорящий зонт", "маленького дракона, который боялся высоты", "кота-капитана и остров снов",
          "снеговика, который отправился на юг", "мышонка и лунный сыр")

_TALE = re.compile(r"\b(?:сказ(?:к[аиуе]|ку|ок)|истори[яюи]|приключени[ея])\b")
#: Чем такая сказка отличается от обычной: выбирает человек.
_CHOOSES = re.compile(
    r"\b(?:(?:а|и|но|где|чтобы|что бы|в которой|там) )*(?:я|мы)(?: (?:сам|сама|сами|тут|там))*"
    r"(?: (?:буду|будем|хочу|хотим|могу|смогу|сможем))?(?: (?:сам|сама|сами))*"
    r" (?:выбира|реша|подсказыва|придумыва)\w*(?: (?:что|куда|как|кто|сам|сама|сами|дальше|будет|было|пойдет|идти|делать"
    r"|героям?|ему|ей|им))*"
    r"|с выбор(?:ом|ами)|интерактивн\w+|с вариантами"
    r"|(?:(?:давай|вместе|со мной|с нами) )*(?:сочин|придум)\w+(?: (?:вместе|со мной|с нами))+"
    r"|(?:давай(?:те)? )?вместе (?:сочин|придум)\w+"
    r"|(?:поигра|сыгра|игра)\w+(?: (?:со мной|с нами))* в (?=сказк)")
_ABOUT = re.compile(r"(?:^| )(?:про|о|об|обо) (?P<about>.+)")
_STOP = frozenset("хватит надоело стоп конец закончим закончили довольно достаточно".split())
_ANY = re.compile(r"(?:не знаю|(?:мне )?все равно|без разницы|любо[ейюм]\w*|(?:сам|ты) (?:выбери|реши|придумай|выбирай|решай)"
                  r"|(?:выбери|реши|придумай|выбирай|решай) (?:сам|ты))")
_AGAIN = frozenset("повтори повторить варианты расслышал расслышала".split())
_FIRST = frozenset("первое первый первую первая 1".split())
_SECOND = frozenset("второе второй вторую вторая 2".split())
#: С этого начинают и просьбу к колонке, и ход в сказке: «открой сундук». В сказке — если дальше слово из неё.
_DEEDS = frozenset("найди открой закрой зажги погаси брось верни проверь подожди скажи спроси".split())
#: На выбор не похоже: сказали «угу» — переспросить.
_EMPTY = frozenset("да ага угу ну давай и а вот это ой так хорошо ладно дальше продолжай".split())
_SMALL = frozenset("и в во на к ко с со за по под над из у о об от до или не а то он она они его ее их".split())
#: Герой, чей пол модель не назвала: «Сурок» — он, «Сова» — она.
_GENDERS = ("male", "female")


def asked(text: str) -> Optional[str]:
    """Про кого такая сказка — пусто, если не сказали; просят не её — ``None``."""
    said = " ".join(words_of(text))
    chooses = _CHOOSES.search(said)
    if not chooses or not _TALE.search(said) or len(said.split()) > 20:
        return None
    rest = " ".join(f"{said[:chooses.start()]} {said[chooses.end():]}".split())
    about = _ABOUT.search(rest)
    topic = re.sub(r" (?:а|и|но|где|пожалуйста)$", "", about["about"]) if about else ""
    return " ".join(word for word in topic.split()[:TOPIC_WORDS])


class Scene(NamedTuple):
    """Сцена, как она прозвучит: ``told`` — слова и чей это голос (пусто — рассказчик), ``picture`` — что на лампе."""

    told: tuple
    picture: str
    options: tuple = ()
    number: int = 1


def teller(voices: Callable[[], list]) -> Optional[Callable]:
    """Чем начать сказку: про кого и :class:`station_games.Reply` → :class:`Story`. Придумывать некому: нет ключа —
    ``None``."""
    think = station_deepseek.asker(RULES, timeout=25, temperature=0.9, max_tokens=700)
    return think and (lambda topic, reply: Story(topic, reply, think, voices))


class Lost(Exception):
    """Продолжения нет: модель не ответила или написала не то."""


class _Draft:
    """Сцена, которую пишут в своём потоке, пока звучит прошлая. Спросят раньше — подождут."""

    def __init__(self, write: Callable[[], dict]) -> None:
        self._write, self._ready, self._sheet = write, threading.Event(), None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            self._sheet = self._write()
        except Exception:  # noqa: BLE001 — сеть, модель, не тот JSON: выберут этот путь — спросим ещё раз
            self._sheet = None
        finally:
            self._ready.set()

    def sheet(self) -> Optional[dict]:
        self._ready.wait()
        return self._sheet


def sheet_of(answer: str, last: bool) -> dict:
    """Лист сцены из ответа модели. Не сошёлся — ``ValueError``."""
    sheet = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])
    lines = [" ".join(line.split()) for line in sheet["lines"] if isinstance(line, str) and line.strip()]
    options = [" ".join(path.split()).strip(" .?!") for path in sheet.get("options") or () if isinstance(path, str)]
    question = str(sheet.get("question") or "").strip()
    if not lines or not last and (len(options) != 2 or not question):
        raise ValueError("не сцена")
    heroes = {" ".join(str(hero["name"]).split()): str(hero.get("gender") or "") for hero in sheet.get("heroes") or ()
              if isinstance(hero, dict) and hero.get("name")}
    return {"lines": lines, "picture": str(sheet.get("picture") or "").strip(), "heroes": heroes,
            "question": "" if last else question, "options": () if last else tuple(options)}


class Story:
    """Одна сказка. Живёт в памяти, пока её рассказывают."""

    over, called, patience = False, "в сказку с выбором", PATIENCE_S

    def __init__(self, topic: str, reply, think: Callable[[str], str], voices: Callable[[], list],
                 choose=random.choice) -> None:
        """``reply`` — :class:`station_games.Reply`; ``think`` — вопрос модели (:data:`RULES`) → её ответ; ``voices`` —
        чем говорить героям: ``[(голос, пол)]``."""
        self._topic, self._reply, self._think, self._voices, self._choose = topic, reply, think, voices, choose
        #: Рассказанное и выбранное — строками для модели; голоса тех, кто уже говорил.
        self._past: list = []
        self._cast: dict = {}
        self._question, self._options, self._drafts = "", (), {}
        self.number = 0

    def begin(self):
        if self._topic:
            return self._scene("")
        return self._reply(self._choose(("Про кого будет сказка?", "Давай! Про кого?")), asks=True)

    def take(self, said: "Said"):
        """Выбор, свой вариант, «повтори», «хватит» — или ``None``: сказали о другом."""
        line = words_of(said.text)  # «первое» облако пишет цифрой; «Thank you.» — ослышка в тишине
        if not re.search("[а-я12]", " ".join(line)) or len(line) > ANSWER_WORDS:
            return None
        if said.words & _STOP and len(line) < 5:
            self.over = True
            return self._reply("Хорошо, доскажем в другой раз.")
        if not self._topic:
            return self._about(said, line)
        path = self._chosen(line)
        if path is None and _ANY.search(" ".join(line)):
            path = self._choose((0, 1))
        if path is not None:
            return self._scene(self._options[path])
        if said.aside or line[0] in ORDERS - {"давай"} and not (line[0] in _DEEDS and self._speaks_of_it(line[1:])):
            return self._reply(self._question, asks=True) if set(line) & _AGAIN else None
        if set(line) <= _EMPTY | _AGAIN:
            return self._reply(self._question, asks=True)
        return self._scene(" ".join(said.text.split()).strip(" .!?"))

    def _about(self, said: "Said", line: list):
        """Ответ на «про кого?»."""
        if line[0] in ORDERS - {"давай"}:
            return None
        bare = re.sub(r"^(?:(?:а|ну|давай|пусть|будет|сказку|хочу|можно|расскажи) )*(?:(?:про|о|об) )?", "", " ".join(line))
        self._topic = self._choose(TOPICS) if not bare or _ANY.search(" ".join(line)) else bare
        return self._scene("")

    def _chosen(self, line: list) -> Optional[int]:
        """Какой из двух путей назвали: по счёту или по словам, которых нет в другом."""
        words = set(line)
        if bool(words & _FIRST) != bool(words & _SECOND):
            return int(bool(words & _SECOND))
        paths = [[word for word in words_of(path) if word not in _SMALL] for path in self._options]
        near = [sum(any(same(word, one) for one in line) for word in path) for path in paths]
        return near.index(max(near)) if len(set(near)) == 2 else None

    def _speaks_of_it(self, line: list) -> bool:
        """Названо ли то, что есть в последней сцене: герой или вещь."""
        scene = [word for word in words_of(" ".join(self._past[-6:])) if len(word) > 3] + words_of(" ".join(self._cast))
        return any(same(word, one) for word in line if word not in _SMALL for one in scene)

    def _scene(self, choice: str):
        """Ход — сцена: её пишут или уже написали."""
        last = self.number + 1 >= SCENES
        return self._reply("", asks=not last, scene=lambda: self._told(choice, last))

    def _told(self, choice: str, last: bool) -> Scene:
        """Рассказать — звать из своего потока: продолжение, может быть, ещё пишется."""
        draft = self._drafts.get(choice)
        past = [*self._past, *([f"Ребёнок выбрал: {choice}."] if choice else [])]
        sheet = draft.sheet() if draft else None
        if sheet is None:
            try:
                sheet = self._written(past, self.number + 1)
            except Exception as exc:  # noqa: BLE001 — сеть, модель: сказка ждёт на том же месте
                raise Lost(f"{type(exc).__name__}: {exc}") from exc
        self.number, self.over = self.number + 1, last
        self._past = [*past, f"Сцена {self.number}.", *sheet["lines"], *filter(None, [sheet["question"]])]
        self._question, self._options = sheet["question"], sheet["options"]
        told = [self._line(line, sheet["heroes"]) for line in sheet["lines"]]
        # пока эта звучит, пишутся обе следующие
        self._drafts = {path: _Draft(self._writer([*self._past, f"Ребёнок выбрал: {path}."], self.number + 1))
                        for path in self._options}
        end = "Вот и сказке конец! Хочешь другую — скажи «ещё раз»." if last else self._question
        return Scene((*told, (end, "")), sheet["picture"], self._options, self.number)

    def _writer(self, past: list, number: int) -> Callable[[], dict]:
        return lambda: self._written(past, number)

    def _written(self, past: list, number: int) -> dict:
        """Лист сцены ``number`` от модели; написала не то — ещё раз."""
        last, heroes = number >= SCENES, ", ".join(self._cast)
        question = "\n".join([f"Сказка про {self._topic}.", *past, *[f"Уже говорили: {heroes}."] * bool(heroes),
                              f"Напиши сцену {number} из {SCENES}." + " Она последняя: закончи сказку." * last])
        try:
            return sheet_of(self._think(question), last)
        except (ValueError, KeyError, TypeError):
            return sheet_of(self._think(question), last)

    def _line(self, line: str, heroes: dict) -> tuple:
        """Строка без имени и голос того, кто её говорит. Забыла модель назвать его среди героев — узнаём по рассказу."""
        name, _, words = line.partition(":")
        called = words_of(name)
        if not called or not words.strip():
            return line, ""
        who = next((hero for hero in (*heroes, *self._cast) if set(called) <= set(words_of(hero))), None)
        if not who and len(called) < 3 and name[0].isupper() and self._met(called):
            who = name.strip()
        return (words.strip(), self._voice(who, heroes.get(who) or _GENDERS[called[-1][-1] in "ая"])) if who else (line, "")

    def _met(self, called: list) -> bool:
        """Говорят ли об этом герое ещё где-нибудь: «Сурок: …» — да, «Вдруг: …» — нет."""
        told = words_of(" ".join(self._past))
        return all(sum(same(word, one) for one in told) > 1 for word in called)

    def _voice(self, who: str, gender: str) -> str:
        """Голос героя — один на всю сказку: свободный его пола, нет такого — любой свободный, нет и его — рассказчик."""
        if who not in self._cast:
            free = [(voice, sex) for voice, sex in self._voices() if voice not in self._cast.values()]
            self._cast[who] = next((voice for voice, sex in free if sex == gender), free[0][0] if free else "")
        return self._cast[who]
