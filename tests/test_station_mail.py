"""Письма бригаде и от неё: какими словами, когда звучат вслух и что остаётся на диске."""

import asyncio
import json
import os
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_setup as ss  # noqa: E402
import station_mail  # noqa: E402
from station_mail import (BY_HAND, BY_HAND_MOST, DRAFT_S, LETTERS_MOST, MOST, NEAR_S, REPLY_S, TIMES,  # noqa: E402
                          Mail, Order, asked, whom_of)

#: Кто живёт дома: их вписывают на странице «Телеграм».
FAMILY = ("Папа", "Юля", "Андрей", "Ия")


@pytest.mark.parametrize("phrase, to, text", [
    ("Передай Кульману, что пылесос опять застрял", "Кульман", "пылесос опять застрял"),
    ("пожалуйста, передай Лоцману спасибо", "Лоцман", "спасибо"),
    ("скажи Клоду Вектору пусть проверит приставку", "Бригада", "пусть проверит приставку"),
    ("напиши сообщение Стапелю: когда обновление?", "Стапель", "когда обновление?"),
    ("спроси у Грома, когда будет рисовалка", "Гром", "Спрашивает: когда будет рисовалка"),
    ("спроси у гроба что еще надо потестировать", "Гром", "Спрашивает: что еще надо потестировать"),  # 29.12
    ("передай бригаде, что всё работает", "Бригада", "всё работает"),
    ("Скажи клоду, что приставка включена", "Бригада", "приставка включена"),
    ("передай клод вектору привет", "Бригада", "привет"),
    # до v0.14.1 это была жалоба в открытый GitHub, а сказанному дома там не место
    ("передай разработчикам, что ты глухой", "Бригада", "ты глухой"),
    ("передай разработчику чтобы он включил интернет", "Бригада", "чтобы он включил интернет"),
    ("сообщи ребятам из бригады, что я уехал", "Бригада", "я уехал"),
    # имя расслышано не в точности
    ("передай громму, что сказка понравилась", "Гром", "сказка понравилась"),
    ("скажи Культману: включаю телевизор", "Кульман", "включаю телевизор"),
    ("передай Селезню, что сервопривод нашёлся", "Селезень", "сервопривод нашёлся"),
    ("спроси у селезня, где паяльник", "Селезень", "Спрашивает: где паяльник"),
    ("передай степелю спасибо", "Стапель", "спасибо"), ("напиши лацману привет", "Лоцман", "привет"),
    ("передай Бурану, что лунная походка понравилась", "Буран", "лунная походка понравилась"),
    ("спроси у Вольфрама, когда поедет робот", "Вольфрам", "Спрашивает: когда поедет робот"),
    ("скажи волфраму спасибо", "Вольфрам", "спасибо"), ("напиши Кортику: экран светится", "Кортик", "экран светится"),
    ("спроси у Рентгена, готово ли", "Рентген", "Спрашивает: готово ли"),
    # так услышали облака фразы, сказанные голосами Яндекса, 28.12.2026
    ("скажи лотсману, пусть проверит робота.", "Лоцман", "пусть проверит робота."),
    ("спросил Кульмана, когда будет готово.", "Кульман", "Спрашивает: когда будет готово."),
    # дома 28.12.2026: первое ушло лампе и стало рисунком, второе — в открытый GitHub
    ("еще передай их бригаде разработчикам что в телефоне нельзя рисовать на всей лампе только на половинке", "Бригада",
     "в телефоне нельзя рисовать на всей лампе только на половинке"),
    ("жалоба разработчикам почему нельзя на всей поверхности лампы рисовать", "Бригада",
     "почему нельзя на всей поверхности лампы рисовать"),
    ("передай пожалуйста ещё нашим разработчикам, что лампа мигает", "Бригада", "лампа мигает"),
    ("а ещё передай разработчикам колонки спасибо", "Бригада", "спасибо"),
    ("можешь передать бригаде разработчиков, что звук тихий?", "Бригада", "звук тихий?"),
    ("передай разработчикам: лампы не хватает", "Бригада", "лампы не хватает"),
    ("вопрос Грому: когда будет рисовалка", "Гром", "Спрашивает: когда будет рисовалка")])
def test_a_letter_is_told_by_its_words(phrase, to, text):
    assert asked(phrase) == Order("send", to, text)


