"""Каталоги: что выбирает колонка из найденного и как читает ленты. Ответы серверов — настоящие, укороченные."""
import email.message
import gzip
import io
import json
import re
import socket
import sys
import threading
import types
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_media as media  # noqa: E402

FOLDER = Path(__file__).resolve().parents[1] / "assets" / "player"
TODAY = datetime(2026, 12, 26, tzinfo=timezone.utc)
FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" version="2.0"><channel>
<title>Передача</title>{kind}
<item><title>Анонс</title><itunes:episodeType>trailer</itunes:episodeType>
  <enclosure url="https://x.ru/0.mp3" type="audio/mpeg"/></item>
<item><title> Второй
  выпуск </title><guid>b</guid><pubDate>Wed, 02 Dec 2026 13:00:05 +0300</pubDate>
  <itunes:duration>43:45</itunes:duration>
  <enclosure url="https://x.ru/2.mp3?a=1&amp;b=2" type="audio/mpeg" length="42022683"/></item>
<item><title>Видео</title><guid>v</guid><enclosure url="https://x.ru/v.mp4" type="video/mp4"/></item>
<item><title>Первый выпуск</title><guid>a</guid><pubDate>Thu, 19 Nov 2026 13:00:00 +0300</pubDate>
  <enclosure url="https://x.ru/1.mp3" type=""/></item>
