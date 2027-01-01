"""Проигрыватель: когда звучит, когда молчит и с какого слова идёт дальше."""
import collections
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_media  # noqa: E402
import station_player  # noqa: E402
import station_radio  # noqa: E402
from station_media import BOOK, PODCAST, RADIO, SONG, TALE, Item, Show  # noqa: E402
from station_media_ask import Order  # noqa: E402

BYTES = 1600  # столько байт потока в куске: 128 кбит/с
SHOW, OTHER = Show(PODCAST, "Запуск завтра", "https://feed/1"), Show(PODCAST, "Синтетик", "https://feed/2")
FM, JAZZ = Show(RADIO, "Наше Радио", "http://nashe"), Show(RADIO, "Джаз", "http://jazz")
NUTS, TALES = Show(BOOK, "Щелкунчик", "nuts"), Show(TALE, "Папины сказки", "https://feed/3")
NIGHTS = Show(BOOK, "Белые ночи", "nights")
KOREA, PYONGYANG = Show(RADIO, "Voice of Korea", "http://vok"), Show(RADIO, "Pyongyang FM Radio", "http://pfm")
FIRE = Show(SONG, "Firestarter", "https://apple/1.m4a", "The Prodigy")
LIVE = Show(SONG, "Firestarter (Live)", "https://apple/2.m4a", "The Prodigy")


def _items(show: Show, count: int = 3, seconds: int = 60) -> list:
    return [Item(f"{show.title}, часть {number}", f"{show.link}/{number}.mp3", f"{show.link}#{number}", seconds)
            for number in range(1, count + 1)]


class _Catalogue:
    """Каталог без сети. ``down`` — сети нет, ``gone`` — каких записей больше нет: начала адресов."""

    def __init__(self) -> None:
        self.down, self.fetched, self.gone = False, 0, ()
        self.shows = {show.link: _items(show) for show in (SHOW, OTHER, NUTS, TALES)}

    def fetch(self, url):
        if self.down:
            raise station_media.Offline("нет сети")
        if url.startswith(self.gone):
            raise station_media.Gone(f"404 {url}")
        return types.SimpleNamespace(close=lambda: None)

    def items(self, show):
        self.fetched += 1
        if self.down:
            raise station_media.Offline("нет сети")
        yield from [Item(show.title, show.link, show.link)] if show.kind in (RADIO, SONG) else self.shows[show.link]

    def known_podcasts(self, folder, words, topic=False):
        return [] if words == "вязание" else [SHOW, OTHER]

    def podcasts(self, words, topic=False, judge=None, hint=None):
        return []

    def radios(self, folder, words):
        return {"": [FM, JAZZ], "джаз": [JAZZ]}.get(words, [])

    def books(self, folder, words):
        return [NUTS, NIGHTS] if words != "дюна" else []

    def tales(self, folder, words):
        if words == "дюна":
            return []
        return [(TALES, self.shows[TALES.link][1])] if words else [(TALES, None)]

    def songs(self, words, said=""):
        self.said = said
        return [FIRE, LIVE] if "Firestarter" in words else []

    def of_songs(self, folder, words):
        return [JAZZ] if words == "песни про джаз" else []

    def known_radio(self, folder, words):
        return words == "джаз"


class _Finder:
    """Ищет станции: всегда эти."""

    def __init__(self, *shows) -> None:
        self.shows, self.asked, self.forgotten = list(shows), [], []

    def __call__(self, words) -> list:
        self.asked.append(words)
        return self.shows

    def forget(self, link) -> None:
        self.forgotten.append(link)


class _Stream:
    """Поток без сети: ``length`` кусков, место в каждом. ``breaks`` — на каком куске оборвётся, ``trouble`` — чем;
    ``mute`` — станции, которые молчат с самого начала."""

    opened: list = []
    length, breaks, ends, mute, title = 600, 10**9, "", (), ""
    #: Докуда хватит скачанного, когда сети нет, — кусков от начала; скачан ли выпуск целиком. Докуда он дошёл по капле:
    #: сеть есть, но не поспевает.
    stored, whole, came = 10**9, False, 10**9

    def __init__(self, program, url, start, endless, log, load=None) -> None:
        self.url, self.breaks = url, 0 if url in self.mute else self.breaks
        self.start, self.at, self.trouble, self.closed = start, start, "", False
        self.size = 0 if endless else self.length * BYTES
        _Stream.opened.append((url, start))

    @property
    def loaded(self) -> int:
        return min(self.stored, self.came, self.length) * BYTES

    @property
    def dry(self) -> bool:
        return self.at >= self.stored * BYTES

    def read(self, wait=0.25):
        if (self.dry or self.at >= self.came * BYTES) and not self.closed:
            return None
        if self.closed or self.at >= min(self.length, self.breaks) * BYTES:
            self.trouble = self.ends if self.at >= self.breaks * BYTES else ""
            return b""
        self.at += BYTES
        return (self.at - self.start).to_bytes(8, "little") + bytes(9600)

    def place(self, block) -> int:
        return self.start + int.from_bytes(block[:8], "little")

    def close(self) -> None:
        self.closed = True


class _Larder:
    """Запас, который ничего не качает: помнит, что открывали и о чём просили впрок."""

    def __init__(self) -> None:
        self.opened, self.provided, self.cleared, self.after = [], [], 0, []

    def following(self) -> list:
        return self.after

    def open(self, url, at) -> None:
        self.opened.append((url, at))

    def provide(self, following) -> None:
        self.provided.append(list(following))

    def clear(self) -> None:
        self.cleared += 1


class _Speaker:
    """Вместо ``aplay``: берёт кусок за кусок, снятый — рвёт трубу. Дальше ``limit`` кусков ждёт, чтобы тест успел."""

    all: list = []
    limit = 10**9

    def __init__(self, command, stdin=None, stderr=None, bufsize=0) -> None:
        self.taken, self.dead, self.finished = 0, False, False
        self.stdin = types.SimpleNamespace(write=self._write, close=self._close, fileno=lambda: -1)
        _Speaker.all.append(self)

    def _write(self, data) -> None:
        while sum(speaker.taken for speaker in _Speaker.all) >= _Speaker.limit and not self.dead:
            time.sleep(0.001)
        if self.dead:
            raise BrokenPipeError
        self.taken += 1

    def _close(self) -> None:
        self.finished = not self.dead

    def poll(self):
        return 0 if self.dead else None

    def terminate(self) -> None:
        self.dead = True

    def wait(self, timeout=None) -> int:
        return 0


class _Mic:
    def __init__(self) -> None:
        self.media, self.flushed = False, 0

    def flush(self) -> None:
        self.flushed += 1


