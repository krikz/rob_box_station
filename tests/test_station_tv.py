"""Телевизор целиком: просьба → что нажали на приставке → что услышал человек. Приставка отвечает по настоящему ADB."""

import base64
import contextlib
import json
import os
import sys
import threading
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_tv  # noqa: E402
from station_adb import AdbError, Key  # noqa: E402
from station_media import Offline  # noqa: E402
from station_tv import (GLANCED_S, NEAR_S, OVERLAY_APP, OVERLAY_CHARS, OVERLAY_PICTURE_MOST,  # noqa: E402
                        OVERLAY_UP_S, PLACE_S, SILENT_S, Order, Tv, _OVERLAY_START, app_of, install_tool, tool_row)
from station_youtube import Video  # noqa: E402
from tv_kit import Box, session  # noqa: E402

KEY = Key.make()
CATS = [Video("cat-1", "Кот Басик 🐱 Все серии | Мультики", 600), Video("cat-2", "Три кота", 900)]


class _Home:
    """Колонка и приставка в одной сети."""

    def __init__(self, base: Path) -> None:
        self.base, self.box, self.now, self.lines, self.told = base, Box(), 1000.0, [], []
        self.over = threading.Event()
        self.tubes, self.wished = [], []  # что найдёт YouTube (``None`` — не ответит) и о чём его спросили
        self.tv = self.again()

    def again(self) -> Tv:
        """Колонку перезапустили."""
        made = Tv(self.base, self.lines.append, port=self.box.port, waits=(2.0,), clock=lambda: self.now,
                  pause=self._rest, tube=self._tube, overlay_port=self.box.overlay.port)
        made.tell = self._told
        return made

    def _tube(self, wish: str) -> list:
        self.wished.append(wish)
        if self.tubes is None:
            raise Offline("youtube: молчит")
        return self.tubes

    def _rest(self, seconds: float) -> None:
        self.now += seconds

    def _told(self, line: str) -> None:
        self.told.append(line)
        self.over.set()

    def join(self) -> None:
        """Подключена раньше: ключ в книге, и приставка ему верит."""
        (self.base / "tv.json").write_text(json.dumps(
            {"key": [f"{KEY.n:x}", f"{KEY.d:x}"], "host": "127.0.0.1", "name": "DQ08", "serial": "SN-1"}))
        self.box.trusts.add(KEY.n)
        self.tv = self.again()

    def say(self, text: str, aside: bool = False) -> str:
        """Фраза человека → ответ колонки; просьба не к телевизору — пусто."""
        order = self.tv.asked(text, aside)
        return self.tv.do(order) if order else ""

    def shown(self, text: str) -> list:
        """Попросить показать и дождаться, чем кончится: команды приставке."""
        self.say(text)
        return self.sought()

    def sought(self) -> list:
        for thread in threading.enumerate():
            if thread.name.endswith("(_seek)"):
                thread.join(10)
        return self.box.done

    def lose(self) -> None:
        """Приставка пропала из сети."""
        self.tv._book["host"], self.tv._waits = "127.0.0.9", (0.3,)  # noqa: SLF001

    def tended(self, back: bool = False) -> list:
        """Прошло полминуты: колонка посмотрела, на связи ли приставка. ``back`` — она вернулась."""
        if back:
            self.tv._book["host"], self.tv._waits = "127.0.0.1", (5.0,)  # noqa: SLF001
        self.tv.tend()
        return self.sought()


@pytest.fixture
def home(tmp_path):
    made = _Home(tmp_path)
    made.join()
    yield made
    made.box.close()


@pytest.fixture
def stranger(tmp_path):
    """Колонка, у которой приставки ещё нет."""
    made = _Home(tmp_path)
    yield made
    made.box.close()


# ------------------------------------------------------------------ пульт


def test_it_wakes_and_sleeps(home):
    assert home.say("включи телевизор") == "Телевизор уже включён." and home.box.done == []
    assert home.say("выключи телевизор") == "Выключаю." and not home.box.awake
    assert home.say("выключи телевизор") == "Приставка и так спит."
    assert home.say("включи телевизор") == "Включаю телевизор." and home.box.awake
    assert home.box.done == ["input keyevent KEYCODE_SLEEP", "input keyevent KEYCODE_WAKEUP"]


def test_a_tv_put_out_by_its_remote_is_not_called_on(home):
    """28.12 ночью: CEC у домашнего монитора нет, его погасили кнопкой, а приставка не уснула — с фильмом на паузе. На
    «включи телевизор» колонка ответила бы «уже включён». Экран пропал с кабеля — так и сказать."""
    home.box.lit = False
    assert home.say("включи телевизор") == "Приставка работает, а экран погашен — включи его кнопкой или пультом."
    home.box.awake = False
    assert home.say("включи телевизор") == "Включаю телевизор. Только экран погашен — включи его кнопкой или пультом."
    assert home.box.done == ["input keyevent KEYCODE_WAKEUP"]
    home.box.sessions = session("ru.ivi.client", 2)
    assert home.say("продолжай на телевизоре") == "Продолжаю. Только экран погашен — включи его кнопкой или пультом."
    home.box.lit = True
    assert home.say("включи телевизор") == "Телевизор уже включён."
    assert home.say("продолжай на телевизоре") == "Продолжаю."


def test_a_video_into_a_dark_tv_is_told(home):
    """Включилось — колонка молчит: видно и так. Но не в погашенный экран."""
    home.tubes, home.box.links, home.box.lit = CATS, 0, False
    assert home.shown("включи на телевизоре мультики про котиков") == [_link("cat-1", "com.google.android.youtube.tv")]
    assert home.told == ["Включил, только экран погашен — включи его кнопкой или пультом."]


@pytest.mark.parametrize("text, key, said", [
    ("телевизор, пауза", "pause", "Поставил на паузу."), ("продолжай на телевизоре", "play", "Продолжаю."),
    ("следующую серию на телевизоре", "next", "Включаю следующее."),
    ("предыдущее видео на телевизоре", "previous", "Включаю предыдущее.")])
