"""Просьбы целиком без облака: своя модель слышит буквы, программа выбирает строку списка, а код её понимает."""
import array
import json
import math
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_alarm_ask  # noqa: E402
import station_book  # noqa: E402
import station_car_ask  # noqa: E402
import station_chimera  # noqa: E402
import station_games  # noqa: E402
import station_hearing  # noqa: E402
import station_hfp  # noqa: E402
import station_jokes  # noqa: E402
import station_lamp_ask  # noqa: E402
import station_loud  # noqa: E402
import station_media_ask  # noqa: E402
import station_midnight  # noqa: E402
import station_nap  # noqa: E402
import station_offline  # noqa: E402
import station_over  # noqa: E402
import station_phrases as sp  # noqa: E402
import station_song  # noqa: E402
import station_tune  # noqa: E402
import station_zoo  # noqa: E402
from test_station_own_words import CLIPS, SECOND, _wav  # noqa: E402

#: Подставная программа: дослушивает и отвечает заготовленным, а что ей дали — в файл рядом.
SPEAKS = """#!/usr/bin/env python3
import pathlib, sys
given = sys.stdin.buffer.read()
pathlib.Path(sys.argv[0] + ".given").write_bytes(" ".join(sys.argv[2:]).encode() + b"\\n" + given)
print({answers!r})
"""


def test_every_line_can_be_spelled_and_is_one_of_a_kind():
    phrases = [phrase for _do, phrase in sp.ROWS]
    assert len(set(phrases)) == len(phrases) and len(max(phrases, key=len)) <= 80
    assert set("".join((*phrases, *sp.AROUND))) <= set("абвгдежзийклмнопрстуфхцчшщъыьэюя ")
    assert sp.CAR | sp.IDLE <= set(sp.WISHES)


def test_words_around_a_request_do_not_make_it_another_one():
    """«Давай» вокруг просьбы ничего не значит, значит «давай дальше» — это «дальше»: иначе у двух дел одна цена, и ни одно
    не выбрать."""
    whose = {phrase: do for do, phrase in sp.ROWS}
    bare = {phrase: " ".join(word for word in phrase.split() if word not in sp.AROUND) for phrase in whose}
    assert not {phrase for phrase, rest in bare.items() if whose.get(rest, whose[phrase]) != whose[phrase]}


CAR = {"rashod": "burn", "oshibki": "errors", "sbros": "erase", "temperatura": "engine", "za_bortom": "outside",
       "maslo": "oil", "probeg": "mileage", "akkumulyator": "battery", "benzin": "fuel", "mashina": "check", "skorost": "speed",
       "oboroty": "rpm", "diagnostika": "doctor", "proverka": "inspect", "propuski": "misfire", "shumit": "noise",
       "podklyuchis": "join", "zapis": "record", "hvatit_zapis": "enough", "grafiki": "charts", "poezdka": "trip"}
#: Дела одной семьи: катализатор — часть диагностики, лампа давления — тоже о масле.
KIN = {"doctor": {"catalyst"}, "oil": {"oil_lamp"}}
MEDIA = {"prodolzhai": "resume", "sleduyushchii": "next", "predydushchii": "previous", "nazad": "back", "vpered": "ahead",
         "snachala": "again", "pauza": "pause", "podkast": "start", "shum_dozhdya": "start", "shum_morya": "start",
         "shum_lesa": "start", "shum_kostra": "start", "shum_belyi": "start"}
LAMP = {"svet": "on", "temno": "off", "yarche": "brighter", "temnee": "dimmer", "salyut": "effect"}
PHONE = {"trubka": "answer", "otboi": "hangup", "perezvoni": "redial"}


@pytest.mark.parametrize("do", sorted(CAR))
def test_code_understands_requests_about_the_car(do):
    """Код берётся за то, как просьбу сказали, или за первую строку дела — и ни в одной не видит другого."""
    assert set(CAR) == sp.CAR
    assert station_car_ask.asked(sp.FIRST[do]).do == CAR[do]
    told = {phrase: station_car_ask.asked(phrase) for whose, phrase in sp.ROWS if whose == do}
    assert {order.do for order in told.values() if order} == {CAR[do], *KIN.get(CAR[do], ())}, told


