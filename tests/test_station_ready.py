"""«Ты готов в дорогу?»: чем колонка займёт детей без интернета — и сколько ещё побыть на связи."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_belief  # noqa: E402
import station_cities  # noqa: E402
import station_cry_game  # noqa: E402
import station_jokes  # noqa: E402
import station_offline as so  # noqa: E402
import station_ready as ready  # noqa: E402
import station_riddles  # noqa: E402
import station_tales  # noqa: E402
import station_zoo  # noqa: E402


@pytest.mark.parametrize("text", [
    "Ты готов в дорогу?", "готов к дороге?", "ну что, ты готов ехать", "всё готово к поездке?", "ты уже собрался в дорогу",
    "готов ли ты к поездке", "игры уже готовы?", "ты всё озвучил?", "озвучил игры?", "готовы ли игры", "сказки озвучены?",
    "что ты умеешь без интернета?", "а что у тебя есть без интернета", "без интернета что ты можешь?", "ты готов без интернета"])
def test_what_is_a_question_about_the_road(text):
    assert ready.asked(text)


@pytest.mark.parametrize("text", [
    "ты готов?", "мы готовы", "готово", "ужин готов?", "ты готов в игру", "можно ехать?", "дорога готова", "сколько ехать",
    "озвучь текст", "что ты умеешь?", "что делать без интернета дома вечером", "расскажи про дорогу", "собрался дождь", ""])
def test_what_is_not(text):
    assert not ready.asked(text)


def _laid(zoo=0, riddles=0, jokes=0, tales=0, cities=0, claims=0, voiced=1.0) -> dict:
    """Фразы: сколько каждого рода и какая их доля уже озвучена."""
    wanted = {station_zoo.AHEAD: [f"zoo-{one}" for one in range(zoo)], station_riddles.AHEAD: [f"riddle-{one}" for one in range(riddles)],
              station_jokes.AHEAD: [f"joke-{one}" for one in range(jokes)],
              station_cities.AHEAD: [f"city-{one}" for one in range(cities)],
              station_belief.AHEAD: [f"belief-{one}" for one in range(claims)], station_cry_game.AHEAD: [],
              station_tales.AHEAD: [f"tale-{tale}-{line}" for tale in "абв"[:tales] for line in range(10)]}
    return lambda kind: ({*wanted[kind][:round(len(wanted[kind]) * voiced)]}, {*wanted[kind]})


def test_everything_is_ready():
    assert ready.told(_laid(500, 120, 30, 3), lost=False) == (
        "Готов! Без интернета у меня есть игры, семьдесят загадок, тридцать анекдотов и три сказки. "
        "Таймер, будильник и всё о машине — тоже.")


def test_cities_are_ready_too():
    assert "есть игры, города, семьдесят загадок" in ready.told(_laid(500, 120, 30, 3, 650), lost=False)
    assert "есть игры, города, «верю — не верю», семьдесят загадок" in ready.told(_laid(500, 120, 30, 3, 650, 90), lost=False)
    assert ready.asked("города озвучены?") and ready.asked("готовы ли города")


@pytest.mark.parametrize("voiced, lost, said", [
    (0.0, False, "Ещё не совсем: побудь на связи минут двадцать пять, озвучу остальное."),
    (0.5, False, "Ещё не совсем: побудь на связи минут десять, озвучу остальное. Уже есть пятнадцать анекдотов и одна сказка."),
    (0.9, False, "Ещё не совсем: побудь на связи пару минут, озвучу остальное. Уже есть двадцать семь анекдотов и две сказки."),
    (0.5, True, "Не совсем: интернета нет, и озвучить остальное не могу. Уже есть пятнадцать анекдотов и одна сказка.")])
def test_it_tells_how_long_to_stay_online(voiced, lost, said):
    assert ready.told(_laid(500, 120, 30, 3, voiced=voiced), lost) == said


def test_full_flash_is_not_a_reason_to_wait():
    assert ready.told(_laid(500, 120, 30, 3, voiced=0.9), lost=False, tight=True) == (
        "Не совсем: место на флешке кончилось, остальное записать некуда. Уже есть двадцать семь анекдотов и две сказки.")


def test_what_is_voiced_is_read_from_the_folder(tmp_path):
    cache = so.OfflinePhrases(tmp_path, print, {"started": ["Раз.", "Два."]})
    cache.learn({"joke-1": "Первый.", "joke-2": "Второй."})
    (tmp_path / "joke-2.ogg").write_bytes(b"")
    (tmp_path / "started.1.ima").write_bytes(b"")
    assert cache.laid("joke-") == ({"joke-2"}, {"joke-1", "joke-2"}) and cache.laid("started") == ({"started.1"}, {"started", "started.1"})
    assert so.OfflinePhrases(tmp_path / "нет", print, {"a": "Раз."}).laid("a") == (set(), {"a"})
