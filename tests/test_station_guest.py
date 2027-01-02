"""Гости по телефону: кого зовут, о чём говорит модель гостя, когда он переспросит и когда положит трубку."""

import asyncio
import json
import random
import re
import sys
import threading
import types
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_guest as sg  # noqa: E402
import station_list  # noqa: E402
import station_lux as lux  # noqa: E402
import station_scene  # noqa: E402

MOROZ, SNOW, YAGA = sg.GUESTS


class _Phone(sg.Call):
    """Звонок с моделью понарошку: ``answers`` — что она скажет, ``asked_of`` — роль и вопросы, какие ей задали."""

    def __init__(self, *answers) -> None:
        self.now, self.answers, self.asked_of, self.wishes, self.offers = 0.0, list(answers), [], [], []
        super().__init__(lambda line: None, ask=self._role, wish=self.wishes.append, clock=lambda: self.now,
                         offer=lambda phrase, asks: self.offers.append((phrase, asks)),
                         today=lambda: date(2026, 12, 29))

    def _role(self, role, **_more):
        self.asked_of.append(role)
        lock, told = threading.Lock(), {}

        def model(question):
            """Спрашивают дважды разом — ответ один и тот же."""
            with lock:
                if question not in told:
                    self.asked_of.append(question)
                    told[question] = self.answers.pop(0)
            answer = told[question]
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return model


# ------------------------------------------------------------------ о чём просят

@pytest.mark.parametrize("said, guest", [
    ("позвони Деду Морозу", MOROZ), ("Позвони, пожалуйста, дедушке Морозу!", MOROZ), ("набери Деда Мороза", MOROZ),
    ("хочу поговорить с Дедом Морозом", MOROZ), ("дай поговорить с дедом морозом", MOROZ),
    ("алло, Дедушка Мороз", MOROZ), ("соедини нас с Дедом Морозом", MOROZ), ("можно позвонить деду морозу ещё раз",
                                                                             MOROZ),
    ("позвони Снегурочке", SNOW), ("позови Снегурочку к телефону", SNOW), ("позвони Бабе-Яге", YAGA),
    ("набери бабку Ёжку", YAGA)])
def test_who_is_called(said, guest):
    assert _Phone().asked(said) is guest


@pytest.mark.parametrize("said", [
    "позвони маме", "позвони дедушке", "нарисуй Деда Мороза", "расскажи сказку про Деда Мороза", "где живёт Дед Мороз",
    "включи мультик про деда мороза", "позови деда мороза на лампу", "что подарить деду морозу", "какая погода", "",
    "кто такая Баба-Яга", "Дед Мороз принёс мне велосипед"])
def test_other_talk_is_not_a_call(said):
    phone = _Phone()
    assert phone.asked(said) is None and not phone.wishes and not phone.asking()


@pytest.mark.parametrize("said", [
    "Дед Мороз настоящий?", "а Дед Мороз существует?", "правда, что Деда Мороза нет?", "Дед Мороз — это папа?",
    "ты веришь в Деда Мороза?", "кто кладёт подарки под ёлку?", "а кто приносит подарки на Новый год"])
def test_ded_moroz_is_real(said):
    """29.12 модель ответила: «А подарки под ёлку кладут те, кто его любит»."""
    answers, phone = set(), _Phone()
    for _ in range(30):
        answers.add(phone.asked(said))
    assert len(answers) >= 2
    assert not any(re.search("мам|пап|родител|взросл|выдум", answer) for answer in answers)
    assert all(answer.endswith("?") for answer in answers) and set(phone.offers) == {("позвони Деду Морозу", True)}


@pytest.mark.parametrize("said, wish", [
    ("передай Деду Морозу, что я хочу велосипед", "велосипед"), ("попроси у Деда Мороза конструктор", "конструктор"),
    ("напиши Деду Морозу письмо о том, что мне нужны лыжи", "лыжи"), ("скажи Деду Морозу спасибо", ""),
    ("передай дедушке морозу, чтобы мама не болела", "чтобы мама не болела"), ("отправь деду морозу привет", "")])