@pytest.mark.parametrize("do", sorted(MEDIA))
def test_code_understands_requests_about_what_is_playing(do):
    assert station_media_ask.asked(sp.FIRST[do], True).do == MEDIA[do]


def test_code_understands_numbers():
    loud, noon = station_loud.Loud(lambda: 50, lambda *_given: None, lambda _line: None), datetime(2026, 12, 31, 12)
    for do, phrase in sp.ROWS:
        kind, _, rest = do.partition(" ")
        if kind == "gromkost":
            assert loud.asked(phrase, aside=False).percent == int(rest), phrase
        if kind == "taimer":
            assert station_alarm_ask.asked(phrase, noon) == station_alarm_ask.asked(f"поставь таймер на {rest}", noon), phrase
        if kind == "cherez":
            assert station_media_ask.asked(phrase, True).do == "sleep", phrase


def test_code_understands_everything_else():
    """Лампа, трубка, таймер и «замолчи» — тоже без сети: лампа в той же квартире, телефон на поводке Bluetooth."""
    assert {do: station_lamp_ask.asked(sp.FIRST[do]).do for do in LAMP} == LAMP
    assert {do: station_hfp.call_command(sp.FIRST[do])[0] for do in PHONE} == PHONE
    assert station_alarm_ask.asked(sp.FIRST["bez_taimera"], datetime(2026, 12, 31, 12)).do == "cancel"
    assert station_over.told_to_hush(sp.FIRST["stop"])
    assert (sp.FIRST["gromche"], sp.FIRST["tishe"]) == (station_hearing.LOUDER, station_hearing.QUIETER)
    beasts = {cry["creature"] for cry in json.loads((ROOT / "assets/chimera/profile.json").read_text(encoding="utf-8"))["calls"]}
    assert set(sp.CRIES.values()) == beasts
    night = {"novyi_god": station_midnight.LOUD, "ne_krichi": station_midnight.LAMP}
    assert {(do, station_midnight.asked(phrase)) for do, phrase in sp.ROWS if do in night} == set(night.items())
    assert all(station_nap.asked(phrase, datetime(2026, 12, 31, 12)) for do, phrase in sp.ROWS if do == "son")
    assert {station_nap.roused(phrase) for do, phrase in sp.ROWS if do == "podyom"} == {""}
    assert all(station_zoo.asked(phrase) not in (None, station_zoo.Hide) for do, phrase in sp.ROWS if do == "zveri")
    numbered = {do for do in sp.WISHES if " " in do}
    known = {*CAR, *MEDIA, *LAMP, *PHONE, *night, "chas", "den", "prazdnik", "bez_taimera", "stop", "gromche", "tishe", "anekdot",
             "skazka", "pesnya", "zveri", *GAMES, "son", "podyom", "zdes", *sp.IDLE, *numbered, ""}
    assert known == set(sp.WISHES)


@pytest.mark.parametrize("text, called", [
    ("ты здесь?", True), ("Ну ты тут", True), ("алло!", True), ("а ты меня слышишь?", True), ("ты ещё здесь", True),
    ("ты здесь был вчера?", False), ("ты слышишь, как поёт кот", False), ("кто здесь", False), ("", False), ("ну", False)])
def test_whether_it_is_only_called(text, called):
    assert sp.here(text) == called


#: Игра и с чего она начинается: на каждую просьбу — она, а не соседняя.
GAMES = {"igra": ("Давай! ",), "goroda": ("Я начинаю: ", "Давай! Мой город — "), "kubik": ("Выпало ", "На кубике "), "monetka": ("Орёл!", "Решка!"), "kamen": ("Раз, два, три!",),
         "chislo": ("Загадал число ", "Есть! Оно "), "moe_chislo": ("Отвечай «больше»",),
         "zagadka": ("Слушай загадку. ", "Загадываю. ", "Угадай-ка. "), "kartinki": ("Смотри на лампу", "На лампе картинка"),
         "veryu": ("Я рассказываю, а ты думай",), "golosa": ("Закрой глаза", "Слушай внимательно")}


