"""Шум дождя, моря и костра: какими словами его просят и как с ним обходится проигрыватель."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_noise as sn  # noqa: E402
from station_media import NOISE  # noqa: E402
from station_media_ask import Order, asked  # noqa: E402
from test_station_player import stand  # noqa: E402, F401  (проигрыватель со всем подставным)


@pytest.mark.parametrize("text, name", [
    ("включи шум дождя", "rain"), ("Шум дождя, пожалуйста", "rain"), ("включи мне звуки дождя для сна", "rain"),
    ("поставь звук ливня", "rain"), ("включи шум моря", "sea"), ("звуки моря", "sea"), ("включи шум прибоя", "sea"),
    ("хочу послушать шум волн", "sea"), ("включи звук океана", "sea"), ("включи треск камина", "fire"),
    ("включи звук костра", "fire"), ("включи треск дров", "fire"), ("включи журчание ручья", "stream"),
    ("включи шум реки", "stream"), ("включи звук воды", "stream"), ("включи сверчков", "night"),
    ("включи стрекот кузнечиков", "night"), ("включи звуки ночи", "night"), ("включи шум ветра", "wind"),
    ("включи вой метели", "wind"), ("включи шум вентилятора", "fan"), ("включи звук фена", "fan"),
    ("включи белый шум", "white"), ("Белый шум", "white"), ("включи розовый шум", "pink"),
    ("включи коричневый шум на ночь", "brown"), ("включи морской прибой", "sea"),
    ("включи шум курятника", "farm"),  # так попросили 29.12, через час после дождя
    ("включи звуки фермы", "farm"), ("включи звуки скотного двора", "farm"), ("включи кудахтанье кур", "farm"),
    ("включи звуки леса", "forest"), ("включи пение птиц", "forest"), ("включи щебет птиц", "forest"),
    ("включи шум леса для сна", "forest"), ("включи звуки болота", "swamp"), ("включи кваканье лягушек", "swamp")])
def test_what_noise_is_asked(text, name):
    assert asked(text) == Order("start", NOISE, sn.by_name(name).title)


@pytest.mark.parametrize("text", ["включи шум для сна", "звуки природы", "включи какой-нибудь шум чтобы заснуть",
                                  "включи фоновый шум", "включи что-нибудь для сна"])
def test_any_noise_to_sleep(text):
    seen = {asked(text).what for _ in range(60)}
    fits = sn._NATURE if "природы" in text else sn._LULLING
    assert len(seen) > 2 and seen <= {sn.by_name(name).title for name in fits}


@pytest.mark.parametrize("text", ["что за шум", "почему шумит вентилятор", "убери шум", "не шуми", "шум", "",
                                  "включи дождь на лампе", "расскажи о шуме моря", "какой сильный ветер"])
def test_not_a_noise(text):
    order = asked(text)
    assert order is None or order.kind != NOISE


def test_wind_down_in_an_hour():
    assert asked("выключи шум через час") == Order("sleep", seconds=3600)
    assert asked("выключи шум").do == "stop"


def test_every_noise_has_a_name_of_its_own():
    assert len({noise.name for noise in sn.NOISES}) == len({noise.title for noise in sn.NOISES}) == len(sn.NOISES)
    source = (ROOT / "tools" / "noise" / "noise.c").read_text(encoding="utf-8")
    known = re.findall(r'\{"(\w+)", \w+, [\d.]+f\}', source)
    for noise in sn.NOISES:  # у каждого начала имени файлы есть
        assert all(sn.voices(ROOT / "assets" / "chimera", noise._replace(cries=(cry,))) for cry in noise.cries)
    assert sorted(known) == sorted(noise.name for noise in sn.NOISES), "программа знает ровно эти"
    assert sn.by_name("шум моря").name == "sea" and sn.by_name("неизвестный") is sn.NOISES[0]
    for noise in sn.NOISES:
        assert sn.called(noise.title) is noise or noise.name == "night"


def test_program_gets_the_right_to_run(tmp_path):
    assert sn.program(tmp_path) == ""
    path = tmp_path / sn.PROGRAM
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\x7fELF")
    path.chmod(0o644)
    assert sn.program(tmp_path) == str(path) and path.stat().st_mode & 0o100 or sys.platform == "win32"


def test_the_kit_has_the_program_for_the_speaker():
    head = (ROOT / sn.PROGRAM).read_bytes()[:20]
    assert head[:4] == b"\x7fELF" and head[18] == 183  # aarch64


# ------------------------------------------------------------------ в проигрывателе


class _Rain:
    """Шум без программы."""

    opened: list = []
    size, title, trouble = 0, "", ""

    def __init__(self, path, name) -> None:
        self.closed = False
        _Rain.opened.append(name)

    def read(self, wait=0.25):
        return b"" if self.closed else bytes(9608)

    def place(self, block) -> int:
        return 0

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def noisy(stand, monkeypatch):  # noqa: F811
    """Проигрыватель, у которого программа шума есть."""
    _Rain.opened = []
    monkeypatch.setattr(sn, "Source", _Rain)
    stand.player._noise = "noise"
    return stand


def test_it_rains_until_asked_to_stop(noisy):
    assert noisy.do("start", NOISE, "шум дождя") == "Включаю шум дождя."
    noisy.heard(700)  # дольше любого «выпуска»: конца у него нет
    assert _Rain.opened == ["rain"] and noisy.player.playing and noisy.mic.media
    assert noisy.player.about() == {"playing": True, "title": "Шум дождя", "show": "Шум для сна"}
    assert noisy.do("now").startswith("Шум дождя.") and noisy.do("ahead", seconds=30) == "Шум не перемотать."
    noisy.do("stop")
    assert noisy.until(lambda: not noisy.mic.media)
    assert noisy.book()["last"][NOISE][0][1] == "шум дождя" and not noisy.book()["places"]


def test_another_noise_and_the_same_one_next_time(noisy):
    noisy.do("start", NOISE, "шум моря")
    assert noisy.do("other") == "Включаю треск костра." and noisy.do("next") == "Включаю журчание ручья."
    assert noisy.do("previous") == "Включаю треск костра."
    noisy.do("stop")
    noisy.start()
    noisy.player._noise = "noise"
    assert noisy.do("start", NOISE) == "Включаю треск костра.", "«включи шум» — тот, что был"
    assert noisy.do("resume") == "Включаю треск костра." or noisy.player.playing


def test_words_of_the_model_are_understood(noisy):
    for what, said in (("дождь", "шум дождя"), ("звуки моря", "шум моря"), ("rain", "шум дождя"), ("", "шум дождя")):
        assert noisy.do("start", NOISE, what) == f"Включаю {said}."


def test_old_kit_has_no_noise(stand):  # noqa: F811
    assert "обнови" in stand.do("start", NOISE, "шум дождя") and not stand.player.playing
    assert json.dumps(stand.offered) == "[]"