def test_the_player_is_ruled_whatever_the_app(home, text, key, said):
    assert home.say(text) == "На телевизоре сейчас ничего не играет." and home.box.done == []
    home.box.sessions = session("com.android.bluetooth", 7) + session("ru.ivi.client", 3)
    assert home.say(text) == said and home.box.done == [f"cmd media_session dispatch {key}"]


def test_a_film_that_was_left_goes_on(home):
    """Вышли из плеера, выключили телевизор, перезапустили колонку — «продолжи» открывает то же видео: где его бросили,
    приложение помнит само."""
    home.tubes = CATS
    home.shown("включи на телевизоре котиков")
    assert home.say("продолжай") == "Продолжаю." and home.box.done[-1] == "cmd media_session dispatch play"
    home.say("телевизор, домой")
    assert home.say("продолжай") == "Продолжаю: Кот Басик." and home.box.done[-1] == _link("cat-1")
    home.box.tube, home.box.awake, home.tv = "", False, home.again()
    assert home.say("продолжаем просмотр") == "Продолжаю: Кот Басик."
    assert home.box.done[-2:] == ["input keyevent KEYCODE_WAKEUP", _link("cat-1")]
    home.box.packages.append("limehd.ru.ctv")
    home.say("включи НТВ")
    assert home.say("верни фильм") == "Продолжаю: Кот Басик." and home.box.done[-1] == _link("cat-1")


def test_without_a_film_there_is_nothing_to_go_on_with(home):
    assert home.say("продолжаем просмотр") == "На телевизоре сейчас ничего не играет." and home.box.done == []
    home.tubes = CATS
    home.shown("включи на телевизоре котиков")
    home.box.tube, home.box.packages = "", ["com.vk.vkvideo"]  # YouTube с приставки убрали
    home.box._shell = lambda command, shell=home.box._shell: (  # noqa: SLF001
        "Error: unable to resolve Intent" if command.endswith("-p ") else shell(command))
    assert home.say("продолжай") == "На телевизоре сейчас ничего не играет."


@pytest.mark.parametrize("text, level", [
    ("сделай телевизор погромче", 11), ("телевизор потише", 7), ("громкость телевизора 20 процентов", 3),
    ("громкость телевизора на максимум", 15), ("громкость телевизора 900", 15)])
def test_volume_is_told_in_percent(home, text, level):
    assert home.say(text) == f"Громкость телевизора {round(100 * level / 15)} из ста." and home.box.level == level


def test_sound_goes_off_and_comes_back(home):
    assert home.say("выключи звук на телевизоре") == "Выключил звук у телевизора." and home.box.muted
    home.say("выключи звук на телевизоре")
    assert home.box.muted  # кнопка на пульте переключает: второй раз её не нажали
    assert home.say("телевизор погромче") == "Громкость телевизора 73 из ста." and not home.box.muted
    home.box.muted = True
    assert home.say("включи звук на телевизоре") == "Громкость телевизора 73 из ста." and not home.box.muted


@pytest.mark.parametrize("sessions, said", [
    ("", "Телевизор включён, но ничего не играет."),
    (session("a", 3), "По телевизору что-то идёт, а названия приставка не говорит."),
    (session("a", 2, about="Жихарка, Колобок и другие, Прамс, null") + session("b", 0),
     "На телевизоре пауза: Жихарка, Колобок и другие."),
    (session("a", 2, about="Старое, x, null") + session("b", 3, about="Кот Басик, x, null"),
     "По телевизору идёт: Кот Басик.")])
def test_it_tells_what_is_on(home, sessions, said):
    home.box.sessions = sessions
    assert home.say("что идёт по телевизору?") == said
    home.box.awake = False
    assert home.say("что идёт по телевизору?") == "Приставка спит."


# ------------------------------------------------------------------ страница колонки


def test_the_page_sees_what_is_on_and_does_not_wait_for_it(home):
    home.box.sessions = session("ru.ivi.client", 3, about="Кот Басик, x, null")
    first = home.tv.glance()
    assert first["on"] is None and first["asking"] and first["host"] == "127.0.0.1"
    home.tv.settle(10)
    seen = home.tv.glance()
    assert (seen["on"], seen["title"], seen["playing"], seen["paused"]) == (True, "Кот Басик", True, False)
    assert seen["volume"] == 60
    home.tv.do(Order("off"))
    home.tv.settle(10)
    assert home.tv.glance()["on"] is False
    home.now += GLANCED_S + 1  # страницу закрыли: приставку больше не беспокоим
    home.tv.settle(10)
    for thread in threading.enumerate():
        if thread.name.endswith("(_look)"):
            thread.join(10)
    assert not home.tv._looking  # noqa: SLF001


def test_a_silent_tv_is_not_asked_all_the_time(home):
    home.box.close()
    home.tv.glance()
    home.tv.settle(10)
    seen = home.tv.glance()
    assert seen["on"] is None and not seen["asking"] and sum("взгляд" in line for line in home.lines) == 1
    home.now += SILENT_S
    assert home.tv.glance()["asking"]


# ------------------------------------------------------------------ что показать


def _link(video: str, app: str = "com.google.android.youtube.tv") -> str:
    return f"am start -a android.intent.action.VIEW -d 'https://www.youtube.com/watch?v={video}' -p {app}"


@pytest.mark.parametrize("more, app", [([], "com.google.android.youtube.tv"),
                                       (["com.teamsmart.videomanager.tv", "org.smarttube.stable"],
                                        "org.smarttube.stable")])
def test_a_video_is_found_on_youtube_and_opened_by_a_link(home, more, app):
    """Сперва плеер ещё показывает то, что играло до ссылки, — это не ответ. SmartTube лучше: у него нет рекламы."""
    home.tubes, home.box.links, home.box.awake = CATS, 2, False
    home.box.packages += more
    assert home.shown("включи на телевизоре мультики про котиков") == [
        "input keyevent KEYCODE_WAKEUP", _link("cat-1", app)]
    assert home.wished == ["мультики про котиков"] and home.told == [] and home.box.links < 0
    assert home.say("что сейчас по телевизору?") == "По телевизору идёт: Кот Басик."  # сам плеер названия не знает


@pytest.mark.parametrize("tubes, links, why", [
    (None, 0, "YouTube не отвечает"), ([], 0, "На YouTube не нашлось"),
    (CATS, None, "На YouTube нашлось «Кот Басик», но не включилось")])
