"""Поиск станции, которой нет в комплекте: каталог, подсказка модели, интернет. Ответы серверов — настоящие,
укороченные."""
import io
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_media as media  # noqa: E402
import station_radio as radio  # noqa: E402
from station_media import Show  # noqa: E402

VOK = {"name": "Voice of Korea 조선의 소리 방송", "url": "http://kp", "url_resolved": "https://kp/live.m3u8"}
MP3 = b"\xff\xfb\x90\x00" * 100


class _Net:
    """Сеть: ``stations`` — каталог (имя, жанр, страна → ряды), ``pages`` — страницы и потоки по адресу."""

    def __init__(self) -> None:
        self.stations, self.pages, self.asked, self.down, self.slow = [], {}, [], (), ()
        self.owners = {}  # адрес потока → как он назвался сам
        self.most = 1000  # длиннее ответ не проходит
        self.over, self.waited = threading.Event(), False

    def rows(self, url: str, **query) -> list:
        self.asked.append(query)
        if any(url.startswith(f"https://{host}") for host in self.slow):
            self.waited = not self.over.wait(20)
        if any(url.startswith(f"https://{host}") for host in self.down) or query["limit"] > self.most:
            raise media.Offline(url)
        return [row for row in self.stations if all(
            str(query[key]).lower() in str(row.get(key, "")).lower()
            for key in ("name", "tag", "countrycode", "language") if key in query)]

    def fetch(self, url, start=0, **given):
        kind, body = self.pages.get(url, ("", None))
        if body is None:
            raise media.Offline(url)
        answer = io.BytesIO(body if isinstance(body, bytes) else body.encode())
        answer.headers = {"Content-Type": kind, "icy-name": self.owners.get(url)}
        return answer


@pytest.fixture
def net(monkeypatch) -> _Net:
    net = _Net()
    monkeypatch.setattr(media, "_json", net.rows)
    monkeypatch.setattr(media, "fetch", net.fetch)
    monkeypatch.setattr(radio, "HURRY_S", 0.05)
    yield net
    net.over.set()


def _row(name: str, link: str = "", **about) -> dict:
    return {"name": name, "url": link or f"http://{abs(hash(name))}", "url_resolved": "", **about}


def _titles(shows: list) -> list:
    return [show.title for show in shows]


# ------------------------------------------------------------------ каталог


def test_station_by_its_name(net):
    net.stations = [_row(" Эхо  online", "http://a", tag="news")]
    assert radio.catalogue(["эхо"]) == [Show("radio", "Эхо online", "http://a")]


def test_foreign_name_is_not_declined(net):
    """27.12: «Free Korea Radio» нашлась как «freefm.lk - Korea South Sinhala Radio»."""
    net.stations = [_row("freefm.lk - Korea South Sinhala Radio"), _row("Голос Кореи")]
    assert radio.catalogue(["Free Korea Radio"]) == [] and _titles(radio.catalogue(["голос корею"])) == ["Голос Кореи"]


def test_whole_name_goes_first_and_a_piece_of_a_word_is_not_a_name(net):
    """«Вера» нашлась бы и в «Радио Севера»: каталог ищет по куску слова."""
    net.stations = [_row("Радио Севера"), _row("Радио Вера Самара"), _row("Радио ВЕРА")]
    assert _titles(radio.catalogue(["вера"])) == ["Радио ВЕРА", "Радио Вера Самара"]


def test_words_of_the_name_in_another_order(net):
    net.stations = [_row("Business Fm (Moscow)")]
    assert _titles(radio.catalogue(["moscow business"])) == ["Business Fm (Moscow)"]


def test_same_stream_under_two_names_is_one_station(net):
    net.stations = [_row("Эхо", "http://a"), _row("Эхо Москвы", "http://a"), _row("Эхо 2", "http://b")]
    assert [show.link for show in radio.catalogue(["эхо", "эхо москвы"])] == ["http://a", "http://b"]


@pytest.mark.parametrize("down, slow, answers", [
    (("at1",), (), True), ((), ("at1",), True), (("at1", "fi1"), (), True), (("at1", "de1", "fi1"), (), False)])
def test_catalogue_that_is_silent_is_not_waited_for(net, down, slow, answers):
    net.stations, net.down, net.slow = [_row("Эхо")], down, slow
    if answers:
        assert _titles(radio.catalogue(["эхо"])) == ["Эхо"] and not net.waited
    else:
        with pytest.raises(media.Offline):
            radio.catalogue(["эхо"])


