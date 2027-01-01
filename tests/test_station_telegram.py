"""Чат с колонкой в Telegram: кого бот слушает, что звучит дома, что приходит из дома и что остаётся на диске."""

import asyncio
import json
import os
import struct
import sys
import time
import types
import zlib
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_nap  # noqa: E402
import station_setup as ss  # noqa: E402
import station_telegram as st  # noqa: E402
import station_tunnel  # noqa: E402
from station_mail import LETTERS_MOST, Mail  # noqa: E402
from station_sight import Seen  # noqa: E402
from station_telegram import HOME, STRANGER, Chat, Station, TelegramError, spoken  # noqa: E402
from station_telegram_page import TelegramPage  # noqa: E402

TOKEN = "12345:AAsecret"
SUBSCRIPTION = "https://host.example/sub/AAkey"


def _at(hour: int) -> float:
    """Час 28.12.2026 по часам машины. Считать при каждом тесте: соседние меняют часовой пояс."""
    return time.mktime((2026, 12, 28, hour, 0, 0, 0, 0, -1))


class _Tunnel:
    """Туннель на столе: что лежит в подписках — в ``LISTS``."""

    LISTS = {SUBSCRIPTION: ["vless://AAid@one.example:443#Первый", "hy2://AAkey@two.example#Второй"]}

    def __init__(self, base: Path, log, given, lists: dict) -> None:
        self.before, self.closed, self.trouble = lists, False, ""
        self.lists = {url: self.LISTS[url] for url in given.lists}
        self.links = [*given.links, *sum(self.lists.values(), [])]

    def __str__(self) -> str:
        return "сервер «Первый»"

    def close(self) -> None:
        self.closed = True


class _Telegram:
    """Telegram на столе: ``news`` — что ему написали, ``sent`` — что ответил бот, ``down`` — чем он сейчас отвечает,
    ``ways`` — какими дорогами к нему ходят, ``shut`` — какие из них закрыты."""

    def __init__(self) -> None:
        self.news, self.sent, self.reactions, self.down, self.ways = [], [], [], None, []
        self.number, self.photos, self.voices, self.files, self.shut = 0, [], [], [], set()

    def __call__(self, token: str, ways):
        self.ways = ways = list(ways)

        def call(method: str, **fields) -> object:
            if self.down or self.shut.issuperset(map(str, ways)):
                raise self.down or TelegramError(0, "ConnectTimeout")
            if token != TOKEN:
                raise TelegramError(401 if token else 404, "Unauthorized")
            return getattr(self, method)(**fields)

        call.way = lambda: next(str(way) for way in ways if str(way) not in self.shut).replace(st.HOST, "")
        return call

    def getMe(self) -> dict:  # noqa: N802
        return {"username": "home_speaker_bot"}

    def getUpdates(self, offset: int, timeout: int, allowed_updates: list) -> list:  # noqa: N802
        return [update for update in self.news if update["update_id"] >= offset]

    def sendMessage(self, chat_id: int, text: str, **_kwargs) -> dict:  # noqa: N802
        self.sent.append((chat_id, text))
        return {}

    def sendVoice(self, chat_id: int, voice: bytes, caption: str) -> dict:  # noqa: N802
        self.voices.append(voice)
        return self.sendMessage(chat_id, caption)

    def getFile(self, file_id: str) -> dict:  # noqa: N802
        self.files.append(file_id)
        return {"file_path": f"voice/{file_id}.oga"}

    def file(self, path: str) -> bytes:
        return path.encode()

    def sendPhoto(self, chat_id: int, photo: bytes, caption: str = "") -> dict:  # noqa: N802
        self.photos.append(photo)
        return self.sendMessage(chat_id, caption)

    def sendDocument(self, chat_id: int, document: tuple, caption: str = "") -> dict:  # noqa: N802
        return self.sendPhoto(chat_id, document, caption)

    def deleteMessage(self, chat_id: int, message_id: int) -> bool:  # noqa: N802
        self.erased = [*getattr(self, "erased", []), (chat_id, message_id)]
        return True

    def setMessageReaction(self, chat_id: int, message_id: int, reaction: list) -> bool:  # noqa: N802
        self.reactions.append((chat_id, message_id, reaction[0]["emoji"]))
        return True


class _Home:
    def __init__(self, base: Path) -> None:
        self.base, self.lines, self.now, self.telegram, self.asked = base, [], _at(12), _Telegram(), []
        self.start_again()

    def start_again(self) -> None:
        """Колонку перезапустили."""
        self.mail = Mail(self.base, self.lines.append, clock=lambda: self.now)
        self.chat = Chat(self.base, self.lines.append, self.mail, dial=self.telegram, dig=_Tunnel,
                         clock=lambda: self.now, pause=lambda seconds: None)
        self.chat.station = Station(
            self._ask, bare=lambda words: words.partition(" ")[2] if words.startswith("Игорёк, ") else None,
            frame=lambda: self.lit, sound=lambda message: b"sound of " + message if self.opens else b"",
            message=lambda sound: b"Ogg " + sound if sound else b"", words=lambda sound: self.says_in_voice,
            see=lambda picture, words: self.shown.append((picture, words)) or self.sees,
            again=lambda who, text: self.repeated.append((who, text)) or self.unheard)
        self.shown, self.repeated = [], []

    unheard = True  # есть ли что повторить вслух
    #: Кадр с лампы — темно; открываются ли записи и что в них сказано; что видно на картинке.
    lit, opens, says_in_voice = b"", True, "Кирилл, иди ужинать"
    sees = Seen("кот сидит на заборе", "A gray cat on a fence")

    def _ask(self, words: str, aloud: bool, who: str) -> str:
        self.asked.append(words)
        self.heard = aloud, who
        return f"ответ на «{words}»"

    def writes(self, chat: int, words: str, reply: str = "", kind: str = "private", **more) -> list:
        """Человек пишет боту; ответ — что бот ему сказал."""
        self.telegram.number += 1
        answered = {"reply_to_message": {"text": reply}} if reply else {}
        self.telegram.news.append({"update_id": self.telegram.number, "message": {
            "message_id": 100 + self.telegram.number, "chat": {"id": chat, "type": kind}, "text": words, **answered,
            **more}})
        before = len(self.telegram.sent)
        assert self.chat.hear()
        return [words for to, words in self.telegram.sent[before:] if to == chat]

    def invite(self, name: str, chat: int) -> str:
        assert self.chat.add(name) == ""
        link = next(one["link"] for one in self.chat.people if one["name"] == name)
        assert self.writes(chat, "/start " + link.partition("start=")[2])
        return link

    def says(self, words: str) -> str:
        """Дома сказали вслух."""
        order = self.mail.asked(words)
        return self.mail.do(order) if order else ""

    def carried(self) -> list:
        before = len(self.telegram.sent)
        self.chat.carry()
        return self.telegram.sent[before:]

    def records(self, chat: int, reply: str = "", seconds: int = 4) -> list:
        """Человек прислал голосовое."""
        return self.writes(chat, "", reply, voice={"file_id": "f1", "duration": seconds})

    def aloud(self) -> str:
        """Что звучит дома; запись голоса — в скобках."""
        parts = self.mail.due(time.localtime(self.now).tm_hour, busy=False, playing=False)
        return " ".join(f"[{sound.decode()}]" if sound else line for line, sound in parts)