def test_without_youtube_it_looks_in_vk_and_says_so(home, tubes, links, why):
    """YouTube не ответил, ничего не нашёл или не заиграл — а мультик всё равно будет. И слышно, почему он в ВК."""
    home.tubes, home.box.links = tubes, links
    assert "input tap 960 366" in home.shown("включи на телевизоре котиков")
    assert home.told == [f"{why}, включил в «ВК Видео»."]
    assert urllib.parse.unquote(home.box.query) == "котиков"


@pytest.mark.parametrize("tubes, links, told", [
    (None, 0, "YouTube сейчас не отвечает. Попробуй чуть позже."),
    ([], 0, "На YouTube по запросу «кирборкджи» ничего не нашлось. Попробуй сказать иначе."),
    (CATS, None, "На YouTube нашлось «Кот Басик», но не включилось. Скажи «другое» — включу следующее.")])
def test_youtube_asked_for_by_name_is_not_swapped_for_vk(home, tubes, links, told):
    """29.12: имя расслышали как «кирборкджи», YouTube по нему ничего не нашёл, и трижды включилось чужое видео из «ВК
    Видео», хотя просили «на youtube, на youtube». Что искали, слышно — слышно и то, что ослышались."""
    home.tubes, home.box.links = tubes, links
    home.shown("включи на ютубе кирборкджи")
    assert home.told == [told] and home.box.query == ""


def test_without_the_youtube_app_vk_is_only_offered(home):
    home.box.packages.remove("com.google.android.youtube.tv")
    home.shown("включи на ютубе котиков")
    assert home.told == ["На приставке нет YouTube. Скажи «найди в ВК» и что искать — поищу там."]
    assert home.box.query == ""


def test_the_place_the_model_lost_is_remembered(home):
    """29.12: на «… на youtube ищи» модель попросила найти видео, а где — не сказала. Но это помнится, только пока речь
    о той же фразе."""
    wish = Order("show", "кирборкджи")
    home.tv.asked("а кирборкджи на youtube поищешь?")
    home.tv.answer(wish)
    home.sought()
    assert "На YouTube" in home.told[-1] and home.box.query == ""
    home.tv.asked("а кирборкджи на youtube поищешь?")
    home.now += PLACE_S
    home.tv.answer(wish)
    home.sought()
    assert urllib.parse.unquote(home.box.query) == "кирборкджи"
    home.box.query = ""
    home.tv.asked("а кирборкджи на youtube поищешь?")
    home.tv.asked("а просто так поищешь?")  # следующая фраза — уже без него
    home.tv.answer(wish)
    home.sought()
    assert urllib.parse.unquote(home.box.query) == "кирборкджи"


def test_the_place_waits_for_the_tv_together_with_the_wish(home):
    """Приставка вернулась через минуты: где искать, и тогда не забыто."""
    home.lose()
    home.tv.asked("а кирборкджи на youtube поищешь?")
    home.tv.answer(Order("show", "кирборкджи"))
    home.sought()
    home.now += PLACE_S + 60
    home.tended(back=True)
    assert home.told[1:] == ["Приставка вернулась. Ищу на телевизоре: кирборкджи.",
                             "На YouTube по запросу «кирборкджи» ничего не нашлось. Попробуй сказать иначе."]
    assert home.box.query == ""


@pytest.mark.parametrize("text, front", [
    ("включи на ютубе котиков", "com.google.android.youtube.tv"), ("открой ютуб", "com.google.android.youtube.tv"),
    ("включи НТВ", "limehd.ru.ctv")])
def test_vk_that_is_left_does_not_play_on_in_a_corner(home, text, front):
    """29.12: играло «ВК Видео», попросили с ютуба — оно свернулось в окошко и играло дальше. Два видео разом приставка
    не тянет, а колонка слушала его плеер, решила, что YouTube не заиграл, и включила «ВК Видео» снова."""
    home.box.packages.append("limehd.ru.ctv")
    home.shown("найди на телевизоре в ВК видео котиков")
    assert home.box.front == "com.vk.vkvideo"
    home.tubes, home.box.query = CATS, ""
    home.shown(text)
    assert (home.box.front, home.box.pinned, home.box.query, home.told) == (front, "", "", [])


def test_vk_on_the_screen_is_not_started_anew(home):
    home.shown("найди на телевизоре в ВК видео котиков")
    home.say("открой ВК видео")
    assert "am force-stop com.vk.vkvideo" not in home.box.done


def test_another_player_beside_it_is_not_taken_for_an_answer(home):
    """Рядом с YouTube играет ещё кто-то: заиграл ли он сам, спрашиваем у него."""
    home.tubes, home.box.sessions = CATS, session("ru.ivi.client", 3)
    assert home.shown("включи на телевизоре котиков") == [_link("cat-1")] and home.told == []


@pytest.mark.parametrize("vk, told", [
    (True, "На YouTube нашлось «Кот Басик», но не включилось, в «ВК Видео» тоже не вышло. Скажи «другое» — включу "
           "следующее."),
    (False, "На YouTube нашлось «Кот Басик», но не включилось. Скажи «другое» — включу следующее.")])
def test_a_video_that_would_not_start_is_not_called_missing(home, vk, told):
    """28.12: YouTube нашёл «Кофе Дэнс», а к видео пускают только после входа в аккаунт, и «ВК Видео» ничего не нашёл —
    колонка сказала «ничего не нашлось». Нашлось, но не включилось: так и сказать, а «другое» — следующее найденное."""
    home.tubes, home.box.links, home.box.results = CATS, None, None
    if not vk:
        home.box.packages.remove("com.vk.vkvideo")
    home.shown("включи на телевизоре котиков")
    assert home.told == [told]
    assert home.say("другое") == "Включаю другое." and home.box.done[-1] == _link("cat-2")


def test_with_nothing_else_found_there_is_nothing_to_offer(home):
    home.tubes, home.box.links, home.box.results = CATS[:1], None, None
    home.shown("включи на телевизоре котиков")
    assert home.told == ["На YouTube нашлось «Кот Басик», но не включилось, в «ВК Видео» тоже не вышло."]