</channel></rss>"""


def _answer(body, status: int = 200) -> io.BytesIO:
    answer = io.BytesIO(body if isinstance(body, bytes) else body.encode("utf-8"))
    answer.status, answer.headers = status, {}
    return answer


@pytest.fixture
def served(monkeypatch) -> dict:
    """Начало адреса → тело ответа; чего нет — сеть не ответила. ``asked`` — какие адреса спрашивали."""
    pages: dict = {"asked": []}

    def fetch(url, *args, **given):
        pages["asked"].append(url)
        body = next((body for start, body in pages.items() if start != "asked" and url.startswith(start)), None)
        if body is None:
            raise media.Offline(url)
        return _answer(body)

    monkeypatch.setattr(media, "fetch", fetch)
    return pages


def _found(*rows) -> str:
    return json.dumps({"results": [
        {"collectionName": name, "feedUrl": f"https://feed/{number}", "trackCount": count, "artistName": "Автор",
         "releaseDate": f"{day}T10:00:00Z", "primaryGenreName": genre}
        for number, (name, count, day, genre) in enumerate(rows)]}, ensure_ascii=False)


ABOUT_AI = _found(("Искусственный интеллект: вред или польза?", 1, "2026-12-08", "Технологии"),
                  ("Искусственный интеллект", 6, "2021-04-04", "Бионауки"),
                  ("СИНТЕТИК", 1510, "2026-12-25", "Бионауки"))


def test_subject_takes_a_show_that_still_comes_out(served):
    served[media.SEARCH] = ABOUT_AI
    assert [show.title for show in media.podcasts("искусственный интеллект", topic=True, today=TODAY)][0] == "СИНТЕТИК"


def _squeezed(text: str, most: int = 10 ** 6) -> io.BytesIO:
    """Сжатый ответ; ``most`` — сколько байт дойдёт."""
    answer = _answer(gzip.compress(text.encode("utf-8"))[:most])
    answer.headers = {"Content-Encoding": "gzip"}
    return answer


@pytest.mark.parametrize("answers, titles", [
    ([_squeezed(ABOUT_AI)], 3), ([_squeezed(ABOUT_AI, 90), _squeezed(ABOUT_AI)], 3), ([_answer(ABOUT_AI)], 3),
    ([_squeezed(ABOUT_AI, 90), _squeezed(ABOUT_AI, 90)], None)])
def test_a_long_answer_is_asked_for_squeezed_and_once_more(monkeypatch, answers, titles):
    """28.12: список подкастов в 50 КБ до колонки не доходил два раза из шести, а сжатый — это 6 КБ."""
    asked, left = [], iter(answers)
    monkeypatch.setattr(media, "fetch", lambda url, **given: asked.append(given["headers"]) or next(left))
    if titles is None:
        with pytest.raises(media.Offline):
            media.podcasts("ии")
    else:
        assert len(media.podcasts("ии")) == titles
    assert asked == [{"Accept-Encoding": "gzip"}] * len(answers)


def test_a_squeezed_feed_is_read_too(monkeypatch):
    monkeypatch.setattr(media, "fetch", lambda url, **given: _squeezed(FEED.format(kind="")))
    assert [item.key for item in media.items(media.Show("podcast", "Передача", "https://feed"))] == ["b", "a"]
    monkeypatch.setattr(media, "fetch", lambda url, **given: _squeezed(FEED.format(kind=""), 90))
    with pytest.raises(media.Offline):
        list(media.items(media.Show("podcast", "Передача", "https://feed")))


STITCH = "ePATTERN - Блог о вышивке крестом и рукоделии."
HANDICRAFT = _found((STITCH, 14, "2021-02-01", "Хобби"), ("True Crime на диване", 145, "2026-12-23", "Тру-крайм"),
                    ("Женская Эволюция", 137, "2026-09-07", "Предпринимательство"))


@pytest.mark.parametrize("answer, titles", [
    ('{"fits": [2]}', [STITCH]), ('{"fits": []}', []),
    ('```json\n{"fits": [2, "1", 2, 9, 0]}\n```', [STITCH, "True Crime на диване"]),
    *((broken, ["True Crime на диване", STITCH, "Женская Эволюция"])
      for broken in ("не знаю", "{}", '{"fits": "третья"}', None))])
def test_what_is_on_the_subject_is_told_by_the_model(served, answer, titles):
    """28.12 на «рукоделие» колонка включила тру-крайм: он ещё выходит, а блог о вышивке — нет."""
    served[media.SEARCH], asked = HANDICRAFT, []
    found = media.podcasts("рукоделие", topic=True, today=TODAY, judge=lambda text: asked.append(text) or answer)
    assert [show.title for show in found] == titles
    assert asked[0].splitlines()[::2] == [
        "Тема: рукоделие", "1. «True Crime на диване», Автор; Тру-крайм; выпусков 145, последний 2026-12",
        "3. «Женская Эволюция», Автор; Предпринимательство; выпусков 137, последний 2026-09"]


def test_the_model_is_not_asked_about_a_name(served):
    served[media.SEARCH] = HANDICRAFT
    assert media.podcasts("женская эволюция", judge=lambda _text: 1 / 0)[0].title == "Женская Эволюция"


def _typed(term: str) -> str:
    """Начало адреса поиска по этим словам."""
    return f"{media.SEARCH}?{urllib.parse.urlencode({'term': term})}&"


DIALOGUES, CHINA = "Диалоги на китайском языке", "ВЕЛИКИЙ КИТАЙСКИЙ ДИДЖИТАЛ"
LESSONS = _found((CHINA, 21, "2026-12-09", "Маркетинг"), (DIALOGUES, 80, "2025-06-23", "Изучаем языки"))
NOT_THAT = json.dumps({"results": [
    {"collectionName": "Бок о бок с Китаем", "feedUrl": "https://feed/9", "trackCount": 40,
     "releaseDate": "2026-12-20T10:00:00Z", "primaryGenreName": "Политика", "artistName": "Автор"}]}, ensure_ascii=False)


def test_request_in_plain_words_is_searched_the_way_shows_are_called(served):
    """30.12 Шифу никак не мог включить уроки китайского: каталогу нужны слова из названия, а не «с … изучения»."""
    served[_typed("с китайским языком изучения")], served[_typed("китайский язык")] = NOT_THAT, LESSONS
    heard, shown = [], []

    def judge(question: str) -> str:
        shown.extend(question.splitlines())
        return '{"fits": [%s]}' % next(line for line in shown if DIALOGUES in line).split(".")[0]

    def hint(words: str) -> str:
        heard.append(words)
        return '{"terms": ["китайский язык", "сеть оборвалась"]}'  # второй поиск не ответит: хватит и первого

    found = media.podcasts("с китайским языком изучения", today=TODAY, judge=judge, hint=hint)
    assert [show.title for show in found] == [DIALOGUES] and heard == ["с китайским языком изучения"]
    assert shown[0] == "Просьба: с китайским языком изучения" and len(shown) == 5  # и то, что нашлось сразу


@pytest.mark.parametrize("answer", ["", "не знаю", '{"terms": 5}', '{"terms": []}', None])
def test_without_a_hint_there_is_what_was_found(served, answer):
    served[_typed("для изучения китайского")] = NOT_THAT
    found = media.podcasts("для изучения китайского", today=TODAY, hint=lambda _words: answer)
    assert [show.title for show in found] == ["Бок о бок с Китаем"]


@pytest.mark.parametrize("rows, words, asked", [
    ([("Китайские", 18, "2014-12-08", "Образование")] * 4, "китайский", True),  # похоже на имя, но давно молчит
    ([("Китайские", 18, "2026-12-08", "Образование")], "китайский", False),
    ([("Читай Китай: китайский на слух", 8, "2026-12-23", "Изучаем языки")], "читай китай", False),
    ([("Закат империи", 60, "2022-01-10", "История")], "закат империи", False)])  # кончился, но назвали его
def test_when_the_name_is_enough(served, rows, words, asked):
    served[media.SEARCH], calls = _found(*rows), []
    media.podcasts(words, today=TODAY, judge=lambda text: calls.append(text) or '{"fits": [1]}',
                   hint=lambda text: 1 / 0)
    assert bool(calls) is asked


def test_named_show_is_taken_even_if_it_is_over(served):
    served[media.SEARCH] = ABOUT_AI
    assert media.podcasts("искусственный интеллект", today=TODAY)[0].title == "Искусственный интеллект"


def test_subject_is_searched_the_way_shows_call_it(served):
    """На «искусственный интеллект» у Apple три ответа, на «ИИ» — двадцать три (26.12)."""
    served[media.SEARCH] = ABOUT_AI
    media.podcasts("искусственный интеллект", topic=True)
    assert "term=%D0%98%D0%98&" in served["asked"][0]


@pytest.mark.parametrize("words, topic, titles", [
    ("запуск завтра", False, ["Запуск завтра"]), ("технологиях", True, ["Запуск завтра", "Технологии и жизнь"]),
    ("ии", True, ["ИИ — не новости", "Радио РБК. ИИ в деле"]), ("историю", True, ["Виват история"]),
    ("искусственный интеллект", True, ["ИИ — не новости", "Радио РБК. ИИ в деле"]),
    ("космосе", True, ["Космос", "Просто космос"]),
    ("вязание", True, []), ("технологии", False, [])])
def test_known_shows(words, topic, titles):
    assert [show.title for show in media.known_podcasts(FOLDER, words, topic)][:2] == titles


def test_any_show_is_not_a_tale():
    known = media.known_podcasts(FOLDER, "")
    assert known[0].title == "Запуск завтра" and not any("казк" in show.title for show in known)


@pytest.mark.parametrize("words, title", [
    ("джаз", "Радио Джаз"), ("наше", "Наше Радио"), ("европу плюс", "Европа Плюс"), ("спокойную", "Релакс ФМ"),
    ("для сна", "Релакс ФМ"), ("классическую", "Орфей"), ("новогоднюю", "Русская зима"), ("", "Европа Плюс"),
    ("русский рок", "Наше Радио"), ("rock fm", "Рок ФМ"), ("для работы", "Лоу-фай"),
    # так просит модель: 30.12 на «новогодние песни» включилось американское разговорное радио
    ("новогодние песни", "Русская зима"), ("новогоднее настроение", "Русская зима"), ("музыка", "Европа Плюс"),
    ("новогодние песни для детей", "Русская зима"), ("рождественские песни", "Рекорд Кристмас"),
    ("зарубежные новогодние хиты", "Рекорд Кристмас"), ("электронная музыка", "Радио Рекорд"),
    ("советские песни", "Советские песни"), ("музыка из фильмов", "Музыка кино"), ("хиты", "Хит ФМ"),
    ("хит фм", "Хит ФМ"), ("песни для детей", "Детское радио"), ("приятная электронная музыка", "Радио Рекорд"),
    ("хорошая музыка для гостей", "Европа Плюс"), ("старые советские", "Советские песни"),
    ("старую музыку", "Ретро ФМ"), ("старое", "Старое радио"), ("весёлую музыку", "Русское Радио"),
    ("песни из мультфильмов", "Детское радио"), ("музыку поспокойнее", "Релакс ФМ")])
def test_station_by_name_or_genre(words, title):
    found = media.radios(FOLDER, words)
    assert found[0].title == title and len(found) == len(set(found))


@pytest.mark.parametrize("words, known", [
    ("Японии", "япон"), ("японская музыка", "япон"), ("на испанском", "испан"), ("аргентинское танго", "танго"),
    ("Индии", "инди[йя]"), ("индийское", "индийская"), ("инди", "инди(?![йя])"), ("португальское фаду", "")])
def test_station_of_a_far_country_is_in_the_kit(words, known):
    """30.12 в машине «радио Индии» искали тридцать пять секунд: семь станций подряд молчали. А «инди» — не Индия."""
    rows = {link: said for _, link, said, _ in media._rows(FOLDER / "world.txt")}
    found = media.radios(FOLDER, words)
    assert all(re.search(known, rows[show.link]) for show in found) and bool(found) == bool(known)


def test_stations_to_choose_from_come_with_a_word_about_them():
    assert all(about for _, about in media.stations(FOLDER, "джаз") + media.stations(FOLDER, "франции"))
    assert {"Вести ФМ", "Звезда"}.isdisjoint(show.title for show, _ in media.stations(FOLDER, ""))
    assert "Вести ФМ" in [show.title for show, _ in media.stations(FOLDER, "новости")]


@pytest.mark.parametrize("words", ["эхо", "марсианская музыка", "песни о любви", "новое", "хорошее"])
def test_station_that_is_not_in_the_kit_is_somebody_elses_work(words):
    assert media.radios(FOLDER, words) == []


@pytest.mark.parametrize("words, title", [
    ("новогодние песни для детей", "Русская зима"), ("детские песни", "Детское радио"), ("музыка", "Европа Плюс"),
    ("песни цоя", ""), ("песню про ёлочку", ""), ("в лесу родилась ёлочка", ""), ("новогодняя", "")])
def test_songs_are_a_station_and_a_song_is_a_song(words, title):
    """30.12 на «новогодние песни для детей» играли полминуты одной песни из магазина."""
    assert [show.title for show in media.of_songs(FOLDER, words)][:1] == [title] * bool(title)


@pytest.mark.parametrize("words, known", [
    ("джаз", True), ("европу плюс", True), ("релакс фм", True), ("новости", True), ("спокойную классическую", False),
    ("новогоднее", True), ("хип-хоп", True), ("песню", False),
    ("звезду", False), ("маяк", False), ("огонь", False), ("лампу", False), ("звёздное небо", False), ("радио", False),
    ("новогоднее радио", True), ("радио маяк", True), ("наше радио", True), ("какое радио", False), ("радио сломалось", False)])
def test_radio_nobody_called_radio(words, known):
    """«Включи звезду» — скорее лампе: такую станцию надо назвать радио."""
    assert media.known_radio(FOLDER, words) is known


@pytest.mark.parametrize("words, title", [
    ("белые ночи", "Белые ночи"), ("чехова", "Человек в футляре"), ("щелкунчик", "Щелкунчик и мышиный царь"),
    ("тургенев записки охотника", "Записки охотника"), ("конек горбунок", "Конёк-Горбунок")])
def test_book_by_title_or_author(words, title):
    assert media.books(FOLDER, words)[0].title == title


def test_book_not_in_the_list_is_looked_for_among_shows_that_read_aloud(served):
    served[media.SEARCH] = _found(
        ("Фрэнк Герберт. Аудиокнига «Дюна»", 53, "2024-11-02", "Книги"), ("Книжный клуб", 90, "2026-12-01", "Книги"),
        ("Дюна: разбор фильма", 9, "2026-12-01", "ТВ и кино"))
    assert [show.title for show in media.books(FOLDER, "дюна")] == ["Фрэнк Герберт. Аудиокнига «Дюна»"]


def test_book_is_the_one_that_was_named_and_not_one_with_the_same_words(served):
    """29.12 на «аудиокнигу Война и мир» включился подкаст «Война, мир и книги»."""
    served[media.SEARCH] = _found(("Война, мир и книги", 90, "2026-12-01", "Книги"),
                                  ("Лев Толстой. Война и мир. Аудиокнига", 40, "2020-12-01", "Книги"))
    assert [show.title for show in media.books(FOLDER, "война и мир")] == ["Лев Толстой. Война и мир. Аудиокнига"]
    served[media.SEARCH] = _found(
        ("Аркадий и Борис Стругацкие. Аудиокнига «Пикник на обочине»", 9, "2020-12-01", "Книги"))
    assert media.books(FOLDER, "стругацкие пикник на обочине") and media.books(FOLDER, "пикник на обочине стругацких")


def test_feed_is_read_in_order_without_what_cannot_be_played(served):
    served["https://feed"] = FEED.format(kind="")
    items = list(media.items(media.Show("podcast", "Передача", "https://feed")))
    assert items == [media.Item("Второй выпуск", "https://x.ru/2.mp3?a=1&b=2", "b", 2625, "2026-12-02"),
                     media.Item("Первый выпуск", "https://x.ru/1.mp3", "a", 0, "2026-11-19")]


def test_story_in_parts_starts_from_the_first(served):
    served["https://feed"] = FEED.format(kind="<itunes:type>serial</itunes:type>")
    assert [item.key for item in media.items(media.Show("podcast", "Рассказ", "https://feed"))] == ["a", "b"]


def test_broken_feed_is_no_network(served):
    served["https://feed"] = "<rss><channel><item>"
    with pytest.raises(media.Offline):
        list(media.items(media.Show("podcast", "Передача", "https://feed")))


def _episodes(*titles: str) -> str:
    """Ответ Apple на вопрос о выпусках: первой строкой — сама передача."""
    return json.dumps({"results": [{"wrapperType": "track", "kind": "podcast"}] + [
        {"wrapperType": "podcastEpisode", "trackName": title, "episodeUrl": f"https://x.ru/{number}.mp3",
         "episodeGuid": f"g{number}", "trackTimeMillis": 61500, "releaseDate": "2026-12-25T10:00:00Z",
         "episodeFileExtension": "m4a" if title == "Видео" else "mp3"} for number, title in enumerate(titles)]},
        ensure_ascii=False)


def test_latest_episodes_are_known_to_apple(served):
    served[media.LOOKUP] = _episodes("Свежий  выпуск", "Видео")
    assert media.latest(media.Show("podcast", "Передача", "https://feed", apple=77), 5) == [
        media.Item("Свежий выпуск", "https://x.ru/0.mp3", "g0", 61, "2026-12-25")]
    assert "id=77" in served["asked"][0] and "limit=5" in served["asked"][0]


def test_every_show_of_the_kit_is_known_to_apple():
    """Лента молчит — выпуски подскажет он: 30.12 «Космос» в машине не открылся ни разу."""
    rows = media._rows(FOLDER / "shows.txt")
    assert all(len(row) == 4 and row[3].isdigit() for row in rows) and len({row[3] for row in rows}) == len(rows)
    assert media.known_podcasts(FOLDER, "космос", topic=True)[0].apple


def test_feed_that_breaks_off_is_read_on(monkeypatch):
    """Соединение умерло посреди ленты: второе дочитывает, и ничего не приходит дважды."""
    text = FEED.format(kind="<itunes:type>serial</itunes:type>").encode("utf-8")
    class Torn(io.BytesIO):
        status, headers = 200, {}

        def read(self, size: int = -1) -> bytes:
            if self.tell() >= text.index(b"<item><title>\xd0\x92\xd0\xb8"):  # до «Видео» дошло
                raise TimeoutError("The read operation timed out")
            return super().read(min(size, 64) if size > 0 else 64)

    answers = [Torn(text), _answer(text)]
    monkeypatch.setattr(media, "fetch", lambda *args, **given: answers.pop(0))
    assert [piece if piece == "serial" else piece.key for piece in media._feed("https://feed")] == ["serial", "b", "a"]
    answers += [Torn(text), Torn(text)]
    with pytest.raises(media.Offline, match="лента feed: The read"):
        list(media._feed("https://feed"))


def test_tale_is_found_though_its_feed_is_silent(served):
    served[media.LOOKUP] = _episodes("Колобок")
    assert {item.title for show, item in media.tales(FOLDER, "колобок")} == {"Колобок"}


def test_tale_is_found_by_the_title_of_an_episode(served):
    lines = (FOLDER / "shows.txt").read_text(encoding="utf-8").splitlines()
    links = [line.split("|")[1] for line in lines if "|сказки|" in line]
    served[links[1]] = FEED.format(kind="").replace("Второй\n  выпуск", "Золушка (Новая версия)")
    served[links[3]] = FEED.format(kind="").replace("Первый выпуск", "Золушка")
    found = media.tales(FOLDER, "золушку")
    assert [(show.link, item.title) for show, item in found] == [
        (links[3], "Золушка"), (links[1], "Золушка (Новая версия)")]  # остальные ленты молчат, и это не беда
    assert media.tales(FOLDER, "колобок") == []
    assert [show.kind for show, item in media.tales(FOLDER, "")] == ["tale"] * len(links)


@pytest.mark.parametrize("words, title", [
    ("на ночь", "Сказка на ночь"), ("перед сном", "Сказка на ночь"), ("папину", "Папины сказки"),
    ("русскую народную", "Русские народные сказки"), ("русская народная сказка", "Русские народные сказки"),
    ("на ночь для ребёнка", "Сказка на ночь"), ("добрую сказку перед сном детям", "Сказка на ночь")])
def test_tale_by_the_name_of_the_show(served, words, title):
    """29.12 на «сказку на ночь» нашлась «Перу. Как на земле появилась ночь»."""
    assert [(show.title, item) for show, item in media.tales(FOLDER, words)] == [(title, None)] and not served["asked"]


@pytest.mark.parametrize("words", [
    "для ребёнка", "детям", "детскую сказку", "для маленьких", "добрую сказку для дочки", "короткую", "внучке",
    "для ребёнка пяти лет"])
def test_any_tale_will_do_for_a_child(served, words):
    """30.12 сказку с именем «для ребёнка» колонка искала одиннадцать секунд и не нашла."""
    shows = media.tales(FOLDER, words)
    assert shows == media.tales(FOLDER, "") and not served["asked"]


@pytest.mark.parametrize("words", ["про золушку для ребёнка", "для детей про золушку", "детскую сказку золушка"])
def test_for_whom_is_not_a_part_of_the_title(served, words):
    link = media.tales(FOLDER, "")[1][0].link
    served[link] = FEED.format(kind="").replace("Первый выпуск", "Золушка")
    assert [item.title for _, item in media.tales(FOLDER, words)] == ["Золушка"]


def test_the_whole_title_goes_before_a_part_of_it(served):
    link = media.tales(FOLDER, "")[1][0].link
    feed = FEED.format(kind="").replace("Второй\n  выпуск", "Золушка")
    served[link] = feed.replace("Первый выпуск", "Добрая Золушка")
    assert [item.title for _, item in media.tales(FOLDER, "добрую золушку")] == ["Добрая Золушка", "Золушка"]


def test_chapters_of_a_book(served):
    files = [{"name": f"nuts_{part}{light}.mp3", "format": kind, "title": f"{part} - Глава {part}", "length": length}
             for part in ("02", "01")
             for light, kind, length in (("", "VBR MP3", "17:01"), ("_64kb", "64Kbps MP3", "1021.28"))]
    served[f"{media.BOOKS}/metadata/nuts/files"] = json.dumps({"result": [{"name": "nuts.jpg"}, *files]})
    assert list(media.items(media.Show("book", "Щелкунчик", "nuts"))) == [
        media.Item("Глава 01", f"{media.BOOKS}/download/nuts/nuts_01_64kb.mp3", "nuts_01_64kb.mp3", 1021),
        media.Item("Глава 02", f"{media.BOOKS}/download/nuts/nuts_02_64kb.mp3", "nuts_02_64kb.mp3", 1021)]


@pytest.mark.parametrize("title, said", [
    ("03 - Ночь третья", "Ночь третья"), ("02 - Second Night", "глава 2"), ("", "глава 7"), ("Night", "глава 7")])
def test_chapter_is_named_in_russian(title, said):
    """«Белые ночи» начитаны по-русски, а главы подписаны по-английски: колонка объявила «First Night» (26.12)."""
    assert media._chapter(title, 7) == said


@pytest.mark.parametrize("text, seconds", [
    ("2625", 2625), ("43:45", 2625), ("1:02:03", 3723), ("", 0), ("17:01.5", 1021)])
def test_length_of_an_episode(text, seconds):
    assert media._seconds(text) == seconds


@pytest.mark.parametrize("troubles, came, tries", [
    ([OSError("имя не нашлось")], True, 2), ([503, OSError("тайм-аут")], True, 3), ([404], False, 1),
    ([OSError()] * 99, False, 3), ([OSError("DNS ждал 11 с"), None], True, 2)])
def test_network_is_asked_again_but_not_forever(monkeypatch, troubles, came, tries):
    asked, now, slow = [], [0.0], "DNS" in str(troubles[0])

    def answer(request, **given):
        asked.append(request)
        now[0] += 11 if slow else 5
        trouble = troubles[len(asked) - 1] if len(asked) <= len(troubles) else None
        if isinstance(trouble, int):
            raise urllib.error.HTTPError(request.full_url, trouble, "нет", email.message.Message(), None)
        if trouble:
            raise trouble
        return "ответ"

    monkeypatch.setattr(media, "_opener", lambda: types.SimpleNamespace(open=answer))
    monkeypatch.setattr(media.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(media.time, "sleep", lambda seconds: None)
    if came:
        assert media.fetch("https://x.ru/выпуск 1.mp3", 100) == "ответ"
        assert asked[0].full_url.endswith("%201.mp3") and asked[0].headers["Range"] == "bytes=100-"
    else:
        with pytest.raises(media.Offline):
            media.fetch("https://x.ru/")
    assert len(asked) == tries


@pytest.mark.parametrize("code, trouble", [
    (404, media.Gone), (410, media.Gone), (423, media.Gone), (416, media.TooFar), (429, media.Offline),
    (451, media.Barred)])
def test_what_is_gone_is_told_apart_from_a_silent_server(monkeypatch, code, trouble):
    def answer(request, **given):
        raise urllib.error.HTTPError(request.full_url, code, "нет", email.message.Message(), None)

    monkeypatch.setattr(media, "_opener", lambda: types.SimpleNamespace(open=answer))
    with pytest.raises(media.Offline) as refused:
        media.fetch("https://x.ru/1.mp3")
    assert type(refused.value) is trouble


@pytest.mark.parametrize("status, headers", [
    (b"ICY 200 OK", {"icy-name": "Radio"}), (b"HTTP/1.0 200 OK", {"Content-Type": "audio/mpeg"})])
def test_old_server_that_does_not_speak_http(monkeypatch, status, headers):
    """SHOUTcast первых версий отвечает «ICY 200 OK»: четверть старых станций вещает так."""
    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=lambda: None))  # в CI его нет
    lines = b"".join(f"{name}: {value}\r\n".encode() for name, value in headers.items())
    with socket.create_server(("127.0.0.1", 0)) as server:
        def serve():
            link = server.accept()[0]
            with link:
                link.recv(4096)
                link.sendall(status + b"\r\n" + lines + b"\r\nsound")

        threading.Thread(target=serve, daemon=True).start()
        with media.fetch(f"http://127.0.0.1:{server.getsockname()[1]}/", headers={"Icy-MetaData": "1"}) as answer:
            name, value = next(iter(headers.items()))
            assert answer.status == 200 and answer.headers[name] == value and answer.read1(100) == b"sound"


# ------------------------------------------------------------------ песни


def _sold(*rows) -> str:
    return json.dumps({"results": [
        {"trackName": title, "artistName": by, "collectionName": album, "trackExplicitness": mark,
         "previewUrl": f"https://apple/{number}.m4a"} for number, (title, by, album, mark) in enumerate(rows)]})


def _sung(served, words: str, *rows) -> list:
    served[media.SEARCH] = _sold(*rows)
    return [f"{show.by} — {show.title}" for show in media.songs(words)]


def test_song_is_the_song_itself_and_not_its_remake(served):
    rows = [("Firestarter (Karaoke Version)", "The Prodigy", "Hits", "notExplicit"),
            ("Firestarter", "Piano Ensemble", "A Tribute to The Prodigy", "notExplicit"),
            ("Breathe", "The Prodigy", "The Fat of the Land", "notExplicit"),
            ("Firestarter", "The Prodigy", "The Fat of the Land", "notExplicit"),
            ("Firestarter (Empirion Mix)", "The Prodigy", "Single", "explicit")]
    assert _sung(served, "The Prodigy Firestarter", *rows)[:2] == ["The Prodigy — Firestarter", "The Prodigy — Breathe"]
    assert _sung(served, "Firestarter karaoke", *rows)[0] == "The Prodigy — Firestarter (Karaoke Version)"
    assert "media=music" in served["asked"][0] and "term=The+Prodigy+Firestarter" in served["asked"][0]


def test_clean_version_goes_before_the_other(served):
    """Дома дети: пометка магазина — не запрет, но без неё лучше."""
    rows = [("Песня", "Кто-то", "Альбом", "explicit"), ("Песня", "Кто-то", "Альбом (чистая)", "cleaned")]
    served[media.SEARCH] = _sold(*rows)
    assert [show.link for show in media.songs("песня")] == ["https://apple/1.m4a", "https://apple/0.m4a"]


def _in_the_store(country: str) -> str:
    """Начало адреса этого магазина: страна в адресе идёт после слов."""
    return f"{media.SEARCH}?term=%D0%A8%D0%B0%D0%BC%D0%B0%D0%BD+%D0%AF+%D1%80%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9" \
           f"&media=music&entity=song&country={country}"


def test_song_is_by_the_one_who_was_named(served):
    """30.12, машина: на «Шаман, Я русский» играла перепевка SHAMANOV без слов: самого SHAMAN в нашем магазине нет."""
    served[_in_the_store("RU")] = _sold(("Я РУССКИЙ", "SHAMANOV", "Я РУССКИЙ", ""), ("Шаман", "Кипелов", "Шаман", ""))
    served[_in_the_store("US")] = _sold(("Я РУССКИЙ", "SHAMAN", "Я РУССКИЙ", ""), ("Я РУССКИЙ", "SHAMANOV", "Сингл", ""))
    assert [f"{show.by} — {show.title}" for show in media.songs("Шаман Я русский")] == [
        "SHAMAN — Я РУССКИЙ", "SHAMANOV — Я РУССКИЙ", "Кипелов — Шаман"]


def test_one_store_is_enough_and_none_is_no_net(served):
    served[_in_the_store("US")] = _sold(("Я РУССКИЙ", "SHAMAN", "Я РУССКИЙ", ""))
    assert [show.by for show in media.songs("Шаман Я русский")] == ["SHAMAN"]
    with pytest.raises(media.Offline):
        media.songs("Другая песня")


def _term(words: str) -> str:
    """Начало адреса поиска по этим словам, в любом магазине."""
    return f"{media.SEARCH}?{urllib.parse.urlencode({'term': words})}&"


@pytest.mark.parametrize("said", [
    "включи песню я тебя могну", "поставь трек «Я тебя могну», пожалуйста", "включи я тебя могну погромче",
    "не включай ничего, ты чего, включи песню я тебя могну, м, о, г, н, у, могну"])
def test_song_is_the_one_that_was_named_and_not_the_one_the_model_knows(served, said):
    """31.12: «включи песню „Я тебя могну“» — и четыре раза подряд «Я тебя люблю»."""
    served[_term("Я тебя люблю")] = _sold(("Я тебя люблю", "Кто-то", "Альбом", ""))
    served[_term("я тебя могну")] = _sold(("Могну", "Другой", "Сингл", ""), ("Я ТЕБЯ МОГНУ (Live)", "Дуэт", "Сингл", ""))
    assert [show.title for show in media.songs("Я тебя люблю", said)] == ["Я ТЕБЯ МОГНУ (Live)"]


@pytest.mark.parametrize("words, said", [
    ("Любэ Конь", "включи песню про коня"), ("Антошка", "включи песню для детей"),
    ("Coffin Dance", "включи её ещё раз"), ("Coffin Dance", "включи песню"), ("Coffin Dance", "да, давай"),
    ("Антошка", "включи любую песню"), ("Антошка", "поставь какую-нибудь новую песню погромче"),
    ("SHAMAN Я русский", "включи песню Шамана «Я русский»"), ("Кино Группа крови", "поставь песню Кино группа крови")])
def test_song_that_was_not_named_or_is_the_same_is_for_the_model(served, words, said):
    served[_term(words)] = _sold(("Песня", "Кто-то", "Альбом", ""))
    assert [show.title for show in media.songs(words, said)] == ["Песня"]
    assert len(served["asked"]) == 2, "один вопрос двум магазинам"


def test_misheard_song_is_looked_for_as_the_model_heard_it(served):
    served[_term("коффин дернс")] = _sold(("Дернс", "Кто-то", "Альбом", ""))
    served[_term("Coffin Dance")] = _sold(("Coffin Dance", "Tony Igy", "Single", ""))
    assert [show.title for show in media.songs("Coffin Dance", "включи песню коффин дернс")] == ["Coffin Dance"]


def test_song_without_sound_is_not_a_song(served):
    served[media.SEARCH] = json.dumps({"results": [{"trackName": "Тишина", "artistName": "Никто"}, {}]})
    assert media.songs("тишина") == []
    assert media.songs(" ") == [] and len(served["asked"]) == 2, "без названия не спрашиваем ни в одном магазине"


def test_song_is_its_only_item():
    show = media.Show(media.SONG, "Firestarter", "https://apple/1.m4a", "The Prodigy")
    assert list(media.items(show)) == [media.Item("Firestarter", "https://apple/1.m4a", "https://apple/1.m4a")]
