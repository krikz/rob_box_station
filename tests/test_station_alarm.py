"""Что поставлено, когда звонить и что об этом сказать. Часы — подставные."""

import json
import sys
import time
import types
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_alarm  # noqa: E402
import station_song  # noqa: E402
import station_tune  # noqa: E402
from station_offline import PHRASES  # noqa: E402

NOON = datetime(2026, 12, 25, 12, 5)  # пятница
ROOT = Path(__file__).resolve().parents[1]


class _Home:
    """Колонка: часы, которые идут, когда скажут, и список звонков в файле."""

    def __init__(self, folder: Path, now: datetime = NOON) -> None:
        self.folder, self.now, self.steady, self.log = folder, now.timestamp(), 1000.0, []
        self.lamp = True
        self.singer = station_song.Singer(folder / "chimera-live", station_tune.load_songs(ROOT))
        self.start()

    def start(self) -> None:
        """Включить; второй раз — перезапуск."""
        self.alarms = station_alarm.Alarms(
            self.folder, self.log.append, lamp=lambda: self.lamp, singer=self.singer, clock=lambda: self.now,
            steady=lambda: self.steady)

    def wait(self, seconds: float) -> None:
        self.now, self.steady = self.now + seconds, self.steady + seconds

    def say(self, text: str) -> str:
        order = self.alarms.asked(text)
        return self.alarms.do(order) if order else "модель"

    def rings(self, seconds: float = 0) -> list:
        """Что прозвучит через столько секунд."""
        self.wait(seconds)
        due, missed = self.alarms.tick()
        self.alarms.ringing = due
        return [self.alarms.line(alarm) for alarm in due] + [self.alarms.missed(alarm) for alarm in missed]


@pytest.fixture
def home(tmp_path) -> _Home:
    return _Home(tmp_path)


def test_timer_rings_once(home):
    assert home.say("Поставь таймер для пиццы на 10 минут") == "Таймер для пиццы на десять минут поставил."
    home.wait(390)
    assert home.say("сколько осталось") == "Ещё четыре минуты."  # три с половиной: до минуты
    assert home.rings(205) == []
    assert home.rings(5) == ["Таймер для пиццы: время вышло!"]
    assert home.rings(600) == [] and home.say("какие таймеры стоят") == "модель"


def test_alarm_on_workdays_rings_again_and_again(home):
    assert home.say("разбуди меня по будням в 7:30") == "Будильник поставил: по будням в семь тридцать утра."
    monday = datetime(2026, 12, 28, 7, 30).timestamp()
    assert home.rings(monday - home.now - 1) == []
    assert home.rings(1) == ["Семь тридцать утра, подъём!"]
    assert home.say("стоп") in PHRASES["woken"]
    assert home.rings(86400) == ["Семь тридцать утра, просыпайся!"]  # вторник: каждый день другими словами


def test_new_request_stops_the_bell(home):
    """«Любая просьба к колонке» — это и другой звонок; строгому будильнику слова не указ."""
    home.say("разбуди меня через час")
    home.rings(3600)
    assert home.alarms.ringing and home.say("поставь будильник на два часа дня").startswith("Будильник поставил")
    assert not home.alarms.ringing
    home.say("поставь строгий будильник через час")
    home.rings(3600)
    home.say("таймер на минуту")
    assert home.alarms.ringing


def test_put_off_right_after_the_button(home):
    """Спросонья сначала жмут, а потом просят: «ещё полчаса» сразу после кнопки — о том же звонке."""
    home.say("поставь строгий будильник через час")
    home.rings(3600)
    assert home.alarms.heard(button=True) and home.say("хватит") == "модель"
    home.wait(20)
    assert home.say("ещё полчаса") == "Хорошо, ещё полчаса."
    (again,) = home.alarms.items
    assert again.when() == home.now + 1800 and again.button
    assert home.say("ещё полчаса") == "модель"  # уже отложен
    home.rings(1800)
    home.alarms.heard(button=True)
    home.wait(61)
    assert home.say("ещё пять минут") == "модель" and not home.alarms.items