@pytest.mark.parametrize("phrase, text", [
    ("попроси разработчиков сделать гарнитуру", "сделать гарнитуру"),
    ("просьба к разработчикам: во время музыки с телефона должна быть возможность звонить",
     "во время музыки с телефона должна быть возможность звонить"),
    ("у меня просьба к разработчикам сделать гарнитуру", "сделать гарнитуру"),
    ("у меня вопрос к разработчикам, когда будет гарнитура?", "Спрашивает: когда будет гарнитура?"),
    ("у меня есть предложение для разработчиков: сделать потише", "сделать потише"),
    ("есть идея для разработчиков, пусть колонка умеет свистеть", "пусть колонка умеет свистеть"),
    ("запиши для разработчиков, что нужен подкаст про китайский", "нужен подкаст про китайский"),
    ("запиши разработчикам, что звук тихий", "звук тихий"),
    ("запиши просьбу к разработчикам добавить подкаст", "добавить подкаст"),
    ("оставь сообщение разработчикам, что ты глохнешь", "ты глохнешь"),
    ("передай моё пожелание разработчикам сделать потише", "сделать потише"),
    ("передай своему создателю, что громкость скачет", "громкость скачет"),
    ("передай программистам, что громкость скачет", "громкость скачет"),
    ("передай тем, кто тебя делает, что громкость скачет", "громкость скачет"),
    ("напиши в техподдержку, что громкость скачет", "громкость скачет"),
    ("поставь задачу бригаде сделать гарнитуру", "сделать гарнитуру"),
    ("пусть разработчики сделают гарнитуру", "пусть разработчики сделают гарнитуру"),
    ("хочу, чтобы разработчики добавили подкаст", "хочу, чтобы разработчики добавили подкаст"),
    ("разработчики, сделайте потише", "разработчики, сделайте потише"),
    ("разработчикам передай, что громкость скачет", "громкость скачет"), ("а разработчикам привет", "привет"),
    ("скажи спасибо разработчикам за лампу", "спасибо за лампу"), ("поблагодари от нас всех создателей", "спасибо"),
    ("вопрос к разработчикам", ""), ("запиши для разработчиков", "")])
def test_a_letter_to_the_whole_crew_begins_with_any_words(phrase, text):
    """До 27.12 «просьба к разработчикам…» оседала в памяти дома: ему отвечали «передано», а бригада их не видела."""
    assert asked(phrase) == Order("send", "Бригада", text)


@pytest.mark.parametrize("phrase", [
    "кто твои разработчики", "сколько у тебя разработчиков", "как передать что-нибудь разработчикам",
    "разработчики молодцы", "скажи: программисты тоже люди", "скажи, разработчики тебя любят?",
    "почему разработчики не сделали гарнитуру", "напомни передать разработчикам, что громкость скачет",
    "запомни: разработчики любят пиццу", "есть вопросы к разработчикам", "игра для разработчиков",
    "а для программистов?", "скажи что-нибудь в поддержку Спартака", "поддержку",
    # бригада бывает и строительной, и из кино
    "запиши: бригада приедет в среду", "запиши бригаду на среду", "запиши бригаде аванс пять тысяч",
    "запиши в список молоко для бригады", "поставь бригаду", "поставь музыку из бригады", "бригада"])
def test_a_talk_about_the_crew_is_not_a_letter_to_it(phrase):
    assert asked(phrase, "Гром", FAMILY) is None


@pytest.mark.parametrize("phrase, to, text", [
    ("передай папе то что он молодец", "Папа", "он молодец"), ("скажи папе, что ужин готов", "Папа", "ужин готов"),
    ("скажи папе чтобы он купил хлеба", "Папа", "чтобы он купил хлеба"), ("скажи папе: я дома", "Папа", "я дома"),
    ("спроси у папы, когда он приедет", "Папа", "Спрашивает: когда он приедет"),
    ("передай Юле, что я дома", "Юля", "я дома"), ("спроси у Юли, где ключи", "Юля", "Спрашивает: где ключи"),
    ("напиши Андрею: купи хлеба", "Андрей", "купи хлеба"),
    ("попроси папу купить хлеба", "Папа", "купить хлеба"),
    ("вопрос к папе, когда он приедет", "Папа", "Спрашивает: когда он приедет"),
    ("передай большой привет папе", "Папа", "большой привет"), ("Передай, пожалуйста, привет Юле", "Юля", "привет"),
    ("передай привет от нас Андрею", "Андрей", "привет от нас")])
def test_a_letter_goes_to_those_who_live_here(phrase, to, text):
    """Кого вписали на странице, тому и письмо; не вписали — это не письмо, разве что родному."""
    assert asked(phrase, family=FAMILY) == Order("send", to, text)
    assert (asked(phrase) or Order("absent")).do == "absent"