class _Stand:
    """Проигрыватель со всем подставным. ``quiet`` — тихо ли вокруг, ``told`` — что колонка сказала сама."""

    def __init__(self, base: Path) -> None:
        self.base, self.quiet, self.told, self.catalogue, self.mic = base, True, [], _Catalogue(), _Mic()
        self.log, self.finder, self.players = [], None, []
        self.start()

    def start(self) -> None:
        self.larder = _Larder()
        self.player = station_player.Player(self.base, self.log.append, ["aplay"], self.finder,
                                            catalogue=self.catalogue, stream=_Stream, larder=self.larder,
                                            online=lambda: not self.catalogue.down,
                                            nap=lambda seconds: time.sleep(0.001))
        self.players.append(self.player)
        self.player.mic, self.player.quiet, self.player.tell = self.mic, lambda: self.quiet, self.told.append
        self.offered = []
        self.player.offer = lambda phrase, asks=False: self.offered.append((phrase, asks))

    def over(self) -> None:
        """Тест кончился — уняться и потокам: опоздавший допишет своё в списки следующего."""
        rests = []
        for player in self.players:
            if player._thread:
                rests.append(threading.Event())
                player._turn = lambda here=rests[-1]: (here.set(), threading.Event().wait())
            player.pause()
        _Speaker.limit = 10**9
        assert all(here.wait(5.0) for here in rests)

    def finds(self, *shows) -> _Finder:
        self.finder = _Finder(*shows)
        self.start()
        return self.finder

    def do(self, deed: str, kind: str = "", what: str = "", **given) -> str:
        return self.player.do(Order(deed, kind, what, **given))

    def until(self, condition, seconds: float = 5.0) -> bool:
        deadline = time.time() + seconds
        while not condition() and time.time() < deadline:
            time.sleep(0.002)
        return bool(condition())

    def heard(self, blocks: int) -> None:
        """Дать прозвучать ровно стольким кускам сверх того, что уже прозвучало."""
        _Speaker.limit = sum(speaker.taken for speaker in _Speaker.all) + blocks
        assert self.until(lambda: sum(speaker.taken for speaker in _Speaker.all) >= _Speaker.limit), self.log

    def book(self) -> dict:
        return json.loads((self.base / "player.json").read_text(encoding="utf-8"))


@pytest.fixture
def stand(tmp_path, monkeypatch) -> _Stand:
    _Stream.opened, _Stream.length, _Stream.breaks, _Stream.ends = [], 600, 10**9, ""
    _Stream.mute, _Stream.title, _Stream.stored, _Stream.whole, _Stream.came = (), "", 10**9, False, 10**9
    _Speaker.all, _Speaker.limit = [], 0
    monkeypatch.setattr(station_player, "NIGHT", (24, 0))  # когда бы ни шёл тест, на улице день
    monkeypatch.setattr(station_player, "CHECK_S", 0.0)
    monkeypatch.setattr(station_player.subprocess, "Popen", _Speaker)
    monkeypatch.setattr(station_player, "SETTLE_S", 0.01)
    monkeypatch.setattr(station_player, "pipe_size", lambda pipe, size: None)
    stand = _Stand(tmp_path)
    yield stand
    stand.over()


def test_plays_and_closes_the_microphone(stand):
    assert stand.do("start", PODCAST, "запуск завтра") == "Включаю подкаст «Запуск завтра»: «Запуск завтра, часть 1»."
    stand.heard(30)
    assert stand.mic.media and stand.player.sounding and _Stream.opened == [("https://feed/1/1.mp3", 0)]


def test_waits_for_the_speaker_to_finish_but_loads_meanwhile(stand):
    stand.quiet = False  # колонка говорит «Включаю…»
    stand.do("start", PODCAST)
    assert stand.until(lambda: _Stream.opened) and not _Speaker.all
    stand.quiet = True
    stand.heard(5)


def test_after_the_name_goes_on_with_the_last_words_again(stand):
    """Назвали — замолчала сразу, микрофон открыт; ответила — идёт дальше, последние две секунды ещё раз."""
    stand.do("start", PODCAST)
    stand.heard(100)
    stand.quiet = False
    stand.player.hold()
    assert _Speaker.all[0].dead and stand.until(lambda: not stand.mic.media) and stand.mic.flushed == 1
    at = stand.player._at
    stand.quiet = True
    stand.heard(1)
    assert len(_Speaker.all) == 2 and at - stand.player._at == (station_player.AGAIN - 1) * BYTES
    assert len(_Stream.opened) == 1  # поток тот же: ждать сети не пришлось


def test_does_not_start_over_a_word_said_at_the_last_moment(stand):
    stand.do("start", PODCAST)
    stand.heard(30)
    stand.player.hold()
    assert stand.until(lambda: _Speaker.all[0].dead)
    stand.quiet = False
    count = len(_Speaker.all)
    _Speaker.limit += 1000
    time.sleep(0.05)
    assert len(_Speaker.all) <= count + 1 and not stand.player._heard


def test_pause_lasts_until_asked(stand):
    stand.do("start", PODCAST)
    stand.heard(200)
    assert stand.do("pause") == "" and stand.until(lambda: not stand.mic.media)
    taken = _Speaker.all[0].taken
    _Speaker.limit += 1000
    time.sleep(0.05)
    assert len(_Speaker.all) == 1 and _Speaker.all[0].taken == taken and stand.player.near()
    _Speaker.limit = taken
    assert stand.do("resume") == "Продолжаю."
    stand.heard(1)


def test_long_pause_closes_the_stream_and_goes_back_a_little(stand, monkeypatch):
    monkeypatch.setattr(station_player, "KEEP_S", 0.01)
    stand.do("start", PODCAST)
    stand.heard(200)
    at = stand.player._at
    stand.do("pause")
    assert stand.until(lambda: stand.player._source is None)
    stand.do("resume")
    stand.heard(1)
    assert _Stream.opened[1] == ("https://feed/1/1.mp3", at - station_player.BACK_S * 16000)


def test_place_survives_a_restart(stand):
    stand.do("start", PODCAST, "запуск завтра")
    stand.heard(300)
    stand.do("pause")
    stand.start()
    assert not stand.player.near()
    assert stand.do("resume") == "Продолжаю подкаст «Запуск завтра»: «Запуск завтра, часть 1»."
    stand.heard(1)
    assert _Stream.opened[-1] == ("https://feed/1/1.mp3", (300 - 50) * BYTES)
    assert stand.do("start", PODCAST).startswith("Продолжаю подкаст «Запуск завтра»")  # «включи подкаст»


def test_heard_episode_is_not_offered_again(stand):
    _Stream.length = 40
    stand.do("start", PODCAST, "запуск завтра")
    stand.heard(40 + 40 + 5)
    assert stand.told == ["Дальше — «Запуск завтра, часть 2».", "Дальше — «Запуск завтра, часть 3»."]
    assert stand.catalogue.fetched == 1  # список выпусков уже был
    stand.do("pause")
    stand.start()
    assert "часть 3" in stand.do("start", PODCAST, "запуск завтра")
    assert stand.book()["places"]["https://feed/1#1"] == {"done": True}


def test_after_the_last_part_it_is_silent(stand):
    _Stream.length = 30
    stand.do("start", BOOK, "щелкунчик")
    stand.heard(90)
    assert stand.until(lambda: not stand.player.playing) and stand.until(lambda: not stand.mic.media) and not stand.told
    assert all(speaker.finished for speaker in _Speaker.all)  # последние слова не оборваны
    assert stand.do("next") == "Дальше ничего нет: это последнее."


def test_tale_ends_with_silence(stand):
    """После сказки следующая не начинается: могли и уснуть."""
    _Stream.length = 30
    assert stand.do("start", TALE, "мороз иванович") == "Включаю сказку «Папины сказки, часть 2»."
    stand.heard(30)
    assert stand.until(lambda: not stand.player.playing) and len(_Stream.opened) == 1
    assert stand.do("next") == "«Папины сказки, часть 3»."


