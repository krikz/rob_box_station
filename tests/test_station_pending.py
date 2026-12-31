"""Просьба, которую не застала связь: одна, последняя и не навсегда."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_back  # noqa: E402
import station_offline  # noqa: E402
import station_pending as pending  # noqa: E402

WEATHER, TALE = pending.Wish(b"weather", 0.9), pending.Wish(b"tale", 0.8)


def _pending() -> tuple:
    now = [0.0]
    return now, pending.Pending(lambda: now[0])


def test_only_the_last_request_is_remembered():
    _now, waits = _pending()
    assert waits.wish is None
    waits.keep(WEATHER)
    waits.keep(TALE)
    assert waits.wish == TALE
    waits.drop()
    assert waits.wish is None


def test_request_is_remembered_until_the_net_itself_becomes_news():
    """Дольше — о том, что интернет вернулся, колонка скажет и без просьбы."""
    now, waits = _pending()
    waits.keep(WEATHER)
    now[0] = station_back.AWAY_S
    assert waits.wish == WEATHER
    now[0] += 1
    assert waits.wish is None


def test_model_that_fails_again_and_again_does_not_make_it_eternal():
    now, waits = _pending()
    waits.keep(WEATHER)
    waits.heard("Игорёк, какая погода")
    now[0] = pending.KEEP_S - 1
    waits.keep(pending.Wish(text="Игорёк, какая погода"))
    now[0] += 2
    assert waits.wish is None
    waits.keep(pending.Wish(text="Игорёк, какая погода"))  # попросили заново: и срок новый
    now[0] += pending.KEEP_S - 1
    assert waits.wish


def test_answer_that_has_sounded_is_forgotten():
    now, waits = _pending()
    waits.keep(pending.Wish(line="Снег.", voice="дед"))
    waits.told("Другое.")
    assert waits.wish
    now[0] = pending.KEEP_S - 1
    waits.keep(pending.Wish(line="Снег.", voice="дед"))  # оборвалось снова: срок прежний
    now[0] += 2
    assert waits.wish is None
    waits.keep(pending.Wish(line="Снег.", voice="дед"))
    waits.told("Снег.")
    assert waits.wish is None


def test_nothing_is_heard_when_nothing_waits():
    _now, waits = _pending()
    waits.heard("Игорёк, какая погода")
    assert waits.wish is None


def test_what_it_says_is_voiced_beforehand():
    assert {"will_answer", "answers_now"} <= set(station_offline.PHRASES)