@pytest.mark.parametrize("phrase, whom", [
    ("передай маме, что я дома", "Маме"), ("передай привет бабушке", "Бабушке"),
    ("напиши тёте, что мы приехали", "Тёте"), ("отправь сестре сообщение про ёлку", "Сестре"),
    ("передай мамуле что я поел", "Маме")])
def test_a_relative_without_a_chat_is_told_about(tmp_path, phrase, whom):
    """29.12 модель на «передай маме, что я дома» ответила: «Скажи просто: передай маме, что я дома»."""
    mail = Mail(tmp_path, lambda line: None)
    order = mail.asked(phrase)
    assert order.do == "absent" and mail.do(order).startswith(f"{whom} написать пока не могу")
    mail.family = ("Папа",)
    said = mail.do(mail.asked(phrase))
    assert said.startswith(f"{whom} написать не могу: в моём чате") and "Телеграм" in said
    assert not json.loads((tmp_path / "mail.json").read_text(encoding="utf-8"))["out"] if (
        tmp_path / "mail.json").exists() else True


@pytest.mark.parametrize("phrase", ["скажи маме спокойной ночи", "скажи папе, что ужин готов", "передай маме",
                                    "спроси у бабушки рецепт", "расскажи маме сказку", "передай соль папе"])
def test_he_may_be_in_the_room(phrase):
    """«Скажи маме…» — может, мама рядом: ответит модель."""
    assert asked(phrase) is None


@pytest.mark.parametrize("name, whom", [
    ("Папа", "папе"), ("Мама", "маме"), ("Юля", "Юле"), ("Мария", "Марии"), ("Андрей", "Андрею"), ("Кирилл", "Кириллу"),
    ("Игорь", "Игорю"), ("Марко", "Марко"), ("Дядя", "дяде"), ("Sam", "Sam")])
def test_whom_a_letter_is_for(name, whom):
    assert whom_of(name) == whom


@pytest.mark.parametrize("phrase, text", [
    ("ответь ему, что да, проверяй", "да, проверяй"), ("ответь: давай", "давай"), ("ответь, что согласен", "согласен"),
    ("передай ему спасибо", "спасибо")])
def test_a_reply_goes_to_the_one_who_wrote(phrase, text):
    assert asked(phrase, "Гром") == Order("send", "Гром", text) and asked(phrase) is None


@pytest.mark.parametrize("phrase", ["есть ли письма?", "прочитай сообщения", "что пишет Кульман", "кто мне писал",
                                    "повтори последнее сообщение", "нет ли новых писем", "пришло ли письмо от Грома",
                                    "письма есть?", "Письма!", "что мне написали?", "мне кто-нибудь писал?",
                                    "а что Кульман ответил?", "что нового от Кульмана?", "есть что-нибудь от Грома?",
                                    "что ответили разработчики?", "есть новости от разработчиков?"])
def test_letters_are_read_when_asked_for(phrase):
    assert asked(phrase) == Order("read")


@pytest.mark.parametrize("phrase", [
    "скажи ребятам, что ужин готов", "скажи папе спокойной ночи", "скажи папе привет", "что подарить папе",
    "передай привет",
    "скажи громче", "ответь на вопрос", "что писал Пушкин", "сколько весит письмо", "скажи, кто такой Громыко",
    "скажи гному, что пора спать", "передай лектору конспект", "скажи громко привет", "что нового", "какие новости",
    "расскажи сказку, где есть письмо", "напиши письмо Деду Морозу", "удали письма", "что ты мне сказал", "был гром?",
    "что пишешь", "какие бывают письма", "сообщения об ошибках", "что мне передать маме", "жалоба на громкий звук",
    "вопрос такой: где живут киты", "скажи ещё раз", "ещё передай привет",
    "скажи котик мяу", "передай тортик бабушке", "скажи барану, чтобы он ушёл", "расскажи, что такое буран",
    "расскажи про гром", "скажи для папы стих", "попроси маму почитать мне", "вопрос к знатокам: где живут киты", ""])
def test_the_rest_is_not_a_letter(phrase):
    """«Ребятам» — это домашним. И папа, если с ним прощаются на ночь, рядом: сказать надо вслух."""
    assert asked(phrase, "Гром", FAMILY) is None


# ------------------------------------------------------------------ ящик


