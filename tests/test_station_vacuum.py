"""Пылесос целиком: просьба → что он сделал → что услышал человек. Пылесос здесь отвечает по настоящему UDP."""

import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_miio import Device, MiioError, find  # noqa: E402
from station_offline import PHRASES  # noqa: E402
from station_vacuum import (LEAVES_IN, NEAR_S, OFFER_S, WATCH_MOST_S, Order, Vacuum, deed, install_tool,  # noqa: E402
                            tool_row)
from station_xiaomi import Found  # noqa: E402
from vacuum_kit import BRUSH, CHARGE, DOCK, FAULT, POWER, SIDE, STATE, TOKEN, WHOLE, Robot  # noqa: E402

CLEANS, IDLE, PAUSED, HALTED, RETURNS, CHARGES = 1, 2, 3, 4, 5, 6


class _Home:
    """Колонка и пылесос в одной сети. ``watch`` — что с ним происходит к каждому взгляду, пока он убирает; ``None`` —
    ничего не меняется."""

    def __init__(self, base: Path) -> None:
        self.base, self.robot, self.now, self.lines, self.told = base, Robot(), 1000.0, [], []
        self.watch, self.over, self.free = None, threading.Event(), threading.Event()
        self.vacuum = self.again()

    def again(self) -> Vacuum:
        """Колонку перезапустили."""
        made = Vacuum(self.base, self.lines.append, lambda: "127.0.0.1", device=self._device, clock=lambda: self.now,
                      pause=self._pause, search=lambda ip: find(ip, 0.3, self.robot.port))
        made.tell = self._told
        return made

    def _device(self, host: str, token: str, device: int = 0) -> Device:
        return Device(host, token, device, port=self.robot.port, wait=0.2)

    def _told(self, line: str) -> None:
        self.told.append(line)
        self.over.set()

    def _pause(self, seconds: float) -> None:
        if self.watch is None:
            self.free.wait(10)
        if self.watch:
            self.now += seconds
            self.robot.props.update(self.watch.pop(0))
        else:  # смотреть больше не на что
            self.now += WATCH_MOST_S
            self.over.set()

    def join(self, **other) -> None:
        """Подключить, как это делает страница."""
        found = Found("Пылесос", "dreame.vacuum.mc1808", TOKEN, self.robot.device, "127.0.0.1")
        self.vacuum.adopt(found._replace(**other))

    def say(self, text: str, aside: bool = False) -> str:
        """Фраза человека → ответ колонки; просьба не к пылесосу — пусто."""
        order = self.vacuum.asked(text, aside)
        return self.vacuum.do(order) if order else ""

    def begins(self) -> None:
        """Начать уборку."""
        self.say("пропылесось")
        assert self.say("да") in PHRASES["vacuum_start"]

    def cleans(self, *watch: dict) -> list:
        """Начать уборку и дождаться, чем она кончится."""
        self.watch = list(watch)
        self.begins()
        assert self.over.wait(10)
        return self.told

    def close(self) -> None:
        self.free.set()
        self.robot.close()


@pytest.fixture
def home(tmp_path):
    made = _Home(tmp_path)
    made.join()
    yield made
    made.close()


@pytest.fixture
def stranger(tmp_path):
    """Колонка, у которой пылесоса ещё нет."""
    made = _Home(tmp_path)
    yield made
    made.close()


# ------------------------------------------------------------------ уборка


def test_it_starts_only_after_yes(home):
    """На полу бывают провода и носки: сначала спросить."""
    assert home.say("Пропылесось!") in PHRASES["vacuum_ask"] and home.vacuum.asking()
    assert home.robot.done == [] and not home.vacuum.asking()  # второй раз ответа без имени не ждём
    assert home.say("да, давай") in PHRASES["vacuum_start"] and home.robot.done == ["start"]


@pytest.mark.parametrize("answer, said", [("нет", "Хорошо, не запускаю."), ("подожди", "Хорошо, не запускаю."),
                                          ("который час", "")])
def test_anything_but_yes_leaves_it_at_home(home, answer, said):
    home.say("пропылесось")
    assert home.say(answer) == said and home.robot.done == []
    assert home.say("да") == ""  # «да» позже — уже не о нём


def test_yes_long_after_the_question_is_about_something_else(home):
    home.say("пропылесось")
    home.now += OFFER_S + 1
    assert home.say("да") == "" and home.robot.done == []