@pytest.mark.parametrize("do, begins", GAMES.items(), ids=GAMES)
def test_every_way_to_ask_for_a_game_begins_it(tmp_path, do, begins):
    (tmp_path / "assets").mkdir()
    for name in ("riddles.txt", "facts.txt"):
        shutil.copyfile(ROOT / "assets" / name, tmp_path / "assets" / name)
    games = station_games.Games(lambda _line: None, riddles=station_book.Book(tmp_path, "riddles", print),
                                cities=ROOT / "assets" / "cities.txt", pictures=ROOT / "assets" / "pictures.txt",
                                facts=station_book.Book(tmp_path, "facts", print), calls=ROOT / "assets" / "cries.txt",
                                cries=station_chimera.load_cries(ROOT))
    for phrase in (phrase for whose, phrase in sp.ROWS if whose == do):
        two = do == "kubik" and re.search("кубики|кости|два", phrase)
        assert games.asked(phrase).say.startswith(begins) or two and "Всего — " in games.asked(phrase).say, phrase


def test_short_answers_are_among_the_voiced_ones():
    assert set(sp.BRIEFLY.values()) <= set(station_offline.PHRASES)
    assert {phrase for phrase in sp.BRIEFLY if "минут" in phrase} >= {"поставь таймер на двадцать минут"}


def test_every_song_of_the_book_can_be_asked_for():
    singer, sung = station_song.Singer(Path("петь не будем"), station_tune.load_songs(ROOT)), set()
    for do, phrase in sp.ROWS:
        kind, _, song = do.partition(" ")
        if kind == "pesnya":
            asked = singer.asked(phrase)
            assert asked and asked[3] == ("хором" in phrase), phrase
            sung.add(song and asked[0])
    assert sung == {*singer.songs, ""} - {"lullaby"}  # «колыбельную» — какую-нибудь, а не одну и ту же


def test_every_way_to_ask_for_a_joke_is_understood(tmp_path):
    (tmp_path / "assets").mkdir()
    shutil.copyfile(ROOT / "assets" / "jokes.txt", tmp_path / "assets" / "jokes.txt")
    jokes = station_jokes.Jokes(tmp_path, print)
    assert all(jokes.asked(phrase) for do, phrase in sp.ROWS if do == "anekdot")


BOOK = [("+79160000001", "Кир Петров"), ("+79160000002", "Мама"), ("+79160000003", "Taxi 24"), ("+79160000004", "Соколова Юлия"),
        ("+79160000005", "Дядя Андрей"), ("+79160000006", "Кирилл")]


@pytest.mark.parametrize("name, to, him", [
    ("кир", "киру", "кира"), ("мама", "маме", "маму"), ("мария", "марии", "марию"), ("андрей", "андрею", "андрея"),
    ("игорь", "игорю", "игоря"), ("таня", "тане", "таню"), ("петрова", "петровой", "петрову"), ("отец", "отцу", "отца"),
    ("чайковский", "чайковскому", "чайковского"), ("гоги", "гоги", "гоги"), ("павел", "павлу", "павла"), ("любимая", "любимой", "любимую")])
def test_name_in_the_case_it_is_called_by(name, to, him):
    assert sp._forms(name) == (name, to, him)


def test_every_name_of_the_phone_can_be_called():
    """Строка списка — и телефон находит по ней того самого человека."""
    calls, numbers = sp._calls(tuple(name for _number, name in BOOK)), {}
    for _whom, phrase in calls:
        action, who = station_hfp.call_command(phrase)
        found = station_hfp.find_contacts(who, BOOK)
        assert action == "dial" and len(found) == 1, phrase
        numbers.setdefault(found[0][0], []).append(phrase)
    assert set(numbers) == {number for number, _name in BOOK} - {"+79160000003"}  # латиницу буквами не услышать
    assert "позвони киру петрову" in numbers["+79160000001"] and "набери дядю андрея" in numbers["+79160000005"]
    assert "позвони юлии соколовой" in numbers["+79160000004"] and sp._calls(("99 +7", "❤️")) == []