class _Home:
    """Колонка с часами: ``now`` — секунды."""

    def __init__(self, base: Path) -> None:
        self.base, self.now, self.lines = base, 10_000.0, []
        self.mail = self.again()

    def again(self) -> Mail:
        """Колонку перезапустили."""
        return Mail(self.base, self.lines.append, clock=lambda: self.now)

    def say(self, text: str) -> str:
        order = self.mail.asked(text)
        return self.mail.do(order) if order else ""

    def due(self, hour: int = 12, busy: bool = False, playing: bool = False) -> str:
        """Что звучит: слова подряд, запись голоса — в скобках."""
        return " ".join(f"[{line}]" if sound else line for line, sound in self.mail.due(hour, busy, playing))


@pytest.fixture
def home(tmp_path):
    return _Home(tmp_path)


def test_a_letter_waits_for_the_crew(home):
    assert home.say("передай Кульману, что пылесос застрял") == "Передал Кульману: пылесос застрял"
    assert home.say("передай бригаде спасибо") == "Передал бригаде: спасибо"
    assert home.say("спроси у Грома, когда будет готово?") == "Спросил: когда будет готово?"
    first, second, asks = home.again().box()["letters"]
    assert asks["text"] == "Спрашивает: когда будет готово?"
    assert (first["to"], first["text"], first["at"]) == ("Кульман", "пылесос застрял", 10_000)
    assert home.mail.box(first["id"])["letters"] == [second, asks]
    assert "«пылесос застрял»" in home.lines[0]  # кавычки: из журнала с жалобой слова вырежут
    assert os.name == "nt" or (home.base / "mail.json").stat().st_mode & 0o777 == 0o600


def test_the_model_writes_what_the_code_did_not_take(home):
    """«Надо бы твоим разработчикам научить тебя свистеть»: слова вольные, а письмо — то же."""
    stand, writer = types.SimpleNamespace(tools=types.SimpleNamespace()), []
    name, *_rest = station_mail.tool_row()
    station_mail.install_tool(stand, home.mail, lambda: "".join(writer))
    write = getattr(stand.tools, f"_t_{name}")
    assert write({"text": "научить  тебя свистеть"}) == (
        True, {"status": "done", "say": "Передал бригаде: научить тебя свистеть"})
    assert write({"text": "спасибо", "to": "Бурану"})[1]["say"] == "Передал Бурану: спасибо"
    writer.append("Папа")
    assert write({"text": "как дела", "to": "Васе"})[1]["say"] == "Передал бригаде: как дела"
    assert [(row["to"], row.get("from")) for row in home.mail.box()["letters"]] == [
        ("Бригада", None), ("Буран", None), ("Бригада", "Папа")]
    writer.clear()
    assert write({"text": " "})[1]["say"] == "Что передать бригаде?" and home.mail.asking()


def test_old_wishes_leave_the_memory_of_the_home(home):
    """26.12 «просьба к разработчикам…» осела в памяти: бригада её не видела, а модель отвечала «уже передано»."""
    kept = ["Просьба к разработчикам: найти подкаст про китайский язык.", "На даче две кошки",
            "Просьба к разработчикам: у колонки нет гарнитуры.", "Любимая просьба детей: сказка", "Кота зовут Батон"]
    memory = types.SimpleNamespace(facts=lambda: [{"fact": fact} for fact in kept], outdate=lambda fact: kept.remove(fact))
    assert station_mail.post_old_wishes(memory, home.mail) == 2
    assert kept == ["На даче две кошки", "Любимая просьба детей: сказка", "Кота зовут Батон"]
    assert [(row["to"], row["text"]) for row in home.mail.box()["letters"]] == [
        ("Бригада", "у колонки нет гарнитуры."), ("Бригада", "найти подкаст про китайский язык.")]
    assert station_mail.post_old_wishes(memory, home.mail) == 0


@pytest.mark.parametrize("phrase", ["передай Кульману", "напиши письмо Кульману.", "передай Кульману, что",
                                    "скажи Кульману то что", "передай Кульману чтобы", "спроси у Кульмана, когда"])
def test_a_letter_without_words_is_asked_about(home, phrase):
    assert home.say(phrase) == "Что передать Кульману?" and home.mail.box()["letters"] == [] and home.mail.asking()


@pytest.mark.parametrize("phrase", ["чтобы он включил Маше интернет", "включи Маше интернет", "я поел", "что на ужин?"])
def test_what_is_said_after_the_question_is_the_letter(home, phrase):
    """28.12, 13:18: «передай папе» — «что передать? скажи одной фразой…». Ребёнок начинал с имени заново."""
    home.mail.family = FAMILY
    home.say("передай папе")
    order = home.mail.asked(phrase, called=False)
    assert home.mail.do(order) == f"Передал папе: {phrase}" and not home.mail.asking()
    assert home.mail.asked(phrase, called=False) is None  # второй раз — уже не письмо