def test_song_is_half_a_minute_and_then_silence(stand):
    """28.12: «включи коффин дэнс» — и через шестнадцать секунд «такого радио я не нашёл»."""
    _Stream.length = 30
    said = stand.do("start", SONG, "The Prodigy Firestarter")
    assert "«Firestarter», The Prodigy" in said and "телевизор" not in said, "телевизора дома нет"
    assert "блютузу" in said, "а целиком песня есть у телефона"
    assert stand.do("now") == "Песня «Firestarter», The Prodigy."
    stand.heard(30)
    assert stand.until(lambda: not stand.player.playing) and _Stream.opened == [("https://apple/1.m4a", 0)]
    assert stand.told == [] and stand.book()["places"] == {}, "места в отрывке не помним"
    seen = stand.player.about()
    assert (seen["playing"], seen["title"], seen["show"]) == (False, "Firestarter", "Отрывок песни, The Prodigy")
    assert stand.do("next") == "Дальше ничего нет: это последнее."
    assert "«Firestarter», The Prodigy" in stand.do("other"), "другая запись той же песни"


def test_whole_song_is_for_the_tv(stand):
    stand.player.screen = lambda: True
    said = {stand.do("start", SONG, "Firestarter") for _ in range(40)}
    assert len(said) == 4 and all("телевизоре" in line for line in said)
    assert set(stand.offered) == {("включи на телевизоре The Prodigy Firestarter", False)}  # на «давай» — туда


def test_songs_are_a_station(stand):
    """30.12 модель попросила «новогодние песни для детей» песней — и заиграли полминуты одной."""
    assert stand.do("start", SONG, "песни про джаз") == "Включаю радио «Джаз»." and stand.player.show == JAZZ


def test_song_that_is_not_there_or_was_not_named(stand):
    assert stand.do("start", SONG, "квадратура круга") == (
        "Такой песни я не нашёл. Включи её на телефоне и подключи его ко мне по блютузу — сыграю.")
    assert stand.do("start", SONG) == "Какую песню включить?" and not stand.offered
    stand.player.screen = lambda: True
    assert {stand.do("start", SONG, "квадратура круга")[-10:] for _ in range(40)} == {"телевизоре?"[-10:], " Поискать?"}
    assert set(stand.offered) == {("включи на телевизоре песня квадратура круга", True)}


def test_book_that_is_not_here_is_looked_for_elsewhere(stand):
    """29.12: «Такой книги я не нашёл» — и всё."""
    said = stand.do("start", BOOK, "дюна")
    assert said.startswith("Такой книги у меня нет.") and "«Щелкунчик»" in said and "«Белые ночи»" in said
    assert not stand.offered, "телевизора дома нет"
    stand.player.screen = lambda: True
    assert "телевизоре" in stand.do("start", BOOK, "дюна")
    assert stand.offered == [("включи на телевизоре аудиокнига дюна", True)]
    stand.catalogue.books = lambda folder, words: []
    assert stand.do("start", BOOK, "винни пух").startswith("Включаю сказку «Папины сказки, часть 2»")


def test_tale_that_is_not_here_can_be_told(stand):
    assert "своими словами" in stand.do("start", TALE, "дюна") and stand.offered == [("расскажи сказку дюна", True)]


def test_next_previous_and_other(stand):
    stand.do("start", PODCAST, "запуск завтра")
    assert stand.do("previous") == "Раньше ничего нет: это первое."
    assert stand.do("next") == "«Запуск завтра, часть 2»." and stand.do("previous") == "«Запуск завтра, часть 1»."
    assert stand.do("other").startswith("Включаю подкаст «Синтетик»")
    assert stand.do("other").startswith("Включаю подкаст «Запуск завтра»")


def test_new_episode_does_not_inherit_the_old_place(stand):
    """Другое включили, пока звучал кусок прежнего: его место к новому выпуску не относится."""
    stand.do("start", PODCAST, "запуск завтра")
    stand.heard(300)
    write = _Speaker.all[0]._write
    _Speaker.all[0].stdin.write = lambda data: (write(data), stand.player._begin(OTHER, _items(OTHER)[0], 0))
    stand.heard(2)  # первый кусок уже был на пути
    assert stand.until(lambda: len(_Stream.opened) == 2) and _Stream.opened[1] == ("https://feed/2/1.mp3", 0)


def test_radio(stand):
    assert stand.do("start", RADIO, "джаз") == "Включаю радио «Джаз»."
    stand.heard(20)
    assert stand.do("back", seconds=30).startswith("Радио идёт в эфире") and stand.do("now") == "Радио «Джаз»."
    assert stand.do("next") == "Включаю «Наше Радио»."  # других джазовых нет — дальше по списку
    stand.heard(1)
    stand.start()
    assert stand.do("start", RADIO) == "Включаю «Наше Радио»."  # «включи радио» — то, что слушали
    assert stand.book()["places"] == {}


def test_rewind_by_the_pace_of_this_episode(stand):
    stand.do("start", PODCAST)
    stand.heard(300)
    assert stand.do("back", seconds=10) == ""
    stand.heard(1)
    assert _Stream.opened[-1][1] == pytest.approx(200 * BYTES, rel=0.02)
    assert stand.do("ahead", seconds=3600) == "До конца осталось меньше." and stand.do("again") == ""
    stand.heard(1)
    assert _Stream.opened[-1][1] == 0


def test_what_is_playing(stand):
    assert stand.do("now") == station_player.IDLE == stand.do("next") == stand.do("back", seconds=5)
    stand.do("start", PODCAST)
    stand.heard(1)
    assert stand.do("now") == "Подкаст «Запуск завтра», «Запуск завтра, часть 1». До конца — минута."


def test_what_the_page_shows(stand):
    assert stand.player.about() == {}
    stand.do("start", PODCAST)
    stand.heard(100)
    seen = stand.player.about()
    assert seen["playing"] and seen["title"] == "Запуск завтра, часть 1" and seen["show"] == "Подкаст «Запуск завтра»"
    assert seen["long"] == 60 and 9 <= seen["at"] <= 11  # кусок — десятая секунды
    stand.do("pause")
    stand.start()  # колонку перезапустили: продолжить можно с того же
    assert stand.player.about()["title"] == "Запуск завтра, часть 1" and not stand.player.about()["playing"]
    _Stream.title = "Любэ - Конь"
    stand.do("start", RADIO)
    stand.heard(1)
    assert stand.player.about() == {"playing": True, "title": "Любэ - Конь", "show": "Радио «Наше Радио»"}


def test_last_sound_is_kept_when_asked_for(stand):
    stand.do("start", PODCAST)
    stand.heard(5)
    assert stand.player.tap is None
    stand.player.tap = tap = collections.deque(maxlen=3)
    stand.heard(10)
    assert len(tap) == 3 and {len(block) for block in tap} == {9600}  # звук, без места в потоке
    _Speaker.limit = 0
    stand.do("start", RADIO)
    assert not tap


def test_falls_silent_at_the_time_asked(stand):
    passed = [0.0]
    stand.player._clock = lambda: time.monotonic() + passed[0]
    stand.do("start", RADIO)
    stand.heard(5)
    assert stand.do("sleep", seconds=1800) == "Хорошо, замолчу через полчаса."
    stand.heard(5)
    _Speaker.limit += 10**6
    passed[0] = 1900.0
    assert stand.until(lambda: not stand.player.playing) and stand.until(lambda: not stand.mic.media)


def test_trouble_is_told_and_the_place_is_kept(stand):
    _Stream.breaks, _Stream.ends = 100, "format"
    stand.do("start", PODCAST)
    stand.heard(100)
    assert stand.until(lambda: stand.told) and stand.told[0].startswith("Этот звук я играть не умею")
    assert not stand.player.playing and stand.book()["places"]["https://feed/1#1"] == {"at": 50 * BYTES}