def test_reminder_says_what_for(home):
    assert home.say("напомни через час выключить духовку") == "Напомню через час: выключить духовку."
    assert home.say("завтра в девять напомни мне про врача") == "Напомню завтра в девять утра про врача."
    assert home.say("напоминай по средам в 19:00 вынести мусор") == (
        "Буду напоминать по средам в семь вечера: вынести мусор.")
    assert home.rings(3600) == ["Напоминаю: выключить духовку."]
    assert home.say("ещё пять минут") == "Хорошо, ещё пять минут."
    assert home.rings(300) == ["Напоминаю: выключить духовку."]
    assert home.say("спасибо") == ""
    assert home.say("о чём ты мне напомнишь") == (
        "Напоминание завтра в девять утра про врача. Напоминание по средам в семь вечера: вынести мусор.")


def test_timer_is_seen_on_the_lamp(home):
    """Лампа спрашивает, какой таймер ближе и сколько ему осталось, а кончился — звонит ли он ещё."""
    seen = []
    home.alarms.show = lambda: seen.append(home.alarms.timer())
    assert home.alarms.timer() is None
    assert home.say("песочные часы на пять минут") == "Таймер на пять минут поставил. Песочные часы — на лампе."
    assert seen == [(home.now + 300, 300)]
    home.say("таймер на две минуты")
    assert home.alarms.timer() == (home.now + 120, 120) and len(seen) == 1
    home.rings(120)
    assert home.alarms.timer() == (home.now, 120)  # звонит
    home.say("ещё минуту")
    assert home.alarms.timer() == (home.now + 60, 120)
    home.lamp = False
    assert "лампы в сети я ещё не видел" in home.say("песочные часы на минуту") and len(seen) == 1


# ------------------------------------------------------------------ дела по часам


@pytest.fixture
def maid(home) -> _Home:
    """В доме есть пылесос: что он умеет, решает он сам."""
    home.alarms.can = lambda deed, whole: "пылесос" in deed and "мух" not in deed
    return home


@pytest.mark.parametrize("asked, told, text", [
    ("через час пропылесось на кухне", "Сделаю через час: пропылесось на кухне.", "пропылесось на кухне"),
    ("Пропылесось через полчаса, пожалуйста", "Сделаю через полчаса: пропылесось.", "пропылесось"),
    ("пропылесось завтра в 10 утра в детской", "Сделаю завтра в десять утра: пропылесось в детской.",
     "пропылесось в детской"),
    ("в 23:55 пропылесось", "Сделаю сегодня в одиннадцать пятьдесят пять вечера: пропылесось.", "пропылесось"),
    ("по будням в десять утра пропылесось", "Буду делать по будням в десять утра: пропылесось.", "пропылесось"),
    ("тридцать первого декабря в 9 утра пропылесось", "Сделаю в четверг в девять утра: пропылесось.", "пропылесось"),
    ("пропылесось 2 января в 9:00", "Сделаю второго января в девять утра: пропылесось.", "пропылесось"),
    ("31 числа в 9 утра пропылесось на кухне", "Сделаю в четверг в девять утра: пропылесось на кухне.",
     "пропылесось на кухне")])
def test_a_deed_waits_for_its_hour(maid, asked, told, text):
    assert maid.say(asked) == told
    (deed,) = maid.alarms.items
    assert (deed.kind, deed.text) == ("deed", text)
    maid.wait(deed.when() - maid.now - 1)
    assert maid.alarms.tick() == ((), ())
    maid.wait(1)
    due, missed = maid.alarms.tick()
    assert [alarm.text for alarm in due] == [text] and not missed
    assert bool(maid.alarms.items) == bool(deed.days)  # повторное ждёт следующего раза


@pytest.mark.parametrize("asked", [
    "пропылесось", "пропылесось на семь", "через час вымой окна", "пропылесось через край", "поймай муху через час"])
def test_what_is_not_a_deed(maid, asked):
    """Срока нет, «на семь» — не час, а окна мыть некому."""
    assert maid.say(asked) == "модель" and not maid.alarms.items


