"""«Угадай мелодию»: кусок песни из динамика, название — голосом, судит код."""
import asyncio
import random
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_games as sg  # noqa: E402
import station_host as sh  # noqa: E402
import station_media  # noqa: E402
import station_melody_game as mg  # noqa: E402

BOOK = ROOT / mg.LIST
SONGS = {
    "колдун": mg.Song("сейчас", "ru", "1", "Кукла колдуна", "Король и Шут", ("ты попала к нему",)),
    "мамонт": mg.Song("мультики", "ru", "2", "Песенка мамонтёнка", "Клара Румянова",
                      ("мамонтенок", "по синему морю к зеленой земле", "пусть мама услышит")),
    "акула": mg.Song("мультики", "us", "3", "Baby Shark", "Pinkfong", ("бэйби шарк", "акуленок")),
}


class _Luck(random.Random):
    """Песни по списку; кончился — любая."""

    def __init__(self, names) -> None:
        super().__init__(0)
        self.names = list(names)

    def choice(self, items):
        wanted = SONGS.get(self.names.pop(0)) if self.names else None
        return wanted if wanted in items else super().choice(items)


def _tone(seconds: int) -> bytes:
    """Звук, где каждая секунда — своё число: видно, какой кусок звучит."""
    return b"".join(struct.pack("<h", second + 1) * mg.RATE for second in range(seconds))


def _game(*names, load=None, seconds: int = 30):
    def maker(shelf, reply, choose):
        found = [song for song in SONGS.values() if song.shelf.startswith(shelf)]
        return mg.Melodies(found, reply, load or (lambda song: _tone(seconds)), lambda line: None, choose)

    games = sg.Games(lambda line: None, luck=_Luck(names), melodies=maker)
    games.say = lambda text: games.answered(text) or games.asked(text)
    return games


def _seconds(piece: bytes) -> list:
    """Какие секунды песни в куске."""
    middle = [struct.unpack_from("<h", piece, at + mg.RATE)[0] for at in range(0, len(piece) - mg.RATE, mg.SECOND)]
    return [second - 1 for second in middle]


@pytest.mark.parametrize("text, shelf", [
    ("угадай мелодию", ""), ("давай в угадай мелодию", ""), ("давай сыграем в угадай мелодию", ""),
    ("давай играть в угадай песню", ""), ("загадай песню", ""), ("хочу угадывать песни", ""),
    ("музыкальная викторина", ""), ("угадай мелодию из мультиков", "мультик"),
    ("давай угадывать новогодние песни", "новогодн"), ("угадай мелодию про новый год", "новогодн"),
    ("поиграем в угадай мелодию с современными песнями", "сейчас")])
def test_game_is_asked_for(text, shelf):
    assert mg.asked(text) == shelf


@pytest.mark.parametrize("text", [
    "включи песню", "какая это песня", "включи мелодию будильника", "спой песню про ёлочку", "угадай число",
    "угадай флаг", "найди песню кукла колдуна"])
def test_other_requests_do_not_start_it(text):
    assert mg.asked(text) is None


def test_it_plays_and_does_not_tell_the_name():
    games = _game("колдун")
    reply = games.say("угадай мелодию")
    assert reply.asks and reply.then in mg._ASK and "олдун" not in reply.say and games.asking()
    assert _seconds(reply.plays()) == list(range(12))


@pytest.mark.parametrize("answer", [
    "Кукла колдуна", "это кукла колдуна", "наверное, куклу колдуна", "ты попала к нему", "кукла калдуна",
    "это же Король и Шут, Кукла колдуна"])
def test_right_answer_brings_the_next_song(answer):
    games = _game("колдун", "мамонт")
    games.say("угадай мелодию").plays()
    reply = games.say(answer)
    assert "«Кукла колдуна», Король и Шут" in reply.say and reply.plays and games.asking()


@pytest.mark.parametrize("answer", [
    "мамонтёнок", "песня мамонтёнка", "пусть мама услышит", "по синему морю к зелёной земле плыву я"])
def test_a_line_of_the_song_is_an_answer_too(answer):
    games = _game("мамонт", "колдун")
    games.say("угадай мелодию").plays()
    assert "«Песенка мамонтёнка»" in games.say(answer).say


def test_the_singer_alone_is_half_the_answer():
    games = _game("колдун", "мамонт")
    games.say("угадай мелодию").plays()
    reply = games.say("это Король и Шут")
    assert reply.say == "Верно, Король и Шут! А песня как называется?" and reply.asks and not reply.plays
    assert "«Кукла колдуна»" in games.say("кукла колдуна").say


def test_wrong_answers_play_further_then_hint_then_tell():
    games = _game("колдун", "мамонт")
    games.say("угадай мелодию").plays()
    first = games.say("прыгну со скалы")
    assert first.say in mg._MISS and _seconds(first.plays()) == list(range(12, 21))
    second = games.say("лесник")
    assert "Поёт Король и Шут" in second.say and _seconds(second.plays()) == list(range(21, 30))
    third = games.say("дурак и молния")
    assert third.say.startswith("Нет. Это «Кукла колдуна», Король и Шут.") and third.plays


def test_short_rest_of_the_song_starts_it_over():
    games = _game("колдун", seconds=14)
    games.say("угадай мелодию").plays()
    assert _seconds(games.say("ещё раз").plays()) == list(range(12))


