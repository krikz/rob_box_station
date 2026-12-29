"""Память дома (``station_memory``): что просили запомнить — показать и забыть. С памятью ядра её проверяет
``test_core_contract``."""
import asyncio
import re
import sys
import time
import types
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_memory as sm  # noqa: E402

CODE, CATS, GARAGE = "Код домофона — тридцать восемь.", "На даче две кошки", "Код от гаража — 4512"


class Store:
    """Память ядра: записи со своими номерами, свежие — первыми."""

    def __init__(self, *facts: str) -> None:
        self.rows, self._last = [], 0
        for fact in facts:
            self.save_fact(fact, speaker_id=sm.HOME)

    def save_fact(self, fact: str, category: str = "general", speaker_id: str = "") -> int:
        assert speaker_id == sm.HOME
        self._last += 1
        self.rows.insert(0, {"id": self._last, "fact": fact, "updated_at": time.time()})
        return self._last

    def delete_fact(self, fact_id: int) -> bool:
        self.rows, before = [row for row in self.rows if row["id"] != fact_id], len(self.rows)
        return len(self.rows) < before

    def get_facts(self, limit: int, speaker_id: str) -> list:
        assert speaker_id == sm.HOME
        return self.rows[:limit]

    @property
    def facts(self) -> list:
        return [row["fact"] for row in self.rows]


@pytest.fixture
def home():
    log = []
    store = Store(CODE, CATS, GARAGE)
    return types.SimpleNamespace(store=store, log=log, memory=sm.Memory(store, log.append))


@pytest.mark.parametrize("asked", [CODE, "код домофона тридцать восемь", "код домофона", "код от домофона", "домофон",
                                   "мой домофон", "что код домофона 38"])
def test_record_is_known_by_its_words(home, asked):
    """Модель называет запись слово в слово, а бывает, что и своими словами."""
    said, asks = home.memory.forget(asked)
    assert said in [phrase.format(CODE[:-1]) for phrase in sm._GONE] and not asks
    assert home.store.facts == [GARAGE, CATS]


@pytest.mark.parametrize("asked", ["", "собака", "код сейфа", "две собаки и попугай", "про"])
def test_nothing_alike_stays_untouched(home, asked):
    said, asks = home.memory.forget(asked)
    assert said in sm._NONE and not asks and len(home.store.facts) == 3


def test_two_alike_are_asked_about(home):
    """«Забудь код»: их два, и какой — знает человек. Ответа ждут без имени."""
    stand = types.SimpleNamespace(tools=types.SimpleNamespace(_t_memory_save=None), rbx_asked=False)
    sm.install_tool(stand, home.memory)
    done, told = stand.tools._t_forget_record({"record": "код"})

    assert done and told["say"] == (
        "Про это у меня две записи: Код от гаража — 4512; Код домофона — тридцать восемь. Какую забыть?")
    assert stand.rbx_asked and len(home.store.facts) == 3
    stand.rbx_asked = False
    assert "гаража" in stand.tools._t_forget_record({"record": GARAGE})[1]["say"]
    assert not stand.rbx_asked and home.store.facts == [CATS, CODE]


ALL = "Стереть всё, что я помню? Это три записи. Скажи: да, сотри всё."


@pytest.mark.parametrize("asked", ["сотри всё, что ты обо мне знаешь", "забудь меня", "Очисти память!", "удали все записи",
                                   "можешь забыть всё обо мне", "забудь всё, что помнишь о нас, пожалуйста"])
def test_everything_is_erased_after_a_yes(home, asked):
    """До v0.9.1 на это отвечало ядро: «Ок, забыл всё!» — и начинало новый разговор, а записи оставались."""
    assert home.memory.asked(asked) == "offer" and home.memory.do("offer") == ALL
    assert home.memory.asking() and not home.memory.asking() and len(home.store.facts) == 3
    assert home.memory.asked("да") == "wipe"
    assert home.memory.do("wipe") in [phrase.format("три записи") for phrase in sm._WIPED] and home.store.facts == []
    assert home.memory.do("offer") in sm._EMPTY and not home.memory.asking()


@pytest.mark.parametrize("answer, meant", [
    ("да, сотри всё", "wipe"), ("ага", "wipe"), ("сотри всё, что ты обо мне знаешь", "wipe"), ("уверен, стирай", "wipe"),
    ("нет", "keep"), ("не надо", "keep"), ("ой нет, помни всё", ""), ("нет, помни всё", "keep"), ("какая погода", ""),
    ("не включай свет", ""), ("сотри пыль", "")])