def test_a_break_after_the_link_is_not_a_failure(home):
    """У приставки рвётся Wi-Fi, но ссылка уже у неё: мультик пойдёт и без нас, оправдываться не в чем."""
    home.tubes, shell = CATS, home.box._shell  # noqa: SLF001

    def gone(command: str) -> str:
        if command == "dumpsys media_session":
            raise OSError("пропала")
        return shell(command)

    home.box._shell = gone  # noqa: SLF001
    assert home.shown("включи на телевизоре котиков") == [_link("cat-1")] and home.told == []


def test_vk_is_asked_for_by_its_name(home):
    home.tubes = CATS
    assert "input tap 960 366" in home.shown("найди на телевизоре в ВК видео котиков") and home.wished == []


def test_silent_youtube_is_named(home):
    home.tubes, home.box.packages = None, ["org.smarttube.stable"]
    home.shown("включи на телевизоре котики")
    assert home.told == ["YouTube сейчас не отвечает. Попробуй чуть позже."]


def test_another_one_right_after_the_search(home):
    """«Не то, другое» — следующее из найденного, а позже — то, что следующим считает плеер."""
    home.tubes = CATS
    home.shown("включи на телевизоре котиков")
    assert home.say("другое") == "Включаю другое." and home.box.done[-1] == _link("cat-2")
    assert home.say("ещё другое") == "Включаю следующее."  # найденное кончилось
    home.shown("включи на телевизоре котиков")
    home.now += NEAR_S
    assert home.say("телевизор, дальше") == "Включаю следующее."
    home.shown("включи на телевизоре котиков")
    home.say("телевизор, домой")
    assert home.say("телевизор, дальше") == "Включаю следующее."


def test_another_one_is_chosen_by_who_chose_the_first(home):
    """Просили «какой-нибудь мультик», название придумала модель: «другое» — это другое название, а не та же серия с
    другого канала."""
    home.tubes = CATS
    home.tv.answer(Order("show", "мультик Простоквашино"))
    home.sought()
    assert home.tv.asked("громче") and home.tv.asked("другое") is None
    home.shown("включи на телевизоре котиков")
    assert home.say("другое") == "Включаю другое."


@pytest.mark.parametrize("text", ["включи ютуб", "включи youtube на приставке", "открой ютуб на телевизоре"])
def test_youtube_itself_is_opened(home, text):
    """28.12: «включи youtube на приставке» — и колонка пошла искать видео со словом «youtube»."""
    assert home.say(text) == "Открываю." and home.box.done == ["am start -n com.google.android.youtube.tv/.Main"]
    assert home.tv.do(Order("show", "YouTube")) == "Открываю." and home.wished == []  # так просит модель


@pytest.mark.parametrize("title, spoken", [
    ("Один дома 🎄 Фильм целиком на русском | Чёткая картинка", "Один дома"), ("Кухня | Сезон 1", "Кухня"),
    ("🔴 ПРЯМОЙ ЭФИР! Маша и Медведь💥 НОВАЯ СЕРИЯ", "ПРЯМОЙ ЭФИР! Маша и Медведь"),
    ("Том & Джерри", "Том & Джерри"), ("Брат (фильм в HD)", "Брат (фильм в HD)"), ("🐱", "🐱")])
def test_a_title_is_cut_for_the_voice(title, spoken):
    assert station_tv._spoken(title) == spoken  # noqa: SLF001


@pytest.mark.parametrize("text, place, said", [
    ("перемотай на пять минут вперёд на телевизоре", 910, "Перемотал вперёд на пять минут."),
    ("отмотай на минуту", 550, "Перемотал назад на минуту."), ("включи с начала", 1, "Включаю с начала."),
    ("перемотай", 640, "Перемотал вперёд на тридцать секунд."),
    ("перемотай на час назад", 1, "Перемотал назад на час.")])
def test_what_was_found_is_opened_from_the_right_second(home, text, place, said):
    """Место известно на десять секунд раньше: пока смотрели, оно ушло вперёд."""
    home.tubes = CATS
    home.shown("включи на телевизоре котиков")
    home.box.at, home.box.uptime = 600, 112
    home.box.links = 1  # играет с сотой секунды её часов
    home.box._player = lambda: session(home.box.tube, 3, since=102, at=600)  # noqa: SLF001
    assert home.say(text) == said and home.box.done[-1] == _link(f"cat-1&t={place}")
    assert home.say("другое") == "Включаю другое."  # найденное не забыто


@pytest.mark.parametrize("text, keys", [
    ("телевизор, перемотай вперёд", " KEYCODE_MEDIA_FAST_FORWARD" * 3),
    ("телевизор, назад на 5 секунд", " KEYCODE_MEDIA_REWIND"),
    ("включи фильм на телевизоре с начала", " KEYCODE_MEDIA_REWIND" * 60),
    ("перемотай на телевизоре на два часа вперёд", " KEYCODE_MEDIA_FAST_FORWARD" * station_tv.KEYS)])
def test_the_rest_is_wound_by_keys(home, text, keys):
    assert home.say(text) == "На телевизоре сейчас ничего не играет."
    home.box.sessions = session("ru.ivi.client", 2, about="Кот, x, null", at=600)
    assert home.say(text) and home.box.done == [f"input keyevent{keys}"]


def test_a_video_is_found_and_shown_on_the_whole_screen(home):
    """Поиск → первое найденное → переждать рекламу: нажать на неё — открыть чужой сайт → на весь экран."""
    home.box.awake = False
    start, *taps = [line for line in home.shown("включи на телевизоре мультики про котиков") if "keyevent" not in line]
    assert start.startswith("am start -S ") and home.box.awake
    assert urllib.parse.unquote(home.box.query) == "мультики про котиков"
    assert taps == ["input tap 960 366", "input tap 720 405", "input tap 1404 732"]
    assert home.told == ["На YouTube не нашлось, включил в «ВК Видео»."] and home.box.ads < 0


def test_the_answer_does_not_wait_for_the_video(home):
    assert home.say("включи на телевизоре «Ну, погоди!»") == "Ищу на телевизоре: Ну погоди."