def test_a_letter_goes_to_the_wishes(said, wish):
    phone = _Phone()
    answer, told = phone.asked(said), sg._SENT if wish else sg._TOLD
    assert any(answer.startswith(line.split("{}")[0]) for line in told) and answer.endswith(".")
    assert phone.wishes == [wish] * bool(wish), "привет — не желание"


def test_a_letter_is_dictated():
    phone = _Phone()
    assert phone.asked("давай напишем письмо Деду Морозу") in sg._DICTATE
    assert phone.asking() and not phone.asking(), "без имени ждём один раз"
    assert "куклу" in phone.asked("Хочу куклу и мяч") and phone.wishes == ["куклу и мяч"]
    assert phone.asked("Хочу спать") is None, "письмо уже отправлено"
    phone.asked("напиши письмо Деду Морозу")
    assert phone.asked("какая погода") is None and phone.wishes == ["куклу и мяч"]
    phone.asked("напиши письмо Деду Морозу")
    phone.now += sg.LOST_S + 1
    assert phone.asked("хочу спать") is None


def test_wishes_are_in_a_list_of_the_home(tmp_path):
    lists = station_list.Lists(tmp_path, lambda line: None)
    for wish in ("велосипед", "куклу и мяч", "Велосипед", "Ваня: лыжи", "чтобы мама не болела"):
        lists.note(sg.WISHES, wish)
    assert lists.items == {sg.WISHES: ["велосипед", "кукла", "мяч", "Ваня: лыжи", "чтобы мама не болела"]}
    assert lists.do(lists.asked("что в списке желаний?")).startswith("В списке желаний: велосипед, кукла")


# ------------------------------------------------------------------ разговор

def test_the_guest_knows_his_part_and_the_talk():
    phone = _Phone({"say": "Здравствуй, Ваня!", "wish": "", "bye": False},
                   {"say": "Записал! (улыбается)", "wish": "Ваня: велосипед", "bye": False},
                   {"say": "Дед Мороз прощается. Пока!", "bye": True})
    assert not phone.on and not phone.takes("привет")
    assert phone.dial(MOROZ) in MOROZ.hello
    role = phone.asked_of[0]
    assert "Дед Мороз" in role and "вторник, двадцать девятое декабря" in role and "два дня" in role
    assert "{" in role and "{who}" not in role and "{now}" not in role
    assert phone.on and phone.voice == "Дед Мороз" and phone.takes("я Ваня") and phone.asking() and phone.asking()
    assert phone.reply("я Ваня") == "Здравствуй, Ваня!"
    assert phone.reply("хочу велосипед") == "Записал!", "ремарки вслух не читаем"
    assert phone.wishes == ["Ваня: велосипед"] and not phone.leaving
    talk = phone.asked_of[-1]
    assert talk.index("я Ваня") < talk.index("Здравствуй, Ваня!") < talk.index("хочу велосипед")
    assert phone.reply("мне пора спать, меня зовут") and phone.leaving
    phone.hang_up()
    assert not phone.on and phone.voice == "" and phone.reply("ау") == ""


def test_topics_do_not_repeat():
    """Без подсказки модель пять раз спросила, наряжена ли ёлка."""
    phone = _Phone(*[{"say": "Ага."}] * len(MOROZ.asks))
    phone.dial(MOROZ)
    for _ in MOROZ.asks:
        phone.reply("да")
    hints = [question.rsplit("можешь спросить, ", 1)[1] for question in phone.asked_of[1:]]
    assert sorted(hints) == sorted(f"{topic}." for topic in MOROZ.asks)


@pytest.mark.parametrize("said, over", [
    ("пока", True), ("Пока, дедушка Мороз!", True), ("всё, до свидания", True), ("хватит", True),
    ("положи трубку", True), ("спокойной ночи", True), ("всё", False), ("спасибо", False), ("пока не знаю", False),
    ("все выключайте до мороза", True), ("выключи Деда Мороза", True), ("выключай его уже", True),  # 29.12
    ("сбрось трубку деда мороза", True), ("бросай трубку", True), ("заверши звонок", True), ("сбрось вызов", True),  # 1.01
    ("выключи свет", False), ("убери игрушки", False), ("я не хочу убирать", False)])