def test_long_answer_does_not_get_through(net):
    """27.12, новое место: ответ каталога обрывался на 14–33 КБ, и «радио Японии» кончалось словами про интернет."""
    net.stations, net.most = [_row("NHK World", countrycode="JP")], 10
    assert _titles(radio.by_subject(radio.Hint([], "JP"))) == ["NHK World"]


# ------------------------------------------------------------------ подсказка модели


@pytest.mark.parametrize("answer, hint", [
    ('{"names": ["Voice of Korea", " "], "country": "kp", "language": "Korean", "tag": ""}',
     radio.Hint(["Voice of Korea"], "KP", "korean", "")),
    ('Вот:\n```json\n{"names": [], "tag": "Death Metal"}\n```', radio.Hint([], "", "", "death metal")),
    ('{"names": "BBC", "country": "Korea"}', radio.Hint([])), ("не знаю", radio.Hint([])), ("[1]", radio.Hint([])),
    ('{"names": null', radio.Hint([]))])
def test_hint_is_read_and_nonsense_is_not_a_hint(answer, hint):
    assert radio.hinted(answer) == hint


def test_genre_in_the_name_goes_before_those_who_play_everything(net):
    net.stations = [_row("Everything FM", tag="reggae", tags=",".join(["reggae"] * 40)),
                    _row("Island Sound", tag="reggae", tags="reggae,ska"),
                    _row("La Grosse Radio Reggae", tag="reggae", tags="reggae")]
    found = radio.by_subject(radio.Hint([], tag="reggae"))
    assert _titles(found) == ["La Grosse Radio Reggae", "Island Sound", "Everything FM"]
    assert net.asked[-1]["tagExact"] == "true"


def test_language_of_a_people_of_russia_is_not_any_russian_station(net):
    net.stations = [_row("Русское Радио", countrycode="RU")]
    assert radio.by_subject(radio.Hint([], "RU", "buryat", "")) == []
    assert _titles(radio.by_subject(radio.Hint([], "RU", "", ""))) == ["Русское Радио"]


def test_genre_of_a_country_and_then_either(net):
    net.stations = [_row("Samba FM", tag="samba", countrycode="BR"),
                    _row("Samba Berlin", tag="samba", countrycode="DE")]
    assert _titles(radio.by_subject(radio.Hint([], "BR", "", "samba"))) == ["Samba FM"]
    assert _titles(radio.by_subject(radio.Hint([], "JP", "", "samba"))) == ["Samba FM", "Samba Berlin"]


# ------------------------------------------------------------------ поиск в интернете


def test_links_to_the_air_on_a_page():
    page = """<a href="https://x.ru/live.mp3">Слушать</a> <img src="https://x.ru/logo.png">
        {"stream":"https:\\/\\/ice.x.ru:8443\\/live"} https://x.ru/podcast/12.mp3 http://1.2.3.4:8000/stream.
        <script src="https://x.ru:8080/player.js"></script> `https://x.ru/pop128k` https://x.ru/a?x=1&amp;y=2.m3u8"""
    assert [link for link, *_ in radio.links_in(page)] == [
        "https://x.ru/live.mp3", "https://ice.x.ru:8443/live", "http://1.2.3.4:8000/stream", "https://x.ru/pop128k",
        "https://x.ru/a?x=1&y=2.m3u8"]


@pytest.mark.parametrize("kind, body, known", [
    ("audio/mpeg", b"\0" * 10, True), ("application/octet-stream", MP3, True), ("", b"ID3\x04", True),
    ("application/ogg", b"OggS", True), ("application/vnd.apple.mpegurl", "#EXTM3U\n#EXT-X-VERSION:3\n", True),
    ("audio/x-scpls", "[playlist]\nFile1=http://x.ru:80/1\n", True), ("text/html", "<html>", False), ("", b"", False),
    ("text/html", None, False)])
def test_only_what_gives_sound_is_a_stream(net, kind, body, known):
    net.pages["http://x.ru/live"] = (kind, body)
    assert radio.sounds("http://x.ru/live") is known


@pytest.mark.parametrize("owner, ours", [
    (None, True), ("Radio Paradise: Mellow Mix (flac)", False), ("BBC Radio 1", True), ("Радио №1", True),
    ("AutoDJ", True), ("128 kbps", True), ("Radio", True)])
