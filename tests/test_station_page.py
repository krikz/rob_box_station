"""Страница колонки: что она видит, что может нажать и как пишут колонке."""
import asyncio
import base64
import json
import re
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_nap  # noqa: E402
import station_page  # noqa: E402
import station_setup as ss  # noqa: E402
from station_media import RADIO  # noqa: E402

HTML = (ROOT / "assets" / "page" / "index.html").read_text(encoding="utf-8")
PICTURE = (ROOT / "assets" / "page" / "picture.html").read_text(encoding="utf-8")


class _Device:
    """Проигрыватель, лампа или пылесос: запоминает, о чём просили."""

    def __init__(self, about, **more) -> None:
        self.orders, self._about = [], about
        self.__dict__.update(more)

    def about(self):
        return self._about

    def do(self, order) -> str:
        self.orders.append(order[:3])
        return "Хорошо."

    def now(self, order) -> str:
        """Пылесос: не переспрашивая."""
        self.sure = True
        return self.do(order)


class _Alarms:
    ringing = ()

    def rows(self) -> list:
        return [("t1", "Таймер, ещё 8 минут")]

    def typed(self, text: str) -> str:
        return f"Поставил: {text}."

    def drop(self, key: str) -> str:
        return f"Отменил: {key}."


class _Room:
    """Колонка со всем подставным и её страница."""

    def __init__(self) -> None:
        self.asked, self.did = [], []
        self.player = _Device({"playing": True, "title": "Конь"}, asked=self._asked)
        self.light = _Device({"on": True}, frame=lambda: b"\x01" * 1536, hang=self._hang)
        self.vacuum = _Device({"name": ""}, known=lambda: True, glance=self._glance,
                              places=types.SimpleNamespace(rows=[types.SimpleNamespace(name="Кухня")]))
        self.tv = _Device({}, known=lambda: True, glance=lambda: {"on": True}, settle=lambda: self.did.append("видно"))
        self.glanced = 0
        self.mail = types.SimpleNamespace(shown=lambda: [{"id": 4, "from": "Гром"}],
                                          seen=lambda letter, text: f"Передал: {text}." if text else "",
                                          unsent=lambda: [{"id": 7, "text": "лампа моргает", "link": "https://"}],
                                          drop=lambda letter: self.did.append(f"убрать {letter}"))
        self.routines = _Device(None, rows=lambda: [{"words": "я ушёл", "deeds": ["погаси свет"]}])
        self.live = types.SimpleNamespace(player=self.player, light=self.light, vacuum=self.vacuum, alarms=_Alarms(),
                                          mail=self.mail, routines=self.routines, tv=self.tv, doing="off",
                                          spent=types.SimpleNamespace(line=lambda: "На Яндекс ушло: сегодня 3 ₽"),
                                          from_page=lambda: self.did.append("со страницы"))
        self.letters = station_page.Letters()
        self.page = station_page.Page(
            self.live, self.letters, {"mic_muted": False}, percent=lambda: 60, volume=self.did.append,
            mute=lambda off: self.did.append(off) or not off, wifi=lambda: "KRIKZ", version="v1", path=ROOT / "assets" / "page" / "index.html")

    def _hang(self, name: str, source: str) -> str:
        self.hung = name, source
        return f"На лампе — {name}."

    def _asked(self, text: str):
        self.asked.append(text)
        return station_page.station_media_ask.Order("start", RADIO, "джаз") if "радио" in text else None

    def _glance(self) -> str:
        self.glanced += 1
        return "На базе."

    def do(self, **wish) -> str:
        return asyncio.run(self.page.do(wish))


@pytest.fixture
def room() -> _Room:
    return _Room()


# ------------------------------------------------------------------ что видно


def test_everything_that_goes_on(room):
    seen = room.page.state()
    assert {key: seen[key] for key in ("version", "wifi", "doing", "muted", "nap", "volume", "note")} == {
        "version": "v1", "wifi": "KRIKZ", "doing": "off", "muted": False, "nap": "", "volume": 60, "note": [0, ""]}
    assert seen["player"]["title"] == "Конь" and seen["lamp"] == {"on": True}
    assert seen["alarms"] == {"ringing": False, "rows": [("t1", "Таймер, ещё 8 минут")]}
    assert seen["vacuum"] == {"name": "Пылесос", "line": "На базе.", "places": ["Кухня"]}
    assert seen["mail"] == [{"id": 4, "from": "Гром"}] and seen["tv"] == {"on": True}
    assert [letter["id"] for letter in seen["unsent"]] == [7]
    assert seen["routines"] == [{"words": "я ушёл", "deeds": ["погаси свет"]}] and "3 ₽" in seen["spent"]
    room.page.state()
    assert room.glanced == 1  # страница спрашивает чаще, чем стоит будить пылесос
    json.dumps(seen)