@pytest.mark.parametrize("phrase", ["ничего", "не надо", "Да забудь!", "ничего не надо, спасибо", "я передумал"])
def test_never_mind(home, phrase):
    home.say("передай Кульману")
    assert home.say(phrase) == "Хорошо, не передаю." and home.mail.box()["letters"] == []
    home.say("передай Кульману")
    assert home.say("ничего страшного, само прошло").startswith("Передал Кульману: ничего страшного")


def test_the_question_is_not_answered_by_something_else(home):
    home.mail.family = FAMILY
    home.say("передай папе")
    assert home.mail.asked("включи музыку", called=True) is None and not home.mail.asking()  # позвали и просят о другом
    home.say("передай папе")
    assert home.mail.asked("я скоро", "Юля") is None and home.mail.asking()  # это пишут из чата, а спрашивали дома
    home.now += DRAFT_S
    assert home.mail.asked("я поел", called=False) is None and not home.mail.asking()


def test_who_writes_from_the_chat_is_not_near(home):
    """Дома никого: чужое письмо не читают вслух, хотя колонке только что писали."""
    home.mail.arrive("Кульман", "Приставка готова")
    home.mail.asked("который час", "Папа")
    assert home.due() == ""
    home.say("который час")
    home.mail.arrive("Кульман", "Проверь приставку", again=10)
    assert "Проверь приставку" in home.due() and home.mail.asked("ладно", "Папа") is None  # и отвечают не из чата


def test_a_letter_goes_with_the_voice(home):
    home.mail.family = FAMILY
    home.mail.do(home.mail.asked("передай папе, что я поел"), sound=b"ate")
    home.mail.do(home.mail.asked("передай Кульману спасибо"), sound=b"thanks")
    first, second = home.mail.letters_to("Папа", 0)[0]["id"], home.mail.box()["letters"][0]["id"]
    assert home.mail.sound(first) == b"ate" and home.mail.sound(second) == b""  # бригаде — словами
    home.mail.delivered(first)
    assert home.mail.sound(first) == b""  # отдали — и забыли


def test_a_voice_from_the_chat_sounds_itself(home):
    home.mail.family = FAMILY
    home.mail.arrive("Папа", "еду домой", urgent=True, sound=b"voice")
    home.mail.arrive("Папа", "купил хлеб", urgent=True)
    assert home.mail.due(12, False, False) == [
        ("Папа передаёт:", b""), ("еду домой", b"voice"), ("Папа передаёт: купил хлеб.", b"")]
    home.mail.arrive("Папа", "Ночью записал", urgent=True, sound=b"voice")
    assert home.due(hour=23) == "" and home.again().due(12, False, False)[0][0] == "Папа передаёт: Ночью записал."


def test_recordings_do_not_fill_the_memory(home, monkeypatch):
    home.mail.family = FAMILY
    monkeypatch.setattr(station_mail, "SOUNDS_MOST", 25)
    for number in range(4):
        home.mail.arrive("Папа", f"письмо {number}", sound=bytes(10))
    assert sorted(home.mail._sounds) == [3, 4]


def test_theirs_is_said_when_somebody_is_near(home):
    home.mail.arrive("Кульман", "Приставка готова.")
    assert home.due() == ""  # дома, может, никого
    home.say("который час")
    assert home.due(busy=True) == home.due(hour=3) == home.due(hour=21) == ""
    assert home.due() == "Кульман передаёт: Приставка готова." and home.due() == ""
    assert home.mail.box()["sent"][0]["told"] == 10_000
    assert home.again().due(12, False, False) == []  # после перезапуска второй раз не читает


def test_after_a_tale_it_waits_for_a_word(home):
    """Под сказку засыпают: кончилась — колонка молчит, пока с ней не заговорят."""
    home.say("включи сказку")
    home.mail.arrive("Гром", "Рисовалка готова")
    assert home.due(playing=True) == home.due() == ""
    home.say("который час")
    assert home.due() == "Гром передаёт: Рисовалка готова."


def test_nobody_near_for_long_is_nobody(home):
    home.say("который час")
    home.now += NEAR_S + 1
    home.mail.arrive("гром", "Рисовалка готова")
    assert home.due() == ""


def test_an_urgent_one_does_not_wait_but_the_night_is_the_night(home):
    home.mail.arrive("Стапель", "Выключаю робота", urgent=True)
    assert home.due(hour=23, playing=True) == ""
    assert home.due(playing=True) == "Стапель передаёт: Выключаю робота."