@pytest.fixture
def home(tmp_path):
    made = _Home(tmp_path)
    assert made.chat.join(TOKEN) == ""
    return made


@pytest.mark.parametrize("trouble, times, reached", [
    ("ConnectTimeout", 2, True), ("ConnectError", 2, True), ("ConnectTimeout", 3, False), ("ReadTimeout", 1, False)])
def test_answer_knocks_again_while_nothing_was_sent(home, trouble, times, reached):
    """30.12 из дома: соединение с Telegram не открылось за 8 с, и ответа человек не увидел. Оборвалось позже — ответ
    мог и уйти: второго такого же не слать."""
    home.invite("Папа", 7)
    failures, plain = [TelegramError(0, trouble)] * times, home.telegram.sendMessage

    def send(chat_id: int, text: str, **more) -> dict:
        if failures:
            raise failures.pop()
        return plain(chat_id, text, **more)

    home.telegram.sendMessage = send
    assert home.writes(7, "что играет?") == (["ответ на «что играет?»"] if reached else [])
    assert not failures and any("ответ не дошёл" in line for line in home.lines) != reached


def test_files_are_carried_one_by_one_and_only_once(home):
    """Графики поездки: связь в дороге рвётся на каждом файле, а дважды один и тот же не приходит."""
    files = [("поездка_1.png", b"PNG 1"), ("поездка_2.png", b"PNG 2"), ("поездка.csv", b"table")]
    assert home.chat.parcel("Поездка: 40 км.", files) == ""  # чат ещё никто не открыл
    home.invite("Папа", 7)
    home.invite("Мама", 8)
    assert home.chat.parcel("", []) == "Папа" and home.chat.parcel("Поездка: 40 км.", files) == "Папа"
    home.telegram.down = TelegramError(0, "ConnectTimeout")
    with pytest.raises(TelegramError):
        home.chat.carry()
    home.telegram.down, plain = None, home.telegram.sendPhoto

    def torn(chat_id: int, photo, caption: str = "") -> dict:
        home.telegram.sendPhoto = plain
        done = plain(chat_id, photo, caption)
        home.telegram.down = TelegramError(0, "WriteTimeout")
        return done

    home.telegram.sendPhoto = torn
    with pytest.raises(TelegramError):
        home.chat.carry()
    home.telegram.down = None
    home.chat.carry()
    assert home.telegram.photos == files and [to for to, _ in home.telegram.sent[-3:]] == [7, 7, 7]
    assert [words for _, words in home.telegram.sent[-3:]] == ["Поездка: 40 км.", "", ""]
    home.chat.carry()
    assert len(home.telegram.photos) == 3


def test_file_that_is_refused_does_not_stop_the_rest(home):
    home.invite("Папа", 7)

    def refuse(chat_id: int, photo, caption: str = "") -> dict:
        raise TelegramError(400, "PHOTO_INVALID_DIMENSIONS")

    home.telegram.sendPhoto, keep = refuse, home.telegram.sendMessage
    home.telegram.sendDocument = lambda chat_id, document, caption="": keep(chat_id, document[0])
    home.chat.parcel("Поездка.", [("1.png", b"?"), ("1.csv", b"table")])
    home.chat.carry()
    assert home.telegram.sent[-1] == (7, "1.csv") and any("файл не взяли" in line for line in home.lines)


def test_recording_comes_as_a_voice_message_and_where_they_are_forbidden_as_a_file(home):
    """«Что шумит»: голосовое слушают одним касанием, а файл ещё надо открыть."""
    home.invite("Папа", 7)
    home.chat.parcel("Что шумит.", [("1.ogg", b"OggS")])
    home.chat.carry()
    assert home.telegram.voices == [("1.ogg", b"OggS")] and home.telegram.sent[-1] == (7, "Что шумит.")
    home.telegram.sendVoice = lambda **_fields: (_ for _ in ()).throw(TelegramError(400, "VOICE_MESSAGES_FORBIDDEN"))
    home.chat.parcel("Что шумит.", [("2.ogg", b"OggS")])
    home.chat.carry()
    assert home.telegram.photos == [("2.opus", b"OggS")] and home.telegram.sent[-1] == (7, "Что шумит.")


# ------------------------------------------------------------------ ответили буквами, а просят вслух


@pytest.mark.parametrize("words, before, same", [
    ("На колонке", "Расскажи сказку про ежа и горку", True), ("Да отправь на колонку", "Расскажи сказку", True),
    ("Ты написал сказку сюда а на колонку не отправил", "Расскажи сказку про ежа", True),
    ("а теперь вслух, пожалуйста", "какая погода?", True), ("озвучь", "какая погода?", True),
    ("озвучь это детям", "какая погода?", True), ("передай это на колонку", "какая погода?", True),
    ("расскажи вслух сказку", "Расскажи сказку про ежа", True), ("расскажи вслух сказку", "какая погода?", False),
    ("расскажи на колонке сказку про ежа", "какая погода?", False), ("не надо на колонке", "какая погода?", False),
    ("сделай потише на колонке", "какая погода?", False), ("что играет на колонке?", "какая погода?", False),
    ("включи радио на колонке", "какая погода?", False), ("на горке", "Расскажи сказку", False), ("да", "Рассказать?", False)])
def test_the_same_but_aloud(words, before, same):
    assert st.same_aloud(words, before) is same


def test_what_was_answered_with_letters_is_said_at_home(home):
    """01.01: сказка пришла в чат, хозяин написал «на колонке» — и модель соврала: «сказка прозвучала»."""
    home.invite("Папа", 7)
    home.writes(7, "Расскажи сказку про ежа")
    assert home.heard == (False, "Папа")
    assert home.writes(7, "На колонке") == ["Говорю на колонке."] and home.repeated == [("Папа", "")]
    assert home.asked == ["Расскажи сказку про ежа"], "модель об этом не спрашивали"
    assert home.writes(7, "на колонке") == ["ответ на «на колонке»"], "прозвучала — повторять уже нечего"


def test_long_ago_is_not_the_same(home):
    home.invite("Папа", 7)
    home.writes(7, "какая погода?")
    home.now += st.AGAIN_S + 1
    home.writes(7, "вслух")
    assert home.repeated == [] and home.heard == (True, "Папа"), "спросим модель, и ответ прозвучит"


def test_nothing_to_repeat_is_asked_aloud(home):
    """Колонку перезапустили, и ответа у неё уже нет: пусть модель расскажет снова — но вслух."""
    home.invite("Папа", 7)
    home.writes(7, "Расскажи сказку")
    home.unheard = False
    assert home.writes(7, "на колонке") == ["ответ на «на колонке»"] and home.heard == (True, "Папа")


def test_an_older_answer_is_pointed_at(home):
    """Ответил на само сообщение бота — значит, вслух вот это. А «на колонке» в ответ на письмо из дома — это письмо."""
    home.invite("Папа", 7)
    home.writes(7, "какая погода?")
    tale = {"message_id": 5, "text": "Жил-был ёж.", "from": {"is_bot": True}}
    assert home.writes(7, "на колонке", reply_to_message=tale) == ["Говорю на колонке."]
    assert home.repeated == [("Папа", "Жил-был ёж.")]
    asked = {"message_id": 6, "text": f"{HOME}Кирилл: где пульт?", "from": {"is_bot": True}}
    home.writes(7, "на колонке", reply_to_message=asked)
    assert len(home.repeated) == 1 and "на колонке" in home.aloud()