def test_book_is_laid_out_once_and_ahead(monkeypatch):
    """Тысяча имён — секунда-другая: их раскладывают, когда телефон отдал книгу, а не когда просят позвонить."""
    names = tuple(name for _number, name in BOOK)
    monkeypatch.setattr(sp, "people", lambda: list(names))
    sp._calls.cache_clear()
    sp.learn_book()
    assert sp._calls.cache_info().misses == 2 and ("zvonok мама", "маме") in sp._calls(names, True)
    assert sp._calls(names, False) and sp._calls.cache_info().misses == 2


#: Подставная программа отвечает теми из этих строк, какие есть в списке; сомневается сеть всегда.
PICKS = """#!/usr/bin/env python3
import sys
rows = sys.stdin.buffer.read().partition(b"\\0")[0].decode("cp1251").split("\\n")
for phrase, price in {prices!r}:
    if phrase in rows:
        print(price, rows.index(phrase))
print("= -1.0 {letters}")
"""


@pytest.fixture
def phone(base, monkeypatch):
    """Телефон с книгой: чем ответит программа на следующую фразу."""
    monkeypatch.setattr(sp, "people", lambda: [name for _number, name in BOOK])
    monkeypatch.setattr(sp, "_ASKED_WHO", [float("-inf")])

    def heard(letters: str, *prices: tuple, **given) -> tuple:
        text = PICKS.format(prices=[*prices, ("позвони маме", -3.0), ("который час", -9.0)], letters=letters)
        (base / sp.PROGRAM).write_text(text, encoding="utf-8")
        return sp.asked(base, SECOND, print, **given)

    return heard


@pytest.mark.parametrize("price, other, hasty, wish", [
    (-0.2, -1.5, False, ("позвони киру",)), (-0.2, -1.5, True, ("позвони киру",)),
    (-0.2, -0.4, False, (sp.WHO,)), (-0.2, -0.4, True, ()),  # Киру или Кириллу — переспросить, если облако не подскажет
    (-0.5, -1.5, False, (sp.WHO,)), (-2.5, -4.0, False, (sp.WHO,))])  # похоже, но не то: такого в книге может и не быть
def test_call_is_made_only_when_it_is_clear_whom_to(phone, monkeypatch, price, other, hasty, wish):
    prices = ("позвони киру", price), ("позвони кириллу", other)
    assert phone("игорек пазвони киру", *prices, hasty=hasty) == wish
    monkeypatch.setattr(sp, "people", tuple)
    assert phone("игорек пазвони киру", *prices, hasty=hasty) == ()  # телефона нет — и звонить некому


@pytest.mark.parametrize("letters, prices, wish", [
    ("киру", [("киру", -0.1), ("кириллу", -1.0)], ("позвони киру",)),  # на «кому?» отвечают именем
    ("набери кира", [("набери кира", -0.1), ("набери кирилла", -1.0)], ("позвони киру",)),
    ("васе", [("маме", -1.9), ("киру", -2.4)], (sp.NOBODY,)),  # второй раз не спрашивает
    ("не надо", [("не надо", 0.0)], ("не надо", "спасибо"))])
def test_answer_to_whom(phone, monkeypatch, letters, prices, wish):
    assert phone("игорек позвони ки", ("позвони киру", -0.9)) == (sp.WHO,)
    assert phone(letters, *prices) == wish
    monkeypatch.setattr(sp, "WHO_S", 0.0)
    assert phone("киру", ("киру", -0.1)) == ()  # не спрашивала — и просто имя не просьба


@pytest.mark.parametrize("reply, key", [
    ("Звоню: Кир.", "calling"), ("Звоню.", "calling"), ("Нашёл несколько: Кир, Кирилл. Скажи точнее.", "several_to_call"),
    ("Телефон не дал набрать номер.", "not_called"), ("Сбросил.", "done")])
