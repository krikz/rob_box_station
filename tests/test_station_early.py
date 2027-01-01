"""Рассказ начинается, пока модель его дописывает: первый абзац — раньше срока, остальное — по порядку и без повторов."""
import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_early as early  # noqa: E402
import station_host as sh  # noqa: E402

FIRST, SECOND, THIRD = "Жил в старой квартире кот Барсик.", "Барсик, пойдём гулять!", "И они ушли. «Мяу!»"
CAST = [{"name": "Мышонок", "gender": "male"}, {"name": "Мама-мышь", "gender": "female"}]
TALE = {"kind": "tale", "cast": CAST, "segments": [FIRST, f"Мышонок: {SECOND}", THIRD], "backing": "calm"}


def _command(**perform) -> str:
    return json.dumps({"perform": perform}, ensure_ascii=False)


def _piece(said: str, whose: str = "a"):
    call = SimpleNamespace(index=0, function=SimpleNamespace(name=None, arguments=said))
    return SimpleNamespace(id=whose, choices=[SimpleNamespace(delta=SimpleNamespace(tool_calls=[call]))])


def _first_known(text: str):
    """Что решено об ответе, который пишут по букве, — и сколько букв для этого хватило."""
    return next(((said, size) for size in range(len(text) + 1) if (said := early.opening(text[:size])) is not None), (None, 0))


def test_what_is_written_so_far():
    whole = json.dumps({"perform": {**TALE, "segments": ["Он сказал: \"[да, {нет}\\\\\"", THIRD]}}, ensure_ascii=False)
    for size in range(len(whole) + 1):  # на каком бы знаке ни оборвалось
        told = early.finished(whole[:size]).get("perform", {})
        assert all(TALE[name][:len(value)] == value if isinstance(value, list) else TALE[name] == value
                   for name, value in told.items() if name not in ("segments", "cast"))
    assert early.finished(whole) == json.loads(whole)
    assert early.finished("Просто слова, без команды") == early.finished("") == early.finished("[1, 2]") == {}


def test_paragraph_is_known_as_soon_as_it_is_written():
    whole = _command(**TALE)
    said, size = _first_known(whole)
    assert said == FIRST and whole[:size].endswith(FIRST + '",')


@pytest.mark.parametrize("command, said", [
    ({"perform": {"kind": "poem", "segments": [FIRST, SECOND]}}, FIRST),
    ({"perform": {"kind": "tale", "cast": [], "segments": [FIRST, SECOND]}}, FIRST),  # рассказ без героев
    ({"perform": {**TALE, "segments": ["Мышонок подумал: пора. Было 12:30.", THIRD]}}, "Мышонок подумал: пора. Было 12:30."),
    ({"perform": {**TALE, "segments": [f"Мышонок: {SECOND}", THIRD]}}, ""),  # начинает герой: его голос решает ядро
    ({"perform": {**TALE, "segments": [f"{FIRST} Мама (строго): Спать!", THIRD]}}, ""),
    ({"perform": {**TALE, "segments": [f"Рассказчик: {FIRST}", THIRD]}}, ""),  # имя ядро снимет
    ({"perform": {**TALE, "kind": "song"}}, ""),
    ({"perform": {**TALE, "segments": ["Долго. " * 60, SECOND]}}, ""),  # такое ядро не примет
    ({"actions": [{"tool": "set_voice", "args": {"voice": "Мудрый учёный"}}], "perform": TALE}, ""),
    ({"speech": "Сейчас расскажу.", "perform": TALE}, ""),
    ({"speech": "Привет, как дела?"}, ""),
    ({"perform": {"kind": "tale", "segments": [FIRST, SECOND], "cast": []}}, None),  # без героев ядро сказку не примет
    ({"perform": {"kind": "poem", "segments": [f"Мышонок: {SECOND}", THIRD], "cast": CAST}}, None),
], ids=["стих", "без героев", "слова рассказчика", "начинает герой", "герой внутри", "рассказчик по имени", "песня", "длинно",
        "голос", "реплика", "ответ", "герои в конце", "басня"])
def test_only_the_storyteller_begins_early(command, said):
    assert _first_known(json.dumps(command, ensure_ascii=False))[0] == said


def test_two_requests_are_not_mixed_up():
    """Модель молчала, её спросили ещё раз: сказки у запросов разные."""
    begun: list = []
    teller = early.Early(lambda line: begun.append(line) or line)
    whole = _command(**TALE)
    teller.hear(_piece('{"perform": {"kind": "tale", "cast": [], "segm', "первый"))
    for at in range(0, len(whole), 7):
        teller.hear(_piece(whole[at:at + 7], "второй"))
    assert begun == [FIRST] == [teller.line]
    teller.begin()
    teller.hear(SimpleNamespace(id="в", choices=[]))  # расход токенов приходит отдельно
    assert not teller.line and teller.rest(FIRST) == FIRST