# ------------------------------------------------------------------ в машине: сеть есть только в посёлках


def _into_a_dead_zone(stand, blocks: int) -> None:
    """Включили подкаст, скачалось столько кусков, а дальше сети нет."""
    _Stream.stored, stand.quiet = blocks, False
    stand.do("start", PODCAST)
    stand.catalogue.down = stand.quiet = True


def test_what_was_loaded_ends_and_the_show_goes_on_by_itself(stand):
    """30.12, Шифу из машины: интернет есть в посёлках, а между ними километров по двадцать без связи."""
    _into_a_dead_zone(stand, 100)
    stand.heard(100)
    assert stand.until(lambda: stand.told) and stand.told[0] in station_player.PHRASES["ran_dry"]
    assert stand.player.playing and stand.player.waiting and stand.until(lambda: not stand.mic.media)
    assert stand.book()["places"]["https://feed/1#1"] == {"at": 50 * BYTES}
    _Stream.stored = 120  # связь мелькнула: полминуты звука не накопилось — молчим и ждём
    time.sleep(0.05)
    assert len(stand.told) == 1 and stand.player.waiting
    _Stream.stored = 100 + station_player.ENOUGH // BYTES + 1
    stand.heard(50)
    assert len(stand.told) == 2 and stand.told[1] in station_player.PHRASES["goes_on"] and not stand.player.waiting
    assert stand.player.tells_of_net()  # второй раз о том же колонка не скажет
    assert _Stream.opened == [("https://feed/1/1.mp3", 0)]  # поток тот же: ни повтора, ни пропуска
    assert stand.player._at == 150 * BYTES


def test_nothing_has_sounded_yet_and_there_is_no_net(stand):
    _into_a_dead_zone(stand, 3)
    assert stand.until(lambda: stand.told) and stand.told[0] in station_player.PHRASES["air_lost"]
    assert not _Speaker.all and stand.player.waiting
    _Stream.stored = 10**9
    stand.heard(5)  # и те три куска, что уже были, не пропали
    assert stand.player._at == 5 * BYTES


def test_hears_its_name_while_the_sound_comes_drop_by_drop(stand, monkeypatch):
    """30.12, «Игорёк завис»: сеть была, а звук по ней не поспевал, и микрофон стоял заглушённым две минуты."""
    monkeypatch.setattr(station_player, "HUNGRY_S", 0.05)
    _Stream.came = 100
    stand.do("start", PODCAST)
    stand.heard(100)
    assert stand.until(lambda: not stand.mic.media) and stand.player.playing
    assert stand.until(lambda: stand.told) and stand.told[0] in station_player.PHRASES["gathers"]
    _Stream.came = 100 + 99  # звук копится, начинать рано: снова смолкнет через десять секунд
    time.sleep(0.05)
    assert not stand.mic.media
    _Stream.came = 100 + 100
    stand.heard(100)
    assert stand.until(lambda: not stand.mic.media)  # не поспел и во второй раз — копить вдвое больше
    _Stream.came = 200 + 199
    time.sleep(0.05)
    assert not stand.mic.media and len(stand.told) == 1  # сказано один раз
    _Stream.came = 10**9
    stand.heard(30)
    assert stand.mic.media and stand.player._at == 230 * BYTES


def test_what_is_gathered_is_not_more_than_the_larder_holds(stand, monkeypatch):
    """Памяти нет — запас держит полминуты. Ждать больше — ждать вечно."""
    monkeypatch.setattr(station_player, "HUNGRY_S", 0.05)
    monkeypatch.setattr(station_player, "GATHER_S", 1000.0)
    _Stream.came = 100
    stand.do("start", PODCAST)
    stand.heard(100)
    assert stand.until(lambda: not stand.mic.media)
    _Stream.came = 100 + station_player.GATHER_MOST // BYTES + 1
    stand.heard(10)


@pytest.mark.parametrize("stubborn, killed", [(False, False), (True, True)])
def test_stuck_speaker_is_asked_first_and_killed_last(stubborn, killed):
    """От SIGKILL ломается общий микшер, и молчит всё, что звучит после: 30.12 так смолкли и радио, и ответы."""
    done: list = []

    def wait(timeout) -> int:
        if stubborn:
            raise station_player.subprocess.TimeoutExpired("aplay", timeout)
        return 0

    station_player._put_down(types.SimpleNamespace(terminate=lambda: done.append("просьба"), wait=wait,
                                                   kill=lambda: done.append("силой")))
    assert done == ["просьба", "силой"][:1 + killed]


def test_server_is_silent_though_there_is_a_net(stand):
    _into_a_dead_zone(stand, 100)
    stand.catalogue.down = False
    stand.heard(100)
    assert stand.until(lambda: stand.told) and stand.told[0] in station_player.PHRASES["server_mute"]
    assert stand.player.playing and stand.player.waiting
    _Stream.stored = 10**9
    stand.heard(5)
    assert stand.told[1] in station_player.PHRASES["goes_on"] and stand.player._at == 105 * BYTES


def _servers(monkeypatch, *silent: str) -> None:
    """Интернет есть, а эти серверы молчат: с них не пришло ни байта."""
    monkeypatch.setattr(_Stream, "dry", property(lambda stream: stream.url.startswith(silent)))


def test_server_that_never_spoke_gives_way_to_another_show(stand, monkeypatch):
    stand.catalogue.shows[OTHER.link] = [Item("Синтетик, часть 1", "https://other/1.mp3", "other1")]
    _servers(monkeypatch, "https://feed/")
    stand.do("start", PODCAST)
    stand.heard(5)
    assert stand.told == ["Сервер с этой записью молчит, ищу другую.",
                          "Включаю подкаст «Синтетик»: «Синтетик, часть 1»."]
    assert stand.player._feeds.mute("https://feed/1/1.mp3") and "done" not in str(stand.book()["places"])


def test_all_the_servers_are_silent(stand, monkeypatch):
    """Перебрать две передачи и замолчать до лучшей связи, а не говорить об этом каждую минуту."""
    stand.catalogue.shows[OTHER.link] = [Item("Синтетик, часть 1", "https://other/1.mp3", "other1")]
    _servers(monkeypatch, "https://")
    stand.do("start", PODCAST)
    assert stand.until(lambda: stand.player.waiting)
    time.sleep(0.05)
    assert stand.told[0] == stand.told[2] == "Сервер с этой записью молчит, ищу другую." and len(stand.told) == 4
    assert stand.told[-1] in station_player.PHRASES["server_mute"] and stand.player.waiting


@pytest.mark.parametrize("night, patience", [((24, 0), station_player.WAIT_S), ((0, 24), station_player.WAIT_NIGHT_S)])
def test_net_is_not_waited_for_forever(stand, monkeypatch, night, patience):
    """Интернет вернулся в три часа ночи: радио никого не будит."""
    monkeypatch.setattr(station_player, "NIGHT", night)
    passed = [0.0]
    stand.player._clock = lambda: time.monotonic() + passed[0]
    _into_a_dead_zone(stand, 100)
    stand.heard(100)
    assert stand.until(lambda: stand.player.waiting)
    passed[0] = patience - 5
    time.sleep(0.05)
    assert stand.player.waiting
    passed[0] = patience + 5
    assert stand.until(lambda: not stand.player.playing) and len(stand.told) == 1
    _Stream.stored = 10**9
    time.sleep(0.05)
    assert not stand.player.playing and stand.do("resume") == "Продолжаю."  # а попросят — с того же места
    stand.heard(1)
    assert _Stream.opened[-1] == ("https://feed/1/1.mp3", 100 * BYTES)