def test_one_of_them_writes_home_and_is_answered(home):
    """Кто не дома, пишет в чат с колонкой: «Суп на балконе» — «ответь ему, что съел»."""
    home.mail.family = FAMILY
    home.mail.arrive("папа", "Суп на балконе, разогрей", urgent=True)
    assert home.due() == "Папа передаёт: Суп на балконе, разогрей."
    assert home.say("ответь ему, что уже съел") == "Передал папе: уже съел"
    assert [row["text"] for row in home.mail.letters_to("Папа", 0)] == ["уже съел"]
    assert home.mail.letters_to("Папа", 2) == home.mail.letters_to("Юля", 0) == []


def test_the_crew_does_not_see_what_they_write_each_other(home):
    home.mail.family = FAMILY
    home.mail.arrive("папа", "Скоро буду")
    home.say("передай папе, что скучаю")
    home.say("передай Кульману спасибо")
    assert [row["text"] for row in home.mail.box()["letters"]] == ["спасибо"] and home.mail.box()["sent"] == []
    assert home.lines[:2] == ["✉ письмо от «Папа»: 10 букв", "✉ письмо «папе»: «скучаю»"]  # имена — тоже в кавычках


def test_the_crew_writes_to_the_owner_in_his_chat(home):
    """Дело не к домашним, а к хозяину: вслух его не читают."""
    home.mail.family = FAMILY
    row = home.mail.arrive("Гром", "Колонку обновить сегодня?", to="папе")
    home.say("который час")
    assert home.due() == "" and home.say("есть письма?") == "Писем нет." and home.mail.shown() == []
    assert home.mail.letters_to("Папа", 0) == [row] and home.mail.box()["sent"] == [row] and row["told"] == 0
    home.now += 5
    home.mail.delivered(row["id"])
    assert home.again().box()["sent"][0]["told"] == 10_005 and home.mail.box()["letters"] == []
    home.mail.write("Гром", "Давай", "Папа")
    assert [(one["from"], one["text"]) for one in home.mail.box()["letters"]] == [("Папа", "Давай")]
    for nobody in ("Кульман", "Петя"):
        with pytest.raises(ValueError, match="Папа, Юля"):
            home.mail.arrive("Гром", "Привет", to=nobody)


def test_what_is_dictated_from_the_chat_is_signed(home):
    order = home.mail.asked("передай Кульману, что всё работает")
    assert home.mail.do(order, "Папа") == "Передал Кульману: всё работает"
    assert home.mail.box()["letters"][0]["from"] == "Папа"


def test_a_letter_to_the_one_without_a_chat_waits(home):
    home.mail.family, home.mail.reached = FAMILY, lambda name: name == "Папа"
    assert home.say("передай папе спасибо") == "Передал папе: спасибо"
    assert home.say("передай Юле спасибо") == "Записал. Юля прочтёт это, когда откроет чат со мной."
    assert home.say("передай Юле") == "Что передать Юле?"


ASKS = "Кульман передаёт: Проверь приставку. Что ответить Кульману? Говори сразу, звать меня не нужно."


def test_a_letter_that_waits_for_an_answer_is_said_again(home):
    """28.12 хозяин просил звать сына, пока не услышит: повторяем раз в десять минут, но не без конца и не ночью."""
    home.mail.arrive("Кульман", "Проверь приставку", again=10)
    assert home.due() == ASKS and home.due() == ""  # срочное: звали не того, кто рядом
    home.now += 600
    assert home.due(busy=True) == home.due(hour=22) == ""
    said = [home.due()]
    assert said == [ASKS.replace("передаёт", "передаёт ещё раз")]
    for _ in range(10):
        home.now += 600
        said.append(home.due())
    assert sum(map(bool, said)) == TIMES - 1 and home.mail.box()["sent"][0]["times"] == TIMES


@pytest.mark.parametrize("phrase", ["я не знаю, где пульт", "сейчас сделаю", "какую приставку?", "да", "потом"])
def test_while_it_listens_whatever_is_said_is_the_answer(home, phrase):
    home.mail.arrive("Кульман", "Проверь приставку", again=10)
    home.due()
    assert home.mail.listen(12)
    assert home.say(phrase) == f"Передал Кульману: {phrase}"
    assert home.mail.box()["letters"][-1]["text"] == phrase and home.mail.box()["sent"][0]["answered"] == 10_000
    home.now += 600
    assert home.due() == "" and not home.mail.listen(12) and home.say(phrase) == ""


