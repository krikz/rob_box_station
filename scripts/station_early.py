"""Начать рассказ, пока модель его дописывает.

Сказку она пишет от пяти до пятнадцати секунд, а первый абзац готов вскоре после первого слова. Ответ приходит по кусочкам
(ядро 0.7.389, ``rob_box_llm.pieces``): дописан абзац — он уже звучит, а когда команда придёт целиком и ядро её одобрит, за
ним встанут остальные.

Раньше срока — только то, что наверняка прозвучит так же: первый абзац сказки или стиха, который читает рассказчик обычным
голосом колонки. Песни, дела, реплики героев и чужие голоса — как раньше."""
from __future__ import annotations

import contextlib
import json
import re
from typing import Any, Callable, Iterable, Optional

from station_stand import STALLING

#: Что рассказывают подряд, как обычную речь. Абзац длиннее ядро не примет.
KINDS, LONGEST = ("tale", "poem"), 400
#: Чья реплика, модель пишет в ней самой: «Лиса: Пойдём!», «Мама (строго): Спать!». Голос героя и само имя — дело ядра.
SPEAKER = re.compile(r"(?:^|[.!?…»\"\n])[\s—«*]*(\w[\w' -]{0,39}?)[\s»*]*(?:\([^()\n]*\)\s*)?:")
#: Кому говорить, что модель уже написала: ставит ``station_host.LiveOut``.
listener: Callable[[Any], None] = lambda piece: None


def overhear(provider: Any) -> None:
    """Слышать ответ модели, пока она его пишет: каждый кусочек ядро показывает её проверке."""
    brain = getattr(provider, "_inner", provider)
    check = brain._post_process_response  # noqa: SLF001

    def heard(piece: Any) -> Any:
        with contextlib.suppress(Exception):  # не вышло начать раньше — расскажет, как обычно
            listener(piece)
        return check(piece)

    brain._post_process_response = heard  # noqa: SLF001


def written(piece: Any) -> str:
    """Что в этом кусочке дописано к команде."""
    choice = piece.choices[0] if piece.choices else None
    calls = getattr(getattr(choice, "delta", None), "tool_calls", None) or ()
    return "".join(call.function.arguments or "" for call in calls if call.function and not call.index)


def finished(text: str) -> dict:
    """Дописанная часть команды: оборванное на полуслове — не в счёт."""
    closers: list = []
    end, tail, quoted, escaped = 0, "", False, False
    for at, letter in enumerate(text):
        if quoted:
            quoted, escaped = letter != '"' or escaped, letter == "\\" and not escaped
        elif letter == '"':
            quoted = True
        elif letter in "{[":
            closers.append("}" if letter == "{" else "]")
        elif letter in "}]," and closers:
            if letter != ",":
                closers.pop()
            end, tail = at + (letter != ","), "".join(reversed(closers))
    try:
        told = json.loads(text[:end] + tail)
    except ValueError:
        return {}
    return told if isinstance(told, dict) else {}


def words(name: str) -> set:
    """Из каких слов имя: «Мама-медведица» зовётся и просто мамой."""
    return set(re.findall(r"\w+", name.casefold().replace("ё", "е")))


def heroes_speak(paragraph: str, heroes: Iterable[str]) -> bool:
    """Есть ли в абзаце реплика с именем. «Лиса увидела: домик» — слова рассказчика."""
    names = words(" ".join(("рассказчик рассказчица автор", *heroes)))
    return any(words(who) <= names for who in SPEAKER.findall(paragraph))


def opening(text: str) -> Optional[str]:
    """Первый абзац рассказа из недописанной команды. ``None`` — пока не знаем, пусто — раньше срока его не начать."""
    command = finished(text)
    if set(command) - {"perform"}:  # дело, вопрос, чужой голос
        return ""
    perform = command.get("perform") or {}
    kind, segments, heroes = perform.get("kind"), perform.get("segments"), perform.get("cast")
    if kind not in (None, *KINDS):
        return ""
    if not (kind and segments):
        return None
    first = str(segments[0]).strip()
    told = list(perform)
    if "cast" not in told[:told.index("segments")] and (kind == "tale" or ":" in first):  # кто герои, ещё не написано
        return None
    speaks = heroes_speak(first, (str(hero.get("name")) for hero in heroes or () if isinstance(hero, dict)))
    return "" if speaks or len(first) > LONGEST else first


class Early:
    """Начатое раньше срока — и что из слов ядра осталось досказать."""

    def __init__(self, start: Callable[[str], str]) -> None:
        """``start`` — произнести абзац; ответ — что зазвучит, пусто — сейчас нельзя."""
        self._start = start
        self.begin()

    def begin(self) -> None:
        """Новая просьба."""
        self._whose, self._text, self._decided = None, "", False
        #: Абзац звучит, а ядро о нём ещё не сказало; колонку прервали, не дождавшись остального.
        self.line, self.cut = "", False

    def hear(self, piece: Any) -> None:
        if self._decided:
            return
        whose = getattr(piece, "id", None)
        if whose != self._whose:  # спросили ещё раз: ответит другой запрос, и сказка у него другая
            self._whose, self._text = whose, ""
        self._text += written(piece)
        first = opening(self._text)
        if first is not None:
            self._decided = True
            self.line = first and self._start(first)

    def interrupted(self) -> None:
        """Колонку прервали. Рассказ уже начат — остальное не вслух; ещё нет — раньше срока и не начинать."""
        self._decided, self.cut = True, bool(self.line)

    def rest(self, line: str) -> str:
        """Реплика ядра без того, что уже звучит."""
        if not self.line:
            return line
        if line in STALLING:  # «секунду, думаю» — поздно: уже рассказывает
            return ""
        early, self.line = self.line, ""
        return line[len(early):].strip() if line.startswith(early) else line