def test_other_kinds_come_first(maid):
    assert maid.say("напомни через час, что пора пылесосить").startswith("Напомню через час")
    assert maid.say("передай, чтобы пропылесосили") == "модель"


def test_deeds_are_told_and_taken_back(maid):
    assert maid.say("что запланировано?") == "Ничего не запланировано."
    maid.say("через час пропылесось")
    maid.say("завтра в 10 утра пропылесось в детской")
    assert maid.say("что запланировано?") == (
        "Дело сегодня в час ноль пять дня: пропылесось. Дело завтра в десять утра: пропылесось в детской.")
    assert maid.say("отмени запланированное на завтра в 10") == (
        "Отменил: дело завтра в десять утра: пропылесось в детской.")
    assert maid.say("отмени всё запланированное") == "Отменил: дело сегодня в час ноль пять дня: пропылесось."
    assert not maid.alarms.items


@pytest.mark.parametrize("words", ["отмени", "Нет, отмени.", "ой, не надо", "отмена", "передумал", "убери его",
                                   "отмени это, пожалуйста", "нет, я передумала"])
def test_what_was_just_set_is_taken_back_in_a_word(home, words):
    home.say("разбуди меня завтра в 7")
    home.say("таймер на 10 минут")
    home.wait(20)
    assert home.say(words) == "Отменил: таймер на десять минут."
    assert home.say(words) == "модель" and home.say("какие будильники стоят") == "Будильник завтра в семь утра."


@pytest.mark.parametrize("words", ["отмени заказ", "не надо грустить", "выключи свет", "выключи", "стоп", "нет"])
def test_other_words_take_nothing_back(home, words):
    home.say("таймер на 10 минут")
    assert home.say(words) == "модель" and len(home.alarms.items) == 1


def test_later_a_word_is_not_enough(home):
    """Через две минуты «отмени» — уже о чём-то другом."""
    home.say("таймер на 10 минут")
    home.wait(station_alarm.UNDO_S)
    assert home.say("отмени") == "модель" and home.say("отмени таймер") == "Отменил: таймер на десять минут."


def test_deeds_are_called_deeds(maid):
    maid.say("через час пропылесось")
    told = "Дело сегодня в час ноль пять дня: пропылесось."
    for words in ("какие дела запланированы?", "что там по расписанию?", "что у нас запланировано на сегодня"):
        assert maid.say(words) == told
    assert maid.say("как дела") == maid.say("что за дела") == maid.say("какие у тебя планы") == "модель"
    gone = "Отменил: дело сегодня в час ноль пять дня: пропылесось."
    for words in ("отмени все запланированные дела", "отмени все дела", "отмени дело"):
        assert maid.say(words) == gone
        maid.say("через час пропылесось")


def test_a_deed_missed_while_off_is_told(maid):
    maid.say("через час пропылесось")
    maid.wait(3 * 3600)
    maid.start()
    due, missed = maid.alarms.tick()
    assert due == () and maid.alarms.missed(missed[0]) == (
        "Пока я был выключен, пропустил дело сегодня в час ноль пять дня: пропылесось.")


def test_stop_and_put_off_need_a_ringing_bell(home):
    assert home.say("стоп") == home.say("ещё пять минут") == "модель"
    assert not home.alarms.answered("стоп")
    home.say("таймер на минуту")
    home.rings(60)
    assert home.alarms.answered("стоп") and not home.alarms.answered("который час")


def test_putting_off_until_an_hour(home):
    home.say("разбуди меня в 13:00")
    home.rings(55 * 60)
    assert home.say("разбуди в полвторого") == "Хорошо, разбужу сегодня в час тридцать дня."
    assert home.rings(1800) == ["Час тридцать дня, подъём!"]


def test_putting_off_a_daily_alarm_keeps_it(home):
    home.say("разбуди меня каждый день в 13:00")
    home.rings(55 * 60)
    home.say("дай поспать")
    assert home.rings(600) == ["Час десять дня, подъём!"]
    home.say("встаю")
    assert home.say("какие будильники стоят") == "Будильник каждый день в час дня."