def test_stream_says_whose_it_is(net, owner, ours):
    """31.12: «включи радио номер один» — «включаю Radio №1», а играло «Radio Paradise»."""
    net.pages["http://x.ru/live"], net.owners["http://x.ru/live"] = ("audio/mpeg", MP3), owner
    assert radio.sounds("http://x.ru/live", ["Radio №1", "Радио №1"]) is ours


def _found_on(net, names: list, **pages) -> list:
    """Ссылки, которые нашлись на страницах ``https://имя.ru``. Звук идёт по адресам из ``net.pages``."""
    net.pages.update({f"https://{name}.ru": ("text/html", page) for name, page in pages.items()})
    return [show.link for show in radio.on_the_web(names, lambda query: [
        {"url": f"https://{name}.ru#1", "title": name} for name in (*pages, "down")])]


def test_link_next_to_the_name_in_a_list_of_strangers(net):
    """27.12: «Free Korea» нашлась в списке всех корейских станций — слова имени стояли там порознь."""
    net.pages = {f"https://any.ru:8000/{number}": ("audio/mpeg", MP3) for number in range(9)}
    strangers = [f"Радио номер {number} https://any.ru:8000/{number}" for number in range(8)]
    page = f"Free radio. {' Korea '.join(strangers)} {'-' * 300} Free Korea: https://any.ru:8000/8"
    assert _found_on(net, ["Free Korea"], list=page) == ["https://any.ru:8000/8"]
    assert _found_on(net, ["Free Korea"], list=page.replace("Free Korea:", "Korea:")) == []


def test_a_number_is_not_a_name(net):
    """От «Radio №1» без «радио» остаётся единица, а она — рядом с каждой ссылкой."""
    net.pages = {link: ("audio/mpeg", MP3) for link in ("http://a.ru/live", "http://b.ru/live")}
    page = f"1. Mellow mix http://a.ru/live {'-' * 300} Радио №1 — слушать http://b.ru/live"
    assert _found_on(net, ["Radio №1", "Радио №1"], list=page) == ["http://b.ru/live"]


def test_lossless_stream_goes_last(net):
    """Полтора мегабита в секунду: в дороге такой поток не звучит."""
    net.pages = {link: ("audio/mpeg", MP3) for link in ("http://a.ru/live-flac", "http://a.ru/live-aac")}
    assert _found_on(net, ["Буряад FM"], one="Буряад FM http://a.ru/live-flac http://a.ru/live-aac",
                     two="Буряад FM http://a.ru/live-flac") == ["http://a.ru/live-aac", "http://a.ru/live-flac"]


def test_link_that_several_pages_give_goes_first(net):
    net.pages = {link: ("audio/mpeg", MP3) for link in ("http://a.ru/live", "http://b.ru/live", "http://c.ru/x")}
    assert _found_on(net, ["Буряад FM"], one="Буряад FM http://c.ru/x http://b.ru/live",
                     two="«Буряад FM» http://a.ru/live", three="Слушать Буряад ФМ http://a.ru/live") == [
        "http://a.ru/live", "http://b.ru/live", "http://c.ru/x"]


def test_page_of_the_station_itself_may_not_name_it(net):
    """Имя — в адресе и заголовке, а рядом со ссылкой — «слушать»; чужая страница с тремя ссылками так не годится."""
    net.pages = {"https://x.net/stream": ("audio/aac", b"\xff\xf1"), "https://x.net/dead": ("text/html", "<html>")}
    page = "생방송 듣기 https://x.net/stream https://x.net/about"
    names = ["Свободная Азия", "Radio Free Asia"]
    assert _found_on(net, names, **{"radio-free-asia": page}) == ["https://x.net/stream"]
    assert _found_on(net, names, other=page) == []


# ------------------------------------------------------------------ всё вместе


class _Stream:
    """Поток без сети: ``air`` — адрес → сколько кусков из него придёт и через сколько секунд; других не слышно."""

    def __init__(self, link: str, air: dict, closed: list) -> None:
        self.link, self.closed = link, closed
        self.left, self.wait = air.get(link, (0, 0.0))

    def read(self):
        time.sleep(self.wait or 0.001)
        self.wait, self.left = 0.0, self.left - 1
        return b"sound" if self.left >= 0 else None

    def close(self) -> None:
        self.closed.append(self.link)