def test_at_night_it_stays_in_the_chat(home):
    home.invite("Папа", 7)
    home.now = _at(23)
    home.writes(7, "Расскажи сказку")
    assert home.writes(7, "на колонке") == ["Ночью вслух не говорю: дома, может быть, спят."] and home.repeated == []


# ------------------------------------------------------------------ бот и приглашения


def test_a_bot_is_joined_by_its_token(tmp_path):
    home = _Home(tmp_path)
    assert home.chat.bot == "" and home.chat.join("12345:wrong") == "Такого бота нет: проверь токен."
    home.telegram.down = TelegramError(0, "ConnectTimeout")
    assert home.chat.join(TOKEN, " https://10.1.1.9:8443/ ").startswith("Telegram не отвечает.")
    assert home.chat.bot == "" and home.chat.via == "10.1.1.9:8443" and home.telegram.ways == [home.chat.via, st.HOST]
    home.telegram.down = None
    assert home.chat.join(TOKEN, home.chat.via) == "" and home.chat.bot == "home_speaker_bot"
    assert os.name == "nt" or (tmp_path / "telegram.json").stat().st_mode & 0o777 == 0o600
    home.start_again()
    assert home.chat.bot == "home_speaker_bot" and home.telegram.ways[0] == "10.1.1.9:8443" and home.chat.hear()
    assert not any(word in " ".join(home.lines) for word in ("secret", "wrong", "home_speaker_bot"))


def test_only_the_invited_are_listened_to(home):
    assert home.writes(7, "погаси лампу") == home.writes(7, "/start") == home.writes(7, "/start чужой") == [STRANGER]
    link = home.invite("Мама", 5)
    assert link.startswith("https://t.me/home_speaker_bot?start=")
    assert home.writes(7, "/start " + link.partition("start=")[2]) == [STRANGER]  # ссылка — на один раз
    assert home.writes(5, "погаси лампу") == ["ответ на «погаси лампу»"] and home.asked == ["погаси лампу"]
    assert home.chat.people[0]["open"] and home.chat.people[0]["link"] != link
    home.chat.drop("Мама")
    assert home.writes(5, "погаси лампу") == [STRANGER] and home.chat.people == []


def test_a_group_is_not_answered(home):
    home.invite("Мама", 5)
    assert home.writes(5, "погаси лампу", kind="group") == [] and home.asked == []


def test_hello_says_how_to_talk(home):
    home.invite("Юля", 5)
    hello = home.telegram.sent[-1][1]
    assert "Игорёк, передай Юле" in hello and home.writes(5, "/start") == home.writes(5, "/help") == [hello]


@pytest.mark.parametrize("name", ["", "  ", "Папа Коля", "Гром", "<b>"])
def test_a_name_is_one_word_and_not_of_the_crew(home, name):
    assert home.chat.add(name).startswith("Впиши одно слово") and home.chat.people == []


def test_everybody_has_a_name_of_his_own(home):
    assert home.chat.add(" мама ") == "" and home.chat.add("Мама") == "Мама здесь уже есть."
    names = [f"Гость{number}" for number in range(st.PEOPLE_MOST)]
    assert [bool(home.chat.add(name)) for name in names] == [False] * (st.PEOPLE_MOST - 1) + [True]


def test_a_bot_is_forgotten_but_not_the_people(home):
    home.invite("Мама", 5)
    home.chat.leave()
    home.start_again()
    assert home.chat.bot == "" and [one["open"] for one in home.chat.people] == [False]
    assert home.chat.hear() and home.carried() == []


# ------------------------------------------------------------------ из дома и домой


def test_words_from_home_come_to_the_chat_and_the_answer_is_said_aloud(home):
    home.invite("Мама", 5)
    assert home.says("передай маме, что я поел") == "Передал маме: я поел"
    assert home.carried() == [(5, HOME + "я поел")] and home.carried() == []
    assert home.writes(5, "молодец, скоро буду", reply=HOME + "я поел") == [] and home.asked == []
    assert home.carried() == [] and home.telegram.reactions == []
    assert home.aloud() == "Мама передаёт: молодец, скоро буду."
    assert home.carried() == [] and home.telegram.reactions == [(5, 102, "👌")]
    home.carried()
    assert len(home.telegram.reactions) == 1


def test_the_crew_writes_here_and_is_answered(home):
    """О самой колонке бригада пишет хозяину сюда, а не вслух детям: ответил на письмо — ответил ей."""
    home.invite("Папа", 9)
    home.mail.arrive("Гром", "Колонку обновить сегодня?", to="Папа")
    assert home.carried() == [(9, "✉ Гром: Колонку обновить сегодня?")] and home.mail.box()["sent"][0]["told"]
    assert home.writes(9, "давай вечером", reply="✉ Гром: Колонку обновить сегодня?") == [] and home.asked == []
    (letter,) = home.mail.box()["letters"]
    assert (letter["to"], letter["from"], letter["text"]) == ("Гром", "Папа", "давай вечером")
    assert home.telegram.reactions == [(9, 102, "👌")] and home.aloud() == ""
    home.telegram.setMessageReaction = lambda **_fields: (_ for _ in ()).throw(TelegramError(400, "REACTION_INVALID"))
    assert home.writes(9, "и завтра", reply="✉ Гром: Колонку обновить сегодня?") == []  # не отметилось — и ладно
    assert home.writes(9, "привет", reply="✉ Чужой: письмо") == ["ответ на «привет»"]


def test_what_was_said_before_the_chat_waits_for_it(home):
    """28.12 дома восемь раз просили передать папе, а чата у него ещё не было."""
    home.chat.add("Папа")
    assert home.says("передай папе, что я дома") == "Записал. Папа прочтёт это, когда откроет чат со мной."
    home.now += 3600
    assert home.carried() == []
    link = home.chat.people[0]["link"]
    home.writes(9, "/start " + link.partition("start=")[2])
    assert home.says("передай папе, что скучаю") == "Передал папе: скучаю"
    assert home.carried() == [(9, HOME + "28.12 12:00 — я дома"), (9, HOME + "скучаю")]
    home.start_again()
    assert home.carried() == []


def test_a_closed_chat_loses_nothing(home):
    home.invite("Мама", 5)
    home.says("передай маме, что я поел")
    home.telegram.down = TelegramError(403, "Forbidden: bot was blocked by the user")
    home.chat.carry()
    assert not home.chat.people[0]["open"]
    home.telegram.down = None
    home.writes(5, "/start " + home.chat.people[0]["link"].partition("start=")[2])
    assert home.carried() == [(5, HOME + "я поел")]


def test_telegram_is_away_and_comes_back(home):
    home.invite("Мама", 5)
    home.says("передай маме, что я поел")
    home.telegram.down = TelegramError(0, "ConnectTimeout")
    assert not home.chat.hear() and not home.chat.hear() and home.chat.trouble == "ConnectTimeout"
    assert sum("ConnectTimeout" in line for line in home.lines) == 1  # раз на беду
    with pytest.raises(TelegramError):
        home.chat.carry()
    home.telegram.down = None
    assert home.chat.hear() and home.chat.trouble == "" and home.carried() == [(5, HOME + "я поел")]