def test_stop_while_waiting_for_the_net(stand):
    _into_a_dead_zone(stand, 100)
    stand.heard(100)
    assert stand.until(lambda: stand.player.waiting)
    stand.do("stop")
    _Stream.stored = 10**9
    time.sleep(0.05)
    assert not stand.player.playing and len(stand.told) == 1


def test_radio_comes_back_with_the_net(stand):
    _Stream.breaks, _Stream.ends = 320, "offline"
    stand.do("start", RADIO)
    stand.catalogue.down = True
    stand.heard(320)
    assert stand.until(lambda: stand.told) and stand.told[0] in station_player.PHRASES["air_lost"]
    assert stand.player.waiting and len(_Stream.opened) == 1
    _Stream.breaks, stand.catalogue.down = 10**9, False
    stand.heard(5)
    assert stand.told[1] in station_player.PHRASES["goes_on"] and len(_Stream.opened) == 2


def test_next_episodes_are_loaded_when_this_one_is_here(stand, monkeypatch):
    monkeypatch.setattr(station_player, "PROVIDE_S", 0.01)
    stand.do("start", PODCAST)
    stand.heard(5)
    assert not stand.larder.provided and stand.larder.opened == [("https://feed/1/1.mp3", 0)]
    _Stream.whole = True
    stand.heard(5)
    assert stand.until(lambda: stand.larder.provided)
    assert stand.larder.provided[-1] == [("https://feed/1/2.mp3", 0), ("https://feed/1/3.mp3", 0)]


def test_next_episodes_are_loaded_on_pause_too(stand, monkeypatch):
    """Заправка, интернет есть: «включи подкаст», «пауза» — и за кофе. В дорогу копятся и следующие."""
    monkeypatch.setattr(station_player, "PROVIDE_S", 0.01)
    stand.do("start", PODCAST)
    stand.heard(5)
    stand.do("pause")
    assert not stand.larder.provided
    _Stream.whole = True
    assert stand.until(lambda: stand.larder.provided) and not stand.player.playing
    stand.do("resume")
    stand.heard(5)


def _load(number: int, share: float) -> types.SimpleNamespace:
    """Следующий выпуск, минута звука, скачан на столько."""
    return types.SimpleNamespace(url=f"https://feed/1/{number}.mp3", size=600 * BYTES, at=int(600 * BYTES * share),
                                 whole=share == 1)


@pytest.mark.parametrize("stored, whole, after, lost, said", [
    (650, False, (), False, "Накачал на минуту. Качаю дальше."),
    (110, False, (), True, "Накачал меньше чем на минуту. Интернета сейчас нет."),
    (10**9, True, (), False, "Накачал на две минуты: этот выпуск целиком."),
    (10**9, True, (1,), False, "Накачал на четыре минуты: этот выпуск целиком и следующий тоже."),
    (10**9, True, (1, 1, 0.5), False, "Накачал на семь минут: этот выпуск целиком и ещё 2 за ним.")])
def test_how_much_is_loaded_ahead(stand, stored, whole, after, lost, said):
    _Stream.stored, _Stream.whole, _Stream.length = stored, whole, 1230
    stand.catalogue.shows[SHOW.link] = _items(SHOW, seconds=123)
    stand.larder.after = [_load(number, share) for number, share in enumerate(after, 2)]
    stand.player.lost = lambda: lost
    stand.do("start", PODCAST)
    stand.heard(30)
    assert stand.do("stock") == said


def test_air_is_not_loaded_ahead(stand):
    assert stand.do("stock") == station_player.IDLE
    stand.do("start", RADIO)
    stand.heard(1)
    assert "оно идёт в эфире" in stand.do("stock")


def test_after_a_tale_nothing_is_loaded(stand, monkeypatch):
    """После сказки — тишина: могли и уснуть."""
    monkeypatch.setattr(station_player, "PROVIDE_S", 0.01)
    _Stream.whole = True
    stand.do("start", TALE)
    stand.heard(10)
    assert not stand.larder.provided


@pytest.mark.parametrize("lost", [False, True])
def test_next_episode_is_named_when_there_is_a_voice_for_it(stand, lost):
    """Без сети имя выпуска не озвучить: звучат слова, записанные заранее."""
    _Stream.length = 20
    stand.player.lost = lambda: lost
    stand.do("start", PODCAST)
    stand.heard(25)
    assert (stand.told[0] in station_player.PHRASES["next_part"]) is lost
    assert lost or stand.told[0] == "Дальше — «Запуск завтра, часть 2»."


def test_what_was_loaded_is_dropped_for_the_radio_and_after_a_long_pause(stand, monkeypatch):
    monkeypatch.setattr(station_player, "KEEP_S", 0.01)
    stand.do("start", PODCAST)
    stand.heard(5)
    stand.do("pause")
    assert stand.until(lambda: stand.larder.cleared == 1)
    stand.do("start", RADIO)
    stand.heard(1)
    assert stand.larder.cleared >= 2


def _gone(stand, *starts: str) -> None:
    """Этих записей на сервере больше нет."""
    stand.catalogue.gone, _Stream.ends = starts, "gone"
    _Stream.mute = tuple(item.url for items in stand.catalogue.shows.values() for item in items
                         if item.url.startswith(starts))


def test_removed_episode_gives_way_to_the_next(stand):
    _gone(stand, "https://feed/1/1", "https://feed/1/2")
    stand.do("start", PODCAST)
    stand.heard(5)
    assert stand.told == ["Этого выпуска на сервере уже нет, ищу другой.",
                          "Включаю подкаст «Запуск завтра»: «Запуск завтра, часть 3»."]
    assert stand.do("start", PODCAST, "запуск завтра").endswith("часть 3».")  # к удалённым больше не возвращаемся


def test_removed_podcast_gives_way_to_another_one(stand):
    """30.12, машина: «включи подкаст китайский» — записи удалены годы назад, а колонка сказала «интернет пропал»."""
    _gone(stand, "https://feed/1/")
    stand.do("start", PODCAST, "космос", topic=True)
    stand.heard(5)
    assert stand.told == ["Этого выпуска на сервере уже нет, ищу другой.",
                          "Включаю подкаст «Синтетик»: «Синтетик, часть 1»."]
    assert stand.do("start", PODCAST, "космос", topic=True) == "Включаю подкаст «Синтетик»: «Синтетик, часть 1»."


def test_another_podcast_is_chosen_by_meaning(stand, monkeypatch):
    """«Китайские» пропал, а рядом в каталоге — «Великий китайский диджитал»: просили-то уроки. Решает модель."""
    lessons = Show(PODCAST, "Читай Китай", "https://feed/9")
    stand.catalogue.shows[lessons.link] = _items(lessons)
    asked = []

    def podcasts(words, topic=False, judge=None, hint=None):
        asked.append((words, topic, judge, hint))
        return [SHOW, lessons, OTHER] if topic else [SHOW, OTHER]

    monkeypatch.setattr(stand.catalogue, "known_podcasts", lambda *given: [])
    monkeypatch.setattr(stand.catalogue, "podcasts", podcasts)
    stand.player._judge, stand.player._hint = judge, hint = object(), object()
    _gone(stand, "https://feed/1/")
    stand.do("start", PODCAST, "китайский")
    stand.heard(5)
    assert stand.told[1] == "Включаю подкаст «Читай Китай»: «Читай Китай, часть 1»."
    assert asked == [("китайский", False, judge, hint), ("китайский", True, judge, hint)]
    assert stand.do("other") == "Включаю подкаст «Синтетик»: «Синтетик, часть 1»."


