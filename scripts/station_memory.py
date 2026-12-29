"""Память дома: что колонку просили запомнить — показать и забыть.

Записывает ядро (тул ``memory_save``), стирает — колонка сама: ядру для этого нужен узнанный голос. Без своего тула на
«забудь код домофона» она обещала больше не произносить его вслух, а на вопрос о коде записала ещё и это (27.12).
"""

from __future__ import annotations

import html
import random
import re
import time
from datetime import date
from functools import lru_cache
from typing import Callable

from station_stand import HOME
from station_words import plural, quoted, same, spelled, stem, words_of

#: Имя своё: ``memory_forget`` ядра (с v0.7.332) стирает записи того, чей голос узнали, и модель видит его только
#: на «забудь», а у колонки запись ещё и устаревает: «кошек теперь три».
FORGET_TOOL = "forget_record"
#: Роботу велено записывать о человеке всё важное: предпочтения, привычки. На «что означает слово эмпатия?» колонка
#: записала «интересуется значениями слов» — и не ответила (27.12). Имя того, кто говорит, она не пишет совсем:
#: :data:`NAME_CATEGORY`.
SAVE_TOOL_DESCRIPTION = (
    "Write one record into the memory of this home, for good. Only when the person asks to remember («запомни…», «не "
    "забудь…», «учти») or tells you a lasting fact about the home or the family («у сына аллергия на орехи», «кота "
    "зовут Батон», «бабушку зовут Валя»). Never write down what they asked you about, what you answered or a passing "
    "remark: a question is answered, not recorded. Never write down the name of whoever is speaking or how to call "
    "them (category `name`): you cannot tell voices apart, and that name would become everyone's. Use it in this talk "
    "only.")
#: Категория ``memory_save`` «как зовут того, кто говорит». Голосов колонка не различает, память у неё одна на дом
#: (``HOME``), и имя одного становится именем каждого. 28.12 в ней лежало «Просит обращаться к нему по имени Игорьян» —
#: так колонка звала весь дом, Шифу тоже. На «не называй меня Игоряном» распознавание съело «не», и записалось
#: «Егорьян».
NAME_CATEGORY = "name"
#: Так же имя записывают и без категории — модель и диктовка ядра («запомни: меня зовут Саша»): «Пользователя зовут
#: Тамара», «Просит обращаться к нему по имени Игорьян», «Зовите меня Егорьяном». Имена родных и кота — не оно.
_OWN_NAME = re.compile(r"\b(?:меня|пользовател[ья]|собеседни(?:ка|цы))\s+зовут\b|\bзовут\s+меня\b|\bмо[её]\s+имя\b|"
                       r"\bимя\s+(?:пользователя|собеседника)\b|"
                       r"\b(?:зови|зовите|называй|называйте|называть|звать)\s+(?:меня|себя|его|е[её])\b|"
                       r"\bобраща(?:ться|йся|йтесь)\s+(?:ко\s+мне|к\s+нему|к\s+ней)\b", re.IGNORECASE)
#: Причина отказа — та же, что у ``memory_save`` ядра, когда голос не узнан (``knowledge.NO_PERSON_REASON``): человек
#: слышит фразу ядра «Не узнаю твой голос, поэтому не запомню.», а из окна модели такой отказ ядро убирает
#: (``WINDOW_DROPPED_REJECTS``). Своя причина звучала бы «Не вышло.» (проверено на ядре v0.7.360).
NAME_REASON = "no_person"
#: Тулы памяти, которых модели не показывают. Поиск: все записи и так перед ней. С ним на «какой код домофона?» она
#: сначала шла искать — лишний круг, полторы секунды, — а его описание стоило пятисот токенов в каждом вопросе.
#: И роботское «забудь»: своё — :data:`FORGET_TOOL`.
HIDDEN_TOOLS = ("memory_search", "memory_context", "memory_forget")
MEMORY_FACTS = (
    "- All that this home asked you to remember is in `speaker_memory` of every turn: answer from it at once. The "
    "person can see and erase it on the settings page, «Память дома».\n")