def test_answer_about_a_call_has_a_short_twin(reply, key):
    assert station_hfp.briefly(reply) == key and key in station_offline.PHRASES


def test_ways_of_a_rule():
    assert sp._ways("(/какой) расход (/топлива)|пробег|расход") == [
        "расход", "расход топлива", "какой расход", "какой расход топлива", "пробег"]


@pytest.fixture
def base(tmp_path) -> Path:
    if os.name == "nt":
        pytest.skip("программа — под Linux")
    (tmp_path / "assets" / "phrases").mkdir(parents=True)
    (tmp_path / sp.MODEL).write_bytes(b"")
    return tmp_path


def _answer(*answers: tuple, certain: float = 0.0, letters: "str | None" = None) -> str:
    """Что отвечает программа: фразы с ценами и последней строкой — буквы; не даны — первую фразу сказали чисто."""
    number = {phrase: place for place, (_do, phrase) in enumerate(sp.ROWS)}
    said = f"игорек {answers[0][0]}" if letters is None else letters
    return "\n".join([*(f"{price:.3f} {number[phrase]}" for phrase, price in answers), f"= {certain:.3f} {said}"])


@pytest.mark.parametrize("answers, given, wish", [
    ([("какой средний расход", 0.0), ("средний расход", -0.5), ("машина", -4.0)], {}, ("какой средний расход", "какой расход")),
    ([("какой расход", -0.1), ("машина", -4.0)], {}, ("какой расход",)),
    ([("сколько в баке", sp.SURE - 0.01), ("машина", -5.0)], {}, ()),  # сказали что-то другое
    ([("громкость тридцать", -0.40), ("громкость двадцать", -0.45)], {}, ()),  # то ли тридцать, то ли двадцать
    ([("громкость тридцать", -0.4), ("громкость на тридцать", -0.45), ("громкость двадцать", -1.4)], {}, ("громкость тридцать",)),
    ([("какая погода", 0.0), ("машина", -4.0)], {}, ()),  # без облака не сделать
    ([("какая температура", 0.0), ("машина", -4.0)], {"at_home": True}, ()),  # дома это и о погоде
    ([("следующий", 0.0), ("машина", -4.0)], {"at_home": True}, ("следующий",)),
    ([("продолжи", 0.0), ("машина", -4.0)], {}, ("продолжи", "продолжай", "продолжай слушать")),
    ([("следующий", (sp.SURE + sp.HASTY) / 2), ("машина", -4.0)], {}, ("следующий",)),
    ([("следующий", (sp.SURE + sp.HASTY) / 2), ("машина", -4.0)], {"hasty": True}, ()),  # облако расслышит лучше
    ([("сколько времени", (sp.SURE + sp.HASTY) / 2), ("машина", -4.0)], {}, ()),  # «…в Омске»
    ([("сколько времени", 0.0), ("машина", -4.0)], {}, ("сколько времени", "который час")),
    ([("ты тут", 0.0), ("машина", -4.0)], {}, ("ты тут", "ты здесь")),
    ([("ты тут", 0.0), ("машина", -4.0)], {"hasty": True}, ("ты тут", "ты здесь")),  # на это отвечает код
    ([("молодец", 0.0), ("машина", -4.0)], {"hasty": True}, ()),  # пусть ответит модель
])
def test_the_closest_line_decides(base, answers, given, wish):
    (base / sp.PROGRAM).write_text(SPEAKS.format(answers=_answer(*answers)), encoding="utf-8")
    assert sp.asked(base, SECOND, print, **given) == wish
    told, _, rest = (base / f"{sp.PROGRAM}.given").read_bytes().partition(b"\n")
    assert rest == sp.LISTED + b"\0" + SECOND and told == f"40 {sp.WASTE}".encode()