@pytest.mark.parametrize("trouble, told", [
    ({"results": None}, "По запросу «котики» ничего не нашлось."),
    ({"ads": 999}, "Видео я открыл, а оно не заиграло."),
    ({"packages": ["ru.ivi.client"]}, "Видео я ищу в приложении «ВК Видео», а на приставке его нет. Поставь его из "
                                      "магазина.")])
def test_it_says_why_nothing_is_shown(home, trouble, told):
    vars(home.box).update(trouble)
    home.shown("включи на телевизоре котики")
    assert home.told == [told]


def test_a_surprise_in_the_search_is_not_silence(home):
    """Размер экрана приставка назвала чужими словами: обещали поискать — значит, скажем, что не вышло."""
    home.box.trusts, shell = {KEY.n}, home.box._shell  # noqa: SLF001
    home.box._shell = lambda command: "?" if command == "wm size" else shell(command)  # noqa: SLF001
    home.shown("включи на телевизоре котики")
    assert home.told == ["Телевизор не послушался. Попробуй ещё раз."]


def test_another_wish_ends_the_search(home):
    """Передумали, пока искали: видео не включаем и не оправдываемся."""
    home.box.results = 10 ** 6
    home.tv._rest = lambda _seconds: home.tv.do(Order("home"))  # noqa: SLF001
    home.shown("включи на телевизоре котики")
    assert not any("tap" in line for line in home.box.done) and home.told == []


def test_louder_does_not_end_the_search(home):
    """«Погромче» говорят и пока видео ищется — его ждут по-прежнему."""
    rest, home.box.results = home.tv._rest, 2  # noqa: SLF001
    home.tv._rest = lambda seconds: rest(seconds) or home.tv.do(Order("louder"))  # noqa: SLF001
    assert "input tap 960 366" in home.shown("включи на телевизоре котики") and len(home.told) == 1


@pytest.mark.parametrize("text, door", [
    ("открой на телевизоре ютуб", "com.google.android.youtube.tv/.Main"),
    ("открой на телевизоре ВК видео", "com.vk.vkvideo/.Main"), ("открой на телевизоре иви", "ru.ivi.client/.Main")])
def test_an_app_is_opened_by_its_name(home, text, door):
    assert home.say(text) == "Открываю." and home.box.done == [f"am start -n {door}"]


def test_an_app_is_closed_for_good(home):
    assert home.say("закрой ВК видео") == "Закрыл." and home.box.done == ["am force-stop com.vk.vkvideo"]
    assert home.say("закрой нетфликс") == "Приложения «нетфликс» на телевизоре нет." and len(home.box.done) == 1


@pytest.mark.parametrize("text", ["телевизор, домой", "включи НТВ", "включи на ютубе котиков"])
def test_a_small_window_does_not_stay_on_top(home, text):
    """28.12: ушли из «ВК Видео», а его видео осталось окошком поверх кино."""
    home.tubes, home.box.pinned = CATS, "com.vk.vkvideo"
    home.box.packages.append("limehd.ru.ctv")
    assert "am force-stop com.vk.vkvideo" in home.shown(text) and not home.box.pinned


def test_a_channel_is_opened_by_a_link(home):
    home.box.awake = False
    home.box.packages.append("limehd.ru.ctv")
    assert home.say("включи Первый канал") == "Включаю: Первый канал." and home.box.awake
    link = "lhd://limehd.ru.ctv.video/105"
    assert home.box.done[-1] == f"am start -a android.intent.action.VIEW -d '{link}' -p limehd.ru.ctv"


def test_a_channel_on_the_screen_has_no_player(home):
    """Приставка отвечает о видео, которое бросили в другом приложении: на паузу колонка ставила его."""
    home.box.packages.append("limehd.ru.ctv")
    home.box.sessions, home.box.front = session("ru.ivi.client", 2, about="Кот Басик, x, null"), "limehd.ru.ctv"
    assert home.say("что идёт по телевизору?") == "Идёт телеканал. Какой, приставка не говорит."
    home.say("включи НТВ")
    assert home.say("какой это канал?") == "Идёт телеканал. Последним я включал НТВ."
    assert home.say("пауза") == "Это телеканал: эфир на паузу не поставить. Могу выключить звук."
    assert home.say("продолжай") == "Телеканал и так идёт." and "не перемотать" in home.say("перемотай на минуту назад")
    assert len(home.box.done) == 1  # одно «включи НТВ»
    home.tv.glance()
    home.tv.settle(10)
    seen = home.tv.glance()
    assert (seen["title"], seen["playing"], seen["paused"]) == ("НТВ", True, False)


def test_channels_are_turned_over(home):
    home.box.packages.append("limehd.ru.ctv")
    home.box.front = "limehd.ru.ctv"
    assert home.say("телевизор, дальше") == "Включаю: Первый канал."  # какой шёл, не знаем
    assert home.say("дальше") == "Включаю: Россия 1." and home.say("следующий канал") == "Включаю: Матч ТВ."
    assert home.say("предыдущий") == "Включаю: Россия 1." and home.say("переключи канал") == "Включаю: Матч ТВ."
    home.say("включи Первый канал")
    assert home.say("предыдущий канал") == "Включаю: Муз-ТВ."  # по кругу
    home.tubes = CATS
    home.shown("включи на телевизоре котиков")
    assert home.say("другой канал") == "Включаю: Первый канал."  # видео тут ни при чём
    assert home.say("другой") == "Включаю: Россия 1."


def test_why_a_channel_is_not_shown(home):
    assert "а на приставке его нет" in home.say("включи НТВ") and home.box.done == []
    assert home.tv.do(Order("channel", "Сто первый")).startswith("Такого канала я не знаю.")


def test_a_channel_in_a_home_without_a_tv(stranger):
    assert stranger.say("включи НТВ") == "" and "раздел «Телевизор»" in stranger.say("включи НТВ на телевизоре")
    assert stranger.say("включи песню с ютуба") == ""


def test_a_missing_app_is_said_to_be_missing(home):
    assert home.say("открой на телевизоре нетфликс") == "Приложения «нетфликс» на телевизоре нет."
    assert home.box.done == []