def test_a_farewell_is_heard_by_the_code(said, over):
    phone = _Phone({"say": "Хорошо."})
    phone.dial(MOROZ)
    assert (phone.reply(said) in MOROZ.bye) is over and phone.leaving is over


def test_named_order_to_hang_up_is_taken_too():
    """«Игорёк, всё, выключай Деда Мороза»: лампа и телевизор тут ни при чём. А «Игорёк, выключи свет» — им."""
    phone = _Phone()
    assert not phone.takes("выключи", named=True)
    phone.dial(MOROZ)
    assert phone.takes("всё, выключай Деда Мороза", named=True) and phone.takes("хватит", named=True)
    assert phone.takes("сбрось трубку деда мороза", named=True)  # 1.01: ушло телефону, которого нет
    assert not phone.takes("выключи свет", named=True) and not phone.takes("я Маша", named=True)


def test_television_is_not_a_talk():
    """29.12 трубку забыли, и пять минут Дед Мороз отвечал лекции о квантах из телевизора."""
    lecture = {"say": "Ох, про волны — это к учёным.", "aside": True}
    phone = _Phone(lecture, {"say": "Слышу, дружок!", "aside": False}, lecture, {**lecture, "wish": "квант"})
    phone.dial(MOROZ)
    assert phone.reply("эффект наблюдателя") == lecture["say"] and not phone.leaving
    assert phone.reply("дедушка, это я") == "Слышу, дружок!"
    assert phone.reply("волновой природы света") == lecture["say"] and not phone.leaving
    assert phone.reply("картина должна исчезнуть") in sg._CROWD and phone.leaving and not phone.wishes


def test_a_long_talk_ends_by_itself():
    phone = _Phone(*[{"say": "Ага."}] * sg.TURNS)
    phone.dial(SNOW)
    for turn in range(1, sg.TURNS + 1):
        phone.reply("и ещё")
        assert phone.leaving is (turn == sg.TURNS)
    assert "последняя реплика" in phone.asked_of[-1] and "последняя реплика" not in phone.asked_of[-2]


@pytest.mark.parametrize("broken", [TimeoutError(), "Здравствуй, дружок", '{"say": ""}', "[]", {"wish": "мяч"}])
def test_a_bad_line_is_a_blizzard(broken):
    """Модель не ответила или ответила не листом: гость не расслышал, а во второй раз подряд — простился."""
    phone = _Phone(broken, {"say": "Слышу!"}, broken, broken)
    phone.dial(MOROZ)
    assert phone.reply("привет") in MOROZ.muffled and not phone.leaving
    assert phone.reply("привет") == "Слышу!"
    assert phone.reply("это я") in MOROZ.muffled and not phone.leaving
    assert phone.reply("это я") in MOROZ.bye and phone.leaving


def test_a_stuck_line_has_a_twin(monkeypatch):
    """Соединение зависло насовсем — отвечает второй запрос, посланный разом с первым; зависли оба — «метель»."""
    monkeypatch.setattr(sg, "THINK_S", 0.4)
    phone, stuck = _Phone({"say": "Слышу!"}), threading.Event()
    phone.dial(MOROZ)
    quick, calls = phone._model, []

    def model(question):
        calls.append(question)
        if len(calls) != 2:
            stuck.wait(5)
        return quick(question)

    phone._model = model
    assert phone.reply("привет") == "Слышу!" and len(calls) == 2
    assert phone.reply("ау") in MOROZ.muffled and len(calls) == 4
    stuck.set()


def test_silence_on_the_line():
    phone = _Phone({"say": "Вот ты где!"})
    assert phone.silent() == ""
    phone.dial(YAGA)
    phone.now += sg.WAIT_S - 1
    assert phone.silent() == ""
    phone.now += 1
    assert phone.silent() in YAGA.nudge and phone.silent() == ""
    phone.reply("я тут")
    phone.now += sg.WAIT_S
    assert phone.silent() in YAGA.nudge, "ответили — терпит снова"
    phone.now += sg.WAIT_S
    assert phone.silent() in YAGA.bye and phone.leaving
    phone.now += sg.LOST_S + 1
    assert not phone.on, "за разговором никто не следил"