@pytest.fixture
def finder(net, tmp_path):
    """Делает искателя: ``think`` — ответ модели или ошибка, ``rows`` — что находит поиск, ``air`` — откуда доходит
    звук. ``log`` — что записал."""
    def make(think=None, rows=None, air=None):
        def answer(question):
            make.thought.append(question)
            if isinstance(think, Exception):
                raise think
            return json.dumps(think)

        def search(query):
            if isinstance(rows, Exception):
                raise rows
            return rows
        listen = None if air is None else lambda link: _Stream(link, air, make.closed)
        return radio.Finder(tmp_path / "radio_found.json", make.log.append, think and answer, rows and search, listen)

    make.log, make.thought, make.closed = [], [], []
    return make


def test_known_name_needs_no_model(net, finder):
    net.stations = [_row("Deutsche Welle")]
    find = finder(think={"names": []})
    assert _titles(find("deutsche welle")) == ["Deutsche Welle"] and not finder.thought


def test_model_tells_how_the_station_is_called(net, finder):
    """27.12: «голос кореи» в каталоге записан только по-английски и по-корейски."""
    net.stations = [VOK]
    find = finder(think={"names": ["Voice of Korea"], "country": "KP"})
    assert find("голос кореи") == [Show("radio", VOK["name"], "https://kp/live.m3u8")]
    assert finder.thought == ["Просьба: радио голос кореи"]


def test_country_or_music_instead_of_a_name(net, finder):
    net.stations = [_row("NHK World", countrycode="JP")]
    assert _titles(finder(think={"names": [], "country": "JP"})("японии")) == ["NHK World"]


def test_foreign_station_that_is_nowhere_gives_way_to_its_neighbour(net, finder):
    """27.12: вместо «Эха Москвы» нашлось «Русское Радио» — свою станцию чужой не подменяем."""
    net.stations = [_row("KBS World", countrycode="KR"), _row("Русское Радио", countrycode="RU")]
    assert finder(think={"names": ["Эхо Москвы"], "country": "RU"}, rows=[])("эхо москвы") == []
    find = finder(think={"names": ["Radio Free Korea"], "country": "KR"}, rows=[])
    for _ in range(2):  # и во второй раз, уже по памяти, она всё та же «другая»
        assert [(show.title, show.by) for show in find("корея свободная")] == [("KBS World", radio.NEARBY)]
    assert len(finder.thought) == 2


def test_station_that_is_nowhere_gives_way_to_one_with_the_same_music(net, finder):
    """31.12: «радио номер один техно» — станции такой нет, а техно есть."""
    net.stations = [_row("Record Techno", tag="techno", countrycode="RU", language="russian"),
                    _row("Русское Радио", countrycode="RU")]
    find = finder(think={"names": ["Radio №1"], "country": "RU", "language": "russian", "tag": "techno"}, rows=[])
    assert [(show.title, show.by) for show in find("номер 1 техно")] == [("Record Techno", radio.ALIKE)]


def test_found_once_is_remembered_and_forgotten_when_silent(net, finder):
    net.stations = [VOK]
    finder(think={"names": ["Voice of Korea"]})("голос кореи")
    net.stations = []
    find = finder(think={"names": []})
    assert _titles(find("Голос Кореи!")) == [VOK["name"]] and len(finder.thought) == 1
    find.forget("https://other")
    assert find("голос кореи")
    find.forget("https://kp/live.m3u8")
    assert find("голос кореи") == [] and len(finder.thought) == 2


def test_not_in_the_catalogue_is_looked_for_on_the_web(net, finder):
    net.pages = {"https://own.ru": ("text/html", "<h1>Own Radio</h1> https://own.ru/stream.mp3"),
                 "https://own.ru/stream.mp3": ("audio/mpeg", MP3)}
    find = finder(think={"names": ["Own Radio"]}, rows=[{"url": "https://own.ru"}])
    assert find("своё") == [Show("radio", "Own Radio", "https://own.ru/stream.mp3")]


def test_without_the_catalogue_the_web_is_still_there(net, finder):
    net.down = ("at1", "de1", "fi1")
    net.pages = {"https://own.ru": ("text/html", "Own Radio https://own.ru/stream.mp3"),
                 "https://own.ru/stream.mp3": ("audio/mpeg", MP3)}
    assert _titles(finder(think={"names": ["Own Radio"]}, rows=[{"url": "https://own.ru"}])("своё")) == ["Own Radio"]
    with pytest.raises(media.Offline):  # «не нашёл» — неправда: до каталога не дозвались
        finder(think={"names": [], "country": "JP"}, rows=[])("японии")