@pytest.mark.parametrize("words, aloud", [
    ("передай маме, что буду в семь", "маме — буду в семь"), ("Скажи всем: еду домой", "еду домой"),
    ("передай Кириллу что суп на балконе", "Кириллу — суп на балконе"), ("скажи дома, что задержусь", "задержусь"),
    ("скажи Кириллу, чтобы поел", "Кириллу — чтобы поел"), ("передай привет маме", "привет маме"),
    ("ну передай, пожалуйста, всем спасибо", "спасибо"), ("скажи пожалуйста маме, что люблю", "маме — люблю"),
    # 28.12, первый час чата: «папа передаёт: на — колонку», «папа передаёт: сообщение — для Кирилла…»
    ("Передай на колонку 你好吗", "你好吗"), ("передай на колонку: всем привет", "всем привет"), ("Передай на колонку", ""),
    ("Скажи в колонку мурка мурка кыс кыс кыс", "мурка мурка кыс кыс кыс"),  # 29.12, голосом
    ("скажи, пожалуйста, через колонку: ужин готов", "ужин готов"), ("скажи в колонку", ""),
    ("Передай сообщение для Кирилла пусть уберет посуду", "для Кирилла — пусть уберет посуду"),
    ("передай домой, что задержусь", "задержусь"), ("отправь сообщение Маше: я скоро", "Маше — я скоро"),
    ("отправь пылесос на базу", ""), ("передай сообщение", ""),
    ("передай пожалуйста спасибо", ""), ("скажи громче", ""), ("скажи мне, что играет", ""), ("скажи ещё раз", ""),
    ("скажи пожалуйста, что играет", ""), ("что играет?", ""), ("погаси лампу", ""),
    ("передай Кульману, что лампа погасла", ""), ("есть письма?", "")])
def test_what_is_for_the_home_and_what_for_the_speaker(words, aloud):
    assert spoken(words) == aloud


def test_at_night_it_waits_for_the_morning(home):
    home.invite("Папа", 9)
    home.now = _at(23)
    assert home.writes(9, "скажи всем: я приехал") == ["Скажу в 8 утра: сейчас дома, может быть, спят."]
    assert home.aloud() == ""
    home.now += 10 * 3600
    assert home.aloud() == "Папа передаёт: я приехал."


def test_while_it_sleeps_the_writer_is_told_so(home, monkeypatch):
    """Ей велели спать, а маме в чат — «передаю»? Нет: скажет, когда проснётся, и до которого часа она спит."""
    until = time.time() + 3600
    monkeypatch.setenv(station_nap.SETTING, f"{until:.0f}")
    hour = time.strftime("%H:%M", time.localtime(round(until)))
    home.invite("Папа", 9)
    assert home.writes(9, "скажи всем: я приехал") == [f"Скажу, когда проснусь: мне велели спать до {hour}."]
    said = home.writes(9, "Расскажи вслух сказку")[0]
    assert home.heard == (False, "Папа") and said.startswith(f"Мне велели спать до {hour}, вслух не говорю.")


def test_what_cannot_be_said_is_answered(home):
    home.invite("Папа", 9)
    assert home.writes(9, "", location={"latitude": 55.7}) == ["Я понимаю слова, голосовые и картинки."]
    assert "ни слов" in home.lines[-1], "и в журнале видно, что письмо было"
    assert home.writes(9, "скажи всем: " + "а" * (LETTERS_MOST + 1)) == [
        f"Вслух длинное не слушают: уложись в {LETTERS_MOST} букв."]
    home.chat.station = Station(lambda *_: "")
    assert home.writes(9, "погаси лампу") == ["Готово."]
    home.chat.station = Station(lambda *_: 1 / 0)
    assert home.writes(9, "погаси лампу") == ["Думаю слишком долго. Спроси ещё раз."]


@pytest.mark.parametrize("words, aloud", [
    ("произнеси колонкой на китайском, как дела", True), ("Расскажи вслух сказку", True), ("озвучь погоду", True),
    ("как дела", False), ("говори голосом Весельчак", False)])
def test_what_it_should_say_itself_it_says_at_home(home, words, aloud):
    """28.12: «произнеси колонкой на китайском» — а ответ пришёл текстом, и дома тишина."""
    home.invite("Папа", 9)
    assert home.writes(9, words) == [f"ответ на «{words}»"] and home.heard == (aloud, "Папа")
    home.now = _at(23)
    said = home.writes(9, words)[0]
    assert home.heard == (False, "Папа") and said.startswith("Ночью вслух не говорю") is aloud


def test_the_lamp_is_shown(home):
    home.invite("Папа", 9)
    home.writes(9, "что горит на лампе?")
    assert home.telegram.photos == []  # погашена — и снимать нечего
    home.lit = bytes([255, 0, 0]) + bytes(1533)
    assert home.writes(9, "что горит на лампе?") == ["ответ на «что горит на лампе?»"]
    home.writes(9, "какая погода")
    (shot,) = home.telegram.photos
    wide, high, rows = _read(shot)
    assert (wide, high) == (512, 256) and rows[0][:4] == [(255, 0, 0)] * 4 and rows[0][15] == rows[15][0] == (0, 0, 0)
    home.chat.station = home.chat.station._replace(frame=lambda: 1 / 0)
    assert home.writes(9, "что горит на лампе?") == ["ответ на «что горит на лампе?»"]
    assert len(home.telegram.photos) == 1


# ------------------------------------------------------------------ картинки

#: Снимок приходит в нескольких размерах, от мелкого к крупному.
PHOTO = [{"file_id": f"cat{wide}", "width": wide, "height": wide} for wide in (90, 320, 800, 1280)]
CAT = "Нарисуй на лампе, как на картинке: кот сидит на заборе. A gray cat on a fence."


def test_a_picture_is_drawn_on_the_lamp(home):
    """31.12 хозяин кинул боту картинку, а тот понимал «только слова и голосовые»."""
    home.invite("Папа", 9)
    home.lit = b"\1" * 1536
    assert home.writes(9, "", photo=PHOTO) == [f"На картинке кот сидит на заборе. ответ на «{CAT}»"]
    assert home.shown == [(b"voice/cat800.oga", "")] and home.telegram.files == ["cat800"], "лица в толпе видны с восьмисот точек"
    assert home.telegram.reactions == [(9, 102, "👀")] and home.heard == (False, "Папа")
    assert len(home.telegram.photos) == 1 and home.aloud() == "" and "✈ «Папа» с картинкой: «»" in home.lines


def test_words_under_the_picture_are_the_wish(home):
    home.invite("Папа", 9)
    home.writes(9, "", photo=PHOTO, caption="Игорёк, пусть  танцует")
    assert home.shown[0][1] == "пусть танцует" and home.asked[0].endswith("Просьба к ней: «пусть танцует».")
    home.writes(9, "", photo=PHOTO, caption="скажи всем: еду домой")
    assert len(home.shown) == 1 and home.aloud() == "Папа передаёт: еду домой.", "а письмо домой — всё же письмо"