@pytest.mark.parametrize("name, packages, package", [
    ("Кинопоиск", {"ru.kinopoisk.tv", "ru.kion"}, "ru.kinopoisk.tv"),
    ("окко", {"tv.okko.androidtv"}, "tv.okko.androidtv"),
    ("ютьюб", {"com.google.android.youtube", "com.teamsmart.videomanager.tv"}, "com.teamsmart.videomanager.tv"),
    ("иви", {"com.divided.app"}, ""), ("тик ток", {"com.tiktok.tv"}, "com.tiktok.tv"), ("я", {"ya.app"}, "")])
def test_apps_are_known_by_their_russian_names(name, packages, package):
    assert app_of(name, packages) == package


# ------------------------------------------------------------------ чья это просьба


@pytest.mark.parametrize("deed, can", [
    ("выключи телевизор", True), ("включи Первый канал", True), ("включи на телевизоре мультики", True),
    ("телевизор, пауза", True), ("что идёт по телевизору", False), ("включи радио", False), ("пауза", False)])
def test_it_knows_what_can_be_put_off(home, deed, can):
    home.say("телевизор потише")  # только что говорили о нём, но через час уже нет
    assert home.tv.can(deed, "") is can
    home.tv.forget()
    assert not home.tv.can(deed, "")


def test_near_the_talk_its_name_is_not_needed(home):
    home.box.sessions = session("ru.ivi.client", 3)
    assert home.say("пауза") == ""
    home.say("телевизор потише")
    assert home.say("ещё тише") == "Громкость телевизора 33 из ста." and home.say("пауза") == "Поставил на паузу."
    assert home.say("пауза", aside=True) == ""  # играет сама колонка — пауза ей
    home.say("телевизор потише")
    home.say("который час")
    assert home.say("пауза") == ""  # заговорили о другом
    home.say("телевизор потише")
    home.now += NEAR_S + 1
    assert home.say("пауза") == ""


# ------------------------------------------------------------------ связь и книга


def test_an_unknown_tv_has_to_be_joined(stranger):
    assert "раздел «Телевизор»" in stranger.say("включи телевизор") and not stranger.tv.known()
    assert stranger.tv.about() == {}


def test_it_is_joined_from_the_remote_and_remembered(stranger):
    assert stranger.tv.join("127.0.0.1") == {"name": "DQ08", "host": "127.0.0.1"}
    assert stranger.again().about()["name"] == "DQ08" and stranger.say("телевизор потише")
    assert os.name == "nt" or (stranger.base / "tv.json").stat().st_mode & 0o777 == 0o600
    key = json.loads((stranger.base / "tv.json").read_text(encoding="utf-8"))["key"]
    assert not any(part in " ".join(stranger.lines) for part in key)
    stranger.tv.forget()
    assert not stranger.again().known()
    stranger.box.allows = False  # ключ прежний — с пульта разрешать больше не надо
    assert stranger.tv.join("127.0.0.1")["name"] == "DQ08"


def test_tv_that_is_not_here_is_not_offered(home):
    """30.12 в машине колонка трижды звала к телевизору, который остался дома."""
    assert home.tv.known() and not home.tv.here()
    home.lose()
    home.tended()
    assert not home.tv.here()
    home.tended(back=True)
    assert home.tv.here()
    home.lose()
    home.tended()
    assert home.tv.here()  # уснула, но она дома
    assert not home.again().here()  # выключили из розетки, увезли, включили


def test_silence_and_a_changed_mind_are_told_apart(home):
    home.box.trusts.clear()
    assert "больше не впускает" in home.say("телевизор потише")
    home.box.close()
    assert home.say("телевизор потише") == "Приставка не отвечает: спит или выключена. Разбуди её пультом."
    assert home.say("телевизор потише") == "Приставка всё ещё не отвечает. Выдерни её из розетки и включи снова."


def test_the_journal_is_told_once_that_it_is_gone(home, monkeypatch):
    """Страница открыта, приставка спит — и журнал, а он в памяти, каждые секунды получал ту же строку."""
    home.tv._book["host"] = "127.0.0.9"  # noqa: SLF001
    home.tv._waits = (0.3, 0.3)  # noqa: SLF001
    monkeypatch.setattr(home.tv, "near", list)
    for _ in range(3):
        home.tv.glance()
        home.tv.settle(10)
        home.now += SILENT_S + 1
    assert len(home.lines) == 2 and "offline" in home.lines[0] and "взгляд" in home.lines[1]
    home.tv._book["host"] = "127.0.0.1"  # noqa: SLF001
    home.say("телевизор потише")
    assert home.lines[2] == "📺 приставка снова отвечает"


ROUSED = ["root:", station_tv._AWAKE, "unroot:"]  # noqa: SLF001


def test_its_wifi_does_not_fall_asleep_any_more(home):
    """28.12: приставка включена, сигнал хороший, а за три часа колонка видела её две минуты."""
    for _ in range(3):  # на связи и уже не спит — больше не беспокоим
        home.tv.tend()
    assert home.box.done == ROUSED and not home.box.root
    assert home.lines == ["📺 Wi-Fi приставки настроен: не заснёт"]
    home.box.boot = "boot-2"  # выдернули из розетки и включили
    home.tv._there = False  # noqa: SLF001
    home.tv.tend()
    assert home.box.done == ROUSED * 2
    home.tv._there = False  # noqa: SLF001
    home.tv.tend()  # сеть моргнула, а приставка та же
    assert home.box.done == ROUSED * 2
    home.now += station_tv.SEEK_AGAIN_S  # пропала надолго: Android мог перезапустить Wi-Fi
    home.tv._there = False  # noqa: SLF001
    home.tv.tend()
    assert home.box.done == ROUSED * 3


def test_a_search_is_not_broken_off(home):
    """Права администратора — это перезапуск adbd: идущий разговор он оборвёт."""
    home.tv._busy.add(1)  # noqa: SLF001
    home.tv.tend()
    assert home.box.done == []
    home.tv._busy.clear()  # noqa: SLF001
    home.tv.tend()
    assert home.box.done == ROUSED


def test_a_tv_that_does_not_allow_it_is_left_alone(home):
    home.box.free = "0"
    home.tv.tend()
    home.tv.tend()
    assert home.box.done == [] and len(home.lines) == 1 and "может не отвечать" in home.lines[0]