def test_nothing_is_left_of_what_was_asked(stand):
    _gone(stand, "https://feed/")
    stand.do("start", PODCAST)
    assert stand.until(lambda: len(stand.told) == 2) and not stand.player.playing
    assert stand.told[-1] == "Другой не нашлось. Назови какую-нибудь, и я её поищу."
    assert stand.do("start", PODCAST, "космос", topic=True) == "Такого подкаста я не нашёл."


def test_net_was_lost_while_looking_for_another_episode(stand, monkeypatch):
    _gone(stand, "https://feed/1/1")
    monkeypatch.setattr(stand.player, "tell", lambda said: (stand.told.append(said),
                                                            setattr(stand.catalogue, "down", True)))
    stand.do("start", PODCAST)
    assert stand.until(lambda: len(stand.told) == 2) and stand.told[-1] in station_player.PHRASES["keeps_waiting"]
    assert not stand.player._empty  # о самой передаче это ничего не говорит
    monkeypatch.setattr(stand.player, "tell", stand.told.append)
    stand.catalogue.down = False
    stand.heard(5)
    assert stand.told[-1] == "Включаю подкаст «Запуск завтра»: «Запуск завтра, часть 2»."


@pytest.mark.parametrize("kind, lost, instead", [
    (TALE, "Этой сказки", "Включаю сказку «Папины сказки, часть 2»."),
    (BOOK, "Этой главы", "Включаю книгу «Щелкунчик»: «Щелкунчик, часть 2».")])
def test_removed_tale_and_chapter(stand, kind, lost, instead):
    _gone(stand, "https://feed/3/1", "nuts/1")
    stand.do("start", kind)
    stand.heard(5)
    assert stand.told[0].startswith(lost) and stand.told[1] == instead


def test_stop_while_looking_for_another_episode(stand, monkeypatch):
    _gone(stand, "https://feed/1/1")
    gate, plain = threading.Event(), stand.catalogue.fetch
    monkeypatch.setattr(stand.catalogue, "fetch", lambda url: gate.wait(5) and plain(url))
    stand.do("start", PODCAST)
    assert stand.until(lambda: stand.told)
    stand.do("stop")
    gate.set()
    time.sleep(0.05)
    assert len(stand.told) == 1 and not stand.player.playing


def test_station_that_is_not_in_the_kit(stand):
    finder = stand.finds(KOREA, PYONGYANG)
    assert stand.do("start", RADIO, "голос кореи") == "Включаю радио «Voice of Korea»."
    stand.heard(1)
    assert finder.asked == ["голос кореи"] and _Stream.opened == [("http://vok", 0)]
    assert stand.do("other") == "Включаю радио «Pyongyang FM Radio»." and finder.asked == ["голос кореи"]
    stand.do("start", RADIO, "джаз")
    stand.do("start", RADIO)
    assert finder.asked == ["голос кореи"]  # своё — без поиска


@pytest.mark.parametrize("by, another", [
    (station_radio.NEARBY, "другая оттуда же"), (station_radio.ALIKE, "похожая по музыке")])
def test_another_station_instead_of_the_named_one(stand, by, another):
    stand.finds(KOREA._replace(by=by), PYONGYANG)
    assert stand.do("start", RADIO, "свободная корея") == (
        f"Такой станции я не нашёл, но есть {another}. Включаю радио «Voice of Korea».")


def test_no_such_station(stand):
    stand.finds()
    assert stand.do("start", RADIO, "такого нет") == "Такого радио я не нашёл."


def test_what_the_station_plays_now(stand):
    stand.do("start", RADIO, "джаз")
    stand.heard(1)
    _Stream.title = "Louis Armstrong - Mack the Knife"
    assert stand.do("now") == "Радио «Джаз», в эфире — Louis Armstrong - Mack the Knife."


@pytest.mark.parametrize("ends", ["offline", "format"])
def test_silent_station_gives_way_to_the_next_one(stand, ends):
    _Stream.mute, _Stream.ends = (KOREA.link,), ends
    finder = stand.finds(KOREA, PYONGYANG)
    stand.do("start", RADIO, "голос кореи")
    stand.heard(5)
    assert stand.told == ["Эта станция молчит. Включаю радио «Pyongyang FM Radio»."]
    assert finder.forgotten == [KOREA.link] and [link for link, _ in _Stream.opened] == [KOREA.link, PYONGYANG.link]


def test_no_station_sounds(stand):
    _Stream.mute, _Stream.ends = (KOREA.link, PYONGYANG.link), "offline"
    stand.finds(KOREA, PYONGYANG)
    stand.do("start", RADIO, "голос кореи")
    assert stand.until(lambda: len(stand.told) == 2) and not stand.player.playing
    assert stand.told[-1] == "Эта станция молчит. Назови другую, и я её поищу."


def test_silent_station_of_the_kit_is_replaced_from_the_whole_world(stand):
    """30.12: «Лаунж» из комплекта молчал, другого лаунжа там нет, и человеку пришлось просить ещё раз."""
    _Stream.mute, _Stream.ends = (JAZZ.link,), "offline"
    finder = stand.finds(JAZZ, KOREA, PYONGYANG)
    stand.do("start", RADIO, "джаз")
    stand.heard(5)
    assert stand.told == ["Эта станция молчит, ищу другую.", "Включаю радио «Voice of Korea»."]
    assert finder.asked == ["джаз"] and [link for link, _ in _Stream.opened] == [JAZZ.link, KOREA.link]


def test_nothing_instead_of_the_silent_station(stand):
    _Stream.mute, _Stream.ends = (JAZZ.link,), "offline"
    finder = stand.finds()
    stand.do("start", RADIO, "джаз")
    assert stand.until(lambda: len(stand.told) == 2) and not stand.player.playing and finder.asked == ["джаз"]
    assert stand.told[-1] == "Другой не нашлось. Назови какую-нибудь, и я её поищу."


@pytest.mark.parametrize("meanwhile", ["stop", "start"])
def test_search_for_another_station_does_not_get_in_the_way(stand, monkeypatch, meanwhile):
    """Пока колонка искала замену, велели молчать или включили другое."""
    _Stream.mute, _Stream.ends = (JAZZ.link,), "offline"
    gate, searched = threading.Event(), threading.Event()

    def slowly(self, words):
        gate.wait(5)
        searched.set()
        return [KOREA]

    stand.finds()
    monkeypatch.setattr(_Finder, "__call__", slowly)
    stand.do("start", RADIO, "джаз")
    assert stand.until(lambda: stand.told)
    stand.do(meanwhile, *((PODCAST, "запуск завтра") if meanwhile == "start" else ()))
    gate.set()
    assert searched.wait(5)
    time.sleep(0.05)
    assert stand.told == ["Эта станция молчит, ищу другую."]
    assert KOREA.link not in [link for link, _ in _Stream.opened]
    assert stand.player.playing == (meanwhile == "start")


def test_another_station_of_the_same_kind(stand):
    """Джаз в комплекте один: «другая станция» — тоже джаз, а не первая из всех."""
    finder = stand.finds(JAZZ, KOREA, PYONGYANG)
    stand.do("start", RADIO, "джаз")
    assert stand.do("other") == "Включаю радио «Voice of Korea»."
    assert stand.do("other") == "Включаю радио «Pyongyang FM Radio»."
    assert stand.do("other") == "Включаю радио «Джаз»." and finder.asked == ["джаз"]