@pytest.mark.parametrize("asked, told", [
    ("отмени таймер", "Их два: таймер на десять минут, таймер для яиц. Скажи, который отменить, или «отмени все таймеры»."),
    ("отмени таймер для яиц", "Отменил: таймер для яиц."),
    ("отмени таймер на 10 минут", "Отменил: таймер на десять минут."),
    ("отмени таймер на 7 минут", "Такого нет. Стоит: таймер на десять минут, таймер для яиц."),
    ("отмени все таймеры", "Отменил два таймера."), ("отмени будильник", "Отменил: будильник по будням в семь утра."),
    ("убери будильник на семь", "Отменил: будильник по будням в семь утра."),
    ("убери будильник на восемь", "Такого нет. Стоит: будильник по будням в семь утра."),
    ("не буди меня в понедельник", "Этот раз пропущу. Следующий — во вторник в семь утра."),
    ("не буди меня завтра", "Такого нет. Стоит: будильник по будням в семь утра."),  # завтра суббота
    ("отмени будильник по будням", "Отменил: будильник по будням в семь утра."),
    ("отмени напоминание", "Напоминаний нет."), ("удали все таймеры и будильники", "Отменил три звонка."),
])
def test_cancel(home, asked, told):
    for said in ("таймер на 10 минут", "таймер на 11 минут для яиц", "разбуди меня по будням в 7"):
        home.say(said)
    assert home.say(asked) == told


def test_which_of_them_is_said_by_its_place(home):
    """29.12: «сколько осталось» — два таймера, «отмени второй» — «Скажи, что отменить»."""
    for said in ("таймер на 5 минут", "таймер на 10 минут", "таймер на 20 минут"):
        home.say(said)
    assert home.say("второй") == "модель", "ничего не перечисляли"
    home.say("сколько осталось")
    assert home.say("второй") == "модель", "не спрашивали"
    assert home.say("отмени второй") == "Отменил: таймер на десять минут."
    assert home.say("отмени второй таймер") == "модель", "его уже нет"
    assert "который отменить" in home.say("отмени таймер") and home.alarms.asking()
    assert home.say("последний") == "Отменил: таймер на двадцать минут."
    home.say("какие таймеры стоят")
    home.wait(station_alarm.UNDO_S + 1)
    assert home.say("отмени первый") == "модель", "перечисляли давно"


def test_double_letters_do_not_matter(home):
    """25.12 MiniMax писал «для пицы», Яндекс — «для пиццы»."""
    home.say("таймер на 10 минут для пиццы")
    assert home.say("отмени таймер для пицы") == "Отменил: таймер для пиццы."


def test_reminder_is_found_by_its_words(home):
    home.say("напомни в шесть позвонить врачу")
    home.say("напомни в семь выключить суп")
    assert home.say("отмени напоминание про врача") == "Отменил: напоминание сегодня в шесть вечера: позвонить врачу."
    assert home.say("отмени напоминание про кошку") == (
        "Такого нет. Стоит: напоминание сегодня в семь вечера: выключить суп.")


def test_the_same_alarm_is_not_set_twice(home):
    for _ in range(2):
        assert home.say("будильник по будням на 7") == "Будильник поставил: по будням в семь утра."
        home.rings(3 * 86400)  # и когда первый раз уже прозвонил
    assert len(home.alarms.items) == 1
    home.say("таймер на 5 минут")
    home.say("таймер на 5 минут")
    assert len(home.alarms.items) == 3  # а таймеров на пять минут бывает и два


def test_list_survives_a_restart(home):
    home.say("таймер на 10 минут")
    home.say("разбуди меня завтра в 7")
    home.wait(300)
    home.start()
    assert home.say("сколько осталось") == "Ещё пять минут."
    assert home.say("какие будильники стоят") == "Будильник завтра в семь утра."
    assert home.rings(300) == ["Таймер на десять минут: время вышло!"]


