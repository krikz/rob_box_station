"""Сценарии: свои слова человека, на которые колонка делает сразу несколько дел (ADR-0148).

«Когда я скажу „я ушёл“, погаси свет, выключи радио и пропылесось». Назначают своими словами — разбирает модель, у неё
есть тул. Дальше слова узнаёт код, без модели, а каждое дело идёт той же дорогой, что и сказанное вслух
(``station_host.follow``). Лежат в ``routines.json``."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_words import alike, plural, quoted, words_of

#: Сколько сценариев помнить, сколько дел в одном и сколько слов в его имени.
MOST, DEEDS_MOST, WORDS_MOST = 30, 10, 6
_FILLERS = set("ну а и же ка вот так ладно пожалуйста".split())
#: Этими словами отвечают и останавливают: сценарию они не имя.
_TAKEN = set("да нет стоп стой хватит тихо замолчи отмена отмени не надо ага угу ок окей".split())
_NOUN = re.compile(r"сценари\w*")
_LIST = re.compile(r"какие|какой|что|есть|покажи|перечисли|назови|расскажи|про|о|об|у|тебя|меня|нас|мои|мой|мне|все|ли"
                   r"|за|знаешь|помнишь|умеешь|ты|там|свои|твои")
_FORGET = re.compile(r"(?:забудь|удали|убери|сотри|отмени|выкинь)(?:те)?")
_RUN = re.compile(r"(?:запусти|включи|выполни|сделай|начни|давай|запускай|включай)(?:те)?")
_HOW = "«когда я скажу „я ушёл“, погаси свет и выключи радио»"
#: Так назначают сценарий, и «запомни» в нём лишнее: на это слово ядро само пишет память дома.
_SETTING = re.compile(r"\b(?:если|когда|как только|каждый раз)\b.*\b(?:скаж|говор|услыш|произнес|крикн)|\bна слов[оа]\b"
                      r"|\bсценари", re.IGNORECASE)
_REMEMBER = re.compile(r"\bзапомни(?:те)?\b[\s,.:—-]*(?:что\s+)?", re.IGNORECASE)


class Routine(NamedTuple):
    """``words`` — что скажет человек, ``deeds`` — просьбы по порядку, каждая как сказанная вслух."""

    words: str
    deeds: tuple


class Order(NamedTuple):
    """``run`` — исполнить, ``list`` — рассказать, ``forget`` — забыть, ``which`` — переспросить, какой забыть;
    ``words`` — о каком речь, пусто — обо всех."""

    do: str
    words: str = ""


def _key(text: str) -> list:
    """Слова без «ну» и «вот»; кроме них ничего нет — как сказано."""
    words = words_of(text)
    return [word for word in words if word not in _FILLERS] or words


class Routines:
    """Что назначено. ``running`` — сценарий исполняется: слова другого внутри него — просто слова."""

    def __init__(self, base: Path, log: Callable[[str], None]) -> None:
        self._path, self._log, self.running = base / "routines.json", log, False
        #: Последний ответ: в нём слова человека, и журнал хода их прячет.
        self.told = ""
        self.items: list = []
        try:
            rows = json.loads(self._path.read_text(encoding="utf-8"))
            self.items = [Routine(str(row["words"]), tuple(map(str, row["deeds"]))) for row in rows]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log(f"🎬 routines.json не читается, начинаю с пустого: {exc}")

    # ---------------------------------------------------------------- просьба

    def meant(self, text: str) -> Optional[Routine]:
        """Сценарий, чьи это слова: «я ушла» — тот же, что «я ушёл»."""
        said = _key(text)
        return next((row for row in self.items if said and alike(said, _key(row.words))), None)

    def asked(self, text: str) -> Optional[Order]:
        """Фраза без имени колонки → что с каким сценарием сделать или ``None``: речь о другом."""
        if self.running:
            return None
        mine = self.meant(text)
        if mine:
            return Order("run", mine.words)
        words = _key(text)
        rest = [word for word in words if not _NOUN.fullmatch(word)]
        if len(rest) == len(words):
            return None
        if all(map(_LIST.fullmatch, rest)):
            return Order("list")
        verb = next((do for do, said in (("forget", _FORGET), ("run", _RUN)) if said.fullmatch(rest[0])), "")
        name = " ".join(rest[1:])
        row = self.meant(name) if name else None
        if verb == "run":  # «сделай сценарий: когда я скажу…» — это к модели
            return Order("run", row.words) if row else None if name else Order("list")
        if verb == "forget":
            every = set(rest[1:]) <= {"все", "мои", "свои", "твои"}
            return Order("forget" if name else "which", "" if every else row.words if row else name)
        return None

    def can(self, deed: str, _whole: str) -> bool:
        """Дело по часам: «каждый день в одиннадцать вечера спокойной ночи»."""
        return self.meant(deed) is not None

    def do(self, order: Order) -> str:
        """Выполнить и сказать, что вышло. Сам сценарий (``run``) исполняет хост."""
        return self._answered(order.do, getattr(self, f"_{order.do}")(order.words))

    def _answered(self, do: str, said: str) -> str:
        self.told = said
        self._log(f"🎬 {do}: {quoted(said)}")
        return said

    def rows(self) -> list:
        """Странице: слова и дела по порядку."""
        return [{"words": row.words, "deeds": list(row.deeds)} for row in self.items]

    # ---------------------------------------------------------------- назначить и забыть

    def save(self, words: str, deeds: list, more: bool = False) -> str:
        """Запомнить; те же слова уже назначены — вместо прежнего, а с ``more`` — вдобавок к нему."""
        return self._answered("add" if more else "save", self._save(words, deeds, more))

    def _save(self, words: str, deeds: list, more: bool) -> str:
        words, deeds = _tidy(words), tuple(filter(None, map(_tidy, deeds)))
        key, old = _key(words), self.meant(words)
        if more and old:
            words, deeds = old.words, old.deeds + deeds
        if not key:
            return f"На какие слова? Скажи целиком, например: {_HOW}."
        if not deeds:
            return f"А что делать на «{words}»? Скажи целиком, например: {_HOW}."
        if set(key) <= _TAKEN:
            return f"«{words}» мне и так говорят. Придумай другие слова."
        if len(key) > WORDS_MOST or len(deeds) > DEEDS_MOST:
            return f"Столько не запомню: слов — до {WORDS_MOST}, дел — до {DEEDS_MOST}."
        others = [row for row in self.items if row != old]
        if len(others) >= MOST:
            return f"Больше {MOST} сценариев я не запомню. Забудь что-нибудь лишнее."
        self._keep([*others, Routine(words, deeds)])
        return f"{'Поменял' if old else 'Запомнил'}. Скажешь «{words}» — сделаю: {', '.join(deeds)}."

    def _forget(self, words: str) -> str:
        if not self.items:
            return "Сценариев у меня нет."
        if not words:
            count = len(self.items)
            self._keep([])
            return f"Забыл {count} {plural(count, 'сценарий', 'сценария', 'сценариев')}." if count > 1 else "Забыл."
        gone = self.meant(words)
        if not gone:
            return f"Сценария «{words}» нет. {self._which()}"
        self._keep([row for row in self.items if row != gone])
        return f"Забыл: «{gone.words}»."

    def _which(self, _words: str = "") -> str:
        names = ", ".join(f"«{row.words}»" for row in self.items)
        return f"Есть такие: {names}. Скажи, какой забыть: «забудь сценарий …»." if names else self._list()

    def _list(self, _words: str = "") -> str:
        if not self.items:
            return f"Сценариев пока нет. Назначить можно так: {_HOW}."
        return " ".join(f"«{row.words}» — {', '.join(row.deeds)}." for row in self.items)

    def _keep(self, items: list) -> None:
        self.items = items
        spare = self._path.with_suffix(".tmp")
        try:
            spare.write_text(json.dumps(self.rows(), ensure_ascii=False), encoding="utf-8")
            spare.replace(self._path)
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self._log(f"🎬 routines.json не записан: {exc}")


def _tidy(text: str) -> str:
    """Без кавычек, точек и лишних пробелов; первая буква строчная, если слово не всё из больших."""
    line = " ".join(re.sub(r"[«»„“”\"]", " ", str(text)).split()).strip(" .,!?:;—-")
    return line if line[1:2].isupper() else line[:1].lower() + line[1:]


def bare(text: str) -> str:
    """«Запомни: если я скажу…» — не факт о человеке, а сценарий: модели — без «запомни»."""
    return _REMEMBER.sub("", text, count=1) if _SETTING.search(text) else text


# ------------------------------------------------------------------ тул модели

ROUTINE_TOOL = "routine"
#: Слова, с которых начинается речь о сценариях: без них модели тул не показывают.
ROUTINE_WORDS = tuple("сценари скажу скажем скажет скажут говорю говорим говорит услышишь слово слова словам команд "
                      "добавь".split())
ROUTINE_FACTS = (
    "- You can learn the person's own commands: certain words that make you do several things at once («когда я скажу "
    "„я ушёл“, погаси свет и пропылесось»). Your code knows them later by itself; to set one, call the "
    f"`{ROUTINE_TOOL}` tool, never `memory_save`. Asked whether you can, just say yes.\n")


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "The person's own commands («сценарии»): words that make this speaker do several things at once. `save` — "
        "whenever the person tells you what to do each time they say certain words («когда я скажу „я ушёл“, погаси "
        "свет, выключи радио и пропылесось», «на слово „кино“ погаси лампу»). `add` — one more deed to an old one. "
        "`list`, `forget`, `forget_all` — asked about them. Setting one does nothing now: do not do the deeds "
        "themselves. Say nothing yourself: the speaker does it and answers.")
    return ROUTINE_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": ["save", "add", "list", "forget", "forget_all"]},
        "words": {"type": "string", "description": (
            "In Russian: what the person will say, exactly as they put it, without your name: «я ушёл», «спокойной "
            "ночи».")},
        "deeds": {"type": "array", "items": {"type": "string"}, "description": (
            "For `save` and `add`, in order: each an order in Russian, complete by itself, as the person would say it: "
            "«погаси свет», «выключи радио», «пропылесось на кухне», «поставь будильник на семь утра», «расскажи, "
            "какая сегодня погода». One thing in each. What sounds long — a tale, a song, the radio — goes last.")},
    }}, "action.local", "say"


def install_tool(stand, routines: Routines, unnamed: Callable[[str], str]) -> None:
    """Обработчик тула: человеку отвечает сама колонка (``say``), а не модель. ``unnamed`` — слова без имени колонки."""

    def routine(args: dict) -> tuple:
        do, words, deeds = args.get("do"), unnamed(str(args.get("words") or "")), args.get("deeds")
        if do in ("save", "add"):
            said = routines.save(words, deeds if isinstance(deeds, list) else [deeds] if deeds else [], do == "add")
        elif do in ("list", "forget", "forget_all"):
            every = do == "forget_all"
            said = routines.do(Order("which" if do == "forget" and not words else do[:6], "" if every else words))
        else:
            return False, {"status": "rejected", "detail": f"сценарий не умеет «{do}»"}
        return True, {"status": "done", "say": said}

    setattr(stand.tools, f"_t_{ROUTINE_TOOL}", routine)
