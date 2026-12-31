"""Лампа под то, что вокруг: что услышала колонка, когда рисует и когда перестаёт."""
import collections
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_follow as follow  # noqa: E402
from station_lamp import LampError  # noqa: E402
from station_media import PODCAST, RADIO, Item, Show  # noqa: E402

NEW_YEAR = datetime(2026, 12, 31, 21, 5)
BLOCK = b"\x01\x00" * (follow.RATE // 10)


def _around(player=None, heard="", phone="", talk=(), log=lambda line: None):
    def words(pcm):
        if isinstance(heard, Exception):
            raise heard
        assert len(pcm) >= follow.FEW * follow.STT_RATE // 10 * 2 * 0.99  # не короче, чем есть смысл распознавать
        return heard

    return follow.Around(player, words, lambda: phone, lambda: list(talk), log, now=lambda: NEW_YEAR)


def _player(kind=RADIO, show="Маяк", item="", song="", blocks=60):
    return types.SimpleNamespace(playing=True, show=Show(kind, show, "http://x"), item=Item(item, "http://x/1", 0),
                                 song=song, tap=collections.deque([BLOCK] * blocks))


def test_silent_room_leaves_the_time_of_the_year():
    lines, alive = _around().seen()
    assert lines == ["Сейчас четверг, тридцать первое декабря, вечер."] and not alive


def test_radio_is_known_by_the_song_and_by_what_is_said_right_now():
    around = _around(_player(song="Любэ - Конь"), heard=" выйду ночью в поле с конём ")
    lines, alive = around.seen()
    assert alive and lines[1:] == ["Играет радио «Маяк»: «Любэ - Конь».", "Слышно сейчас: «выйду ночью в поле с конём»"]
    assert around.seen()[0][-1] == "Слышно было раньше: «выйду ночью в поле с конём»"


def test_asked_for_one_theme_it_does_not_listen():
    around = _around(_player(song="Любэ - Конь"), heard=AssertionError("слушать незачем"))
    assert around.seen("новогодние картинки") == (
        ["Сейчас четверг, тридцать первое декабря, вечер.", "Просили: «новогодние картинки»."], True)
    assert not _around().seen("зимние картинки")[1] and _around(talk=["привет"]).seen("зимние картинки")[1]


def test_other_show_begins_with_a_clean_sheet():
    player = _player(PODCAST, "Космос", "Чёрные дыры")
    around = _around(player, heard="горизонт событий")
    assert around.seen()[0][1] == "Играет подкаст «Космос»: «Чёрные дыры»."
    player.show = Show(PODCAST, "Кухня", "http://y")
    assert not [line for line in around.seen()[0] if "раньше" in line]


@pytest.mark.parametrize("player, heard", [
    (_player(blocks=10), "мало"), (_player(), TimeoutError("облако молчит")), (_player(), "")])
def test_nothing_recognised_the_name_is_enough(player, heard):
    told = []
    lines, alive = _around(player, heard, log=told.append).seen()
    assert alive and lines[1:] == ["Играет радио «Маяк»."] and bool(told) is isinstance(heard, Exception)


def test_paused_player_is_not_what_is_around():
    player = _player()
    player.playing = False
    lines, alive = _around(player, "слова", phone="Кино — Группа крови", talk=[str(n) for n in range(9)]).seen()
    assert alive and lines[1:] == ["С телефона играет «Кино — Группа крови».",
                                   "Рядом говорили: «4» «5» «6» «7» «8»"]


def test_own_sound_is_kept_only_while_it_is_asked_for():
    player = _player()
    around = _around(player)
    around.listen(True)
    assert player.tap.maxlen == follow.BLOCKS and not player.tap
    around.listen(False)
    assert player.tap is None
    _around().listen(True)  # проигрывателя нет


class _Light:
    def __init__(self) -> None:
        self.asked, self.answers = [], []

    def paint(self, what, wake):
        self.asked.append((what, wake))
        answer = self.answers.pop(0) if self.answers else ""
        if isinstance(answer, Exception):
            raise answer
        return answer


class _Room:
    """Часы, лампа и то, что вокруг, — подставные; ``turn`` зовём вместо потока."""

    def __init__(self, monkeypatch) -> None:
        monkeypatch.setattr(follow.threading, "Thread", lambda **given: types.SimpleNamespace(start=lambda: None))
        monkeypatch.setenv(follow.AGAIN, "")
        self.now, self.light, self.told, self.log = 1000.0, _Light(), [], []
        self.alive, self.heard, self.thought = True, [], ["Кит."]
        around = types.SimpleNamespace(seen=lambda theme: (["Сейчас вечер.", *[f"Просили: {theme}"] * bool(theme)], self.alive),
                                       listen=self.heard.append)
        self.follow = follow.Follow(self.light, around, self.think, self.log.append, clock=lambda: self.now)

    def think(self, told):
        self.told.append(told)
        thought = self.thought.pop(0) if len(self.thought) > 1 else self.thought[0]
        if isinstance(thought, Exception):
            raise thought
        return thought


@pytest.fixture
def room(monkeypatch):
    return _Room(monkeypatch)


def test_first_picture_at_once_then_by_the_clock(room):
    assert room.follow.turn() is None and not room.follow.on
    room.thought = ["«Кит пускает фонтан.»", "Чайка над волнами", "Маяк"]
    assert "раз в пять минут" in room.follow.every()
    assert room.follow.turn() == 300 and room.light.asked == [("Кит пускает фонтан", True)]
    room.now += 299
    assert room.follow.turn() == pytest.approx(1) and len(room.light.asked) == 1
    room.now += 1
    assert room.follow.turn() == 300 and room.light.asked[1] == ("Чайка над волнами", False)
    assert room.told[1].endswith("Уже нарисовано: Кит пускает фонтан.")


def test_the_talk_knows_that_the_lamp_draws_by_itself(room):
    """30.12 хозяин объяснял гостю, что лампа рисует под радио, а модель его поправила: «сам не перерисовываю»."""
    assert room.follow.told == ""
    room.follow.every(5)
    assert room.follow.told.startswith("every 5 min you yourself draw") and "the last one" not in room.follow.told
    room.follow.turn()
    assert "the last one — «Кит»" in room.follow.told
    room.follow.every(0)
    assert room.follow.told == ""


def test_every_picture_is_on_the_theme_until_told_otherwise(room, monkeypatch):
    said = room.follow.every(theme="новогодние картинки")
    assert said == "Хорошо: новогодние картинки, новая — раз в три минуты. Первую рисую сейчас."
    assert room.heard == [False] and "«новогодние картинки»" in room.follow.told  # звук хранить незачем
    room.follow.turn()
    room.now += 180
    room.follow.turn()
    assert all("Просили: новогодние картинки" in told for told in room.told) and len(room.told) == 2
    monkeypatch.setattr(follow.station_deepseek, "asker", lambda *_rules, **_how: lambda question: "кит")
    again = follow.open_follow(room.light, _around(), lambda line: None)  # обновилась — тема прежняя
    assert again.on and "«новогодние картинки»" in again.told
    room.follow.every(5)
    assert "новогодние" not in room.follow.told and room.heard[-1] is True


def test_busy_lamp_is_waited_for(room):
    room.light.answers = ["busy", ""]
    room.follow.every(5)
    assert room.follow.turn() == follow.BUSY_S
    room.now += follow.BUSY_S
    assert room.follow.turn() == 300 and [wake for _, wake in room.light.asked] == [True, True]


def test_lamp_put_out_is_left_alone(room):
    room.follow.every(5)
    room.follow.turn()
    room.light.answers = ["off"]
    room.now += 300
    assert room.follow.turn() is None and not room.follow.on and room.heard == [True, False]
    assert "погасили" in room.log[-1]


def test_lost_lamp_is_not_looked_for_forever(room):
    lost = LampError("offline", "нет")
    room.light.answers = [lost, lost, "", lost, lost, lost]
    room.follow.every(1)
    for _ in range(5):
        room.follow.turn()
        room.now += 60
    assert room.follow.on  # между пропажами она нашлась
    assert room.follow.turn() is None and "нет в сети" in room.log[-1]


def test_cloud_that_does_not_think_is_asked_later(room):
    room.thought = [OSError("нет сети"), "   ", "Кит"]
    room.follow.every(5)
    assert room.follow.turn() == 300 and "OSError" in room.log[-1]
    room.now += 300
    assert room.follow.turn() == 300 and not room.light.asked
    room.now += 300
    room.follow.turn()
    assert room.light.asked == [("Кит", True)]


def test_nobody_for_three_hours_is_enough(room):
    room.follow.every(60)
    room.follow.turn()
    room.alive = False
    turns = 0
    while room.follow.on:
        room.now += 3600
        room.follow.turn()
        turns += 1
    assert turns == 4 and "тихо" in room.log[-1]


@pytest.mark.parametrize("minutes, said", [
    (1, "раз в минуту"), (30, "раз в полчаса"), (10_000, "раз в двенадцать часов")])
def test_says_how_often(room, minutes, said):
    assert said in room.follow.every(minutes)


def test_told_to_stop_while_it_was_thinking(room):
    room.follow.every(5)
    think = room.think

    def thinks_long(told):
        room.follow.every(0)
        return think(told)

    room.follow._think = thinks_long
    assert room.follow.turn() is None and not room.light.asked
    assert room.follow.every(0) == "Я её сам и не меняю."


def test_no_key_no_follower(monkeypatch):
    monkeypatch.setattr(follow.station_deepseek, "asker", lambda *args, **given: None)
    assert follow.open_follow(None, None, None) is None
    monkeypatch.setattr(follow.station_deepseek, "asker", lambda *args, **given: str)
    assert not follow.open_follow(_Light(), None, None).on


@pytest.mark.parametrize("asked, again", [((10,), True), ((10, 0), False), ((), False)])
def test_goes_on_after_it_has_updated_itself(room, monkeypatch, asked, again):
    """30.12 обновилась — и картинки на лампе остановились: просить пришлось бы заново."""
    monkeypatch.setattr(follow.station_deepseek, "asker", lambda *_rules, **_how: lambda question: "кит")
    for minutes in asked:
        room.follow.every(minutes)
    assert follow.open_follow(room.light, _around(), lambda line: None).on is again


def test_nobody_to_think_of_pictures(monkeypatch):
    monkeypatch.setenv(follow.AGAIN, "5")
    monkeypatch.setattr(follow.station_deepseek, "asker", lambda *_rules, **_how: None)
    assert follow.open_follow(None, None, None) is None