@pytest.fixture
def speaker(monkeypatch):
    """Колонка: её очередь динамика, рассказ модели по кусочкам и он же — от ядра."""
    put, told = [], []
    monkeypatch.setattr(sh, "log", told.append)
    monkeypatch.setattr(sh, "HEARD", sh.collections.deque([(time.monotonic(), "Игорёк, расскажи сказку")]))
    monkeypatch.setattr(sh.LiveOut, "_put", lambda _self, line, voice, key: put.append((line, voice)))
    voice = SimpleNamespace(stop=lambda: None, hushed=False)
    stand = SimpleNamespace(session=SimpleNamespace(snapshot=SimpleNamespace(voice=SimpleNamespace(applied="Б"))),
                            speech=sh.station_stand.Speech(), ports=SimpleNamespace(stage=lambda *_: None))

    def run(turn) -> list:
        async def tell() -> None:
            live = sh.LiveOut(stand, voice, None)

            async def hear(_text, _begin, _end, **_writer):
                await turn(live)

            stand.hear = hear
            await sh.take_turn(stand, "расскажи сказку")
            live.close()

        asyncio.run(tell())
        return put

    def say(*lines) -> None:
        for line, voice in lines:
            stand.speech.say("ход", 0, line, voice)

    monkeypatch.setitem(sh.os.environ, "RBX_VOICE", "Б")
    return SimpleNamespace(run=run, say=say, put=put, told=told)


WHOLE = ((FIRST, None), (SECOND, "голос мышонка"), (THIRD, None))


def test_tale_begins_before_it_is_written(speaker):
    async def turn(_live) -> None:
        early.listener(_piece(_command(**TALE)))
        assert speaker.put == [(FIRST, "Б")] and "первый абзац готов" in speaker.told[-1]
        speaker.say(("Секунду, думаю.", None), *WHOLE)  # ядро о начатом не знает

    assert speaker.run(turn) == [(FIRST, "Б"), (SECOND, "голос мышонка"), (THIRD, "Б")]


def test_paragraphs_glued_by_the_core_are_not_said_twice(speaker):
    async def turn(_live) -> None:
        early.listener(_piece(_command(**TALE)))
        speaker.say((f"{FIRST} {THIRD}", None))

    assert speaker.run(turn) == [(FIRST, "Б"), (THIRD, "Б")]


def test_another_tale_is_told_from_its_beginning(speaker):
    """Ядро команду не приняло и спросило модель ещё раз."""
    async def turn(_live) -> None:
        early.listener(_piece(_command(**TALE)))
        early.listener(_piece(_command(**{**TALE, "segments": [THIRD, SECOND]}), "ещё раз"))
        speaker.say((THIRD, None), (SECOND, None))

    assert speaker.run(turn) == [(FIRST, "Б"), (THIRD, "Б"), (SECOND, "Б")]


def test_interrupted_tale_does_not_come_back_by_itself(speaker):
    """«Стоп» прозвучал, пока модель дописывала: остальное — только на «продолжай»."""
    async def turn(live) -> None:
        early.listener(_piece(_command(**TALE)))
        live._now, live._since = (FIRST, "Б", ""), sh.steady()
        live.stop()
        live._now = None
        speaker.say(("Секунду, думаю.", None), *WHOLE)
        assert speaker.put == [(FIRST, "Б")]
        assert live.go_on() and list(live._queue._queue) == [(FIRST, "Б", ""), (SECOND, "голос мышонка", ""), (THIRD, "Б", "")]

    speaker.run(turn)


def test_false_alarm_does_not_lose_the_rest(speaker):
    """Имя только послышалось, и колонка досказывает: что модель допишет, звучит следом."""
    async def turn(live) -> None:
        early.listener(_piece(_command(**TALE)))
        live._now, live._since = (FIRST, "Б", ""), sh.steady()
        live.stop(asked=False)
        live._now = None
        assert live.go_on(mistaken=True)
        speaker.say(*WHOLE)

    assert speaker.run(turn) == [(FIRST, "Б"), (SECOND, "голос мышонка"), (THIRD, "Б")]


def test_told_to_stop_it_does_not_begin_early(speaker):
    async def turn(live) -> None:
        live.stop()
        early.listener(_piece(_command(**TALE)))
        assert not speaker.put
        speaker.say(*WHOLE)

    assert [line for line, _voice in speaker.run(turn)] == [FIRST, SECOND, THIRD]


@pytest.mark.parametrize("why", ["голос", "письмо", "без сети"])
def test_sometimes_the_whole_answer_is_waited_for(speaker, monkeypatch, why):
    async def turn(live) -> None:
        if why == "голос":
            sh.remember_heard("расскажи сказку голосом Деда Мороза")
        live._letter = [] if why == "письмо" else None
        live.only_ready = why == "без сети"
        early.listener(_piece(_command(**TALE)))
        live._letter, live.only_ready = None, False
        assert not speaker.put
        speaker.say(*WHOLE)

    assert [line for line, _voice in speaker.run(turn)] == [FIRST, SECOND, THIRD]


def test_overheard_answer_is_checked_as_before(monkeypatch):
    checked: list = []
    provider = SimpleNamespace(_inner=SimpleNamespace(_post_process_response=lambda piece: checked.append(piece) or piece))
    early.overhear(provider)
    monkeypatch.setattr(early, "listener", lambda piece: 1 / 0)  # своя ошибка ответу не помеха
    assert provider._inner._post_process_response("кусочек") == "кусочек" and checked == ["кусочек"]