def test_page_tells_that_it_sleeps(room, monkeypatch):
    """Молчит и не отзывается — не сломалась ли? Страница скажет, что спит и до скольких."""
    until = time.time() + 600
    monkeypatch.setenv(station_nap.SETTING, f"{until:.0f}")
    assert room.page.state()["nap"] == time.strftime("%H:%M", time.localtime(round(until)))


def test_house_without_devices(room):
    room.vacuum.known = room.tv.known = lambda: False
    assert room.page.state()["vacuum"] is room.page.state()["tv"] is None
    room.live.player = room.live.light = room.live.vacuum = room.live.alarms = room.live.mail = room.live.tv = None
    room.live.routines = room.live.spent = None
    seen = room.page.state()
    assert seen["player"] == {} and not seen["lamp"] and not seen["alarms"] and room.page.frame() == b""
    assert seen["mail"] == seen["unsent"] == [] and seen["routines"] is seen["tv"] is None
    for wish in ({"what": "mail", "letter": 4}, {"what": "routine", "forget": "я ушёл"}):
        with pytest.raises(ValueError):
            room.do(**wish)


def test_what_turned_out_later_is_told_on_the_page(room):
    room.page.note("Готово: кот на крыше.")
    assert room.page.state()["note"] == [1, "Готово: кот на крыше."]


# ------------------------------------------------------------------ что нажали


@pytest.mark.parametrize("wish, device, order", [
    ({"what": "player", "do": "pause"}, "player", ("pause", "", "")),
    ({"what": "play", "text": "радио джаз"}, "player", ("start", RADIO, "джаз")),
    ({"what": "lamp", "do": "draw", "text": "кот"}, "light", ("draw", "кот", False)),
    ({"what": "lamp", "do": "off"}, "light", ("off", "", False)),
    ({"what": "lamp", "do": "dance", "text": "0"}, "light", ("dance", "0", False)),
    ({"what": "vacuum", "do": "home"}, "vacuum", ("home", "", False))])
def test_button_asks_the_device(room, wish, device, order):
    assert room.do(**wish) == "Хорошо." and getattr(room, device).orders == [order]
    assert room.did == ["со страницы"]


def test_volume_microphone_and_alarms(room):
    assert room.do(what="volume", percent=140) == ""
    assert "выключен" in room.do(what="mic", on=False) and "слушаю" in room.do(what="mic", on=True)
    room.page._mute = lambda off: False  # выключен кнопкой на колонке
    assert "только ею" in room.do(what="mic", on=True)
    assert [one for one in room.did if one != "со страницы"] == [100, True, False]
    assert room.do(what="alarm", say="таймер на 10 минут") == "Поставил: таймер на 10 минут."
    assert room.do(what="alarm", drop="t1") == "Отменил: t1."


def test_routine_is_done_by_its_words_and_forgotten_by_a_button(room, monkeypatch):
    """Исполнить и назначить — теми же словами, что и вслух: решает разговор."""
    async def ask(text: str, aloud: bool, who: str) -> str:
        return f"{text}: {aloud}{who}"

    monkeypatch.setattr(room.letters, "ask", ask)
    assert room.do(what="routine", say="я ушёл") == "я ушёл: False" and not room.routines.orders
    assert room.do(what="routine", forget="я ушёл") == "Хорошо." and room.routines.orders == [("forget", "я ушёл")]


def test_one_room_is_cleaned(room):
    room.do(what="vacuum", do="start", place="Кухня")
    assert room.vacuum.sure and room.vacuum.orders == [("start", "Кухня", False)]


@pytest.mark.parametrize("wish, order, hushed", [
    ({"do": "show", "text": "мультики"}, ("show", "мультики"), ["pause"]),
    ({"do": "volume", "text": "35"}, ("volume", "35"), []), ({"do": "pause"}, ("pause", ""), [])])