def test_what_is_an_answer(home, answer, meant):
    home.memory.do("offer")
    assert home.memory.asked(answer) == meant
    assert home.memory.asked("да") == ""  # спросили один раз — и ответили один раз


@pytest.mark.parametrize("text", ["забудь всё", "да", "сотри", "не забудь меня разбудить", "забудь код домофона",
                                  "забудь, что я говорил", "удали всё", "очисти экран", "что ты обо мне знаешь", ""])
def test_what_is_not_about_the_whole_memory(home, text):
    """«Забудь всё» — это про разговор: его начинает заново ядро."""
    assert home.memory.asked(text) == ""


def test_late_yes_is_not_an_answer():
    now = [100.0]
    memory = sm.Memory(Store(CODE), print, clock=lambda: now[0])
    assert "одна запись" in memory.do("offer")
    now[0] += sm.OFFER_S
    assert memory.asked("да") == ""


@pytest.mark.parametrize("record", ["всё", "Всё обо мне", "вся память", "все записи"])
def test_model_cannot_erase_everything_itself(home, record):
    """Тулом стирают по одной записи: на «всё» колонка спросит человека, сколько бы раз модель его ни позвала."""
    for _ in range(2):
        assert home.memory.forget(record) == (ALL, True)
    assert len(home.store.facts) == 3 and home.memory.asked("да") == "wipe"


def test_all_about_one_thing_is_still_one_record(home):
    assert CATS in home.memory.forget("всё про кошек")[0] and home.store.facts == [GARAGE, CODE]


def test_the_same_record_is_kept_once(home):
    """Одно и то же просят запомнить снова — запись одна, свежая."""
    stand = types.SimpleNamespace(tools=types.SimpleNamespace(), rbx_asked=False)
    stand.tools._t_memory_save = lambda args: (True, {"id": home.store.save_fact(args["fact"], speaker_id=sm.HOME)})
    sm.install_tool(stand, home.memory)

    assert stand.tools._t_memory_save({"fact": "на даче две кошки."})[0]
    assert home.store.facts == ["на даче две кошки.", GARAGE, CODE]


@pytest.mark.parametrize("category, fact", [
    ("name", "Просит обращаться к нему по имени Егорьян"), ("Name", "Егорьян"), (" name ", "Зовут Егорьян"),
    ("preference", "Просит обращаться к нему по имени Егорьян"), ("general", "Пользователя зовут Тамара"),
    (None, "Меня зовут Саша"), ("general", "Зовите меня Егорьяном"), ("habit", "Моё имя — Саша"),
    ("general", "Пользователь просит называть его Игорьяном")])
def test_the_name_of_whoever_speaks_is_not_kept(home, category, fact):
    """28.12 в памяти дома лежало «Просит обращаться к нему по имени Игорьян» — и так колонка звала всех: голосов она не
    различает. Отказ — как у ядра, когда голос не узнан: «Не узнаю твой голос, поэтому не запомню.» Имена родных и
    кота — обычные записи."""
    written = []
    stand = types.SimpleNamespace(tools=types.SimpleNamespace(), rbx_asked=False)
    stand.tools._t_memory_save = lambda args: written.append(args) or (True, {"id": 9})
    sm.install_tool(stand, home.memory)

    asked = {"fact": fact, **({"category": category} if category is not None else {})}
    assert stand.tools._t_memory_save(asked) == (False, {"status": "rejected", "reason": "no_person"})
    assert written == [] and len(home.store.facts) == 3 and fact in " ".join(home.log)
    kin = ["Кота зовут Батон", "Бабушку зовут Валя", "У сына аллергия на орехи", "Сына зовут Петя, ему десять"]
    for other in kin:
        assert stand.tools._t_memory_save({"fact": other, "category": "general"})[0]
    assert [args["fact"] for args in written] == kin


@pytest.mark.parametrize("said, private", [
    (["Забыл: Код домофона — тридцать восемь."], True), (["Тридцать восемь."], True), (["На даче кошек две."], True),
    (["Гаражный код: 4512."], True), (["Сейчас полдень."], False), (["Включаю."], False), ([], False)])
def test_answer_with_a_record_is_private(home, said, private):
    assert home.memory.tells(said) is private


def _forms(page: str) -> list:
    return re.findall(r'<button name="drop" value="(\d+)">', page)