def test_hints_go_from_the_singer_to_the_letter():
    games = _game("колдун")
    games.say("угадай мелодию").plays()
    assert [games.say("подскажи").say for _ in range(3)] == [
        "Поёт Король и Шут.", "Начинается на букву «К», слов — два.", "Могу сказать: скажи «сдаюсь»."]


@pytest.mark.parametrize("text", ["сдаюсь", "не знаю", "давай следующую"])
def test_giving_up_tells_the_song(text):
    games = _game("колдун", "мамонт")
    games.say("угадай мелодию").plays()
    reply = games.say(text)
    assert "Это «Кукла колдуна», Король и Шут." in reply.say and reply.plays


def test_score_at_the_end():
    games = _game("колдун", "мамонт", "акула")
    games.say("угадай мелодию").plays()
    games.say("кукла колдуна").plays()
    games.say("мамонтёнок").plays()
    reply = games.say("всё, хватит")
    assert reply == sg.Reply("Это «Baby Shark», Pinkfong. Песен было две, угадано — две.", "won") and not games.asking()
    assert games.answered("акула") is None


def test_songs_do_not_repeat_and_come_to_an_end():
    games = _game()
    reply, seen = games.say("угадай мелодию"), []
    while reply.plays:
        reply.plays()
        seen.append(games._game._song.title)
        reply = games.say(seen[-1])
    assert sorted(seen) == sorted(song.title for song in SONGS.values()) and "Песни кончились" in reply.say


@pytest.mark.parametrize("text", ["включи музыку", "какая завтра погода", "поставь таймер на пять минут", ""])
def test_other_talk_is_not_an_answer(text):
    games = _game("колдун", "мамонт")
    games.say("угадай мелодию").plays()
    assert games.answered(text) is None
    assert "«Кукла колдуна»" in games.answered("кукла колдуна").say


def test_a_song_that_does_not_load_is_replaced_silently():
    def load(song):
        if song.title == "Кукла колдуна":
            raise station_media.Gone("нет такой")
        return _tone(30)

    games = _game("колдун", "мамонт", load=load)
    assert games.say("угадай мелодию").plays()
    assert "«Песенка мамонтёнка»" in games.say("мамонтёнок").say


# ------------------------------------------------------------------ звук и список


def test_sound_goes_through_the_player_program_and_comes_out_as_a_voice(tmp_path):
    block = bytes(mg.station_stream.HEAD) + struct.pack("<h", 900) * (mg.station_stream.SOUND // 2)
    asked = []

    def run(command, input, **_):  # noqa: A002
        asked.append((command, input))
        return SimpleNamespace(stdout=block * 300)

    answer = SimpleNamespace(read=lambda: b"m4a")
    answer.__enter__ = lambda: answer

    class Answer:
        def __enter__(self):
            return answer

        def __exit__(self, *_):
            return False

    catalogue = SimpleNamespace(track=lambda number, store: f"{store}/{number}",
                                fetch=lambda link: asked.append(link) or Answer())
    sound = mg.loader("player", lambda line: None, catalogue=catalogue, run=run)(SONGS["акула"])
    assert asked == ["us/3", (["player"], b"m4a")]
    assert abs(len(sound) / mg.SECOND - 30) < 0.1
    short = mg.loader("player", lambda line: None, catalogue=catalogue,
                      run=lambda *a, **k: SimpleNamespace(stdout=block))
    with pytest.raises(station_media.Gone):
        short(SONGS["акула"])


def test_every_song_of_the_list_can_be_answered_by_any_of_its_names():
    found = mg.songs(BOOK)
    assert len(found) > 50 and len({song.number for song in found}) == len(found)
    assert {song.shelf for song in found} == {"мультики", "сейчас", "взрослые", "новогодние"}
    for song in found:
        assert song.number.isdigit() and song.store in ("ru", "us") and song.title
        for name in (song.title, *song.names):
            assert mg._says([word for word in mg.words_of(name) if word not in mg._BESIDE], name), (song.title, name)


# ------------------------------------------------------------------ колонка


class _Live:
    """Динамик для одного хода."""

    hushes = 0

    def __init__(self, games) -> None:
        self.games, self.heard = games, []

    def earcon(self) -> None:
        pass

    def answer(self, asked, said) -> None:
        self.heard.append(said)

    def speak(self, said) -> None:
        self.heard.append(said)

    def sound(self, pcm, what) -> None:
        self.heard.append(len(pcm) // mg.SECOND)

    async def drain(self) -> None:
        pass


def test_words_then_the_song_then_the_question():
    games = _game("колдун")
    live, move = _Live(games), games.asked("угадай мелодию")
    assert asyncio.run(sh.play_move(live, "угадай мелодию", move))
    assert live.heard == [move.say, 12, move.then] and games.asking()


def test_no_network_no_game():
    def load(song):
        raise station_media.Offline("сети нет")

    games = _game("колдун", load=load)
    live = _Live(games)
    asyncio.run(sh.play_move(live, "угадай мелодию", games.asked("угадай мелодию")))
    assert live.heard[-1] in sh.NO_PIECE and not games.asking() and games.answered("кукла колдуна") is None


def test_told_to_hush_while_it_loads():
    games = _game("колдун")
    live, move = _Live(games), games.asked("угадай мелодию")
    plays = move.plays

    def slow():
        live.hushes += 1
        return plays()

    asyncio.run(sh.play_move(live, "угадай мелодию", move._replace(plays=slow)))
    assert live.heard == [move.say]