#: Сколько записей показывать и перебирать: больше дому не набрать.
FACTS_MAX = 1000
#: Знаков в записи, вписанной на странице.
FACT_CHARS = 300
_GONE = ("Забыл: {}.", "Стёр: {}.")
_NONE = ("Такого в моей памяти нет.", "Этого я и не помнил.")
#: Короткие слова, по которым запись не узнать.
_FILLERS = frozenset("что про это как для мой моя мое мои наш наша наше нас мне меня все".split())

#: «Сотри всё, что ты обо мне знаешь», «забудь меня», «очисти память». «Забудь всё» — о разговоре: его начнёт заново ядро.
_ERASE = frozenset("забудь забудьте забыть сотри сотрите стереть удали удалите удалить очисти очистить".split())
_OURS = frozenset("меня мне мной нас нам нами знаешь помнишь запомнил записал записи память памяти".split())
_BESIDE = frozenset("все всю вся что чего ты о об обо про из свою своей и а ну пожалуйста целиком полностью совсем можешь "
                    "давай".split())
#: Ответ на «стереть?» — и слова, которые бывают рядом с «нет».
_SURE = frozenset("да ага угу конечно точно уверен уверена давай стирай удаляй забывай".split())
_KEEP = frozenset("нет не неа отмена передумал передумала оставь стой стоп".split())
_KEEP_BESIDE = frozenset("надо нужно ну ладно спасибо пока все пусть помни".split())
#: Столько ждём ответа.
OFFER_S = 60.0
_EMPTY = ("Я ничего и не записывал.", "Записей у меня нет.")
_WIPED = ("Стёр всё: {}.", "Забыл всё: {}.")
_KEPT = ("Хорошо, помню всё как было.", "Ладно, ничего не стираю.")


#: Столько имя, которым назвались, помнится: один разговор.
TALK_S = 1800.0
_CALLED = re.compile(r"\b(?:меня\s+зовут|зовут\s+меня|мо[её]\s+имя)\s+(?!не\b|как\b)"
                     r"(?P<name>[а-яё]{2,20}(?:-[а-яё]+)?)\b", re.IGNORECASE)
_WHO_AM_I = re.compile(r"(?:(?:а|и|ну|ты|скажи|знаешь|помнишь|вспомни|ли|теперь) )*(?:как меня зовут|как мое имя"
                       r"|какое у меня имя|кто я(?: такой| такая)?)(?: помнишь| знаешь)?")
_YOU_ARE = ("{}, если я верно расслышал. А по голосу пока не узнаю.",
            "{} — так прозвучало в этом разговоре. По голосу я пока не узнаю.")