@pytest.mark.parametrize("props, said", [
    ({STATE: CLEANS}, "Пылесос уже убирает."),
    ({CHARGE: 9}, "У пылесоса зарядки 9 процентов, на уборку не хватит. Пусть сначала зарядится."),
    ({STATE: HALTED, FAULT: 12}, "Пылесос остановился: застряла главная щётка. Уже поправил? Тогда скажи «да», и я его "
                                 "запущу.")])
def test_it_says_why_not_to_start(home, props, said):
    home.robot.props.update(props)
    assert home.say("пропылесось") == said and home.robot.done == []


def test_page_sees_how_it_is_and_does_not_fill_the_log(home):
    home.robot.props.update({STATE: CHARGES, CHARGE: 80})
    lines = len(home.lines)
    assert "80" in home.vacuum.glance() and len(home.lines) == lines
    home.robot.close()
    assert home.vacuum.glance().startswith("Не отвечает")


def test_it_is_started_again_when_the_trouble_is_over(home):
    home.robot.props.update({STATE: HALTED, FAULT: 12})
    home.say("пропылесось")
    assert home.say("уже поправил") == ""  # не «да» — не поедет
    home.begins()
    assert home.robot.done == ["start"]


def test_it_is_stopped_and_goes_on(home):
    home.begins()
    assert home.say("хватит") in PHRASES["vacuum_stop"]
    assert home.say("продолжай") in PHRASES["vacuum_start"]  # пол тот же, спрашивать незачем
    assert home.say("на базу") in PHRASES["vacuum_home"]
    assert home.robot.done == ["start", "stop", "start", "home"]


def test_nothing_to_stop_and_nowhere_to_go(home):
    assert home.say("останови пылесос") == "Пылесос и так стоит."
    assert home.say("пылесос, на базу") == "Пылесос уже на базе."
    home.robot.props.update({STATE: IDLE, DOCK: 4})  # зарядился доверху
    assert home.say("пылесос, на базу") == "Пылесос уже на базе."
    assert home.robot.done == []


def test_resting_vacuum_leaves_enough_to_others(home):
    """«Хватит», когда он стоит, — не ему, а рассказу или музыке. И пока играет передача — тоже."""
    home.say("как там пылесос")
    assert home.say("хватит") == ""
    home.begins()
    assert home.say("хватит", aside=True) == "" and home.say("пылесос, стоп", aside=True) in PHRASES["vacuum_stop"]


def test_talk_about_it_does_not_last_forever(home):
    home.begins()
    home.now += NEAR_S + 1
    assert home.say("хватит") == "" and home.robot.done == ["start"]


def test_other_talk_ends_the_one_about_the_vacuum(home):
    home.begins()
    home.say("который час")
    assert home.say("на базу") == ""


# ------------------------------------------------------------------ чем кончилась уборка


@pytest.mark.parametrize("watch, told", [
    ([{STATE: CLEANS}, {STATE: RETURNS}, {STATE: CHARGES}], ["Пылесос закончил и вернулся на базу."]),
    ([{STATE: CLEANS}, {STATE: HALTED, FAULT: 15}], ["Пылесос остановился: застряло левое колесо."]),
    ([{STATE: CLEANS}, {STATE: PAUSED}, {STATE: CLEANS}, {STATE: CHARGES}], ["Пылесос закончил и вернулся на базу."]),
    ([{STATE: CLEANS}, {STATE: CHARGES, WHOLE: 0, CHARGE: 70}], ["Пылесос вернулся на базу, но убрал не всё."]),
    ([{STATE: CLEANS}, {STATE: HALTED, FAULT: 99}], ["Пылесос остановился: ошибка номер 99."]),
    ([{STATE: CHARGES}] * LEAVES_IN, ["Пылесос не поехал, так и стоит на базе."])])
def test_it_tells_how_the_cleaning_ended(home, watch, told):
    assert home.cleans(*watch) == told


def test_recharging_is_not_the_end(home):
    """Сел посреди уборки — уезжает зарядиться и доделывает: второй раз «поехал заряжаться» говорить не надо."""
    hungry = {STATE: CHARGES, WHOLE: 0, CHARGE: 16}
    home.cleans({STATE: CLEANS}, hungry, {CHARGE: 60}, {STATE: CLEANS}, {STATE: CHARGES, WHOLE: 1})
    while len(home.told) < 2:
        assert home.over.wait(10)
    assert home.told == ["Пылесос уехал подзарядиться, потом доделает.", "Пылесос закончил и вернулся на базу."]