def test_the_tv_obeys_and_the_radio_makes_way(room, wish, order, hushed):
    """Телевизор сейчас зазвучит — своё радио колонка ставит на паузу. Отвечаем, когда нажатое уже видно."""
    room.player.playing = True
    assert room.do(what="tv", **wish) == "Хорошо." and room.tv.orders == [order]
    assert [done[0] for done in room.player.orders] == hushed and room.did == ["со страницы", "видно"]


def test_a_letter_is_read_and_answered_on_the_page(room):
    assert room.do(what="mail", letter=4) == ""
    assert room.do(what="mail", letter="4", text=" и \n так ") == "Передал: и так."
    assert room.do(what="mail", drop=7) == "" and room.did[-1] == "убрать 7"


def test_clean_means_clean(room):
    """Вслух колонка переспрашивает, а кнопку «Убрать» случайно не скажут."""
    room.do(what="vacuum", do="start")
    assert room.vacuum.sure and room.vacuum.orders == [("start", "", False)]


@pytest.mark.parametrize("wish", [
    {}, {"what": "wifi"}, {"what": "player", "do": "start"}, {"what": "lamp", "do": "dawn"},
    {"what": "vacuum", "do": "go"}, {"what": "tv", "do": "forget"}, {"what": "__class__"},
    {"what": "picture", "wide": 16, "frames": []}, {"what": "picture", "wide": 16, "frames": ["AAAA"]}])
def test_other_buttons_do_not_exist(room, wish):
    with pytest.raises(ValueError):
        room.do(**wish)
    assert not room.player.orders and not room.light.orders and not room.vacuum.orders and not room.tv.orders


def test_picture_from_a_phone_goes_to_the_lamp(room, tmp_path):
    """Точки присылает страница, а программу для лампы собирает колонка: чужого в неё не попадёт."""
    shot = base64.b64encode(b"\xff\x80\x00" * 256).decode()
    wish = {"what": "picture", "name": ' кот "Пират"\n', "wide": 16, "seconds": 2, "frames": [shot, shot]}
    status, answer, _ = _ask(_server(tmp_path, page=room.page), "POST", "/do", wish)
    name, source = room.hung
    assert status == "200 OK" and json.loads(answer)["said"] == 'На лампе — Кот "Пират".'
    assert source.startswith('effect "Кот  Пират"') and "frame shot1 {" in source and "fmod(t * 1, 2)" in source
    room.live.light = None
    with pytest.raises(ValueError):
        room.do(**wish)


@pytest.mark.parametrize("typed, asked", [
    ("сказка Золушка", "включи сказку Золушка"), ("Книга", "включи книгу"), ("джаз", "включи джаз")])
def test_things_are_named_as_they_are_written(room, typed, asked):
    """Код такого не понял — просьба идёт в разговор, как и сказанная вслух."""
    async def play() -> str:
        doing = asyncio.ensure_future(room.page.do({"what": "play", "text": typed}))
        letter = await room.letters.before(asyncio.get_running_loop().create_future())
        assert letter.text == asked and not letter.aloud
        letter.answer.set_result("Включаю.")
        return await doing

    assert asyncio.run(play()) == "Включаю." and room.asked == [asked]


# ------------------------------------------------------------------ письма


def test_letters_wait_for_no_voice_and_voice_for_no_letters():
    async def talk() -> None:
        letters, loop = station_page.Letters(), asyncio.get_running_loop()
        voice = loop.create_future()
        asking = asyncio.ensure_future(letters.ask("который час", True))
        letter = await letters.before(voice)
        assert (letter.text, letter.aloud) == ("который час", True)
        letter.answer.set_result("Полдень.")
        assert await asking == "Полдень."
        loop.call_later(0.02, voice.set_result, "фраза")
        assert await letters.before(voice) is None
        second = asyncio.ensure_future(letters.ask("а теперь?", False))  # пришло, пока отвечали вслух, — не потеряется
        await asyncio.sleep(0)
        assert (await letters.before(voice)).text == "а теперь?"
        second.cancel()

    asyncio.run(talk())


def test_a_letter_from_the_chat_is_signed(room):
    async def talk() -> str:
        asking = asyncio.ensure_future(room.page.say(" что  играет? ", True, "Папа"))
        letter = await room.letters.before(asyncio.get_running_loop().create_future())
        assert letter[:2] == ("что играет?", True) and letter.who == "Папа"
        letter.answer.set_result("Джаз.")
        return await asking

    assert asyncio.run(talk()) == "Джаз."