def test_doubt_of_the_net_is_a_price_too():
    """Крик тюленя «похож» на «не надо», потому что похож на всё сразу: сеть в нём ни в чём не уверена."""
    clear, seal = (sp.understood(_answer(("не надо", -0.5), ("машина", -4.0), certain=certain)) for certain in (-0.2, -1.4))
    assert clear[:2] == seal[:2] == ("spasibo", "не надо") and clear.lead == 3.5 and clear.letters == "игорек не надо"
    assert sp.sure(clear, sp.SURE) and not sp.sure(seal, sp.SURE)


@pytest.mark.parametrize("right, other, heard, lead", [
    (-0.9, -0.8, "хлеб", 0.5), (-0.1, -3.0, "хлеб", 3.5), (-1.5, -0.1, "лед", 0.8)], ids=["на волосок", "ясно", "сказали другое"])
def test_right_answer_to_a_riddle_wins_by_a_hair(right, other, heard, lead):
    """2.01, в гуле машины: «это хлеб» слышно как «этохлет», лёд к нему на волосок ближе — и на верный ответ звучало «Мимо!»."""
    told = sp.understood("\n".join([*sorted((f"{right} 0", f"{other} 1"), key=lambda line: -float(line.split()[0])), "= -0.2 этохлет"]),
                         [(sp.RIGHT, "хлеб"), ("лед", "лед")])
    assert (told.phrase, told.price) == (heard, right if heard == "хлеб" else other) and told.lead == pytest.approx(lead)


@pytest.mark.parametrize("letters, certain, price, heard", [
    ("игорек какой расход", -0.2, -9.0, True), ("и горек какой расход", -0.2, -9.0, True), ("игарек расход", -0.9, -9.0, True),
    ("какой расход игорек", -0.2, -9.0, True),
    ("а я ему и говорю", -0.2, -9.0, False), ("егор какой", -0.2, -9.0, None), ("игорь иди сюда", -0.2, -9.0, None),
    ("поехали с игорем", -0.2, -9.0, None), ("горе лючи подкас", -0.2, -9.0, None),  # похоже на имя — решит облако
    ("а я ему и говорю", -0.6, -9.0, None), ("", -99, -9.0, None),  # не разобрать
    ("какой расход", -0.2, 0.0, None)])  # просьбу слышно, а имя утонуло
def test_second_opinion_about_the_name(base, letters, certain, price, heard):
    """Первое ухо слышит имя на 0,4 и в чужой речи, а буквами в 3400 чужих фразах «игорек» послышался один раз. Ясно слышно
    другое — говорят не ей. Не звали — о чём говорили, в журнал не попадает: разговор чужой."""
    (base / sp.PROGRAM).write_text(SPEAKS.format(answers=f"{price} 0\n= {certain} {letters}"), encoding="utf-8")
    lines: list = []
    assert sp.called(base, SECOND, lines.append) is heard and bool(lines) == bool(heard)
    if heard:
        assert (base / f"{sp.PROGRAM}.given").read_bytes().partition(b"\n")[2] == sp.listed([("", "игорек")]) + b"\0" + SECOND


@pytest.mark.parametrize("letters, enough", [
    ("игорек вой", True), ("игорек по", False), ("игореко", False), ("игоре", False), ("и горек", False), ("", False),
    ("повой", True), ("горек пово", True)])
def test_a_scrap_of_a_request_is_not_a_request(letters, enough):
    """Гул глотает просьбу целиком, остаётся «о» — и дешевле всех строк обходится самая короткая."""
    assert sp.sure(sp.understood(_answer(("повой", -1.3), ("машина", -4.0), letters=letters)), sp.SURE) == enough


@pytest.mark.parametrize("letters, alone", [
    ("игорек", True), ("и горек", True), ("игорек о", True), ("игорек вой", False), ("какой расход", False), ("", False)])
def test_bare_name_is_not_a_request_yet(base, letters, alone):
    """«Игорёк!» — и человек переводит дух: просьба прозвучит следом."""
    (base / sp.PROGRAM).write_text(SPEAKS.format(answers=_answer(("повой", -1.3), ("машина", -4.0), letters=letters)),
                                   encoding="utf-8")
    assert (sp.asked(base, SECOND, print) == sp.ALONE) == alone