def test_question_about_a_picture_is_answered(home):
    home.invite("Папа", 9)
    home.sees = Seen("Это сиамская кошка.")
    assert home.writes(9, "", photo=PHOTO, caption="кто это?") == ["Это сиамская кошка."] and home.asked == []


def test_an_album_is_one_picture(home):
    """Альбом приходит по картинке: рисовать все — значит, показать одну последнюю, а ответить десять раз."""
    home.invite("Папа", 9)
    assert len(home.writes(9, "", photo=PHOTO, media_group_id="7", caption="в Казани")) == 1
    assert home.writes(9, "", photo=PHOTO, media_group_id="7") == home.writes(9, "", photo=PHOTO, media_group_id="7") == []
    assert len(home.writes(9, "", photo=PHOTO, media_group_id="8")) == len(home.writes(9, "", photo=PHOTO)) == 1


def test_picture_sent_before_is_answered_with_words(home):
    """«Нарисуй это» — в ответ на свой старый снимок. А ответ на снимок лампы от бота — просьба, как всегда."""
    home.invite("Папа", 9)
    home.writes(9, "нарисуй это", reply_to_message={"from": {"is_bot": False}, "photo": PHOTO})
    assert home.shown == [(b"voice/cat800.oga", "нарисуй это")]
    home.writes(9, "добавь луну", reply_to_message={"from": {"is_bot": True}, "photo": PHOTO, "caption": "Готово: Кот."})
    assert len(home.shown) == 1 and home.asked[-1] == "добавь луну"


@pytest.mark.parametrize("message, file", [
    ({"photo": PHOTO[2:]}, "cat800"),  # мелких нет — самый мелкий из тех, что есть
    ({"sticker": {"file_id": "still", "is_animated": False, "is_video": False, "thumbnail": {"file_id": "small"}}}, "still"),
    ({"sticker": {"file_id": "moves", "is_animated": True, "thumbnail": {"file_id": "first"}}}, "first"),
    ({"animation": {"file_id": "gif", "thumbnail": {"file_id": "first"}}, "document": {"file_id": "gif"}}, "first"),
    ({"video": {"file_id": "film", "thumbnail": {"file_id": "first"}}}, "first"),
    ({"document": {"file_id": "scan", "mime_type": "image/png", "thumbnail": {"file_id": "small"}}}, "small"),
    ({"document": {"file_id": "book", "mime_type": "application/pdf", "thumbnail": {"file_id": "cover"}}}, None),
    ({"video": {"file_id": "film"}}, None), ({"location": {"latitude": 1}}, None)])
def test_what_has_a_picture_in_it(message, file):
    assert st.picture_in(message).get("file_id") == file


def test_a_picture_that_cannot_be_seen_is_answered(home):
    home.invite("Папа", 9)
    home.sees = Seen("")
    assert home.writes(9, "", photo=PHOTO)[0].startswith("Не разглядел") and home.asked == []
    home.telegram.getFile = lambda file_id: (_ for _ in ()).throw(TelegramError(400, "file is too big"))
    assert home.writes(9, "", photo=PHOTO) == ["Картинка не открылась. Пришли ещё раз."]
    assert "картинку не скачать: 400" in home.lines[-1]


def test_one_bad_letter_does_not_silence_the_bot(home):
    """Ответ облака оборвался на полуслове — это ``IncompleteRead``, и раньше поток, который читает чат, от него умирал."""
    home.invite("Папа", 9)
    home.chat.station = home.chat.station._replace(see=lambda picture, words: (_ for _ in ()).throw(IncompleteRead(b"{")))
    assert home.writes(9, "", photo=PHOTO) == ["С этим письмом я не справился. Попробуй ещё раз."]
    assert "письмо не разобрал: IncompleteRead, test_station_telegram.py:" in home.lines[-1]
    assert home.writes(9, "что играет?") == ["ответ на «что играет?»"]


def test_hello_says_who_looks_at_pictures(home):
    """Присылать будут и домашние фотографии: куда они уходят, человек должен знать заранее."""
    home.invite("Папа", 9)
    assert "Смотрит на неё облако MiniMax" in home.writes(9, "/start")[0]


def test_a_stranger_draws_nothing(home):
    assert home.writes(66, "", photo=PHOTO) == [STRANGER] and home.shown == []


# ------------------------------------------------------------------ голос


def test_a_voice_message_sounds_at_home(home):
    home.invite("Папа", 9)
    assert home.records(9) == [] and home.asked == []
    assert home.aloud() == "Папа передаёт: [sound of voice/f1.oga]"
    home.carried()
    assert home.telegram.reactions == [(9, 102, "👌")]
    assert home.says("ответь ему, что иду") == "Передал папе: иду"
    home.says_in_voice = ""  # ни слова не разобрать: смех, песня — всё равно звучит
    assert home.records(9) == [] and "[sound of" in home.aloud()


def test_a_voice_message_may_be_for_the_speaker(home):
    home.invite("Папа", 9)
    home.says_in_voice = "Игорёк, погаси лампу"
    assert home.records(9) == ["ответ на «погаси лампу»"] and home.aloud() == ""
    assert home.writes(9, "Игорёк, скажи всем: еду") == [] and home.aloud() == "Папа передаёт: еду."  # и письмом


def test_a_voice_that_asks_the_speaker_to_say_is_said_by_the_speaker(home):
    """29.12, голосом: «Скажи в колонку мурка мурка кыс кыс кыс» — а дома звучала бы сама просьба."""
    home.invite("Папа", 9)
    home.says_in_voice = "Скажи в колонку мурка мурка кыс кыс кыс"
    assert home.records(9) == [] and home.aloud() == "Папа передаёт: мурка мурка кыс кыс кыс."
    home.says_in_voice = "Скажи всем, что люблю"  # а это — своим голосом
    assert home.records(9) == [] and "[sound of" in home.aloud()


def test_a_voice_answers_the_crew_in_words(home):
    home.invite("Папа", 9)
    home.says_in_voice = "давай вечером"
    assert home.records(9, reply="✉ Гром: Обновить?") == [] and home.aloud() == ""
    assert home.mail.box()["letters"][0]["text"] == "давай вечером"


def test_a_voice_that_will_not_sound_is_answered(home):
    home.invite("Папа", 9)
    assert home.records(9, seconds=61) == ["Длиннее минуты дома не дослушают. Скажи короче."]
    home.opens = False
    assert home.records(9) == ["Запись не открылась. Пришли ещё раз."] and home.aloud() == ""
    home.telegram.getFile = lambda **_fields: (_ for _ in ()).throw(TelegramError(0, "ReadTimeout"))
    assert home.records(9) == ["Запись не открылась. Пришли ещё раз."]
    home.now = _at(23)
    home.opens = True
    del home.telegram.getFile
    assert home.records(9) == ["Скажу в 8 утра: сейчас дома, может быть, спят."] and home.aloud() == ""