def test_the_lamp_is_not_shot_while_it_is_being_painted(room):
    assert room.page.shot() == b"\x01" * 1536
    room.light.about = lambda: {"painting": "кот"}
    assert room.page.shot() == b"" and room.page.frame()
    room.live.light = None
    assert room.page.shot() == b""


@pytest.mark.parametrize("text", ["", "  \n "])
def test_empty_letter_is_not_sent(room, text):
    with pytest.raises(ValueError):
        asyncio.run(room.page.say(text, False))


def test_letter_is_to_the_speaker_and_its_answer_is_lines():
    assert station_page.addressed("который час", ("игорёк",)) == "Игорёк, который час"
    assert station_page.addressed("Игорёк, который час", ("игорёк",)) == "Игорёк, который час"
    assert station_page.told(["Рисую. ", "Рисую.", "", "Готово."]) == "Рисую.\nГотово." and station_page.told([]) == ""


# ------------------------------------------------------------------ по сети


def _server(tmp_path, **parts) -> ss.SettingsServer:
    return ss.SettingsServer(tmp_path / "settings.json", tmp_path / ".env", ss.Auth(), lambda *a: None,
                             lambda line: None, **parts)


def _ask(server, method: str, path: str, wish=None, **headers) -> tuple:
    body = b"" if wish is None else json.dumps(wish).encode()
    return asyncio.run(server._handle(method, path, body, {"host": "station", **headers}))


def test_page_is_served(room, tmp_path):
    server = _server(tmp_path, page=room.page, memory=object(), vacuum=object())
    assert _ask(server, "GET", "/")[:2] == ("200 OK", HTML)
    assert _ask(server, "GET", "/picture")[:2] == ("200 OK", PICTURE)
    status, seen, kind = _ask(server, "GET", "/state")
    assert status == "200 OK" and kind == ss.JSON
    assert [href for href, _ in json.loads(seen)["links"]] == ["/settings", "/memory", "/vacuum", "/log"]
    assert _ask(server, "GET", "/lamp/frame") == ("200 OK", b"\x01" * 1536, "application/octet-stream")


def test_press_answers_with_what_changed(room, tmp_path):
    server = _server(tmp_path, page=room.page)
    status, answer, _ = _ask(server, "POST", "/do", {"what": "player", "do": "next"}, origin="http://station")
    answer = json.loads(answer)
    assert status == "200 OK" and answer["said"] == "Хорошо." and answer["state"]["volume"] == 60
    assert _ask(server, "POST", "/do", {"what": "player", "do": "next"}, origin="http://evil")[0] == "403 Forbidden"
    assert room.player.orders == [("next", "", "")]


@pytest.mark.parametrize("path, wish", [
    ("/do", {"what": "reboot"}), ("/do", []), ("/do", {"what": "volume"}), ("/do", {"what": "volume", "percent": "?"}),
    ("/say", {"text": " "}), ("/say", 5)])
def test_nonsense_is_refused(room, tmp_path, path, wish):
    assert _ask(_server(tmp_path, page=room.page), "POST", path, wish)[0] == "400 Bad Request"


def test_nobody_answers_the_letter(room, tmp_path, monkeypatch):
    monkeypatch.setattr(station_page, "LETTER_S", 0.01)
    assert _ask(_server(tmp_path, page=room.page), "POST", "/say", {"text": "ау"})[0] == "504 Gateway Timeout"


def test_without_a_talk_there_are_only_settings(tmp_path, monkeypatch):
    """Ключей ещё нет: разговора нет, а вписать их где-то надо."""
    server = _server(tmp_path)

    async def no_wifi() -> dict:
        return {}

    monkeypatch.setattr(server, "_wifi_info", no_wifi)
    for path in ("/", "/settings"):
        status, page = _ask(server, "GET", path)
        assert status == "200 OK" and "Ключи" in page
    assert _ask(server, "GET", "/state")[0] == _ask(server, "POST", "/do", {})[0] == "404 Not Found"


# ------------------------------------------------------------------ сама страница


def test_page_needs_no_internet():
    """Дома интернета может и не быть, а колонку и лампу слушаться надо."""
    for page in (HTML, PICTURE):
        assert not re.search(r"""(?:src|href)=["'](?:https?:)?//""", page)
    assert set(re.findall(r"https?://[^'\" )]+", HTML)) == {"http://www.w3.org/2000/svg"}


