"""Разговор на ядре: кто и когда сказал, что ответить, чей тул позвать.

Ядро (krikz/rob_box_dialog_core) решает, колонке ли сказано, что сделать и чем ответить. Здесь — то, чем оно для этого
пользуется: беседа и её часы, память, тулы, речь. До v0.4 это место занимал «сухой стенд» — робот без железа из
проверок ядра. С ним ехали поддельные плеер, лицо и каталог звуков, а собеседник при каждом запуске получал новый
номер: всё, что колонку просили запомнить, терялось с первым же обновлением.
"""

from __future__ import annotations

import inspect
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional, Sequence, Tuple

import station_whisper
from station_alarm import YEAR
from station_clock import steady
from station_offline import PHRASES
from station_when import date_words, hour_words
from station_words import without_labels, words_of

#: Агент ядра, которым говорит колонка: «Личность» (голос в динамик), а не оператор и не чат.
AGENT = "personality"
#: Откуда фраза. С микрофона колонку зовут по имени.
MICROPHONE = "respeaker"
#: Чья память. Голосов колонка не различает, поэтому всё, что ей велели запомнить, — память дома.
HOME = "home"
#: Фразу не сказали, а написали в чат: что об этом знать модели. Второе — просили ответить вслух.
WRITES = tuple(f"in the Telegram chat under this `name` (a name asked for in the memory is somebody else's), {where}"
               for where in ("most likely away from home: reads your answer there, nobody at home hears it",
                             "away from home; your answer to this one is said aloud at home"))
#: Согласие, которое ядро принимает за оклик, и сколько после слов колонки оно — ответ: «да» — на вопрос, а «давай» — и
#: на обещание. 30.12 она пообещала сказку, не начала, и на «давай» дважды промолчала.
YES, GO_AHEAD, REPLY_S = "да", "давай", 60.0
#: Слова, пока модель думает или ищут: ответом не считаются.
STALLING = frozenset(PHRASES["thinking"] + PHRASES["searching"])
#: Сколько знаков рассказанного модель видит дальше: начало и конец.
TOLD_HEAD, TOLD_TAIL = 600, 250
#: Сколько свежих записей модель видит в каждом вопросе. Больше дому не набрать, а сотня — это полторы тысячи токенов.
FACTS_SHOWN = 100
#: Скорость речи, знаков в секунду: столько времени занял ответ.
SPEECH_CPS = 14.0
PARTS_OF_DAY = ("ночь", "утро", "день", "вечер")
#: Нерусский голос читает по-русски, но слышно, что нерусский.
ACCENT = " (с акцентом)"
#: Англичанка, которая шепчет по-русски с акцентом: колонка шепчет сама (``station_whisper``).
ENGLISH_WHISPER = "English_Whispering_girl"
#: Тулы, которых у колонки нет: движок голоса один, а длину фразы считать незачем; голоса названы в ``set_voice``.
#: Выключить она себя не может: ``power_off`` гасит платы робота.
NO_SUCH_TOOLS = ("set_tts_provider", "list_tts_voices", "estimate_tts_duration", "say", "say_aloud", "power_off")