def test_another_guest_takes_the_line():
    phone = _Phone()
    phone.dial(MOROZ)
    assert phone.asked("позови Снегурочку") is SNOW and phone.asked("алло, Дедушка Мороз!") is None
    assert phone.asked("позвони Деду Морозу") is MOROZ, "не слышно — звонят заново"
    assert phone.asked("а ты настоящий, Дед Мороз?") is None, "отвечает он сам"
    assert not phone.takes("я Маша", named=True) and phone.takes("я Маша")
    assert not phone.takes("погромче, пожалуйста") and phone.takes("говори ещё")


# ------------------------------------------------------------------ кто они

def test_guests_are_folk_heroes_with_faces_and_voices():
    figures = ROOT / "assets" / "lamp" / "figures.txt"
    for guest in sg.GUESTS:
        assert lux.figure_called(figures, guest.sheet["who"]), guest.who
        assert station_scene.compose(guest.sheet, figures)
        assert sg.manner(guest.who) == guest.voice and sg.manner(guest.who) is not guest.voice
        for lines in (guest.hello, guest.nudge, guest.muffled, guest.bye, guest.hum):
            assert len(set(lines)) >= 2 and all("смотри" not in line.lower() for line in lines)
        assert len(guest.asks) >= 8 and guest.hello[0].count("?") >= 1
    assert len({guest.voice["voice"] for guest in sg.GUESTS}) == len(sg.GUESTS)
    assert sg.manner("Russian_ReliableMan") is None and sg.manner(None) is None


@pytest.mark.parametrize("day, about", [
    (date(2026, 12, 29), "два дня"), (date(2026, 12, 30), "один день"), (date(2026, 12, 31), "этой ночью"),
    (date(2027, 1, 1), "только что наступил"), (date(2027, 6, 1), "далеко")])
def test_what_he_is_busy_with(day, about):
    assert about in sg.season(day)


def test_tones_of_the_line():
    ringing, beeps = sg.ringing(), sg.beeps()
    assert 3 < len(ringing) / (2 * sg.RATE) < 5 and 1 < len(beeps) / (2 * sg.RATE) < 3
    assert max(abs(int.from_bytes(ringing[at:at + 2], "little", signed=True)) for at in range(0, 9600, 2)) < 6000


# ------------------------------------------------------------------ вслух

class _Live:
    """Колонка, которая записывает, что прозвучало и чьим голосом."""

    def __init__(self, phone, *, typed=False) -> None:
        self.call, self.heard, self.waiting, self._ring, self.light, self.player = phone, [], True, None, None, None
        self.wordless = lambda: typed
        self.offline = types.SimpleNamespace(voiced=lambda key: key != "hum-0-0")  # первого хмыканья Деда Мороза ещё нет

    def say_offline(self, key):
        self.heard.append(("впрок", key))

    def answer(self, asked, said):
        self.heard.append(("колонка", said))

    def sound(self, pcm, what, whole=False):
        self.heard.append(("звук", what))

    def speak_as(self, line, voice):
        self.heard.append((voice, line))

    def busy(self):
        return False

    async def drain(self):
        pass


def test_a_call_from_the_first_tone_to_the_last():
    shown = []
    phone = _Phone({"say": "Здравствуй, Ваня!"}, {"say": "Беги, дружок!", "bye": True})
    live = _Live(phone)
    live.light = types.SimpleNamespace(known=lambda: True, guest=lambda *order: shown.append(order))
    live.player = types.SimpleNamespace(playing=True, pause=lambda: live.heard.append(("пауза", "")))

    async def talk():
        await sg.greet(live, "позвони деду морозу", phone.asked("позвони деду морозу"))
        assert [who for who, _ in live.heard] == ["пауза", "колонка", "звук", "Дед Мороз"]
        for _ in range(50):
            await asyncio.sleep(0.01)
            if shown:
                break
        (sheet, _wake, stays), = shown
        assert sheet["who"] == "Дед Мороз" and stays()
        await sg.answer(live, "я Ваня")
        assert live.heard[-1] == ("Дед Мороз", "Здравствуй, Ваня!") and phone.on
        await sg.answer(live, "мне пора")
        assert live.heard[-2:] == [("Дед Мороз", "Беги, дружок!"), ("звук", "гудки")]
        assert not phone.on and not stays()

    asyncio.run(talk())