def test_nobody_watches_what_the_person_stopped(home):
    """Остановили сами — рассказывать, что он встал, незачем."""
    stopped = threading.Event()
    home.vacuum._pause = lambda _seconds: stopped.wait(10)  # noqa: SLF001
    home.say("пропылесось")
    home.say("да")
    home.say("пылесос, стоп")
    home.robot.props.update({STATE: CHARGES})
    stopped.set()
    assert home.say("как там пылесос") and home.told == []


# ------------------------------------------------------------------ что он о себе знает


@pytest.mark.parametrize("props, said", [
    ({}, "Пылесос на базе, заряжен полностью."),
    ({CHARGE: 41}, "Пылесос на базе, заряжается, зарядки 41 процент."),
    ({STATE: CLEANS, CHARGE: 73}, "Пылесос убирает, зарядки 73 процента."),
    ({STATE: HALTED, CHARGE: 55}, "Пылесос на паузе, зарядки 55 процентов."),
    ({STATE: RETURNS, CHARGE: 20}, "Пылесос едет на базу, зарядки 20 процентов."),
    ({STATE: IDLE, DOCK: 2, CHARGE: 90}, "Пылесос стоит не на базе, зарядки 90 процентов."),
    ({STATE: IDLE, DOCK: 4}, "Пылесос на базе, заряжен полностью."),  # так отвечает настоящий mb1808
    ({STATE: PAUSED, FAULT: 8}, "Пылесос остановился: нет контейнера для пыли.")])
def test_it_tells_how_things_are(home, props, said):
    home.robot.props.update(props)
    assert home.say("как там пылесос") == said


def test_it_gives_a_sound_when_looked_for(home):
    assert home.say("где пылесос") == "Пылесос на базе, заряжен полностью." and home.robot.done == []
    home.robot.props.update({STATE: IDLE, DOCK: 2, CHARGE: 50})
    assert home.say("где пылесос") == (
        "Пылесос стоит не на базе, зарядки 50 процентов. Слушай, сейчас он подаст голос.")
    assert home.say("пылесос, отзовись") == "Слушай, он сейчас подаст голос." and home.robot.done == ["locate"] * 2


def test_power_and_wear(home):
    assert home.say("пылесос на максимум") == "Пылесос теперь убирает в полную силу." and home.robot.props[POWER] == 3
    assert home.say("что со щётками у пылесоса") == (
        "Осталось: главная щётка — 90 процентов, боковая щётка — 80 процентов, фильтр — 40 процентов.")
    home.robot.props.update({BRUSH: 5, SIDE: 0})
    assert home.say("что с фильтром у пылесоса").endswith("Пора менять: главная щётка и боковая щётка.")


# ------------------------------------------------------------------ связь


def test_it_is_found_at_a_new_address(home):
    """Адрес раздаёт роутер, и по прежнему может жить уже другой: ищем по номеру, и новый адрес помним."""
    home.join(host="127.0.0.9")  # там никого
    assert home.say("как там пылесос") == "Пылесос на базе, заряжен полностью."
    assert home.vacuum.about()["host"] == home.again().about()["host"] == "127.0.0.1"


def test_lost_vacuum_is_said_to_be_lost(home):
    home.robot.deaf = 99
    assert home.say("пропылесось") in PHRASES["vacuum_lost"] and not home.vacuum.asking()


def test_changed_key_and_refusal_are_told_apart(home):
    home.robot.refuses.add("locate")
    assert home.say("пылесос, отзовись") == "Пылесос не послушался. Попробуй ещё раз."
    home.join(token="ff" * 16)
    assert home.say("как там пылесос").startswith("Пылесос меня больше не узнаёт: ключ сменился.")


# ------------------------------------------------------------------ книга


def test_it_is_remembered_after_a_restart(home):
    again = home.again()
    assert again.known() and again.do(Order("status")) == "Пылесос на базе, заряжен полностью."
    assert again.about() == {"name": "Пылесос", "model": "dreame.vacuum.mc1808", "host": "127.0.0.1"}


def test_the_key_is_seen_by_nobody(home):
    book = home.base / "vacuum.json"
    assert json.loads(book.read_text(encoding="utf-8"))["token"] == TOKEN
    assert os.name == "nt" or book.stat().st_mode & 0o777 == 0o600
    home.say("как там пылесос")
    assert TOKEN not in " ".join(home.lines) + str(home.vacuum.about())