@pytest.mark.parametrize("phrase, answer", [
    ("я всё сделал", True), ("Приставка не работает", True), ("ладно", True), ("не получается", True),
    ("я её перезагрузила, интернет есть", True), ("сейчас иду", True), ("какая сейчас погода", False), ("да", False),
    ("хочу сказку", False), ("как её перезагрузить, я не могу понять", False), ("громче", False), ("", False)])
def test_later_the_answer_is_known_by_its_words(home, phrase, answer):
    home.mail.arrive("Кульман", "Проверь приставку", again=10)
    assert home.say(phrase) == ""  # письма ещё не слышали
    home.due()
    home.now += 60
    assert home.say(phrase) == (f"Передал Кульману: {phrase}" if answer else "")


@pytest.mark.parametrize("phrase", ["включи свет", "ну ладно, расскажи сказку", "стоп", "который час", "сделай потише"])
def test_a_wish_to_the_speaker_is_not_an_answer(home, phrase):
    home.mail.arrive("Кульман", "Проверь приставку", again=10)
    home.due()
    home.mail.listen(12)
    assert home.say(phrase) == "" and not home.mail.box()["sent"][0]["answered"]


def test_an_ordinary_letter_waits_for_nothing(home):
    home.say("который час")
    home.mail.arrive("Кульман", "Приставка готова")
    assert home.due() == "Кульман передаёт: Приставка готова."
    assert not home.mail.listen(12) and home.say("ладно") == home.say("я всё сделал") == ""


def test_seen_on_the_page_it_is_not_said_again(home):
    home.mail.arrive("Кульман", "Проверь приставку", again=10)
    home.due()
    home.mail.seen(1)
    home.now += 600
    assert home.due() == "" and home.again().due(12, False, False) == []


def test_letters_are_read_and_read_again(home):
    assert home.say("есть письма?") == "Писем нет."
    home.mail.arrive("Кульман", "Первое")
    home.mail.arrive("Гром", "Второе!")
    assert home.say("есть письма?") == "Кульман передаёт: Первое. Гром передаёт: Второе!"
    assert home.say("есть письма?") == "Нового нет. Последнее: Гром передаёт: Второе!"


def test_a_reply_finds_its_letter_for_an_hour(home):
    home.mail.arrive("Гром", "Нравится рисовалка?")
    home.say("есть письма?")
    assert home.say("ответь ему, что детям нравится") == "Передал Грому: детям нравится"
    home.now += REPLY_S + 1
    assert home.say("ответь ему, что детям нравится") == ""


def test_a_letter_seen_on_the_page_is_not_said(home):
    home.mail.arrive("Гром", "Нравится рисовалка?")
    home.mail.arrive("Кульман", "Приставка готова")
    first, second = home.mail.shown()
    assert first == {"id": 1, "from": "Гром", "whom": "Грому", "text": "Нравится рисовалка?", "new": True}
    home.say("который час")
    assert home.mail.seen(first["id"]) == "" and home.mail.seen(second["id"], "включаю") == "Передал Кульману: включаю"
    assert home.due() == "" and [row["new"] for row in home.mail.shown()] == [False, False]
    assert [(row["to"], row["text"]) for row in home.mail.box()["letters"]] == [("Кульман", "включаю")]
    home.now += REPLY_S + 1
    assert home.mail.shown() == []
    with pytest.raises(ValueError):
        home.mail.seen(77)


@pytest.mark.parametrize("sender, text", [
    ("Кто-то", "привет"), ("Кульман", "  "), ("Кульман", "а" * (LETTERS_MOST + 1))])
def test_a_strange_letter_is_not_taken(home, sender, text):
    with pytest.raises(ValueError):
        home.mail.arrive(sender, text)
    assert home.mail.box()["sent"] == []


def test_the_box_does_not_grow_forever(home):
    for number in range(MOST + 5):
        home.say(f"передай Кульману число {number}")
    letters = home.mail.box()["letters"]
    assert len(letters) == MOST and letters[-1]["id"] == MOST + 5 and len({row["id"] for row in letters}) == MOST


def test_a_broken_book_is_an_empty_one(tmp_path):
    (tmp_path / "mail.json").write_text(json.dumps(["чужое"]), encoding="utf-8")
    assert _Home(tmp_path).say("есть письма?") == "Писем нет."


# ------------------------------------------------------------------ колонка, у которой бригады нет