@pytest.mark.parametrize("name", ["index", "picture"])
def test_script_finds_everything_it_looks_for(name):
    page = {"index": HTML, "picture": PICTURE}[name]
    ids = re.findall(r'\bid="([\w-]+)"', page)
    assert len(ids) == len(set(ids)) and set(re.findall(r'\$\("([\w-]+)"\)', page)) <= set(ids)


#: Синее поле 8×6, по нему сверху вниз едет жёлтый прямоугольник 3×2: три кадра, 80, 120 и 200 мс.
GIF = ("R0lGODlhCAAGAIEAAPrcAAAAyAAAAAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQACAAAACwAAAAACAAGAAAIFAADCBxIEIBBggEM"
       "AkDIsKHDAAEBACH5BAEMAAIALAIAAQADAAMAgfrcAAAAyAAAAAAAAAgJAAMIFEAQgMGAACH5BAEUAAIALAIAAgADAAMAgfrcAAAA"
       "yAAAAAAAAAgJAAMIFEAQgMGAADs=")
_DECODES = """
const fs = require("fs"), page = fs.readFileSync(process.argv[1], "utf8"), kit = {exports: {}};
new Function("module", page.slice(page.indexOf("<script>") + 8, page.indexOf("</script>")))(kit);
const {gif, crisp, palette, ground, cleared, FINE, HIGH} = kit.exports;
const moving = gif(new Uint8Array(Buffer.from(process.argv[2], "base64")), 2), W = 16 * FINE;
const spot = new Uint8ClampedArray(4 * W * HIGH * FINE).fill(255);
for (let y = 32; y < 96; y++) for (let x = 32; x < 96; x++) spot.set([200, 0, 0, 255], 4 * (y * W + x));
const back = ground([spot], 16);
cleared([spot], 16, back);
const [dots] = crisp([spot], 16, palette([spot]));
const {wide, high, long, shots} = moving, notGif = gif(new Uint8Array([1, 2, 3]), 2);
console.log(JSON.stringify({wide, high, long, shots: shots.map(one => [...one]), dots: [...dots], notGif}));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="нет node")
def test_page_turns_a_picture_into_dots():
    """Гифку страница разбирает сама: браузер отдаёт ей только первый кадр. Белый фон на лампе не горит."""
    done = subprocess.run(["node", "-e", _DECODES, str(ROOT / "assets" / "page" / "picture.html"), GIF],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    seen = json.loads(done.stdout or done.stderr)
    assert (seen["wide"], seen["high"], seen["long"], seen["notGif"]) == (8, 6, 400, None)
    assert len(seen["shots"]) == 2, "кадров не больше, чем просили"
    for number, shot in enumerate(seen["shots"]):
        yellow = {(at // 4 % 8, at // 32) for at in range(0, len(shot), 4) if shot[at] > 200}
        assert yellow == {(x, y) for x in (2, 3, 4) for y in (1 + number, 2 + number)}
    dots = [tuple(seen["dots"][at:at + 3]) for at in range(0, 768, 3)]
    inside = [4 <= at % 16 < 12 and 4 <= at // 16 < 12 for at in range(256)]
    assert all((dot[0] > 180 and max(dot[1:]) < 20) if red else max(dot) < 20 for dot, red in zip(dots, inside))


def test_main_page_finds_its_forms():
    ids = re.findall(r'\bid="([\w-]+)"', HTML)
    asked = set(re.findall(r'\$\("([\w-]+)"\)', HTML)) | set(re.findall(r'form\("([\w-]+)", "([\w-]+)"', HTML)[0])
    assert asked <= set(ids)


def test_buttons_of_the_page_are_known_here():
    assert set(re.findall(r'data-do="(\w+)"', HTML)) <= set(station_page.PLAYER)
    assert set(re.findall(r'data-vac="(\w+)"', HTML)) == set(station_page.VACUUM)
    for asked in (r'data-tv="(\w+)"', r'what: "tv", do: "(\w+)"'):
        assert set(re.findall(asked, HTML)) <= set(station_page.TV)
    assert set(re.findall(r'what: "lamp", do: "(\w+)"', HTML)) <= set(station_page.LAMP)
