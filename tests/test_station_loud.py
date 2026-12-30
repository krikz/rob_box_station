"""Громкость решает код: «давай до 80» и «плавно, за минуту» — тоже."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_loud import NEAR_S, Loud, Wish  # noqa: E402


class Knob:
    """Регулятор и часы понарошку."""

    def __init__(self, percent=50):
        self.percent, self.kept, self.said, self.now = percent, percent, [], 100.0
        self.loud = Loud(lambda: self.percent, self.put, self.said.append, clock=lambda: self.now)

    def put(self, percent, keep):
        self.percent = percent
        self.kept = percent if keep else self.kept


@pytest.fixture
def knob():
    return Knob()


def test_the_talk_of_december_30(knob):
    """Живой разговор: модель дважды сказала «поднимаю» и ничего не сделала."""
    assert knob.loud.asked("Включи вполгромкости радио лондж") is None  # и радио тоже: это к модели
    assert knob.loud.asked("Ну другой найди, там где спокойная лондж музыка играет") is None
    assert knob.loud.asked("Супер теперь плавно поднимай громкость на протяжении минуты") == Wish(80, 60)
    assert knob.loud.asked("Ну давай до 80") == Wish(80)
    assert knob.loud.asked("Давай на всю теперь") == Wish(100)


@pytest.mark.parametrize("text, wish", [
    ("громкость 80", Wish(80)),
    ("поставь громкость на восемьдесят процентов", Wish(80)),
    ("сделай громкость до восьмидесяти пяти", Wish(85)),
    ("сделай звук на максимум", Wish(100)),
    ("громкость на полную катушку", Wish(100)),
    ("сделай полгромкости", Wish(50)),
    ("звук наполовину", Wish(50)),
    ("громкость на минимум", Wish(0)),
    ("громче на 10", Wish(60)),
    ("сделай потише на двадцать процентов", Wish(30)),
    ("прибавь громкость на 70", Wish(70)),  # 120 процентов не бывает — это «до семидесяти»
    ("плавно сделай потише", Wish(20, 60)),
    ("плавно убавь звук за пять минут", Wish(20, 300)),
    ("громкость 30 за полминуты", Wish(30, 30)),
    ("постепенно увеличивай громкость в течение двух минут до ста", Wish(100, 120)),
    ("плавно, за полторы минуты, прибавь громкость", Wish(80, 90)),
    ("сделай музыку погромче, на 80", Wish(80)),
    ("громкость в пол громкости", Wish(50)),
])
def test_volume_is_named(knob, text, wish):
    assert knob.loud.asked(text) == wish


@pytest.mark.parametrize("text", [
    "громче", "сделай потише", "прибавь громкость",  # это умеет ядро
    "какая громкость вредна для слуха", "громкость 300", "сделай громкость с 20 до 80",
    "громкость 80 через минуту", "сделай громче на минуту",  # не сейчас или не навсегда
    "расскажи плавно про звук моря", "плавно погаси свет", "до 80", "на всю", "еще", "",
])
def test_the_rest_is_for_the_model(knob, text):
    assert knob.loud.asked(text) is None


def test_next_words_are_still_about_it(knob):
    assert knob.loud.asked("громче") is None  # ядро прибавило само
    assert knob.loud.asked("еще") == Wish(63)
    assert knob.loud.asked("еще чуть-чуть") == Wish(63)
    assert knob.loud.asked("потише") is None
    assert knob.loud.asked("еще немного") == Wish(37)
    assert knob.loud.asked("побольше") == Wish(63)
    assert knob.loud.asked("на всю", aside=True) is None  # только что просили лампу ярче


def test_not_for_long_and_not_after_another_matter(knob):
    knob.loud.asked("громче")
    knob.now += NEAR_S + 1
    assert knob.loud.asked("на всю") is None
    knob.loud.asked("громче")
    assert knob.loud.asked("поставь радио 100") is None  # станция, а не проценты
    knob.loud.asked("громче")
    knob.loud.asked("расскажи анекдот")
    assert knob.loud.asked("еще") is None  # ещё анекдот


def test_answers_say_the_number(knob):
    assert knob.loud.do(Wish(80)) == "Громкость восемьдесят." and knob.percent == knob.kept == 80
    assert knob.loud.do(Wish(80)) == "Громкость и так восемьдесят."
    assert knob.loud.do(Wish(100)) == "Громкость на всю."


def led(knob, wish, seconds, until=None):
    """Вести понарошку: часы идут в тысячу раз быстрее."""
    began, start = time.monotonic(), knob.now
    knob.loud._clock = lambda: start + (time.monotonic() - began) * 1000
    said = knob.loud.do(wish)
    end = time.monotonic() + seconds
    while knob.loud.moving() and time.monotonic() < end:
        if until and until():
            break
        time.sleep(0.005)
    return said


@pytest.fixture
def fast(monkeypatch):
    """Ждать между шагами — тоже в тысячу раз меньше."""
    whole = threading.Event.wait
    monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None: whole(self, timeout and timeout / 1000))


def test_smoothly(knob, fast):
    seen = []
    put = knob.put
    knob.loud._put = lambda percent, keep: (seen.append((percent, keep)), put(percent, keep))
    assert led(knob, Wish(80, 600), 5) == "Прибавляю плавно: за десять минут будет восемьдесят."
    assert not knob.loud.moving() and knob.percent == knob.kept == 80
    levels = [percent for percent, _ in seen]
    assert levels == sorted(levels) and len(levels) > 5  # росла, а не прыгнула
    assert [keep for _, keep in seen].count(True) == 1  # в память — один раз, в конце


def test_down_smoothly(knob, fast):
    assert led(knob, Wish(20, 300), 5) == "Убавляю плавно: за пять минут будет двадцать."
    assert knob.percent == 20


def test_a_hand_on_the_knob_stops_it(knob, fast):
    led(knob, Wish(100, 600), 5, until=lambda: knob.percent > 60)
    knob.percent = 40  # кнопкой на колонке
    end = time.monotonic() + 5
    while knob.loud.moving() and time.monotonic() < end:
        time.sleep(0.005)
    assert not knob.loud.moving() and knob.percent == 40


def test_enough(knob, fast):
    led(knob, Wish(100, 600), 5, until=lambda: knob.percent > 60)
    assert knob.loud.moving()
    knob.loud._at = knob.loud._clock()
    wish = knob.loud.asked("хватит")
    assert wish == Wish(-1)
    assert knob.loud.do(wish).startswith("Оставляю ") and knob.kept == knob.percent > 60
    assert not knob.loud.moving() and knob.loud.asked("хватит") is None


def test_hush_is_for_the_player_but_ends_it(knob, fast):
    led(knob, Wish(100, 600), 5, until=lambda: knob.percent > 60)
    assert knob.loud.asked("стоп") is None and not knob.loud.moving()