def read_keys(path: Path) -> int:
    """Ключи из ``.env`` — в окружение; заданное там важнее. Ответ — сколько взято."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return 0
    taken = 0
    for line in lines:
        name, sep, value = (part.strip() for part in line.strip().removeprefix("export ").partition("="))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if sep and value and not name.startswith("#") and not os.environ.get(name):
            os.environ[name] = value
            taken += 1
    return taken


def voice_tool() -> tuple:
    """``set_voice`` словами колонки. В каталоге ядра он описан для робота: у того четыре движка и голоса зовут по id, и
    на «Васильчак» модель подставляла первый попавшийся. Имена из списка — и расслышанное с ошибкой она узнаёт сама."""
    names = [name.removesuffix(ACCENT) for name in voices().values()]
    text = (
        "Change your voice for good, until the person asks for another one. Only when they ask («говори голосом "
        "Весельчак»); `default` is the usual voice («верни обычный голос»). Say nothing yourself: the speaker tells "
        "the result. The voice «Химера» is not here: it only says single phrases and sings.")
    return "set_voice", text, {"type": "object", "required": ["voice"], "properties": {"voice": {
        "type": "string", "enum": [*names, "default"],
        "description": "The name closest to what was heard: speech recognition garbles names."}}}


def voices() -> dict:
    """Голоса MiniMax для страницы настроек: id → имя, каким его зовут вслух («говори голосом Весельчак»)."""
    from rob_box_dialog_host import tts_voice_registry as registry  # noqa: PLC0415

    return {voice["voice_id"]: voice["display_name"] + ("" if voice["language"].startswith("ru") else ACCENT)
            for voice in registry.voices_info_for(registry.ROBOT_DEFAULT_PROVIDER)
            if "legacy" not in voice["display_name"] and voice["voice_id"] != ENGLISH_WHISPER}


def keep_facts(path: Path) -> int:
    """Записанное до v0.4 — тоже память дома: номера собеседников, которых колонка выдумывала при запуске, ни один
    вопрос уже не назовёт. Ответ — сколько записей вернулось."""
    if not path.is_file():
        return 0
    with sqlite3.connect(path, timeout=5) as base:
        if not base.execute("SELECT 1 FROM sqlite_master WHERE name = 'voice_facts'").fetchone():
            return 0
        found = base.execute("UPDATE voice_facts SET speaker_id = ? WHERE speaker_id IS NOT ?", (HOME, HOME)).rowcount
    base.close()
    return found


class Journal:
    """Что ядро пишет о ходе. Журнал у него просят и функцией, и логгером, и узлом ROS — это одно место."""

    def __init__(self) -> None:
        self.lines: list = []
        self.info = self.warning = self.warn = self.error = self.debug = self

    def __call__(self, line: str) -> None:
        self.lines.extend(str(line).splitlines())

    def get_logger(self) -> "Journal":
        return self


@dataclass
class Turn:
    """Чем кончилась фраза: колонке ли она, что сказано в ответ, сделано ли что-нибудь и что об этом пишет ядро."""

    addressed: bool
    reason: str = ""
    said: list = field(default_factory=list)
    acted: bool = False
    log: str = ""


class Speech:
    """Реплики хода. Динамик берёт их прямо из ``say``, пока ход ещё идёт (``station_host.LiveOut``)."""

    def __init__(self) -> None:
        self.said, self.sounding = [], {}

    def say(self, turn_id: str, epoch: int, text: str, voice: Optional[str]) -> str:
        speech_id = uuid.uuid4().hex
        self.said.append(text)
        self.sounding[speech_id] = text
        return speech_id

    def heard_by(self, engine) -> float:
        """Реплики отзвучали: ядру — что человек услышал. Ответ — сколько они звучали, с."""
        heard, self.sounding = self.sounding, {}
        for speech_id, text in heard.items():
            engine.speech_started(speech_id)
            engine.speech_ended(speech_id, len(text))
        return sum(map(len, heard.values())) / SPEECH_CPS


class Tools:
    """Тулы, которые зовёт модель: память — из ядра, остальные ставят части колонки, каждая свой ``_t_<тул>``.

    Обработчик — функция от аргументов, ответ — удача и данные. Долгий возвращает ``await``: пока он ждёт сети, колонка
    говорит и слушает."""

    def __init__(self, stand: "Stand") -> None:
        from rob_box_mcp_tools.tools import memory  # noqa: PLC0415

        self._stand, self.calls = stand, []
        node = SimpleNamespace(get_logger=stand.journal.get_logger, voice_memory=stand.memory)
        for tool in (memory.MemorySaveTool(node), memory.MemorySearchTool(node), memory.MemoryContextTool(node)):
            setattr(self, f"_t_{tool.name}", lambda args, tool=tool: self._remember(tool, args))

    async def execute(self, call):
        """Вызов ядра — обработчику; о том, чего колонка не умеет, — честный отказ."""
        from rob_box_llm.provider import ToolResult  # noqa: PLC0415
        from rob_box_mcp_tools.tool_outcome import tool_outcome_line  # noqa: PLC0415

        args = dict(call.arguments)
        self.calls.append((call.name, args))
        self._stand.journal(f"📥 {call.name} {args}")
        handler = getattr(self, f"_t_{call.name}", None)
        answer = handler(args) if handler else (False, {"status": "rejected", "reason": "unavailable"})
        done, data = await answer if inspect.isawaitable(answer) else answer
        self._stand.journal(tool_outcome_line(call.name, done, data, None if done else data.get("reason")))
        return ToolResult(tool_call_id=call.id, content=json.dumps(data, ensure_ascii=False, default=str),
                          is_error=not done, data=data)

    @staticmethod
    def _remember(tool, args: dict) -> Tuple[bool, dict]:
        result = tool.execute(**args)
        data = dict(result.data or {})
        if not result.success:
            data.update(status="rejected", reason=(result.message or result.error or "error")[:120])
        return bool(result.success), data

    @staticmethod
    def _t_get_current_time(args: dict) -> Tuple[bool, dict]:
        """Часы колонки. Без питания они не идут, и до первого ответа сети на них 1970 год."""
        now = datetime.now()
        if now.year < YEAR:
            return False, {"status": "rejected", "reason": "часы ещё не сверены: жду интернета"}
        return True, {"time": now.strftime("%H:%M"), "formatted_time": hour_words(now.hour, now.minute),
                      "iso": now.isoformat(timespec="seconds"),
                      "date": now.strftime("%d.%m.%Y"), "today": date_words(now.date()),
                      "period": PARTS_OF_DAY[now.hour // 6]}

    def _t_set_voice(self, args: dict) -> Tuple[bool, dict]:
        """Сменить голос: имя из каталога («Весельчак») или «обычный» — выбранный на странице. Его помнит
        ``RBX_USUAL_VOICE``; нет её — словами голос ещё не меняли, и обычный — нынешний."""
        from rob_box_dialog import knowledge  # noqa: PLC0415
        from rob_box_dialog_host import tts_voice_registry as voices  # noqa: PLC0415
        from rob_box_mcp_tools.voice_request import VoiceOutcome, outcome_data  # noqa: PLC0415

        provider, now = self._stand.voice_provider, self._stand.voice_now()
        asked, reason = str(args.get("voice") or "").strip(), ""
        if not asked:
            return False, {"status": "rejected", "reason": "voice_empty"}
        available, usual = voices.voices_for(provider), asked.lower() == knowledge.VOICE_DEFAULT_ARG
        if usual:
            page = os.environ.get("RBX_USUAL_VOICE", os.environ.get("RBX_VOICE", ""))
            voice = page or voices.default_voice_for(provider)
        else:
            voice = voices.voice_id_by_name(provider, asked) or asked
        if voice not in available:
            status, voice, reason = "fallback", now, "voice_unavailable"
        elif usual and voice == now:
            status = "already_default"
        else:
            status = "applied"
            self._stand.session.set_voice(voice, voice, provider)
        outcome = outcome_data(VoiceOutcome(status, asked, voice, provider, reason))
        return not reason, {**outcome, "available": available}


class Ports:
    """Порты хода: мозги и тулы зовёт ядро (``V2Ports``), говорит колонка. Лица, колёс и выступлений с битом у неё
    нет: сказка или стих звучат подряд, как обычная речь, а за абзацем кричит зверь, которого он назвал."""

    def __init__(self, brains, speech: Speech) -> None:
        self._brains, self._speech, self.performed = brains, speech, []
        #: За какими абзацами кто кричит и сам крик: ставит ``station_chimera.install_tales``.
        self.beasts, self.cry = lambda perf: {}, lambda beast: None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.__dict__["_brains"], name)

    def say(self, turn_id: str, epoch: int, text: str, voice: Optional[str] = None,
            emotion: Optional[str] = None) -> str:
        return self._speech.say(turn_id, epoch, text, voice)

    def perform(self, turn_id: str, epoch: int, perf: Any, edit: bool) -> dict:
        voices = perf.voice_per_segment or ("",) * len(perf.segments)
        beasts = self.beasts(perf)
        for spot, (segment, voice) in enumerate(zip(perf.segments, voices)):
            self._speech.say(turn_id, epoch, segment, voice or None)
            if spot in beasts:
                self.cry(beasts[spot])
        self.performed.append((turn_id, len(perf.segments), " ".join(perf.segments)))
        return {"status": "pending"}

    def stage(self, turn_id: str, epoch: int, stage: str, status: str, reason: str = "", cls: Optional[str] = None,
              llm_calls: int = 0, provider: str = "", source: str = "") -> None:
        pass

    def cancel_speech(self, epoch: int, reason: str, boundary: str = "as_requested") -> None:
        self._speech.sounding.clear()

    def stop_perform(self, how: str) -> bool:
        return False

    def intent(self, turn_id: str, epoch: int, kind: str) -> None:
        pass


class Stand:
    """Беседа с колонкой: сессия ядра, его движок хода и всё, что вокруг."""

    def __init__(self, providers: Sequence[str], persona: str, owners: Sequence[str], wake: Sequence[str],
                 memory: Path, window_tokens: int, system_patch: Callable[[str], str] = str) -> None:
        from rob_box_dialog.backlog import Backlog  # noqa: PLC0415
        from rob_box_dialog.prompts import parse_persona, personality_prompt  # noqa: PLC0415
        from rob_box_dialog.session import Session  # noqa: PLC0415
        from rob_box_dialog.turn import TurnEngine  # noqa: PLC0415
        from rob_box_dialog.turn_log import TurnLog  # noqa: PLC0415
        from rob_box_dialog_host import tts_voice_registry as voices  # noqa: PLC0415
        from rob_box_dialog_host.dialog_v2_ports import CallCounter, V2Ports, assemble_llm  # noqa: PLC0415
        from rob_box_dialog_host.voice_memory import VoiceMemory  # noqa: PLC0415

        self.wake, self.voice_provider = list(wake), voices.ROBOT_DEFAULT_PROVIDER
        self.journal, self.speech, self.backlog = Journal(), Speech(), Backlog()
        #: Часы беседы: когда звучала фраза, знает микрофон. Сами они не идут — между фразами спрашивать их некому.
        self.now = steady()
        self._phrases, self._writes = 0, ""
        #: Когда кончился её вопрос — и её слова, за которыми дела не было.
        self._asked = self._promised = float("-inf")
        #: Когда рассказала сказку сама, по ``time.monotonic``.
        self.told_at = float("-inf")
        #: Модель дважды ответила не словами: сказать об этом (ставит ``station_host.LiveOut``).
        self.mumbled: Callable[[], None] = lambda: None
        # поиска по смыслу на колонке нет: порт закрыт, отказ мгновенный, ищет по словам
        self.memory = VoiceMemory(str(memory), ollama_base_url="http://127.0.0.1:9", ollama_timeout=0.2)
        self.session = Session(AGENT, clock=self._clock, wake_words=self.wake, owners=tuple(owners))
        #: Что колонка делает сама, пока с ней говорят (``station_host.doing_now``): словарь, ничего — пустой.
        self.doing: Callable[[], dict] = dict
        #: Где она: город, а в поездке — и дом (``station_place.Place.position``).
        self.where: Callable[[], dict] = dict
        self.tools = Tools(self)
        counter = CallCounter()
        llm, system = assemble_llm(providers, counter, prompt=personality_prompt(parse_persona(persona)),
                                   log=self.journal, busy=self._voices, owners=tuple(owners))
        self.ports = Ports(V2Ports(None, llm, counter, self.tools, log=self.journal,
                                   epoch=lambda: self.session.snapshot.epoch), self.speech)
        self.engine = TurnEngine(self.session, self.ports, system_prompt=system_patch(system), sections=self._sections,
                                 turn_log=TurnLog(max_tokens=window_tokens), clock=self._clock, log=self.journal,
                                 voices=lambda: voices.named_voices_for(self.voice_provider),
                                 phrase_voice=self._stranger)

    def _clock(self) -> float:
        return self.now

    @staticmethod
    async def _stranger(utterance_id: str, wait_s: float) -> dict:
        """«Ты меня узнал?» — нет: по голосу колонка не узнаёт никого."""
        return {"is_known": False, "utterance_id": utterance_id}

    def voice_now(self) -> str:
        """Голос, которым колонка говорит: выбранный словами, а до этого — сохранённый или обычный."""
        from rob_box_dialog_host.tts_voice_registry import default_voice_for  # noqa: PLC0415

        chosen = self.session.snapshot.voice.applied or os.environ.get("RBX_VOICE")
        return chosen or default_voice_for(self.voice_provider)

    def _voices(self):
        """Голоса для героев сказки: русские, кроме того, которым колонка говорит сама."""
        from rob_box_dialog.command import Busy  # noqa: PLC0415
        from rob_box_dialog_host import tts_voice_registry as voices  # noqa: PLC0415

        roles = tuple(voices.role_voices_for(self.voice_provider, self.voice_now()))
        return Busy(voices=roles, voice_genders=tuple((v, voices.gender_of(self.voice_provider, v)) for v in roles))

    def _sections(self, snapshot, _text: str) -> dict:
        """Что модель знает, кроме слов человека: какой сегодня день (часы не сверены — раздела нет), о собеседнике —
        ничего, а записанное о доме — всегда перед глазами. «Забудь всё» начинает разговор заново, но записей не
        стирает: код домофона спросят и после него."""
        from rob_box_dialog.clock_ask import moment_told  # noqa: PLC0415
        from rob_box_dialog.speaker_adapter import speaker_block  # noqa: PLC0415
        from rob_box_dialog_host import tts_voice_registry as voices  # noqa: PLC0415

        now, doing, where = datetime.now(), self.doing(), self.where()
        facts = [row["fact"] for row in self.memory.get_facts(limit=FACTS_SHOWN, speaker_id=HOME)]
        speaker = {**speaker_block(snapshot.speaker), **({"writes": self._writes} if self._writes else {})}
        return {"now": moment_told(now) if now.year >= YEAR else "", "speaker": speaker,
                **({"speaker_memory": {"facts": facts}} if facts else {}), **({"robot_tasks": doing} if doing else {}),
                **({"position": where} if where else {}),
                "tts_context": {"languages": voices.spoken_languages(self.voice_provider, self.voice_now()),
                                **(station_whisper.TOLD if station_whisper.on() else {})}}

    async def hear(self, text: str, began: float, ended: float, who: str = "", aloud: bool = False) -> Turn:
        """Фраза, которая звучала с ``began`` до ``ended``: ответ — или запись о том, что говорили рядом. ``who`` — её
        написали в чат, и кто; ``aloud`` — просил ответить дома вслух."""
        from rob_box_dialog.address import NotAddressed, decide_in_session, heard_from  # noqa: PLC0415
        from rob_box_dialog.speaker_adapter import speaker_ref, voice_tag  # noqa: PLC0415

        self.journal.lines.clear()
        self.now, self._phrases = ended, self._phrases + 1
        self._writes = WRITES[aloud] if who else ""
        voice = {"is_known": True, "speaker_id": HOME, "name": who or None, "confidence": float(bool(who))}
        phrase = SimpleNamespace(text=text, source=MICROPHONE, started_at=_stamp(began), ended_at=_stamp(ended),
                                 utterance_id=f"u{self._phrases}", chat_id=0)
        heard = heard_from(phrase, now=ended, person_ref=HOME)
        self.session.set_speaker(speaker_ref(voice, now=ended, prev=self.session.snapshot.speaker))
        decision = self._agreed(heard) or decide_in_session(heard, self.backlog, self.wake, self.session.snapshot)
        if isinstance(decision, NotAddressed):
            self.backlog.add(heard)
            self.backlog.note_voice(phrase.utterance_id, voice_tag(voice))
            return Turn(False, decision.reason, log="\n".join(self.journal.lines))
        return await self._turn(decision)

    def _agreed(self, heard):
        """«Рассказать подробнее?» — «Игорёк, да». Для ядра «да» и «давай» рядом с именем — не слова, а оклик
        (``ADDRESS_FILLER_WORDS``): 29.12 на пробе колонка на такое согласие молчала. Сразу после её вопроса это
        ответ на него, «давай» — и после обещания; а больше отвечать не на что — по-прежнему оклик."""
        from rob_box_dialog.address import VOICE, Addressed, is_bare  # noqa: PLC0415
        from rob_box_dialog.words import strip_wake_word  # noqa: PLC0415

        asked, promised = self._asked, self._promised
        self._asked = self._promised = float("-inf")
        rest = (strip_wake_word(heard.text, self.wake) or "").strip(" ,.!?")
        words = set(words_of(rest))
        since = max(asked, promised) if GO_AHEAD in words else asked if YES in words else float("-inf")
        if heard.t - since > REPLY_S or not is_bare(rest):
            return None
        return Addressed(rest, VOICE, utterance_id=heard.utterance_id)

    async def _turn(self, decision, again: bool = True) -> Turn:
        from rob_box_dialog.turn import settle  # noqa: PLC0415

        self.tools.calls.clear()
        self.speech.said, self.speech.sounding = [], {}
        await self.engine.run(decision)
        await settle(self.engine)  # несколько дел подряд идут уже после ответа
        acted, performed = bool(self.tools.calls), list(self.ports.performed)
        answer = [line for line in self.speech.said if line not in STALLING]
        if answer and not acted and not performed and not any(map(without_labels, answer)):
            if again:
                self._unsay()
                return await self._turn(decision, again=False)
            self.mumbled()
        self.now += self.speech.heard_by(self.engine)
        for turn_id, segments, told in performed:
            self.engine.log.performance_ended(turn_id, "done", segments)
            self.engine.log.mark(turn_id, shortened(told))
            self.told_at = time.monotonic()
        self.ports.performed.clear()
        if self.speech.said and "?" in self.speech.said[-1]:  # «Записать? Скажи да — запишу.» — тоже вопрос
            self._asked = self.now
        elif self.speech.said and not acted and not performed:
            self._promised = self.now
        return Turn(True, said=self.speech.said, acted=acted, log="\n".join(self.journal.lines))

    def _unsay(self) -> None:
        """Модель ответила меткой из прошлых ходов («[ответ действием: perform tale — сделано]») — и ничего не сделала.
        30.12 так вышло с каждой пятой сказкой. Ход — вон из окна: по нему она учится отвечать так же; и спросить
        снова."""
        self.journal(f"модель ответила меткой: {self.speech.said} — спрашиваю ещё раз")
        turns = self.engine.log._turns  # noqa: SLF001
        for speech_id in self.speech.sounding:
            self.engine.log._speech.pop(speech_id, None)  # noqa: SLF001
        turns.pop(next(reversed(turns)), None)

    def close(self) -> None:
        self.memory.close()


def shortened(told: str) -> str:
    """Рассказанное — модели, чтобы на «а что было дальше?» и «перескажи» она знала, о чём речь: длинное — начало и
    конец. До 30.12 вместо сказки она видела метку «perform tale — сделано» — и ею же стала отвечать."""
    if len(told) <= TOLD_HEAD + TOLD_TAIL:
        return told
    return f"{told[:TOLD_HEAD].rsplit(' ', 1)[0]} … {told[-TOLD_TAIL:].split(' ', 1)[-1]}"


def _stamp(moment: float) -> SimpleNamespace:
    """Время в том виде, в каком его несёт сообщение ROS: ядро читает его так."""
    return SimpleNamespace(sec=int(moment), nanosec=int(moment % 1 * 1e9))