def test_what_was_due_while_the_speaker_was_off(home):
    home.say("таймер на 20 минут")
    home.say("напомни через 5 минут про суп")
    home.say("разбуди меня через час")
    home.say("напоминай каждый день в 12:07 пить воду")
    home.wait(1500)  # опоздали на пять минут — звоним, на двадцать — тоже
    home.start()
    assert home.rings() == [
        "Таймер на двадцать минут: время вышло!", "Напоминаю про суп.", "Напоминаю: пить воду."]
    home.wait(7200)
    home.start()
    assert home.rings() == []  # проспали час — будильник уже ни к чему
    assert any("пропущено" in line and "будильник" in line for line in home.log)
    home.wait(86400)
    home.start()
    assert home.rings() == [
        "Пока я был выключен, пропустил напоминание каждый день в двенадцать ноль семь дня: пить воду."]


def test_timer_does_not_jump_with_the_clock(home):
    """Питание пропало, часы колонки отстали; сеть вернулась, и время прыгнуло."""
    home.say("таймер на 10 минут")
    home.say("разбуди меня в 15:00")
    home.alarms.tick()
    home.now += 40000  # только часы: прошло мгновение
    assert home.rings() == []  # будильник опоздал на часы, таймеру ждать все десять минут
    assert home.rings(600) == ["Таймер на десять минут: время вышло!"]