def test_a_silent_one_is_not_looked_after(home):
    home.box.close()
    home.tv.tend()
    assert home.lines == []


def test_an_unknown_one_is_not_looked_after(stranger):
    stranger.tv.tend()
    assert stranger.lines == [] and stranger.box.done == []


def test_one_that_does_not_let_in_is_not_knocked_at_all_the_time(home):
    home.box.trusts.clear()
    for _ in range(3):
        home.tv.tend()
    assert home.lines == ["📺 Wi-Fi приставки: stranger: ключ не знает"]


def test_a_break_in_the_middle_is_tried_again(home):
    shell = home.box._shell  # noqa: SLF001

    def gone(command: str) -> str:
        raise OSError("пропала")

    home.box._shell = gone  # noqa: SLF001
    home.tv.tend()
    home.box._shell = shell  # noqa: SLF001
    home.tv.tend()
    assert home.box.done == ROUSED and home.lines[-1] == "📺 Wi-Fi приставки настроен: не заснёт"


def test_what_was_asked_without_it_is_shown_when_it_is_back(home):
    """28.12 приставка пропала из сети, и одно и то же просили четыре раза."""
    home.box.packages.append("org.smarttube.stable")
    home.tubes = CATS
    home.lose()
    assert home.shown("включи на телевизоре котики") == [] and home.told == [
        "Приставка не отвечает: спит или выключена. Разбуди её пультом, и я сразу включу."]
    assert home.tended() == []
    home.box.ready = ""  # включили, но она ещё загружается
    assert home.tended(back=True) == []
    home.box.ready = "1"
    assert "watch?v=cat-1" in home.tended()[-1]
    assert home.told[1:] == ["Приставка вернулась. Ищу на телевизоре: котики."]
    assert home.tv.asked("ещё громче")  # и дальше речь о телевизоре
    assert len(home.tended()) == len(ROUSED) + 1  # один раз


def test_the_last_wish_is_kept_and_not_for_ever(home):
    home.lose()
    home.say("включи на телевизоре первый канал")
    assert home.say("включи НТВ") == (
        "Приставка всё ещё не отвечает. Выдерни её из розетки и включи снова, а дальше я сам.")
    assert home.say("телевизор потише").endswith("а дальше я сам.")  # это не про другое: просьба ждёт
    home.now += station_tv.WISH_S + 1
    assert home.tended(back=True) == ROUSED and home.told == []


def test_a_changed_mind_lets_the_wish_go(home):
    home.lose()
    home.shown("включи на телевизоре котики")
    home.say("выключи телевизор")
    assert home.tended(back=True) == ROUSED and len(home.told) == 1


def test_one_that_is_lost_again_is_waited_for_in_silence(home, monkeypatch):
    home.box.packages.append("limehd.ru.ctv")
    home.lose()
    home.say("включи НТВ")
    monkeypatch.setattr(station_tv, "_answers", lambda *_: True)  # ухо открыто, а разговора нет
    home.tv._roused = "boot-1"  # noqa: SLF001
    home.tv._there = True  # noqa: SLF001
    for _ in range(2):
        home.now += 60
        assert home.tended() == [] and home.told == []
    assert "lhd://" in home.tended(back=True)[-1] and home.told == ["Приставка вернулась. Включаю: НТВ."]


def test_the_speaker_does_not_take_itself_for_a_tv(tmp_path, monkeypatch):
    """28.12: приставка была выключена, и колонка нашла в сети саму себя: отладка открыта и на ней."""
    asked = []
    monkeypatch.setattr(station_tv.socket, "create_connection",
                        lambda address, _wait: asked.append(address[0]) or contextlib.nullcontext())
    found = Tv(tmp_path, print, lambda: "192.168.1.119").near()
    assert sorted(found) == sorted(asked)  # спрашивают разом, и порядок у потоков свой
    assert len(found) == 253 and "192.168.1.119" not in found


@pytest.mark.parametrize("who", ["DQ08\nSN-2\n33\n", "sh: getprop: not found\n" * 3, ""])
def test_a_stranger_at_the_door_is_not_our_tv(home, monkeypatch, who):
    """Чужое устройство без спроса впускает кого угодно, но серийный номер у него не тот."""
    home.tv._book["host"], home.tv._waits, home.box.who = "127.0.0.9", (0.3,), who  # noqa: SLF001
    monkeypatch.setattr(home.tv, "near", lambda: ["127.0.0.1"])
    assert "не отвечает" in home.say("телевизор потише") and home.box.done == []
    assert home.again().about()["host"] == "127.0.0.1"  # в книге — прежний адрес


def test_not_an_android_is_not_joined(stranger):
    stranger.box.who = "sh: getprop: not found\n" * 3
    with pytest.raises(AdbError, match="не Android"):
        stranger.tv.join("127.0.0.1")
    assert not stranger.again().known()


def test_it_is_found_at_a_new_address(home, monkeypatch):
    """Роутер дал приставке другой адрес: ищем, кто в сети слушает отладку и знает наш ключ."""
    home.tv._book["host"] = "127.0.0.9"  # noqa: SLF001
    home.tv._waits = (0.3,)  # noqa: SLF001
    looks = []
    monkeypatch.setattr(home.tv, "near", lambda: looks.append(1) or ["127.0.0.9", "127.0.0.1"])
    assert home.say("телевизор потише").startswith("Громкость")
    assert home.tv.about()["host"] == home.again().about()["host"] == "127.0.0.1"
    home.box.close()
    for _ in range(2):  # выключена — по всей сети каждый раз её не ищем
        assert "не отвечает" in home.say("телевизор потише")
    assert len(looks) == 1


# ------------------------------------------------------------------ надписи поверх экрана


def _cards(home) -> list:
    """Надписи, которые приняло приложение на приставке."""
    return [body for path, body in home.box.overlay.got if path == "/notify"]


