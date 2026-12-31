"""Сказки впрок: книжка, запас, просьба, голоса героев — и рассказ, на котором прервали."""
import asyncio
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_book  # noqa: E402
import station_host as sh  # noqa: E402
import station_offline  # noqa: E402
import station_phrases  # noqa: E402
import station_tales as st  # noqa: E402

BOOK = station_book.load(ROOT / "assets" / "tales.txt")


@pytest.fixture
def home(tmp_path):
    """Колонка с настоящей книжкой и пустой памятью."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "tales.txt").write_bytes((ROOT / "assets" / "tales.txt").read_bytes())
    return tmp_path


@pytest.fixture
def tales(home):
    return st.Tales(home, pytest.fail)


def _named(name: str) -> list:
    return next(st.lines(tale) for tale in BOOK if f"«{name}»" in tale.text)


# ------------------------------------------------------------------ книжка


def test_book_is_enough_for_a_long_road():
    assert len(BOOK) >= 12 and len({tale.key for tale in BOOK}) == len(BOOK)


@pytest.mark.parametrize("tale", BOOK, ids=[st.title(st.lines(tale)) for tale in BOOK])
def test_tale_can_be_told_by_roles(tale):
    told = st.lines(tale)
    assert re.fullmatch(r"Сказка «[^»]+»\.", told[0].text) and not told[0].who and st.title(told)
    assert not told[1].who and not told[-1].who  # начинает и кончает рассказчик
    assert len({line.who for line in told}) > 2
    for line in told:
        assert len(line.text) <= 400 and re.search(r"[.!?…:]$", line.text), line.text
        assert not re.search(r"[0-9A-Za-z@#*_|]", line.text), line.text
        assert not re.match(r"[А-ЯЁ][а-яё]+: ", line.text), f"такого героя нет в VOICES: {line.text}"
    assert "игорёк" not in tale.text.lower()  # своё имя посреди рассказа её прервёт


def test_every_hero_has_a_voice_of_his_own():
    """В одной сказке двое не говорят одинаково."""
    assert {line.who for tale in BOOK for line in st.lines(tale)} == {"", *st.VOICES}
    for tale in BOOK:
        heroes = {line.who for line in st.lines(tale)} - {""}
        assert len({tuple(st.manner(who).values()) for who in heroes}) == len(heroes)
    assert st.manner("Russian_ReliableMan") is None is st.manner(None)


# ------------------------------------------------------------------ запас


def test_stock_waits_for_its_turn(home):
    """Озвучка стоит денег и места: после перезапуска запас прежний. Рассказанная остаётся — её просят ещё раз, — пока не
    расскажут другую."""
    first = st.Tales(home, pytest.fail)
    stock = first.stock()
    assert stock == st.Tales(home, pytest.fail).stock()
    keys = {line.key for line in stock}
    assert len({key.rpartition("-")[0] for key in keys}) == st.STOCK and all(key.startswith(st.AHEAD) for key in keys)
    told = first.asked("расскажи сказку", keys.__contains__)
    after = {line.key for line in first.stock()}
    assert keys < after and {line.key for line in told} < after
    other = first.asked("расскажи сказку", keys.__contains__)
    assert other != told and not {line.key for line in told} & {line.key for line in first.stock()}


def test_heroes_are_voiced_by_their_own_voices(tmp_path):
    """«Кто в тереме живёт?» спрашивают и мышка, и лягушка: слова одни, голоса разные. Сменили голос колонки — героев
    переозвучивать незачем."""
    calls: list = []

    async def synth(text: str, voice: str) -> bytes:
        calls.append((text, voice))
        return b"\1\0" * 2400

    told = _named("Теремок")
    cache = station_offline.OfflinePhrases(tmp_path, print, {"heard": "Да?"})
    assert cache.learn({line.key: line.text for line in told}, st.AHEAD, {line.key: line.who for line in told if line.who})
    asyncio.run(cache.refresh(synth, "Колонка"))
    assert calls == [("Да?", "Колонка"), *((line.text, line.who or "Колонка") for line in told)]
    asks = [line for line in told if line.text == "Терем-теремок! Кто в тереме живёт?"]
    assert [line.who for line in asks] == ["Мышка", "Лягушка"]
    assert [cache.key_for(line.text, line.who) for line in asks] == [line.key for line in asks]
    assert cache.key_for(asks[0].text) == cache.key_for(asks[0].text, "Колонка") == asks[0].key
    assert set(cache.missing("Другая")) == {"heard", *(line.key for line in told if not line.who)}
    assert cache.fresh(asks[1].key, "Другая") and not cache.fresh(told[0].key, "Другая")
    cache.learn({}, st.AHEAD)
    assert cache.missing("Колонка") == [] and not cache.voiced(told[0].key) and cache.voiced("heard")


# ------------------------------------------------------------------ просьба


@pytest.mark.parametrize("text", [
    "расскажи сказку", "Расскажи нам, пожалуйста, какую-нибудь сказку", "сказку!", "хочу сказку на ночь", "давай другую сказку",
    "расскажи ещё одну сказку", "расскажи сказку про лису", "а расскажи сказку о медведе", "Сказка."])
def test_tale_is_asked(tales, text):
    assert tales.asked(text, bool)


@pytest.mark.parametrize("text", [
    "ещё одну", "ещё раз", "придумай сказку про космос", "включи сказку", "не надо сказок", "расскажи сказку про динозавра",
    "расскажи анекдот", "продолжай сказку", "какие сказки ты знаешь", "выключи сказку", ""])
def test_the_rest_is_for_others(tales, text):
    """И то, чего в книжке нет: об этом расскажет модель, когда вернётся связь."""
    assert tales.asked(text, bool) == []


@pytest.mark.parametrize("about, names", [
    ("лису", {"Теремок", "Колобок", "Лиса и журавль", "Заюшкина избушка", "Кот и лиса", "У страха глаза велики"}),
    ("репку", {"Репка", "Вершки и корешки"}), ("колобка", {"Колобок"}), ("Машу", {"Маша и медведь"}),
    ("солдата", {"Каша из топора"})])
def test_tale_about(tales, about, names):
    assert {st.title(tales.asked(f"расскажи сказку про {about}", bool)) for _ in BOOK} == names


@pytest.mark.parametrize("text", ["ещё раз", "расскажи её ещё раз", "повтори сказку", "давай сначала", "расскажи эту же сказку"])
def test_the_same_tale_once_more(home, text):
    now = [0.0]
    tales = st.Tales(home, pytest.fail, clock=lambda: now[0])
    first = tales.asked("расскажи сказку", bool)
    assert tales.asked(text, bool) == first
    more = tales.asked("ещё одну", bool)
    assert more and more != first
    now[0] += st.NEAR_S + 1
    assert tales.asked(text, bool) == []


def test_only_voiced_tales_are_told(tales):
    """Без сети — только то, что озвучено целиком; кончилось новое — самая давняя из них."""
    stock = tales.stock()
    assert tales.asked("расскажи сказку", {line.key for line in stock[1:]}.__contains__) != st.lines(tales.book.coming(1)[0])
    voiced = {line.key for line in stock}.__contains__
    told = [st.title(tales.asked("расскажи сказку", voiced)) for _ in range(st.STOCK + 1)]
    assert len(set(told)) == st.STOCK and tales.asked("расскажи сказку", lambda _key: False) == []


def test_own_ear_knows_how_tales_are_asked(tales):
    """Каждая строка списка — просьба, которую код поймёт: сразу или вслед за сказкой."""
    phrases = [phrase for do, phrase in station_phrases.ROWS if do == "skazka"]
    assert phrases[0] == "расскажи сказку" and len(phrases) > 20
    for phrase in phrases:
        assert tales.asked("расскажи сказку", bool) and tales.asked(phrase, bool), phrase


def test_no_book_no_tales(tmp_path):
    lines: list = []
    tales = st.Tales(tmp_path, lines.append)
    assert tales.asked("расскажи сказку", bool) == [] == tales.stock() and len(lines) == 1


# ------------------------------------------------------------------ рассказ


@pytest.mark.parametrize("mute, slow, told", [(True, False, True), (False, True, True), (False, False, False)],
                         ids=["сети нет", "сеть еле дышит", "сеть хорошая"])
def test_code_tells_it_on_the_road(home, monkeypatch, mute, slow, told):
    """Абзацы — по порядку и каждый своим голосом, звери кричат, модель о рассказанном знает. На хорошей связи — модель."""
    said, noted, learnt = [], [], []

    async def drain():
        said.append("дослушали")

    book = st.Tales(home, pytest.fail)
    voiced = {line.key for line in book.stock()}
    beast = SimpleNamespace(caption="(пищит мышка)")
    ports = SimpleNamespace(beasts=lambda perf: {2: beast} if perf.kind == "tale" and len(perf.segments) > 5 else pytest.fail(),
                            cry=lambda one: said.append(one.caption))
    live = SimpleNamespace(tales=book, earcon=lambda: said.append("щелчок"), drain=drain, only_ready=mute,
                           _stand=SimpleNamespace(ports=ports), offline=SimpleNamespace(voiced=voiced.__contains__),
                           diary=SimpleNamespace(note=lambda *what: noted.append(what)),
                           speak=lambda line, who="": said.append((line, who)), learn_tales=lambda: learnt.append(book.stock()))
    remembered: list = []
    monkeypatch.setattr(sh, "remember_answer", lambda _stand, asked, words: remembered.append((asked, words)))
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh.station_net, "PACE", SimpleNamespace(slow=slow))
    assert asyncio.run(sh.tale_from_stock(live, "расскажи сказку")) is told
    if not told:
        assert not said and not learnt
        return
    tale = st.lines(book.book.last())
    lines = [(line.text, line.who) for line in tale]
    assert said == ["щелчок", *lines[:3], "(пищит мышка)", *lines[3:], "дослушали"]
    assert remembered == [("расскажи сказку", " ".join(line.text for line in tale))] and noted == [("tale", st.title(tale))]
    assert learnt == [book.stock()]


@pytest.mark.parametrize("mistaken", [True, False])
def test_voiced_paragraph_goes_on_from_its_beginning(monkeypatch, mistaken):
    """Озвученный абзац звучит только целиком: полабзаца без сети не озвучить."""
    paragraph = "Стоял в поле теремок. " * 8
    put: list = []
    monkeypatch.setattr(sh, "log", lambda line: None)
    stand = SimpleNamespace(ports=SimpleNamespace(stage=lambda *_: None), speech=SimpleNamespace(say=lambda *_: None))

    async def tell() -> None:
        live = sh.LiveOut(stand, SimpleNamespace(stop=lambda: None, hushed=False), None)
        monkeypatch.setattr(live.offline, "ready", lambda line: line == paragraph)
        live._now, live._since = (paragraph, "Б", ""), sh.steady() - 6.0
        live._queue.put_nowait(("Кто там?", "Мышка", ""))
        live.stop(asked=not mistaken)
        live._now = None
        assert live.go_on(mistaken)
        put.extend(live._queue._queue)
        live.close()

    asyncio.run(tell())
    assert put == [(paragraph, "Б", ""), ("Кто там?", "Мышка", "")]


def test_diary_remembers_tales(tmp_path):
    diary = sh.station_diary.Diary(tmp_path, print)
    diary.note("tale", "Теремок")
    diary.note("tale", "Репка")
    assert "Рассказывал сказки: Репка и Теремок." in diary.answer("что ты сегодня делал")