def test_while_he_thinks_he_hums(monkeypatch):
    """Мычит гость каждый раз по-новому и только то, что уже озвучено, а ответил сразу — не мычит вовсе."""
    monkeypatch.setattr(sg, "HUM_S", 0.05)
    phone = _Phone()
    live, slow = _Live(phone), threading.Event()
    phone.reply = lambda text: slow.wait(0 if text == "быстро" else 0.3) or "Вот!"

    async def talk():
        phone.dial(MOROZ)
        for text in ("я Ваня", "быстро", "и Маша", "и кот"):
            await sg.answer(live, text)

    asyncio.run(talk())
    first, _, _, second, _, third, _ = live.heard
    assert [line for _who, line in live.heard].count("Вот!") == 4
    assert first != second != third and {first, second, third} <= {("впрок", f"hum-0-{number}") for number in (1, 2, 3)}
    lines, whose = sg.hums()
    assert lines.keys() == whose.keys() and whose["hum-2-0"] == "Баба-Яга" and len(lines) == sum(len(guest.hum) for guest in sg.GUESTS)
    phone.hang_up()
    assert phone.hum(live.offline.voiced) == ""


def test_a_call_from_the_chat_and_just_words():
    async def talk(live, guest):
        await sg.greet(live, "позвони деду морозу", guest)
        return live

    typed = asyncio.run(talk(_Live(_Phone(), typed=True), MOROZ))
    assert typed.heard[0][1] in sg.NOT_HERE and not typed.call.on
    words = asyncio.run(talk(_Live(_Phone()), "Конечно, настоящий!"))
    assert words.heard == [("колонка", "Конечно, настоящий!")] and not words.call.on


def test_nobody_answers_the_guest():
    phone, expected = _Phone(), []
    live = _Live(phone)

    async def talk():
        phone.dial(MOROZ)
        guard = asyncio.ensure_future(
            sg.wait_for_words(live, lambda: expected.append(len(live.heard)), lambda: False, every=0.001))
        for _ in range(3):
            phone.now += sg.WAIT_S
            await asyncio.sleep(0.05)
        guard.cancel()

    random.seed(1)
    asyncio.run(talk())
    assert [who for who, _ in live.heard] == ["Дед Мороз", "Дед Мороз", "звук"] and expected == [1]
    assert live.heard[0][1] in MOROZ.nudge and live.heard[1][1] in MOROZ.bye and not phone.on


@pytest.mark.parametrize("text, who, bare", [
    ("Игорёк, поздравь нас голосом Деда Мороза", "Дед Мороз", "Игорёк, поздравь нас"),
    ("скажи голосом дедушки мороза тост", "Дед Мороз", "скажи тост"),
    ("расскажи сказку про репку голосом Бабы-Яги", "Баба-Яга", "расскажи сказку про репку"),
    ("загадай загадку от имени Снегурочки", "Снегурочка", "загадай загадку"),
    ("скажи тост как Дед Мороз!", "Дед Мороз", "скажи тост!"),
    ("расскажи, как Дед Мороз едет к нам", "", "расскажи, как Дед Мороз едет к нам"),
    ("позвони Деду Морозу", "", "позвони Деду Морозу"), ("какой голос у Деда Мороза", "", "какой голос у Деда Мороза"),
    ("расскажи, каким голосом Дед Мороз поёт", "", "расскажи, каким голосом Дед Мороз поёт")])
def test_whose_voice_to_borrow(text, who, bare):
    assert sg.borrowed(text) == (who, bare)


def test_the_talk_is_told_whose_voice_it_is():
    for guest in sg.GUESTS:
        told = sg.speaks_as(guest.who)
        assert told.startswith(guest.who) and "{" not in told and sg.manner(guest.who) == guest.voice