def test_a_letter_from_home_comes_with_the_voice(home):
    home.invite("Мама", 5)
    order = home.mail.asked("передай маме, что я поел")
    home.mail.do(order, sound=b"I ate")
    assert home.carried() == [(5, HOME + "я поел")] and home.telegram.voices == [b"Ogg I ate"]
    home.telegram.sendVoice = lambda **_fields: (_ for _ in ()).throw(TelegramError(400, "VOICE_MESSAGES_FORBIDDEN"))
    home.mail.do(home.mail.asked("передай маме, что я сыт"), sound=b"full")
    assert home.carried() == [(5, HOME + "я сыт")]  # голосовых не принимает — словами
    home.chat.with_voices()
    del home.telegram.sendVoice
    home.mail.do(home.mail.asked("передай маме, что я сплю"), sound=b"zzz")
    assert home.carried() == [(5, HOME + "я сплю")] and len(home.telegram.voices) == 1
    home.start_again()
    assert not home.chat.voices


def test_an_answer_to_a_letter_with_the_voice_is_said_aloud(home):
    """У голосового слова — в подписи."""
    home.invite("Мама", 5)
    assert home.writes(5, "молодец", reply_to_message={"caption": HOME + "я поел"}) == []
    assert home.aloud() == "Мама передаёт: молодец."


def _read(png: bytes) -> tuple:
    """Ширина, высота и точки PNG без фильтров."""
    wide, high = struct.unpack("!2I", png[16:24])
    size = struct.unpack("!I", png[33:37])[0]
    raw = zlib.decompress(png[41:41 + size])
    rows = [raw[at + 1:at + 1 + wide * 3] for at in range(0, len(raw), wide * 3 + 1)]
    assert png.startswith(b"\x89PNG") and png.endswith(b"IEND\xaeB`\x82") and len(rows) == high
    return wide, high, [[tuple(row[at:at + 3]) for at in range(0, len(row), 3)] for row in rows]


def test_what_turned_out_later_comes_too(home):
    """«Беру кисти» — и через десять секунд рисунок."""
    home.invite("Папа", 9)
    home.lit = b"\1" * 1536
    home.chat.later("Папа", "Получилось: кот.", True)
    home.chat.later("Юля", "Чужое.", False)
    assert home.carried() == [(9, "Получилось: кот.")] and len(home.telegram.photos) == 1
    home.chat.later("Папа", "Ищу на телевизоре: не нашёл.", False)
    assert home.carried() == [(9, "Ищу на телевизоре: не нашёл.")] and len(home.telegram.photos) == 1


def test_names_and_words_do_not_leave_with_the_journal(home):
    """Журнал уходит с жалобой в открытый GitHub, а из него вырезают то, что в кавычках."""
    home.invite("Мама", 5)
    home.writes(5, "погаси лампу")
    home.writes(5, "скажи всем: еду")
    home.says("передай маме, что я поел")
    home.carried()
    masked = ss.mask_speech("\n".join(home.lines)).lower()
    assert not any(word in masked for word in ("мама", "маме", "лампу", "еду", "поел"))


def test_it_listens_and_carries_by_itself(home):
    """Сам, в своих потоках: ответить на письмо и принести то, что сказали дома."""
    home.invite("Мама", 5)
    home.chat._pause = lambda seconds: time.sleep(0.01)
    quick = home.telegram.getUpdates
    home.telegram.getUpdates = lambda **fields: time.sleep(0.01) or quick(**fields)
    home.chat.start(Station(lambda words, aloud, who: f"слышу: {words}"))
    home.says("передай маме, что я поел")
    home.telegram.news.append({"update_id": 50, "message": {
        "message_id": 1, "chat": {"id": 5, "type": "private"}, "text": "что играет?"}})
    until = time.monotonic() + 10
    while time.monotonic() < until and len(home.telegram.sent) < 3:
        time.sleep(0.01)
    home.chat.leave()
    assert sorted(home.telegram.sent[1:]) == [(5, "слышу: что играет?"), (5, HOME + "я поел")]


# ------------------------------------------------------------------ соединение


class _Door:
    """Туннель, у которого спрашивают только дверь; ``address`` — где она, пусто — закрыта."""

    address, passed = "127.0.0.1:41233", 0

    def door(self) -> str:
        return self.address

    def pass_by(self) -> None:
        self.passed += 1

    def __str__(self) -> str:
        return "туннель"


@pytest.mark.parametrize("way, where, patience", [
    (st.HOST, st.HOST, None), ("10.1.1.9:8443", "10.1.1.9:8443", None), (_Door(), _Door.address, (65.0, 20.0))])
def test_the_way_through_is_only_a_way(monkeypatch, way, where, patience):
    """Дорога меняет, куда соединяться, но не с кем: сертификат спрашивают у ``api.telegram.org``."""
    asked, answers = [], [{"ok": True, "result": {"username": "x"}}, {"ok": False, "error_code": 401,
                                                                      "description": "Unauthorized"}]
    client = types.SimpleNamespace(post=lambda url, **how: asked.append((url, how)) or types.SimpleNamespace(
        json=lambda: answers.pop(0)))
    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(
        HTTPError=OSError, InvalidURL=KeyError, Timeout=lambda whole, connect: (whole, connect)))
    monkeypatch.setattr(st.station_net, "steady", lambda kind, timeout: client if timeout == (65.0, 8.0) else None)
    call = st.line(TOKEN, [way])
    assert call("getMe") == {"username": "x"}
    url, how = asked[0]
    assert url == f"https://{where}/bot{TOKEN}/getMe" and how["headers"] == {"Host": "api.telegram.org"}
    assert how["extensions"] == {"sni_hostname": "api.telegram.org"} and how.get("timeout") == patience
    with pytest.raises(TelegramError) as refused:
        call("getMe")
    assert refused.value.code == 401
    answers.append({"ok": True, "result": {}})
    call("sendPhoto", chat_id=5, photo=b"PNG", caption="кот")
    how = asked[-1][1]
    assert how["files"] == {"photo": ("photo.png", b"PNG")} and how["data"] == {"chat_id": 5, "caption": "кот"}
    assert "json" not in how
    client.get = lambda url, **how: asked.append((url, how)) or types.SimpleNamespace(status_code=404, content=b"{}")
    assert call("file", path="voice/f1.oga") == b""  # не нашлось
    url, how = asked[-1]
    assert url == f"https://{where}/file/bot{TOKEN}/voice/f1.oga" and how["headers"] == {"Host": "api.telegram.org"}
    assert how["extensions"] == {"sni_hostname": "api.telegram.org"}
    client.get = lambda url, **how: types.SimpleNamespace(status_code=200, content=b"OggS")
    assert call("file", path="voice/f1.oga") == b"OggS"
    client.post = lambda url, **how: (_ for _ in ()).throw(OSError(url))
    with pytest.raises(TelegramError) as lost:
        call("getMe")
    assert lost.value.code == 0 and TOKEN not in str(lost.value)


class ConnectTimeout(OSError):
    """Так ``httpx`` зовёт дорогу, которая не открылась."""


class ReadTimeout(OSError):
    """А так — ту, что оборвалась посреди разговора."""


@pytest.fixture
def roads(monkeypatch):
    """Дороги до Telegram: ``shut`` — что с какой случилось, ``tried`` — куда стучались."""
    made = types.SimpleNamespace(shut={}, tried=[])

    def post(url: str, **_how) -> object:
        where = url.split("/")[2]
        made.tried.append(where)
        if where in made.shut:
            raise made.shut[where](where)
        return types.SimpleNamespace(json=lambda: {"ok": True, "result": where})

    monkeypatch.setitem(sys.modules, "httpx", types.SimpleNamespace(
        HTTPError=OSError, InvalidURL=KeyError, Timeout=lambda whole, connect: None))
    monkeypatch.setattr(st.station_net, "steady", lambda kind, timeout: types.SimpleNamespace(post=post))
    return made