def test_a_note_goes_over_whatever_is_on(home):
    """29.12: надпись легла поверх SmartTube на паузе. Служба надписей после перезапуска приставки может не встать —
    колонка поднимает её сама и гасит её часы. Плеер и экран не трогает, что написано — в журнал не пишет."""
    home.box.packages.append(OVERLAY_APP)
    home.box.front = "org.smarttube.stable"
    assert home.tv.overlay("Траты за декабрь", "Еда — 12 400 ₽\nКружки — 3 000 ₽", seconds=20) == "shown"
    assert home.box.done == [_OVERLAY_START]
    assert home.box.overlay.got[0] == ("/set/overlay", {"clockOverlayVisibility": 0, "overlayVisibility": 0})
    card, = _cards(home)
    assert card.pop("id").startswith("igorek-")
    assert card == {"title": "Траты за декабрь", "message": "Еда — 12 400 ₽\nКружки — 3 000 ₽", "source": "Игорёк",
                    "corner": "top_end", "duration": 20}
    assert home.tv.overlay("График", picture=b"\x89PNG") == "shown"  # служба уже слушает — второй раз не поднимаем
    assert home.box.done == [_OVERLAY_START] and home.box.front == "org.smarttube.stable"
    assert base64.b64decode(_cards(home)[1]["image"]) == b"\x89PNG"
    assert not any("Траты" in line or "Еда" in line for line in home.lines)
    assert home.lines[-1] == "📺 надпись на 15 с: shown"


def test_a_note_does_not_wake_a_dark_tv(home):
    """Надпись — не повод будить приставку: экран погашен, приставка спит или пропала — показать некому."""
    home.box.packages.append(OVERLAY_APP)
    home.box.lit = False
    assert home.tv.overlay("Ужин готов") == "dark"
    home.box.lit, home.box.awake = True, False
    assert home.tv.overlay("Ужин готов") == "dark"
    home.lose()
    assert home.tv.overlay("Ужин готов") == "dark"
    assert home.box.done == [] and home.box.overlay.got == []


def test_without_the_app_there_is_nothing_to_write_with(home):
    assert home.tv.overlay("Ужин готов") == "missing"
    home.box.packages.append(OVERLAY_APP)
    home.box.allowed = "SYSTEM_ALERT_WINDOW: ignore; time=+1m ago\n"  # поставили, а рисовать поверх не разрешили
    assert home.tv.overlay("Ужин готов") == "missing"
    assert home.box.done == [] and home.box.overlay.got == []


def test_a_speaker_without_a_tv_writes_nowhere(stranger):
    assert stranger.tv.overlay("Ужин готов") == "missing"


@pytest.mark.parametrize("service", ["gone", "silent"])
def test_a_note_fails_when_the_app_does_not_start(home, service):
    """Служба не нашлась — сразу; запустилась, а не слушает, — ждём её недолго."""
    home.box.packages.append(OVERLAY_APP)
    home.box.service, begun = service, home.now
    assert home.tv.overlay("Ужин готов") == "failed"
    assert home.box.done == [_OVERLAY_START] and home.now - begun <= OVERLAY_UP_S + 1.5
    assert "📺 надписи: служба не поднялась" in home.lines and home.box.overlay.got == []


def test_a_refused_note_is_not_shown(home):
    home.box.packages.append(OVERLAY_APP)
    home.box.overlay.answer = b'{"success":false,"message":"Invalid notification"}'
    assert home.tv.overlay("Ужин готов") == "failed"


def test_a_note_is_bounded(home):
    home.box.packages.append(OVERLAY_APP)
    assert home.tv.overlay(" ", "") == "failed" and home.box.done == []  # писать нечего
    assert home.tv.overlay("x", picture=b"0" * (OVERLAY_PICTURE_MOST + 1)) == "failed"
    assert home.tv.overlay("Долго", seconds=600) == home.tv.overlay("Коротко", seconds=0) == "shown"
    assert [card["duration"] for card in _cards(home)] == [60, 1]
    assert home.tv.overlay("Длинно", "я" * 900) == "shown"
    message = _cards(home)[-1]["message"]
    assert len(message) == OVERLAY_CHARS and message.endswith("я…")


# ------------------------------------------------------------------ тул модели


def test_tool_describes_what_it_can(home):
    name, text, schema, *_ = tool_row()
    assert name == "tv" and "say nothing yourself" in text
    # 29.12, копия колонки с настоящей моделью: «что сегодня по телевизору?» — `status`, а «что идёт по Первому
    # каналу?» — `channel`: включилось другое. Это вопрос о программе передач — поиску, а не телевизору.
    assert "`status` tells what is on this screen right now" in text
    assert "«что идёт по Первому каналу?»" in text and "answer it with `search_web`" in text
    for do in schema["properties"]["do"]["enum"]:
        assert callable(getattr(home.tv, f"_{do}"))


def test_the_model_writes_on_the_tv(home):
    """«Напиши на телевизоре, что ужин готов»: коротко — жирным заголовком, длинно — текстом под ним."""
    stand = SimpleNamespace(tools=SimpleNamespace())
    install_tool(stand, home.tv)
    tool = stand.tools._t_tv  # noqa: SLF001
    home.box.packages.append(OVERLAY_APP)
    home.box.overlay.up()  # служба уже слушает: тул ждёт приставку недолго
    assert tool({"do": "note", "what": "Ужин готов!"}) == (True, {"status": "done", "say": "Написал на телевизоре."})
    walk = "Через десять минут выходим гулять: возьмите шапки, варежки и самокат, он в коридоре"
    assert tool({"do": "note", "what": walk})[1]["say"] == "Написал на телевизоре."
    assert [(card["title"], card["message"]) for card in _cards(home)] == [("Ужин готов!", ""), ("", walk)]
    assert tool({"do": "note"})[1]["say"] == "Что написать на телевизоре?"
    home.box.lit = False
    assert tool({"do": "note", "what": "Ужин готов!"})[1]["say"] == (
        "Не написал: телевизор не горит. Включи его и попроси снова.")
    assert home.box.done == []


def test_the_model_uses_it_too(home):
    stand = SimpleNamespace(tools=SimpleNamespace())
    install_tool(stand, home.tv)
    tool = stand.tools._t_tv  # noqa: SLF001
    assert tool({"do": "volume", "what": "40"}) == (True, {"status": "done", "say": "Громкость телевизора 40 из ста."})
    assert tool({"do": "взорвать"})[0] is False
    assert home.say("ещё громче").startswith("Громкость")  # модель поговорила о телевизоре — и дальше о нём