def test_time_zone_changed_the_alarm_did_not(home, monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("на Windows пояса процесса не сменить")
    home.say("разбуди меня завтра в 7")
    home.say("таймер на 10 минут")
    before = [alarm.when() for alarm in home.alarms.items]
    try:
        monkeypatch.setenv("TZ", "XXX-9")
        time.tzset()
        after = [alarm.when() for alarm in home.alarms.items]
        assert datetime.fromtimestamp(after[0]).hour == 7
        assert after[0] != before[0] and after[1] == before[1]
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("content", ["", "{", "[1, 2]", '[{"text": "без вида"}]'])
def test_spoilt_file_is_an_empty_list(tmp_path, content):
    (tmp_path / "alarms.json").write_text(content, encoding="utf-8")
    home = _Home(tmp_path)
    assert home.alarms.items == [] and len(home.log) == 1
    home.say("таймер на 10 минут")
    assert json.loads((tmp_path / "alarms.json").read_text(encoding="utf-8"))[0]["span"] == 600


def test_list_of_a_newer_version_is_read(tmp_path):
    """Обновление откатили, а в списке уже есть поле, которого прежняя версия не знает."""
    row = {"kind": "alarm", "at": "2026-12-26T07:00:00", "smell": "кофе"}
    (tmp_path / "alarms.json").write_text(json.dumps([row]), encoding="utf-8")
    assert _Home(tmp_path).say("какие будильники стоят") == "Будильник завтра в семь утра."


def test_what_to_remind_of_does_not_leave_in_a_complaint(home):
    """Хвост журнала уходит в открытый GitHub, и слова человека вырезаются из него по кавычкам."""
    import station_setup

    home.say("напомни через час забрать анализы")
    home.say("поставь таймер на 5 минут для сюрприза")
    home.say("отмени напоминание про кошку")
    home.wait(10 ** 5)
    home.rings()
    log = "\n".join(map(station_setup.mask_speech, home.log))
    assert len(home.log) == 5 and "⏰ reminder: «…»" in log
    assert not any(word in log for word in ("анализ", "сюрприз", "кошк"))


def test_there_are_limits(home):
    assert home.say("напомни сегодня в 9 утра позвонить") == "Это время уже прошло. Назови другое."
    for minutes in range(1, 21):
        home.say(f"таймер на {minutes} минут")
    assert home.say("таймер на 30 минут") == "Больше 20 я не запомню. Отмени что-нибудь лишнее."
    assert home.say("какие таймеры стоят").endswith("И ещё пятнадцать.")


def test_clock_without_the_internet_knows_only_how_long(tmp_path):
    home = _Home(tmp_path, datetime(2020, 1, 1))
    assert home.say("разбуди меня в 7").startswith("Не знаю, который час")
    assert home.say("таймер на 5 минут") == "Таймер на пять минут поставил."


# ------------------------------------------------------------------ рассвет


def test_lamp_rises_ten_minutes_before(home):
    assert home.say("разбуди меня каждый день в 13:00 с рассветом") == (
        "Будильник поставил: каждый день в час дня, с рассветом на лампе.")
    assert home.say("какие будильники стоят") == "Будильник каждый день в час дня с рассветом."
    home.wait(44 * 60)
    assert home.alarms.dawning() == []
    home.wait(60)
    assert home.alarms.dawning() == [600] and home.alarms.dawning() == []
    home.wait(300)
    home.start()  # лампа светает сама: перезапуск колонки ей не помеха
    assert home.alarms.dawning() == []
    assert home.rings(300) and home.say("стоп") == ""
    home.wait(86400 - 540)
    assert home.alarms.dawning() == [540]  # и завтра


def test_short_night_has_a_short_dawn(home):
    home.say("разбуди меня через пять минут с рассветом")
    home.say("разбуди меня через десять секунд с рассветом")
    assert sorted(home.alarms.dawning()) == [60, 300]
    home.rings(10)
    home.say("ещё пять минут")
    assert home.alarms.dawning() == []  # уже светло


def test_dawn_is_added_to_the_alarm_that_stands(home):
    home.say("разбуди меня завтра в 7")
    home.say("разбуди меня завтра в 7 с рассветом")
    assert [alarm.dawn for alarm in home.alarms.items] == [True]


def test_no_lamp_no_promise_of_a_dawn(home):
    home.lamp = False
    assert home.say("разбуди меня завтра в 7 с рассветом").endswith("Только самой лампы в сети я ещё не видел.")
    assert home.say("разбуди меня завтра в 8") == "Будильник поставил: завтра в восемь утра."


# ------------------------------------------------------------------ песня


def test_choir_wakes(home):
    """Шифу 26.12 на «чем будить — мелодией или песней»: «было бы круто песню заказать хором»."""
    set_for = "Будильник поставил: каждый день в час дня"
    assert home.say("разбуди меня каждый день в 13:00 калинкой хором") == f"{set_for}. Будить будет хор: «Калинка»."
    home.start()
    assert home.say("какие будильники стоят") == "Будильник каждый день в час дня с песней."
    home.rings(55 * 60)
    assert [alarm.song for alarm in home.alarms.ringing] == ["kalinka"]
    home.say("ещё пять минут")
    home.rings(300)
    assert [alarm.song for alarm in (*home.alarms.ringing, *home.alarms.items)] == ["kalinka"] * 2
    assert home.say("буди меня каждый день в 13:00 с рассветом и песней") == (
        f"{set_for}, с рассветом на лампе. Будить будет хор.")
    assert home.say("какие будильники стоят") == "Будильник каждый день в час дня с рассветом, с песней."
    assert [alarm.song for alarm in home.alarms.items] == [station_alarm.ANY]


def test_song_by_its_kind_is_chosen_at_once(home):
    assert home.say("разбуди меня завтра в 7 новогодней песней").split("хор: ")[1] in (
        "«Ёлочка».", "«Jingle Bells».", "«Тихая ночь».")


def test_words_do_not_stop_a_strict_alarm(home):
    """Чтобы не выключить во сне: ни «стоп», ни «ещё пять минут», ни разговор — только кнопка."""
    assert home.say("разбуди меня каждый день в 13:00, только кнопкой") == (
        "Будильник поставил: каждый день в час дня. Замолчу только от кнопки.")
    home.start()
    assert home.say("какие будильники стоят") == "Будильник каждый день в час дня только кнопкой."
    home.rings(55 * 60)
    for said in ("стоп", "ещё пять минут", "спасибо, встаю"):
        assert home.say(said) in PHRASES["button_only"] and home.alarms.ringing
    assert not home.alarms.heard() and home.alarms.ringing
    assert home.alarms.heard(button=True) and not home.alarms.ringing
    assert home.rings(86400) == ["Час дня, просыпайся!"]


def test_bell_hears_that_they_speak_of_its_subject(home):
    home.say("напомни через пять минут снять макароны")
    assert home.rings(300) and not home.alarms.answered("снял картошку")
    assert home.alarms.answered("макароны снял") and home.alarms.ringing
    home.say("макароны снял")
    assert not home.alarms.ringing and not home.alarms.answered("макароны снял")


def test_strict_alarm_does_not_keep_the_timer_ringing(home):
    home.say("разбуди меня через минуту строгим будильником")
    home.say("таймер на минуту для чая")
    home.rings(60)
    assert home.say("ещё пять минут") in PHRASES["button_only"]
    assert [alarm.kind for alarm in home.alarms.ringing] == ["alarm"]
    assert [alarm.kind for alarm in home.alarms.items] == ["timer"]


def test_no_program_no_promise_of_a_song(home):
    home.singer = None
    home.start()
    assert home.say("разбуди меня завтра в 7 песней") == (
        "Будильник поставил: завтра в семь утра. Петь я сейчас не могу, разбужу мелодией.")
    assert home.say("какие будильники стоят") == "Будильник завтра в семь утра."


# ------------------------------------------------------------------ тул модели


@pytest.fixture
def tool(home):
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    station_alarm.install_tool(stand, home.alarms)
    return stand.tools._t_alarm


_NOTHING = "Ни таймеров, ни будильников, ни напоминаний нет."


@pytest.mark.parametrize("args, say", [
    ({"do": "timer", "when": "10 минут", "text": "для пиццы"}, "Таймер для пиццы на десять минут поставил."),
    ({"do": "timer", "when": "10"}, "Таймер на десять минут поставил."),
    ({"do": "timer", "when": "8 минут", "text": "макароны"}, "Таймер «макароны» на восемь минут поставил."),
    ({"do": "reminder", "when": "каждый час", "text": "пить воду"},
     "Повторять умею по дням: каждый день, по будням, по средам. В какие дни и во сколько?"),
    ({"do": "alarm", "when": "завтра в 7 утра"}, "Будильник поставил: завтра в семь утра."),
    ({"do": "alarm", "when": "7:30"}, "Будильник поставил: завтра в семь тридцать утра."),
    ({"do": "alarm", "when": "7:30", "dawn": True},
     "Будильник поставил: завтра в семь тридцать утра, с рассветом на лампе."),
    ({"do": "alarm", "when": "7:30", "button": True},
     "Будильник поставил: завтра в семь тридцать утра. Замолчу только от кнопки."),
    ({"do": "alarm", "when": "2026-12-27 08:00"}, "Будильник поставил: послезавтра в восемь утра."),
    ({"do": "alarm", "when": "завтра в 7", "sing": True}, "Будильник поставил: завтра в семь утра. Будить будет хор."),
    ({"do": "alarm", "when": "завтра в 7", "sing": True, "song": "любая песня"},
     "Будильник поставил: завтра в семь утра. Будить будет хор."),
    ({"do": "alarm", "when": "завтра в 7", "song": "Калинка"},
     "Будильник поставил: завтра в семь утра. Будить будет хор: «Калинка»."),
    ({"do": "alarm", "when": "завтра в 7", "song": "Бетховен", "dawn": True},
     "Будильник поставил: завтра в семь утра, с рассветом на лампе. Будить будет хор: «Ода к радости»."),
    ({"do": "alarm", "when": "завтра в 7", "sing": True, "song": "Кукушка"},
     "Будильник поставил: завтра в семь утра. Будить будет хор. Нот «Кукушка» у меня нет, спою другую."),
    ({"do": "timer", "when": "10 минут", "sing": True, "song": "Калинка"}, "Таймер на десять минут поставил."),
    ({"do": "reminder", "when": "20 минут", "text": "пицца в духовке."},
     "Напомню через двадцать минут: пицца в духовке."),
    ({"do": "reminder", "when": "по будням в 18:30", "text": "про таблетки"},
     "Буду напоминать по будням в шесть тридцать вечера про таблетки."),
    ({"do": "list"}, _NOTHING), ({"do": "cancel_all"}, _NOTHING), ({"do": "cancel", "kind": "timer"}, "Таймеров нет."),
])
def test_tool(tool, args, say):
    assert tool(args) == (True, {"status": "done", "say": say})


def test_tool_puts_off_a_deed_only_if_somebody_can_do_it(maid, tool):
    """Модель понимает и «пусть приберёт, пока нас нет», но обещать чужое нельзя."""
    asked = {"do": "deed", "when": "через 2 часа"}
    assert tool({**asked, "text": "пропылесось на кухне"})[1]["say"] == "Сделаю через два часа: пропылесось на кухне."
    assert "сделать не смогу" in tool({**asked, "text": "вымой окна"})[1]["say"] and len(maid.alarms.items) == 1
    assert "На когда" in tool({"do": "deed", "when": "потом", "text": "пропылесось"})[1]["say"]
    assert tool({"do": "cancel_all", "kind": "deed"})[1]["say"].startswith("Отменил: дело")


def test_bell_says_what_for(home, tool):
    tool({"do": "timer", "when": "8 минут", "text": "макароны"})
    tool({"do": "alarm", "when": "завтра в 7", "text": "самолёт в десять"})
    tool({"do": "alarm", "when": "завтра в 6", "text": "рыбалка"})
    assert tool({"do": "cancel", "kind": "alarm", "text": "рыбалка"})[1]["say"] == (
        "Отменил: будильник завтра в шесть утра: рыбалка.")
    assert home.rings(480) == ["Таймер «макароны»: время вышло!"]
    assert home.rings(19 * 3600 - 300 - 480) == ["Семь утра, просыпайся! Самолёт в десять."]


def test_tool_cancels_by_time_and_words(home, tool):
    home.say("разбуди меня завтра в 7")
    home.say("напомни в шесть позвонить врачу")
    for args, told in (({"kind": "alarm", "when": "7 утра"}, "Отменил: будильник завтра в семь утра."),
                       ({"kind": "alarm", "text": "на рыбалку"}, "Будильников нет."),
                       ({"kind": "reminder", "text": "врач"}, "Отменил: напоминание сегодня в шесть вечера")):
        assert tool({"do": "cancel", **args})[1]["say"].startswith(told)


@pytest.mark.parametrize("args", [{"do": "alarm"}, {"do": "timer", "when": "скоро"},
                                  {"do": "reminder", "when": "когда придёт Катя", "text": "про ключи"}])
def test_tool_asks_for_the_time_it_did_not_get(home, tool, args):
    assert not home.alarms.asking()
    done, data = tool(args)
    assert done and data["say"].startswith("Не понял, на ") and data["say"].endswith("?")
    assert home.alarms.items == [] and home.alarms.asking() and not home.alarms.asking()  # спросили один раз


def test_tool_refuses_what_it_cannot(tool):
    done, data = tool({"do": "sing"})
    assert not done and data["status"] == "rejected"


def test_page_sets_and_cancels_with_the_same_words(home):
    """Страница настроек: что стоит, снять кнопкой, поставить — написав то, что сказал бы вслух."""
    assert home.alarms.typed("разбуди по будням в 7:30") == "Будильник поставил: по будням в семь тридцать утра."
    assert home.alarms.typed("таймер для пиццы на 10 минут") == "Таймер для пиццы на десять минут поставил."
    pizza, morning = home.alarms.rows()
    assert (pizza[1], morning[1]) == ("Таймер для пиццы: ещё десять минут", "Будильник по будням в семь тридцать утра")

    assert home.alarms.drop(pizza[0]) == "Отменил: таймер для пиццы."
    assert home.alarms.drop(pizza[0]) == "Этого уже нет."  # нажали в другой вкладке
    assert home.alarms.rows() == [morning]
    home.start()
    assert home.alarms.rows() == [morning]  # и после перезапуска


def test_page_answers_what_it_did_not_understand(home):
    for text in ("включи свет", "поставь будильник", ""):
        assert home.alarms.typed(text).startswith("Не понял.")
    assert home.alarms.rows() == []


def test_page_stops_the_ringing(home):
    home.say("разбуди меня завтра в семь")
    home.rings(datetime(2026, 12, 26, 7).timestamp() - home.now)
    assert home.alarms.typed("стоп") in PHRASES["woken"] and not home.alarms.ringing