@pytest.mark.parametrize("think, rows", [
    (None, None), (TimeoutError("модель"), None), ({"names": []}, RuntimeError("поиск")), ({"names": ["X"]}, [])])
def test_nothing_is_found_without_a_fuss(net, finder, think, rows):
    assert finder(think=think, rows=rows)("такого нет") == []
    assert not (think and rows) or "поиск" in " ".join(finder.log)


def test_memory_is_not_endless_and_a_spoiled_one_is_new(net, finder, tmp_path, monkeypatch):
    monkeypatch.setattr(radio, "REMEMBERED", 3)
    path = tmp_path / "radio_found.json"
    path.write_text("[1, 2", encoding="utf-8")
    net.stations = [VOK]
    find = finder(think={"names": ["Voice of Korea"]})
    for number in range(5):
        find(f"голос {number}")
    assert list(json.loads(path.read_text(encoding="utf-8"))) == ["голос 2", "голос 3", "голос 4"]


WHOLE = 99


@pytest.fixture
def soon(monkeypatch):
    monkeypatch.setattr(radio, "LISTEN_S", 0.4)
    monkeypatch.setattr(radio, "GRACE_S", 0.2)


def _japan(net, count: int) -> list:
    net.stations = [_row(f"Станция {number}", f"http://{number}", countrycode="JP") for number in range(count)]
    return [row["url"] for row in net.stations]


def test_station_whose_sound_gets_here_goes_first(net, finder, soon):
    """27.12, новое место: из восьми станций Японии звук доходил от одной, остальные обрывались на двух секундах."""
    links = _japan(net, 4)
    find = finder(think={"names": [], "country": "JP"}, air={links[1]: (12, 0.0), links[2]: (WHOLE, 0.05)})
    assert [show.link for show in find("японии")][0] == links[2]
    assert [show.link for show in find("японии")][0] == links[2] and len(finder.thought) == 1  # и запомнена она


@pytest.mark.parametrize("wait, best", [(0.1, 0), (0.35, 1)])
def test_better_station_is_waited_for_but_not_long(net, finder, soon, wait, best):
    links = _japan(net, 2)
    find = finder(think={"names": [], "country": "JP"}, air={links[0]: (WHOLE, wait), links[1]: (WHOLE, 0.0)})
    assert [show.link for show in find("японии")] == [links[best], links[1 - best]]


def test_none_of_the_first_eight_sounds(net, finder, soon):
    links = _japan(net, 10)
    find = finder(think={"names": [], "country": "JP"}, air={links[9]: (WHOLE, 0.0)})
    assert [show.link for show in find("японии")][0] == links[9]
    assert set(finder.closed) >= set(links[:8])


def test_named_station_that_is_not_heard_gives_way_to_its_neighbour(net, finder, soon):
    net.stations = [_row("NHK World", "http://nhk", countrycode="JP"), _row("City Pop", "http://pop", countrycode="JP")]
    find = finder(think={"names": ["NHK World"], "country": "JP"}, rows=[], air={"http://pop": (WHOLE, 0.0)})
    first = find("нхк")[0]
    assert (first.link, first.by) == ("http://pop", radio.NEARBY)


def test_nothing_is_heard_from_anywhere(net, finder, soon):
    _japan(net, 3)
    with pytest.raises(radio.Unheard):
        finder(think={"names": [], "country": "JP"}, rows=[], air={})("японии")


def test_long_search_is_not_waited_for_but_not_wasted(net, finder, monkeypatch):
    """27.12, сеть еле шла: искала полторы минуты, и всё это время тишина."""
    monkeypatch.setattr(radio, "SEARCH_S", 0.2)
    gate = threading.Event()
    find = finder(think={"names": ["Own Radio"]}, rows=[{"url": "https://own.ru"}])
    search, find._search = find._search, lambda query: gate.wait(20) and search(query)
    net.pages = {"https://own.ru": ("text/html", "Own Radio https://own.ru/stream.mp3"),
                 "https://own.ru/stream.mp3": ("audio/mpeg", MP3)}
    with pytest.raises(media.Offline):
        find("своё")
    gate.set()
    find._crew.shutdown(wait=True)
    assert find("своё") == [Show("radio", "Own Radio", "https://own.ru/stream.mp3")]


def test_name_in_latin_letters():
    assert radio.latin("Наше радио") == "nashe radio" and radio.latin("Rock Щука 5") == "rock shchuka 5"