HOUSE, SPARE, STRAIGHT = "100.64.0.8:8444", "100.64.0.9:8444", "api.telegram.org"


def test_when_one_way_dies_another_is_taken(roads):
    """31.12: проход стоял дома, дома пропал интернет — и бот замолчал, хотя у колонки связь была."""
    call = st.line(TOKEN, [HOUSE, SPARE, STRAIGHT])
    assert call("getMe") == HOUSE and call.way() == HOUSE
    roads.shut[HOUSE] = ConnectTimeout
    assert call("sendMessage", chat_id=1, text="поел") == SPARE and call.way() == SPARE
    roads.tried.clear()
    assert call("getMe") == SPARE and roads.tried == [SPARE]  # в закрытую дверь больше не стучимся
    roads.shut[SPARE] = ConnectTimeout
    assert call("getMe") == STRAIGHT and call.way() == ""  # а тут Telegram виден и напрямую
    del roads.shut[HOUSE]
    roads.shut[STRAIGHT] = ConnectTimeout
    assert call("getMe") == HOUSE


def test_letter_that_might_have_gone_is_not_sent_twice(roads):
    call = st.line(TOKEN, [HOUSE, STRAIGHT])
    roads.shut[HOUSE] = ReadTimeout
    with pytest.raises(TelegramError):
        call("sendMessage", chat_id=1, text="поел")
    assert roads.tried == [HOUSE] and call.way() == ""  # но следующее письмо пойдёт другой дорогой
    assert call("sendMessage", chat_id=1, text="еду") == STRAIGHT


def test_every_way_is_shut(roads):
    roads.shut = dict.fromkeys((HOUSE, SPARE, STRAIGHT), ConnectTimeout)
    with pytest.raises(TelegramError) as lost:
        st.line(TOKEN, [HOUSE, SPARE, STRAIGHT])("getMe")
    assert str(lost.value) == "ConnectTimeout" and roads.tried == [HOUSE, SPARE, STRAIGHT]


def test_a_tunnel_tries_another_server_before_it_is_left(roads):
    """Оборвалось на полуслове — тем же туннелем, но другим сервером; оборвалось и там — мимо туннеля. А закрыта его
    дверь — сразу следующей дорогой."""
    tunnel = _Door()
    call = st.line(TOKEN, [tunnel, STRAIGHT])
    for passed in (1, 2):
        roads.shut[tunnel.address] = ReadTimeout
        with pytest.raises(TelegramError):
            call("sendMessage", chat_id=1, text="поел")
        assert call.way() == "туннель" and tunnel.passed == passed
        del roads.shut[tunnel.address]
        assert call("sendMessage", chat_id=1, text="еду") == tunnel.address  # и счёт сбоям — снова с начала
    roads.shut[tunnel.address] = ReadTimeout
    for _ in range(2):
        with pytest.raises(TelegramError):
            call("getUpdates")
    assert call.way() == "" and tunnel.passed == 3 and call("getMe") == STRAIGHT
    call, tunnel.address = st.line(TOKEN, [tunnel, STRAIGHT]), ""
    assert call("getMe") == STRAIGHT and call.way() == "" and tunnel.passed == 3 and "" not in roads.tried


# ------------------------------------------------------------------ туннель и подписка


def test_a_subscription_is_a_way_too(tmp_path):
    """Вписали подписку — ходим туннелем, а сама она остаётся тайной: ни в журнале её, ни на странице."""
    home = _Home(tmp_path)
    assert home.chat.join(TOKEN, f"10.1.1.9:8443\r\n{SUBSCRIPTION}") == ""
    tunnel, *rest = home.telegram.ways
    assert isinstance(tunnel, _Tunnel) and rest == ["10.1.1.9:8443", st.HOST]
    assert home.chat.way == "через сервер «Первый», а всего их 2" and home.chat.hear()
    assert home.chat.via == "https://host.example/…\n10.1.1.9:8443"
    home.start_again()
    assert home.telegram.ways[0].before == _Tunnel.LISTS  # подписка не откроется — пойдём по прежнему списку
    home.telegram.ways[0].lists = {SUBSCRIPTION: ["vless://AAnew@three.example#Третий"]}
    home.telegram.ways[0].learned()
    home.start_again()
    assert home.telegram.ways[0].before == {SUBSCRIPTION: ["vless://AAnew@three.example#Третий"]}
    home.telegram.shut.add("сервер «Первый»")
    assert home.chat.way == "через 10.1.1.9:8443"
    assert not any(word in " ".join(home.lines) for word in ("AA", "example", "Первый"))


def test_what_is_not_a_way_is_said_at_once(home):
    assert home.chat.join(TOKEN, "дома на катане") == station_tunnel.NOT_A_WAY and home.chat.bot == "home_speaker_bot"
    assert home.chat.through(home.chat.ways("https://host.example/…")) == station_tunnel.NOT_A_WAY


def test_a_tunnel_that_does_not_lead_says_why(tmp_path):
    home = _Home(tmp_path)
    home.telegram.shut |= {"сервер «Первый»", st.HOST}
    dug = []

    def dig(*about) -> _Tunnel:
        dug.append(_Tunnel(*about))
        dug[-1].trouble = "пароль не подошёл"
        return dug[-1]

    home.chat._dig = dig
    assert home.chat.join(TOKEN, SUBSCRIPTION).startswith("Telegram не отвечает. Туннель: пароль не подошёл.")
    assert dug[0].closed and home.chat.bot == "" and home.chat.via == "https://host.example/…"


@pytest.mark.parametrize("words", [
    SUBSCRIPTION, "vless://AAid@one.example:443?type=ws#Первый", f"Вот подписка {SUBSCRIPTION}"])
def test_a_way_is_thrown_to_the_bot(home, words):
    """Так удобнее всего: прислал ссылку в чат — и колонка ходит через неё. В чате ссылка не остаётся: это пароль."""
    assert home.chat.through(home.chat.ways("10.1.1.9:8443")) == "Готово: хожу через 10.1.1.9:8443."
    home.invite("Папа", 7)
    said = home.writes(7, words)
    assert said[0].startswith("Готово: хожу через сервер «Первый»") and home.asked == []
    assert home.telegram.ways[1:] == ["10.1.1.9:8443", st.HOST]  # проходы, что вписали раньше, остаются
    assert home.telegram.erased == [(7, 100 + home.telegram.number)]
    assert not any(word in " ".join(home.lines) for word in ("AA", "example"))
    first = home.telegram.ways[0]
    assert home.writes(7, "hy2://AAkey@two.example#Второй") and first.closed and not home.telegram.ways[0].closed
    assert home.chat.through(home.chat.ways("")) == "Готово: хожу напрямую." and home.telegram.ways == [st.HOST]
    assert json.loads((home.base / "telegram.json").read_text("utf-8"))["lists"] == {}  # чужих паролей не храним


def test_a_way_that_does_not_lead_changes_nothing(home):
    home.invite("Папа", 7)
    home.telegram.shut.add("сервер «Первый»")
    assert home.writes(7, SUBSCRIPTION) == ["Этой дорогой до Telegram не дойти. Хожу прежней."]
    assert home.chat.way == "напрямую" and home.chat.via == ""