def test_a_letter_nobody_takes_is_left_for_the_person(home):
    """31.12: «как другому человеку этим пользоваться?» Его письма не заберёт никто, а колонка говорила «передал»."""
    home.mail.by_hand = lambda text: f"https://github.com/new?body={text}"
    for _ in range(2):  # повторил — письмо всё равно одно
        assert home.say("передай разработчикам, что лампа моргает") == BY_HAND
    home.mail.family = FAMILY
    assert home.say("передай папе, что я поел") == "Передал папе: я поел"
    (letter,) = home.again().unsent()
    assert letter == {"id": 1, "text": "лампа моргает", "link": "https://github.com/new?body=лампа моргает"}
    home.mail.drop(letter["id"])
    assert home.mail.unsent() == home.again().unsent() == []


def test_the_page_keeps_only_the_last_letters(home):
    home.mail.by_hand = lambda text: "https://github.com/new"
    for number in range(BY_HAND_MOST + 3):
        home.say(f"передай разработчикам число {number}")
    assert [row["text"] for row in home.mail.unsent()] == [f"число {at}" for at in range(3, BY_HAND_MOST + 3)]


def test_the_crew_came_and_takes_them_from_now_on(home):
    home.mail.by_hand = lambda text: "https://github.com/new"
    home.say("передай разработчикам, что лампа моргает")
    assert home.mail.box()["letters"] and home.mail.unsent() == []
    home.mail = home.again()
    home.mail.by_hand = lambda text: "https://github.com/new"
    assert home.say("передай разработчикам спасибо") == "Передал бригаде: спасибо" and home.mail.unsent() == []
    assert [row["text"] for row in home.mail.box()["letters"]] == ["лампа моргает", "спасибо"]


# ------------------------------------------------------------------ страница для бригады


@pytest.fixture
def site(home, tmp_path):
    made = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, home.lines.append,
                             mail=home.mail)
    made.home = home
    return made


def _ask(site, method: str, target: str, body: bytes = b"", peer: str = "100.107.62.87") -> tuple:
    status, said, *_kind = asyncio.run(site._handle(method, target, body, {"peer": peer}))
    return status[:3], json.loads(said) if status.startswith("200") else said


def test_the_crew_takes_letters_and_leaves_its_own(site):
    site.home.say("передай Кульману, что пылесос застрял")
    status, box = _ask(site, "GET", "/mail")
    assert status == "200" and [row["text"] for row in box["letters"]] == ["пылесос застрял"] and box["sent"] == []
    assert _ask(site, "GET", "/mail?after=1")[1]["letters"] == []
    status, row = _ask(site, "POST", "/mail", json.dumps({"from": "Кульман", "text": "Иду чинить"}).encode())
    assert (status, row["told"], row["from"]) == ("200", 0, "Кульман")
    assert site.home.say("есть письма?") == "Кульман передаёт: Иду чинить."
    assert _ask(site, "GET", "/mail", peer="127.0.0.1")[1]["sent"][0]["told"]
    letter = json.dumps({"from": "Кульман", "text": "Ну как?", "again": 10}).encode()
    assert _ask(site, "POST", "/mail", letter)[1]["again"] == 10
    site.home.mail.family = FAMILY
    letter = json.dumps({"from": "Кульман", "text": "Привет", "to": "Папа"}).encode()
    assert _ask(site, "POST", "/mail", letter)[1]["to"] == "Папа" and site.home.due().startswith("Кульман передаёт: Ну")


@pytest.mark.parametrize("peer", ["192.168.1.20", "10.1.1.9", "8.8.8.8", "", "не адрес", "100.128.0.1"])
def test_nobody_else_reads_the_letters(site, peer):
    site.home.say("передай Кульману секрет")
    for method, body in (("GET", b""), ("POST", '{"from": "Кульман", "text": "x"}'.encode())):
        status, said = _ask(site, method, "/mail", body, peer)
        assert status == "403" and "секрет" not in said
    assert site.home.mail.box()["sent"] == []


@pytest.mark.parametrize("method, target, body", [
    ("GET", "/mail?after=x", b""), ("POST", "/mail", b"{"), ("POST", "/mail", b"[]"), ("POST", "/mail", b"{}"),
    ("POST", "/mail", '{"from": "Чужой", "text": "x"}'.encode()),
    ("POST", "/mail", '{"from": "Кульман", "text": "x", "again": 90}'.encode()),
    ("POST", "/mail", '{"from": "Кульман", "text": "x", "to": "Папа"}'.encode())])
def test_a_bad_letter_is_refused(site, method, target, body):
    assert _ask(site, method, target, body)[0] == "400"


def test_no_mail_no_page(tmp_path):
    bare = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, print)
    assert _ask(bare, "GET", "/mail")[0] == "404"