class Speaker:
    """Как зовут того, кто говорит, — до конца разговора. В память дома его имя не идёт (:data:`NAME_CATEGORY`), но на
    «меня зовут Маша» — «как меня зовут?» колонка через пять секунд отвечала «По голосу пока не узнаю» (29.12)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._name, self._at = clock, "", float("-inf")

    def asked(self, text: str) -> str:
        """Назвались — запомнить; спросили «как меня зовут?» — ответ, если назвались; фраза о другом — пусто."""
        called = _CALLED.search(text)
        if called and not called["name"].lower().endswith(("ть", "ти")):  # «меня зовут гулять»
            self._name, self._at = called["name"].title(), self._clock()
            return ""
        fresh = self._name and self._clock() - self._at < TALK_S
        if not fresh or not _WHO_AM_I.fullmatch(" ".join(words_of(text))):
            return ""
        self._at = self._clock()
        return random.choice(_YOU_ARE).format(self._name)


def weighty(text: str) -> list:
    """Слова, по которым узнают запись: числа и слова от трёх букв. Нет таких — все."""
    words = words_of(text)
    return [word for word in words if word.isdigit() or len(word) > 2 and word not in _FILLERS] or words


@lru_cache(maxsize=256)
def _stems(text: str) -> frozenset:
    return frozenset(map(stem, weighty(text)))


def meant(said: str, facts: list) -> list:
    """Записи, о которых просят: та самая слово в слово, а нет её — самые похожие. Похожа — значит, нашлось больше
    половины слов просьбы: «код от домофона» — это «Код домофона — тридцать восемь»."""
    exact = [fact for fact in facts if words_of(fact["fact"]) == words_of(said)]
    if exact or not words_of(said):
        return exact
    asked = weighty(said)
    found = [sum(any(same(word, other) for other in weighty(fact["fact"])) for word in asked) for fact in facts]
    best = max(found, default=0)
    return [fact for fact, words in zip(facts, found) if words == best] if best * 2 > len(asked) else []


def _all_of_them(said: str) -> bool:
    """Модель просит стереть не запись, а всё сразу: «всё», «всё обо мне», «вся память»."""
    words = set(words_of(said))
    return bool(words & ({"все", "всю", "вся"} | _OURS)) and words <= _ERASE | _OURS | _BESIDE


class Memory:
    """Записи дома. ``store`` — память ядра (``VoiceMemory``)."""

    def __init__(self, store, log: Callable[[str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._store, self._log, self._clock = store, log, clock
        self._offered, self._asks = float("-inf"), False

    def facts(self) -> list:
        """Все записи, свежие — первыми."""
        return self._store.get_facts(limit=FACTS_MAX, speaker_id=HOME)

    def outdate(self, said: str) -> None:
        """Та же запись слово в слово сейчас запишется снова: прежняя не нужна."""
        for fact in self.facts():
            if words_of(fact["fact"]) == words_of(said):
                self._store.delete_fact(fact["id"])

    def nameless(self, fact: str) -> tuple:
        """Имя того, кто говорит, в общую память не пишем (:data:`NAME_CATEGORY`): отказ, как у ядра без голоса."""
        self._log(f"🧠 имя в память дома не пишу: {quoted(fact)}")
        return False, {"status": "rejected", "reason": NAME_REASON}

    def asked(self, text: str) -> str:
        """Просят стереть всё (``offer``) или отвечают, стирать ли (``wipe``, ``keep``); фраза о другом — пусто."""
        words, offered = set(words_of(text)), self._clock() < self._offered + OFFER_S
        self._offered = float("-inf")
        if offered and words & _KEEP and words <= _KEEP | _KEEP_BESIDE:
            return "keep"
        if offered and words & (_SURE | _ERASE) and words <= _SURE | _ERASE | _OURS | _BESIDE:
            return "wipe"
        return "offer" if words & _ERASE and words & _OURS and words <= _ERASE | _OURS | _BESIDE else ""

    def asking(self) -> bool:
        """Спросили ли только что, стирать ли: ответ человек скажет без имени. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    def do(self, what: str) -> str:
        """Стирает всё сразу только код и только после «да»: ошибётся модель или «сотри всё» скажут в телевизоре —
        память дома не вернуть."""
        facts = self.facts()
        count = (f"{spelled(len(facts), 'одна', 'две') if len(facts) < 100 else len(facts)} "
                 f"{plural(len(facts), 'запись', 'записи', 'записей')}")
        if what == "keep":
            return random.choice(_KEPT)
        if not facts:
            return random.choice(_EMPTY)
        if what == "offer":
            self._offered, self._asks = self._clock(), True
            return f"Стереть всё, что я помню? Это {count}. Скажи: да, сотри всё."
        for fact in facts:
            self._store.delete_fact(fact["id"])
        self._log(f"🧠 стёрто всё: {len(facts)}")
        return random.choice(_WIPED).format(count)

    def forget(self, said: str) -> tuple:
        """Стереть запись, о которой просят, и назвать её: ошибку услышат сразу. Второе — спрашивает ли колонка."""
        if _all_of_them(said):
            return self.do("offer"), self.asking()
        found = meant(said, self.facts())
        texts = list(dict.fromkeys(fact["fact"].rstrip(".") for fact in found))
        if len(texts) > 1:
            count = f"{spelled(len(texts), 'одна', 'две')} {plural(len(texts), 'запись', 'записи', 'записей')}"
            return f"Про это у меня {count}: {'; '.join(texts)}. Какую забыть?", True
        for fact in found:
            self._store.delete_fact(fact["id"])
        self._log(f"🧠 забыть {quoted(said)}: стёрто {len(found)}")
        return random.choice(_GONE).format(texts[0]) if texts else random.choice(_NONE), False

    def tells(self, said: list) -> bool:
        """Есть ли в ответе слова записей: журнал уходит с жалобой в открытый GitHub, а код домофона — нет."""
        spoken = _stems(" ".join(said))
        return any(spoken & _stems(fact["fact"]) for fact in self.facts())

    def page(self, form: dict) -> str:
        """Страница «Память дома»: записи, у каждой — «Забыть»; своя запись — внизу."""
        note, drop, say = "", form.get("drop", ""), " ".join(form.get("say", "").split())[:FACT_CHARS]
        gone = next((fact for fact in self.facts() if str(fact["id"]) == drop), None)
        if gone:
            self._store.delete_fact(gone["id"])
            back = html.escape(gone["fact"], quote=True)
            note = (f'<form class="note" method="post">Забыл: {back} <button name="say" value="{back}">Вернуть</button>'
                    "</form>")
        elif say:
            self.outdate(say)
            self._store.save_fact(say, speaker_id=HOME)
            note = f'<p class="note">Запомнил: {html.escape(say)}</p>'
        if gone or say:
            self._log(f"🧠 со страницы: {'забыл' if gone else 'запомнил'} {quoted(gone['fact'] if gone else say)}")
        rows = "".join(
            f"<li><span>{html.escape(fact['fact'])} <small>{date.fromtimestamp(fact['updated_at']):%d.%m.%Y}</small>"
            f'</span> <button name="drop" value="{fact["id"]}">Забыть</button></li>' for fact in self.facts())
        listed = f'<form method="post"><ul>{rows}</ul></form>' if rows else "<p>Пока ничего не просили.</p>"
        return f"""<h1>Память дома</h1><p><a href="/">← к Игорьку</a></p>{note}
<p>Что колонку просили запомнить. Это она держит в голове в каждом разговоре.</p>
{listed}<form method="post"><label>Запомнить <small>то же, что вслух: «Игорёк, запомни…»</small>
<input name="say" maxlength="{FACT_CHARS}" autocomplete="off"></label><button type="submit">Запомнить</button></form>"""


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "Erase one record from what you were told to remember. Call it when the person asks to forget something "
        "(«забудь код домофона», «про кошек больше не помни») and when a record has gone out of date: «код домофона "
        "теперь сорок пять» — forget the old record and save the new one with `memory_save` in the same answer. For "
        "everything you remember at once pass «всё»: the speaker asks whether to erase it all. Say nothing yourself: the "
        "speaker erases it and names what it has forgotten.")
    return FORGET_TOOL, text, {"type": "object", "required": ["record"], "properties": {
        "record": {"type": "string", "description": "The record word for word, as you see it in your memory."},
    }}, "action.local", "say"


def install_tool(stand, memory: Memory) -> None:
    """Обработчик тула: отвечает человеку сама колонка (``say``), а не модель. Записывает по-прежнему ядро, кроме имени
    того, кто говорит."""
    write = stand.tools._t_memory_save  # noqa: SLF001

    def save(args: dict) -> tuple:
        fact = str(args.get("fact") or "")
        if str(args.get("category") or "").strip().lower() == NAME_CATEGORY or _OWN_NAME.search(fact):
            return memory.nameless(fact)
        memory.outdate(fact)
        return write(args)

    def forget(args: dict) -> tuple:
        said, asks = memory.forget(str(args.get("record") or ""))
        stand.rbx_asked = stand.rbx_asked or asks  # «какую забыть?» — ответа ждём без имени
        return True, {"status": "done", "say": said}

    stand.tools._t_memory_save = save  # noqa: SLF001
    setattr(stand.tools, f"_t_{FORGET_TOOL}", forget)