def test_another_station_when_there_is_none_of_the_kind(stand):
    stand.finds()
    stand.do("start", RADIO, "джаз")
    assert stand.do("other") == "Включаю «Наше Радио»."


def test_no_internet_is_not_the_fault_of_the_station(stand):
    _Stream.mute, _Stream.ends = (KOREA.link,), "offline"
    finder = stand.finds(KOREA, PYONGYANG)
    stand.do("start", RADIO, "голос кореи")
    stand.catalogue.down = True
    assert stand.until(lambda: stand.told) and not finder.forgotten
    assert len(stand.told) == 1 and stand.told[0] in station_player.PHRASES["air_lost"]


def test_station_that_went_silent_is_not_changed(stand):
    """Радио играло и смолкло: другую музыку никто не просил."""
    _Stream.breaks, _Stream.ends = 320, "offline"
    stand.finds(KOREA, PYONGYANG)
    stand.do("start", RADIO, "голос кореи")
    stand.heard(320)
    assert stand.until(lambda: stand.told) and stand.told == ["Радио замолчало."] and len(_Stream.opened) == 1


def test_station_cut_at_the_second_second_gives_way(stand):
    """27.12: провайдер обрывает зарубежный сервер на первых килобайтах — это не «радио играло и смолкло»."""
    _Stream.breaks, _Stream.ends = 20, "offline"
    finder = stand.finds(KOREA, PYONGYANG)
    stand.do("start", RADIO, "голос кореи")
    stand.heard(20)
    assert stand.until(lambda: stand.told) and finder.forgotten[0] == KOREA.link
    assert stand.told[0] == "Эта станция молчит. Включаю радио «Pyongyang FM Radio»."


def test_no_network_while_searching(stand):
    """30.12 из машины «включи подкаст про космос» просили трижды. Теперь просят раз, а дальше старается она."""
    stand.catalogue.down = True
    assert stand.do("start", PODCAST, "космос", topic=True) in station_player.PHRASES["keeps_waiting"]
    assert not stand.player.playing and stand.player.near() and not stand.told
    assert stand.do("now") == "Ещё ищу: связь плохая. Найду — включу."
    stand.catalogue.down = False
    stand.heard(5)
    assert stand.told == ["Включаю подкаст «Запуск завтра»: «Запуск завтра, часть 1»."]
    assert stand.player._promise.order is None and "Сейчас" not in stand.do("now")


@pytest.mark.parametrize("words", ["не надо", "хватит искать", "выключи", "всё, не ищи"])
def test_no_longer_wanted(stand, words):
    stand.catalogue.down = True
    stand.do("start", PODCAST, "космос", topic=True)
    order = stand.player.asked(words)
    assert order.do == "stop" and stand.player.do(order) == "Хорошо, больше не ищу."
    stand.catalogue.down = False
    time.sleep(0.05)
    assert not stand.player.playing and not stand.told and stand.player.asked("не надо") is None


def test_something_else_is_wanted(stand):
    stand.catalogue.down = True
    stand.do("start", PODCAST, "космос", topic=True)
    stand.catalogue.down = False
    assert stand.do("start", RADIO, "джаз") == "Включаю радио «Джаз»."
    time.sleep(0.05)
    assert stand.player.show == JAZZ and not stand.told


@pytest.mark.parametrize("words", ["попробуй ещё раз", "ну попробуй снова", "поищи ещё", "ещё раз попробуй", "ищи дальше"])
def test_once_more(stand, words):
    """30.12: «попробуй ещё раз» — а модель ответила, что в этой реплике просьбы не прозвучало."""
    assert stand.player.asked(words) is None
    stand.catalogue.down = True
    stand.do("start", PODCAST, "космос", topic=True)
    stand.player._promise.drop()
    stand.catalogue.down = False
    order = stand.player.asked(words)
    assert (order.do, order.kind, order.what, order.topic) == ("start", PODCAST, "космос", True)
    assert stand.player.do(order).startswith("Включаю подкаст") and stand.player.asked(words) is None


def test_next_episode_when_there_is_no_net(stand):
    """Продолжили вчерашнее, дослушали, а что дальше — неизвестно: сети нет. Появилась — следующий."""
    first, second = stand.catalogue.shows[SHOW.link][:2]
    stand.player._begin(SHOW, first, 0)
    stand.heard(10)
    stand.catalogue.down, _Stream.length = True, 20
    stand.heard(10)
    assert stand.until(lambda: stand.told) and stand.told[0] in station_player.PHRASES["keeps_waiting"]
    stand.catalogue.down, _Stream.length = False, 600
    stand.heard(5)
    assert stand.player.item == second and stand.told[1] == "«Запуск завтра, часть 2»."


def test_what_is_next_is_learnt_while_there_is_a_net(stand, monkeypatch):
    """«Включи подкаст» — недослушанный: ленты не открывали, а в дорогу нужны и следующие."""
    monkeypatch.setattr(station_player, "PROVIDE_S", 0.01)
    _Stream.whole = True
    stand.player._begin(SHOW, stand.catalogue.shows[SHOW.link][0], 0)
    stand.heard(50)
    assert stand.until(lambda: stand.player._items)
    while not stand.larder.provided:
        stand.heard(5)
    assert stand.larder.provided[-1] == [("https://feed/1/2.mp3", 0), ("https://feed/1/3.mp3", 0)]
    assert stand.catalogue.fetched == 1


def test_stations_whose_sound_does_not_get_here(stand, monkeypatch):
    finder = stand.finds()
    monkeypatch.setattr(_Finder, "__call__", lambda self, words: (_ for _ in ()).throw(station_radio.Unheard("нет")))
    assert finder and stand.do("start", RADIO, "японии").startswith("Станции я нашёл, но звук от них сюда не доходит.")


def test_silent_server_is_not_a_lost_internet(stand):
    """27.12: каталог радио молчал, колонка сказала «интернет не отвечает», и человек пошёл чинить Wi-Fi."""
    stand.catalogue.down, stand.player._online = True, lambda: True
    assert stand.do("start", PODCAST, "космос", topic=True) in station_player.PHRASES["keeps_trying"]


def test_nothing_found(stand):
    assert stand.do("start", PODCAST, "вязание", topic=True) == "Такого подкаста я не нашёл."


def test_radio_is_recognised_without_the_word(stand):
    assert stand.player.asked("включи джаз").what == "джаз" and stand.player.asked("включи огонь") is None
    assert stand.player.asked("дальше") is None
    stand.do("start", RADIO)
    assert stand.player.asked("дальше").do == "next"


def test_model_does_not_wait_for_a_long_search(stand, monkeypatch):
    monkeypatch.setattr(station_player, "PATIENCE_S", 0.02)
    gate = threading.Event()
    monkeypatch.setattr(stand.catalogue, "known_podcasts", lambda *args: gate.wait(5) and [SHOW])
    assert stand.player.answer(Order("start", PODCAST, "запуск завтра")) == "Ищу, сейчас включу."
    gate.set()
    assert stand.until(lambda: stand.told) and stand.told[0].startswith("Включаю подкаст")
    assert stand.player.answer(Order("pause")) == "Хорошо."