def test_what_people_said_stays_out_of_the_public_log(home):
    """Журнал уходит с жалобой в открытый GitHub: ответы — в кавычках, их оттуда вырезают."""
    home.say("как там пылесос")
    assert home.lines[-1] == "🧹 status: «Пылесос на базе, заряжен полностью.»"


def test_forgotten_vacuum_is_a_stranger(home):
    home.vacuum.forget()
    assert not home.vacuum.known() and not home.again().known() and home.vacuum.about() == {}
    assert "страницу настроек" in home.say("пропылесось") and home.robot.done == []


@pytest.mark.parametrize("book", ["", "[]", "{}", '{"model": "roborock.vacuum.s5"}', "{битый"])
def test_spoiled_book_is_not_a_vacuum(tmp_path, book):
    (tmp_path / "vacuum.json").write_text(book, encoding="utf-8")
    assert not Vacuum(tmp_path, print, lambda: "").known()


def test_unknown_model_and_bad_key_are_refused(home):
    for spoiled in ({"model": "roborock.vacuum.s5"}, {"model": ""}, {"token": "нет"}):
        with pytest.raises(ValueError):
            home.join(**spoiled)
    assert home.vacuum.about()["model"] == "dreame.vacuum.mc1808"  # прежний цел


def test_owner_of_a_key_is_found_in_the_network(stranger):
    found = stranger.vacuum.owner_of(TOKEN)
    assert found == Found("Пылесос", "dreame.vacuum.mc1808", TOKEN, stranger.robot.device, "127.0.0.1")
    with pytest.raises(MiioError) as caught:
        stranger.vacuum.owner_of("ff" * 16)
    assert caught.value.kind == "token"
    stranger.robot.deaf = 99
    with pytest.raises(MiioError) as caught:
        stranger.vacuum.owner_of(TOKEN)
    assert caught.value.kind == "offline"


def test_home_without_a_vacuum(stranger):
    """Назвали его — объяснить, как подключить; не назвали — просьба не к нему."""
    assert "войти в Xiaomi" in stranger.say("пропылесось") and "войти в Xiaomi" in stranger.say("подключи пылесос")
    assert stranger.say("уберись в комнате") == ""


def test_joined_one_need_not_be_joined_again(home):
    assert home.say("подключи пылесос") == "Пылесос у меня уже подключён. Сменить его можно на странице настроек."


# ------------------------------------------------------------------ тул модели


def _tool(home: _Home):
    stand = SimpleNamespace(tools=SimpleNamespace())
    install_tool(stand, home.vacuum)
    return stand.tools._t_vacuum


def test_model_asks_the_same_question(home):
    """«На полу крошки» понимает модель, а запуск всё равно ждёт «да» — и ответить можно без имени."""
    done, said = _tool(home)({"do": "start"})
    assert done and said["say"] in PHRASES["vacuum_ask"] and home.vacuum.asking() and home.robot.done == []
    assert home.say("да") in PHRASES["vacuum_start"]


def test_model_cannot_ask_for_what_it_does_not_do(home):
    assert _tool(home)({"do": "go"})[0] is False and _tool(home)({})[0] is False and home.robot.done == []


def test_slow_vacuum_does_not_hold_the_model(home, monkeypatch):
    """Искать его по сети — секунды: колонка отвечает сразу, а итог говорит, когда он есть."""
    monkeypatch.setattr("station_vacuum.PATIENCE_S", 0.05)
    home.join(host="127.0.0.9")
    assert _tool(home)({"do": "status"})[1]["say"] == "Ищу пылесос, сейчас скажу."
    assert home.over.wait(10) and home.told == ["Пылесос на базе, заряжен полностью."]


def test_tool_describes_what_it_can(home):
    name, text, schema, *_ = tool_row()
    assert name == "vacuum" and "no rooms" in text
    can = [method[1:] for method in dir(home.vacuum) if f"_{method[1:]}" == method]
    assert set(schema["properties"]["do"]["enum"]) <= set(can)


def test_deed_is_told_to_the_model_in_its_own_words():
    assert deed(Order("go")) == deed(Order("leave")) == {"do": "start", "what": ""}
    assert deed(Order("power", "3")) == {"do": "power", "what": "3"}