def _hum(seconds: float, at: float, loud: int = 6000) -> bytes:
    """Гул машины, громкий и низкий, а в нём — четверть секунды голоса."""
    count, middle = round(seconds * sp.RATE), round(at * sp.RATE)
    return array.array("h", (round(loud * math.sin(0.02 * n) + 2500 * math.sin(0.5 * n) * (abs(n - middle) < 2000))
                             for n in range(count))).tobytes()


def test_words_are_looked_for_as_they_sound(monkeypatch, tmp_path):
    """2.01: «Это слон?» — «Не угадала!», а своё ухо слышит «нилгадала», и «угадала» к этому ближе. Игра такого слова не знает,
    и получает его написанным верно."""
    lists: list = []

    def listen(base, pcm, rows, log, around=()):
        lists.append(rows)
        return sp.Heard("no", "нилгадала", -0.5, 2.0, "нилгадала")

    monkeypatch.setattr(sp, "_listen", listen)
    rows = sp.ways(yes=sp.RIGHTLY, no=sp.WRONGLY)
    assert sp.picked(tmp_path, SECOND, rows, lambda line: None).phrase == "не угадала"
    assert lists[0][:len(rows)] == [*rows] and {("no", "нилгадал"), ("no", "неправильна")} <= {*lists[0][len(rows):]}
    assert not {phrase for _do, phrase in rows} & {*sp._WRITTEN}, "слова игр — как пишутся"


def test_loudest_place_is_the_voice_and_not_the_hum():
    """Голос в гуле вдвое тише самого гула, а в разности соседних отсчётов — в десять раз громче."""
    sound = _hum(4.0, 1.5)
    piece = sp._loudest(sound)
    assert piece in sound and len(piece) == pytest.approx((sp.BEFORE_S + sp.AFTER_S) * sp.RATE * 2, abs=2)
    assert sound.index(piece) / 2 / sp.RATE + sp.BEFORE_S == pytest.approx(1.5, abs=0.1)
    assert sp._loudest(b"") == b"" and sp._loudest(sound[:4000]) == sound[:4000]


@pytest.mark.parametrize("first, again, heard, second", [
    (("да", -150.0, 9.0, ""), ("да", -0.7, 9.0, "да"), "да", sp._loudest),
    (("да", -150.0, 9.0, ""), ("нет", -2.5, 9.0, "ет"), "", sp._loudest), (("да", -150.0, 9.0, ""), None, "", sp._loudest),
    (("нет", -2.5, 0.1, "де"), ("да", -0.7, 9.0, "да"), "да", sp._lower),
    (("нет", -2.5, 0.1, "де"), ("да", -2.5, 9.0, "да"), "де", sp._lower), (("да", -0.3, 9.0, "да"), None, "да", None)],
    ids=["узнала со второго раза", "и тогда не уверена", "программа упала", "ребёнок", "и ниже не разобрать", "узнала сразу"])
def test_answer_that_is_not_understood_is_listened_to_again(monkeypatch, tmp_path, first, again, heard, second):
    """«Да» в трёх секундах гула: во всей фразе ни буквы, а в самом громком месте — слышно. А детский голос — ниже и медленнее."""
    answers, sounds, sound = iter((first, again)), [], _hum(4.0, 1.5)

    def listen(base, pcm, rows, log, around=()):
        sounds.append(pcm)
        told = next(answers)
        return told and sp.Heard("да", *told[:3], told[3])

    monkeypatch.setattr(sp, "_listen", listen)
    reply = sp.picked(tmp_path, sound, (("да", "да"), ("нет", "нет")), lambda line: None, twice=True)
    assert reply.letters == heard and sp.wordless(reply) == (not heard)
    assert sounds == [sound, *([second(sound)] if second else [])]