@pytest.mark.parametrize("meanwhile, playing", [("stop", None), ("start", FM), ("now", TALES)])
def test_what_was_found_too_late_does_not_interrupt(stand, monkeypatch, meanwhile, playing):
    """30.12 сказку искали десять секунд, за это время попросили радио — и она его перебила."""
    gate, tales = threading.Event(), stand.catalogue.tales
    monkeypatch.setattr(station_player, "PATIENCE_S", 0.02)
    monkeypatch.setattr(stand.catalogue, "tales", lambda *args: gate.wait(5) and tales(*args))
    assert stand.player.answer(Order("start", TALE, "мороз иванович")) == "Ищу, сейчас включу."
    stand.do(meanwhile, *([RADIO] if meanwhile == "start" else []))
    gate.set()
    stand.player._hand.submit(int).result(5)  # искать закончили
    assert stand.player.show == playing and stand.player.playing is bool(playing)
    assert stand.until(lambda: stand.told) if meanwhile == "now" else not stand.told


def test_the_newer_of_two_long_searches_wins(stand, monkeypatch):
    gate, tales = threading.Event(), stand.catalogue.tales
    monkeypatch.setattr(station_player, "PATIENCE_S", 0.02)
    monkeypatch.setattr(stand.catalogue, "tales", lambda *args: gate.wait(5) and tales(*args))
    stand.player.answer(Order("start", TALE, "мороз иванович"))
    stand.player.answer(Order("start", PODCAST, "запуск завтра"))
    gate.set()
    stand.player._hand.submit(int).result(5)
    assert stand.until(lambda: stand.told) and stand.player.show == SHOW
    assert len(stand.told) == 1 and stand.told[0].startswith("Включаю подкаст")


def test_another_tale_is_any_other_one(stand, monkeypatch):
    more = Show(TALE, "Кудрявые сказки", "https://feed/9")
    stand.catalogue.shows[more.link] = _items(more)
    shows = [(TALES, None), (more, None)]
    monkeypatch.setattr(stand.catalogue, "tales",
                        lambda folder, words: [(TALES, stand.catalogue.shows[TALES.link][1])] if words else shows)
    stand.do("start", TALE, "мороз иванович")
    assert stand.do("other") == "Включаю сказку «Кудрявые сказки, часть 1»."
    assert stand.do("other") == "Включаю сказку «Папины сказки, часть 2»."


def test_tool_of_the_model(stand):
    table = types.SimpleNamespace(tools=types.SimpleNamespace())
    station_player.install_tool(table, stand.player)
    play = getattr(table.tools, f"_t_{station_player.PLAY_TOOL}")
    done, outcome = play({"do": "start", "kind": "radio", "what": "джаз"})
    assert done and outcome == {"status": "done", "say": "Включаю радио «Джаз»."}
    assert "«Firestarter»" in play({"do": "start", "kind": "song", "what": "The Prodigy Firestarter"})[1]["say"]
    for nonsense in ({}, {"do": "dance"}, {"do": "start", "kind": "video"}, {"do": "back", "seconds": "много"}):
        assert play(nonsense)[0] is False


@pytest.mark.parametrize("kind, heard", [("song", "включи песню файерстартер"), ("radio", None)])
def test_song_is_looked_for_by_the_words_of_the_person_too(stand, kind, heard):
    """Имя песни модель, случается, поправляет: искать — и тем, что сказал человек."""
    table = types.SimpleNamespace(tools=types.SimpleNamespace())
    station_player.install_tool(table, stand.player, lambda: "включи песню файерстартер")
    getattr(table.tools, f"_t_{station_player.PLAY_TOOL}")({"do": "start", "kind": kind, "what": "джаз"})
    assert getattr(stand.catalogue, "said", None) == heard


def test_spoiled_book_is_a_new_book(stand):
    for text in ("[1, 2]", "{", '{"places": 5, "last": []}'):
        (stand.base / "player.json").write_text(text, encoding="utf-8")
        stand.start()
        assert stand.do("resume").startswith("Продолжать пока нечего")


@pytest.mark.parametrize("title, said", [
    ('Сказка "Мороз Иванович" (Владимир Одоевский) | Аудиокнига', "Мороз Иванович"),
    ("Золушка. Шарль Перро", "Золушка. Шарль Перро"), ("(без названия)", "(без названия)"),
    ("На чём держится безопасность в интернете? Разбираемся в криптографии",
     "На чём держится безопасность в интернете?"),
    ("Podlodka #508 – Карьерные кризисы в IT", "Podlodka номер 508 – Карьерные кризисы в IT"),
    ("«Виват История»: История шампанского.", "Виват История»: История шампанского")])
def test_title_as_it_is_said(title, said):
    assert station_player.spoken(title) == said


def test_player_is_only_where_its_program_is(tmp_path):
    assert station_player.open_player(tmp_path, print, []) is None
    (tmp_path / "assets/player").mkdir(parents=True)
    (tmp_path / station_player.PROGRAM).write_text("")
    assert station_player.open_player(tmp_path, print, []) is not None


@pytest.mark.parametrize("deed, whole, can", [
    ("включи радио джаз", "в девять включи радио джаз", True), ("включи джаз", "включи джаз в девять", True),
    ("выключи радио", "в десять выключи радио", True), ("включи свет", "включи свет в девять", False),
    ("выключи радио", "выключи радио через полчаса", False), ("дальше", "через час дальше", False)])
def test_it_knows_what_can_be_put_off(stand, deed, whole, can):
    """Таймер сна у проигрывателя свой, а «включи свет» — не станция."""
    assert stand.player.can(deed, whole) is can and not _Stream.opened


KNIT = Show(PODCAST, "Петля за петлёй", "https://feed/4", "", 44)


@pytest.fixture
def shelf(stand) -> _Stand:
    """На полке — одна передача: о вязании. В коротком списке комплекта такой нет."""
    folder = stand.base / "assets" / "player"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shelf.txt").write_text(
        f"{KNIT.title}|{KNIT.apple}|{KNIT.link}|как связать первый шарф|вязание,рукоделие|все|уроки|4\n", encoding="utf-8")
    stand.catalogue.shows[KNIT.link] = _items(KNIT)
    return stand


def test_podcast_from_the_shelf_is_not_searched_for(shelf, monkeypatch):
    """30.12, машина: каталог Apple не отвечал, и подкаст «не находился»."""
    monkeypatch.setattr(shelf.catalogue, "podcasts", lambda *_args, **_given: pytest.fail("Apple спрошен"))
    assert shelf.do("start", PODCAST, "вязание", topic=True) == (
        "Включаю подкаст «Петля за петлёй»: «Петля за петлёй, часть 1».")


def test_something_near_from_the_shelf_when_the_search_is_silent(shelf, monkeypatch):
    def silent(*_args, **_given):
        raise station_media.Offline("нет сети")

    monkeypatch.setattr(shelf.catalogue, "podcasts", silent)
    assert "Петля за петлёй" in shelf.do("start", PODCAST, "вязание")


def test_chosen_is_played_and_the_rest_are_for_another(shelf):
    choice = shelf.player.choice
    assert choice.do(choice.asked("найди подкаст про вязание")).startswith("Есть один вариант. «Петля за петлёй»")
    assert choice.asking() and not shelf.player.playing
    assert "«Петля за петлёй, часть 1»" in choice.do(choice.asked("давай"))
    shelf.heard(3)
    assert shelf.player.choose(SHOW, [KNIT]) == "Включаю подкаст «Запуск завтра»: «Запуск завтра, часть 1»."
    assert "Петля за петлёй" in shelf.do("other")


def test_model_asks_to_suggest(shelf):
    assert shelf.do("suggest", PODCAST, "вязание").endswith("Включить?") and shelf.player.choice.asking()