def test_page_shows_forgets_and_takes_back(home):
    page = home.memory.page({})
    assert _forms(page) == ["3", "2", "1"] and page.index("гаража") < page.index("кошки") < page.index("домофона")

    page = home.memory.page({"drop": "2"})
    assert _forms(page) == ["3", "1"] and f"Забыл: {CATS}" in page
    back = re.search(r'name="say" value="([^"]+)">Вернуть', page)[1]
    assert _forms(home.memory.page({"drop": "2"})) == ["3", "1"]  # страницу обновили: стирать уже нечего

    page = home.memory.page({"say": back})
    assert home.store.facts == [CATS, GARAGE, CODE] and f"Запомнил: {CATS}" in page
    assert len(_forms(home.memory.page({"say": back}))) == 3  # и записывать второй раз — тоже


def test_words_on_the_page_are_not_markup(home):
    page = home.memory.page({"say": '  <b onclick="x">Пароль</b>  гостя  '})
    assert "<b onclick" not in page and "&lt;b onclick=&quot;x&quot;&gt;Пароль&lt;/b&gt; гостя" in page
    page = home.memory.page({"drop": _forms(page)[0]})
    assert "<b onclick" not in page
    assert len(home.memory.page({"say": "ы" * 5000})) < 5000


def test_empty_memory_says_so():
    assert "Пока ничего не просили." in sm.Memory(Store(), print).page({})


def test_log_of_the_memory_leaves_without_words(home, tmp_path):
    """«Завести баг» уносит хвост журнала в открытый GitHub: код домофона туда не попадает."""
    import station_setup

    home.memory.forget("код домофона")
    home.memory.page({"say": "Пароль гостя 777"})
    lines = home.log + ["🔎 LLM RESPONSE: content='Код от гаража — 4512' finish=stop tool_calls=[]"]
    assert "домофона" in "".join(lines) and "777" in "".join(lines)
    hidden = " ".join(map(station_setup.mask_speech, lines))
    assert not re.search("домофон|777|4512|гараж", hidden) and "finish=stop" in hidden


def test_page_is_served_without_the_button(home, tmp_path):
    import station_setup as ss

    settings, keys = tmp_path / "settings.json", tmp_path / ".env"
    server = ss.SettingsServer(settings, keys, ss.Auth(), lambda *a: None, home.log.append, memory=home.memory)

    def ask(method: str, **form) -> tuple:
        body = urllib.parse.urlencode(form).encode()
        return asyncio.run(server._handle(method, "/memory", body, {"host": "station"}))

    status, page = ask("GET")
    assert status == "200 OK" and page.startswith("<!doctype html>") and "Память дома" in page and CATS in page
    assert ask("POST", drop="2")[0] == "200 OK" and CATS not in home.store.facts
    foreign = asyncio.run(server._handle("POST", "/memory", b"drop=1", {"host": "station", "origin": "http://evil"}))
    assert foreign[0] == "403 Forbidden" and CODE in home.store.facts
    assert ["/memory", "Память дома"] in server._links()
    server.memory = None
    assert ask("GET")[0] == "404 Not Found" and len(server._links()) == 2


# ------------------------------------------------------------------ кто говорит


@pytest.fixture
def speaker():
    now = [0.0]
    who = sm.Speaker(clock=lambda: now[0])
    who.wait = lambda seconds: now.__setitem__(0, now[0] + seconds)
    return who


@pytest.mark.parametrize("asks", ["как меня зовут?", "А ты помнишь, как меня зовут?", "кто я?", "какое у меня имя"])
def test_name_told_in_this_talk_is_remembered(speaker, asks):
    """29.12: «меня зовут Маша» — «как меня зовут?» — «По голосу пока не узнаю»."""
    assert speaker.asked(asks) == ""  # не назвались — ответит ядро, как и прежде
    assert speaker.asked("Привет, меня зовут маша") == ""  # и на само знакомство — тоже
    said = speaker.asked(asks)
    assert said.startswith("Маша") and "голосу" in said


@pytest.mark.parametrize("text", ["меня зовут гулять", "меня зовут не Маша", "как меня зовут", "сына зовут Петя",
                                  "расскажи, кто я по гороскопу"])
def test_not_a_name(speaker, text):
    assert speaker.asked(text) == "" == speaker.asked("как меня зовут?")


def test_new_talk_new_guest(speaker):
    speaker.asked("меня зовут Анна-Мария")
    assert speaker.asked("кто я").startswith("Анна-Мария")
    speaker.wait(sm.TALK_S + 1)
    assert speaker.asked("кто я") == ""