def test_second_time_is_only_for_answers_without_the_cloud(monkeypatch, tmp_path):
    """Облако есть — второй раз слушает оно. А длинная фраза — разговор рядом, не ответ."""
    sounds: list = []
    monkeypatch.setattr(sp, "_listen", lambda base, pcm, *rest: sounds.append(pcm) or sp.Heard("no", "нет", -2.5, 0.1, "де"))
    for sound, twice in ((_hum(2.0, 1.0), False), (bytes(round(sp.LONG_S * sp.RATE + 1) * 2), True)):
        assert not sp.sure(sp.picked(tmp_path, sound, (("no", "нет"),), lambda line: None, twice), sp.SURE)
    assert len(sounds) == 2
    child = _hum(2.0, 1.0)
    assert len(sp._lower(child)) == pytest.approx(len(child) * sp.LOWER, abs=4)


def test_silence_is_not_a_request():
    assert not sp.sure(sp.understood(_answer(("ответь", -3.9), ("стоп", -4.2), certain=-99, letters="")), sp.SURE)


@pytest.mark.parametrize("letters, certain, clear", [
    ("чебурашка", -0.2, True), ("чебурашка", -0.7, False), ("чи", -0.1, False), ("", -99, False),
    ("мама дай мне попить воды", -0.1, False)])  # слово, невнятица, обрывок, тишина и разговор рядом
def test_clear_word_is_clear_whatever_it_looks_like(letters, certain, clear):
    assert sp.clear(sp.understood(_answer(("машина", -2.5), ("стоп", -3.0), certain=certain, letters=letters))) is clear
    assert not sp.clear(None)


@pytest.mark.parametrize("program", ["#!/bin/sh\nexit 1\n", "#!/bin/sh\ncat >/dev/null; echo не то\n", "#!/bin/sh\nsleep 60\n",
                                     "#!/bin/sh\ncat >/dev/null; echo =\n", "не программа"])
def test_broken_program_is_one_line_in_the_log(base, monkeypatch, program):
    monkeypatch.setattr(sp, "ANSWER_S", 0.3)
    (base / sp.PROGRAM).write_text(program, encoding="utf-8")
    lines: list = []
    assert sp.asked(base, SECOND, lines.append) == () and len(lines) == 1
    assert not sp.called(base, SECOND, lines.append) and len(lines) == 2


def test_without_the_model_nothing_is_heard(tmp_path):
    assert sp.asked(tmp_path, SECOND, print) == () and not sp.called(tmp_path, SECOND, print)


@pytest.fixture
def real(base) -> Path:
    """Настоящие программа и веса: программу собирает ``training/phrases/build.sh`` (CI — ``kws.yml``)."""
    program = os.environ.get("PHRASES_RUN", "")
    if not program:
        pytest.skip("нет PHRASES_RUN")
    shutil.copyfile(program, base / sp.PROGRAM)
    shutil.copyfile(ROOT / sp.MODEL, base / sp.MODEL)
    return base


@pytest.mark.parametrize("clip", CLIPS, ids=lambda path: path.stem)
def test_real_model_hears_the_request(real, clip):
    """«Игорёк, какой расход?» голосами, которых в обучении не было: синтез MiniMax."""
    assert sp.FIRST[clip.stem.split("_")[1]] in sp.asked(real, _wav(clip), print) and sp.called(real, _wav(clip), print)


def test_real_model_hears_no_request_in_other_sounds(real):
    clips = [*(ROOT / "tests" / "data").glob("other*.wav"), *(ROOT / "assets" / "chimera").glob("*.wav")]
    heard = {path.stem: wish for path in clips
             if (wish := sp.asked(real, _wav(path), print) or sp.called(real, _wav(path), print))}
    assert len(clips) >= 5 and not heard, heard


def test_weights_cut_short_are_not_read(real):
    """Обновление оборвалось на полпути — программа говорит об этом, а не падает."""
    (real / sp.MODEL).write_bytes((ROOT / sp.MODEL).read_bytes()[:-1])
    lines: list = []
    assert sp.asked(real, SECOND, lines.append) == () and lines[0].endswith("non-zero exit status 1.")