@pytest.mark.parametrize("words", ["https://example.com/news", "глянь подписку https://example.com/@channel"])
def test_a_page_in_the_chat_is_only_a_page(home, words):
    home.invite("Папа", 7)
    assert home.writes(7, words) == [f"ответ на «{words}»"] and not hasattr(home.telegram, "erased")


# ------------------------------------------------------------------ страница


@pytest.fixture
def site(tmp_path):
    home = _Home(tmp_path)
    made = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, home.lines.append,
                             telegram=TelegramPage(home.chat))
    made.home = home
    return made


def _page(site, body: bytes = b"", peer: str = "192.168.1.20") -> str:
    status, page = asyncio.run(site._handle("POST" if body else "GET", "/telegram", body, {"peer": peer}))
    assert status == "200 OK"
    return page


def test_the_page_leads_from_a_token_to_a_chat(site):
    assert "@BotFather" in _page(site) and ["/telegram", "Телеграм"] in site._links()
    join = f"do=join&token={TOKEN}&via=10.1.1.9:8443".encode()
    assert "Нажми любую кнопку на колонке" in _page(site, join) and site.home.chat.bot == ""
    site.auth.grant()
    page = _page(site, join)
    assert "@home_speaker_bot" in page and TOKEN not in page and "@BotFather" not in page
    page = _page(site, "do=add&name=Мама".encode())
    assert "<b>Мама</b>" in page and site.home.chat.people[0]["link"] in page
    site.home.writes(5, "/start " + site.home.chat.people[0]["link"].partition("start=")[2])
    assert "чат открыт" in _page(site) and "?start=" not in _page(site)
    site.home.chat.trouble = "<ConnectTimeout>"
    assert "Telegram сейчас не отвечает (&lt;ConnectTimeout&gt;)" in _page(site)
    assert "уходит и сама запись" in _page(site) and "уходят только слова" in _page(site, b"do=voices")
    assert "<b>Мама</b>" not in _page(site, "do=drop&name=Мама".encode())
    assert "@BotFather" in _page(site, b"do=leave") and ">10.1.1.9:8443</textarea>" in _page(site)


def test_the_page_changes_the_way(site):
    """Страницу видит любой в домашней сети: дороги на ней — без паролей, но и так их можно оставить."""
    site.auth.grant()
    _page(site, f"do=join&token={TOKEN}".encode())
    page = _page(site, f"do=way&via={quote('10.1.1.9:8443' + chr(10) + SUBSCRIPTION)}".encode())
    assert "Готово: хожу через сервер «Первый», а всего их 2." in page and "AAkey" not in page
    assert ">https://host.example/…\n10.1.1.9:8443</textarea>" in page and "Сейчас — через сервер «Первый»" in page
    page = _page(site, f"do=way&via={quote('https://host.example/…')}".encode())
    assert "Готово" in page and site.home.telegram.ways[0].lists == _Tunnel.LISTS
    site.home.telegram.ways[0].trouble = "сервер не отвечает"
    assert "Туннель не ведёт: сервер не отвечает." in _page(site)
    assert station_tunnel.NOT_A_WAY in _page(site, "do=way&via=никак".encode())


def test_those_who_came_by_tailscale_need_no_button(site):
    """Хозяин в сотне километров от колонки: до её кнопок не дотянуться, а в Tailscale — только свои."""
    assert "Такого бота нет" in _page(site, b"do=join&token=wrong", peer="100.101.102.103")
    assert "Нажми любую кнопку" in _page(site, b"do=join&token=wrong", peer="10.0.0.7")


def test_no_chat_no_page(tmp_path):
    bare = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, print)
    assert asyncio.run(bare._handle("GET", "/telegram", b""))[0].startswith("404")


def test_a_broken_book_is_an_empty_one(tmp_path):
    (tmp_path / "telegram.json").write_text(json.dumps(["чужое"]), encoding="utf-8")
    assert _Home(tmp_path).chat.people == []


# ------------------------------------------------------------------ смайлики и бригада


def test_a_smile_in_reply_is_said_as_a_word(home):
    """28.12 папа отвечал на письма из дома — сердечко в ответе должно прозвучать, а не промолчать."""
    home.invite("Папа", 9)
    assert home.writes(9, "❤️😘", reply=HOME + "я поел") == []
    assert home.writes(9, "Молодец! 👍", reply=HOME + "я убрал посуду") == []
    assert home.aloud() == "Папа передаёт: сердечко и поцелуй. Папа передаёт: Молодец!"


@pytest.mark.parametrize("words, to, text, whom", [
    ("Гром на НГ пусть будет салют", "Гром", "на НГ пусть будет салют", "Грому"),  # 28.12: ушло модели, а не бригаде
    ("Кульман, перемотка работает", "Кульман", "перемотка работает", "Кульману"),
    ("Клод, спасибо!", "Бригада", "спасибо!", "бригаде")])
def test_the_crew_is_called_by_name(home, words, to, text, whom):
    home.invite("Папа", 9)
    assert home.writes(9, words) == [f"ответ на «{words}»"]  # чужая колонка: такой бригады у неё нет
    home.asked.clear()
    home.mail.box()
    assert home.writes(9, words) == [f"Передал {whom}."]
    (letter,) = home.mail.box()["letters"]
    assert (letter["to"], letter["from"], letter["text"]) == (to, "Папа", text) and home.asked == []


def test_loudly_is_not_a_name(home):
    home.invite("Папа", 9)
    assert home.writes(9, "Громко включи радио") == ["ответ на «Громко включи радио»"]
    assert home.writes(9, "Гром") == ["ответ на «Гром»"]  # позвали и ничего не сказали
    assert home.mail.box()["letters"] == []


def test_a_secret_command_is_erased_and_told_to_nobody(tmp_path):
    """«Свяжи с DuckSidian … код»: код живёт три минуты, но и их хватит, если он останется в чате или в журнале."""
    home = _Home(tmp_path)
    assert home.chat.join(TOKEN) == ""
    home.invite("Папа", 7)
    asked = []
    home.chat.station = home.chat.station._replace(
        secret=lambda who, chat, words: asked.append((who, chat, words)) or "Связал." if "код" in words else None)
    assert home.writes(7, "Свяжи с DuckSidian код123") == ["Связал."]
    assert asked == [("Папа", 7, "Свяжи с DuckSidian код123")] and home.asked == []
    assert home.telegram.erased == [(7, 100 + home.telegram.number)]
    assert "код123" not in "\n".join(map(str, home.lines))
    assert home.writes(7, "погаси лампу") == ["ответ на «погаси лампу»"]


def test_a_personal_card_cannot_be_forwarded(tmp_path):
    home = _Home(tmp_path)
    assert home.chat.join(TOKEN) == ""
    home.invite("Папа", 7)
    sent = []
    home.telegram.sendMessage = lambda **fields: sent.append(fields)
    assert home.chat.card(7, "Траты\n12 345 рублей")
    assert sent[0]["protect_content"] is True and sent[0]["chat_id"] == 7
    home.telegram.down = TelegramError(403, "Forbidden: bot was blocked by the user")
    assert not home.chat.card(7, "Траты")
