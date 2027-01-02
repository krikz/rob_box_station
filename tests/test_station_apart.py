"""Чужой разговор остаётся дома: что в облако идёт, а что нет — по слуху своего уха (``station_apart``)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_net  # noqa: E402
from station_apart import AGAIN_S, CALL_S, FAINT, Apart, Said  # noqa: E402

IGOREK, FAR = ["игорёк", "игорек"], {"igorek": 0.05, "stop": 0.11}


def _said(ended: float, seconds: float = 5.0) -> Said:
    return Said(ended, seconds, b"\0\0")


def _apart(lines: "list | None" = None) -> Apart:
    return Apart((lines if lines is not None else []).append)


def test_talk_without_the_name_stays_home():
    lines: list = []
    assert _apart(lines).keeps(FAR, IGOREK, _said(100.0))
    assert "остаётся дома" in lines[0] and "stop 0.11" in lines[0]


@pytest.mark.parametrize("own, wake_words, gate", [
    ({"igorek": FAINT}, IGOREK, "1"),  # имя хоть немного, но слышно
    ({}, IGOREK, "1"),                 # уха нет
    (FAR, ["алиса"], "1"),             # такого имени оно не знает
    (FAR, IGOREK, "0"),                # выключено
])
def test_everything_else_goes_to_the_cloud_as_before(monkeypatch, own, wake_words, gate):
    monkeypatch.setenv("RBX_EAR_GATE", gate)
    apart = _apart()
    assert not apart.keeps(own, wake_words, _said(100.0)) and not apart.recall(0.0)


def test_on_a_slow_net_only_a_clear_name_goes_to_the_cloud(monkeypatch):
    """Чужая фраза в машине звучала именем на 0,24, а свои зовут и на 0,29: «Игорек ты здесь» (30.12)."""
    pace = station_net.Pace()
    monkeypatch.setattr(station_net, "PACE", pace)
    for _ in range(4):
        pace.note(1.0)
    assert _apart().keeps({"igorek": 0.24}, IGOREK, _said(100.0))
    assert not _apart().keeps({"igorek": 0.29}, IGOREK, _said(100.0))


@pytest.mark.parametrize("name, seconds, slow, home", [
    (0.12, 1.4, False, False),  # «Игорёчек…» вполголоса (30.12), следом позвали снова
    (0.12, 4.0, False, True),   # длинная - разговор
    (0.05, 1.4, False, True),   # имени нет и намёка
    (0.12, 1.4, True, True)])   # дорога узкая: там и чужих хватает
def test_a_short_phrase_with_a_hint_of_the_name_is_a_call(monkeypatch, name, seconds, slow, home):
    pace = station_net.Pace()
    monkeypatch.setattr(station_net, "PACE", pace)
    for _ in range(4 * slow):
        pace.note(1.0)
    assert _apart().keeps({"igorek": name, "stop": 0.2}, IGOREK, _said(100.0, seconds)) is home


@pytest.mark.parametrize("name, seconds, other, slow, home", [
    (0.3, 4.0, True, False, True),    # имя послышалось, а буквами ясно другое
    (0.3, 4.0, False, False, False),  # не разобрать — решит облако
    (0.3, 2.0, True, False, False),   # короткая — скорее зовут
    (0.55, 4.0, True, False, False),  # имя слышно уже не вполсилы
    (0.3, 4.0, True, True, True)])
def test_half_heard_name_is_checked_by_letters(monkeypatch, name, seconds, other, slow, home):
    """1–2.01 имя на 0,15–0,5 послышалось в трёх с половиной десятках чужих фраз, и все они ушли в облако."""
    pace = station_net.Pace()
    monkeypatch.setattr(station_net, "PACE", pace)
    for _ in range(4 * slow):
        pace.note(1.0)
    lines: list = []
    apart = _apart(lines)
    assert apart.keeps({"igorek": name}, IGOREK, _said(100.0, seconds), other) is home
    assert len(lines) == len(apart.recall(0.0)) == home and all("нет среди букв (igorek 0.30)" in line for line in lines)


def test_letters_change_nothing_when_the_gate_is_off(monkeypatch):
    monkeypatch.setenv("RBX_EAR_GATE", "0")
    assert not _apart().keeps({"igorek": 0.3}, IGOREK, _said(100.0), True)


def test_called_twice_in_a_row_is_heard():
    """«Игорёк!.. Игорёк!»: первую ухо проспало, вторая идёт в облако. Не помогла и она — снова со второй."""
    apart = _apart()
    calls = [apart.keeps(FAR, IGOREK, _said(100.0 + 4 * number, 1.5)) for number in range(4)]
    assert calls == [True, False, True, False]


@pytest.mark.parametrize("first, second, gap", [
    (CALL_S + 0.1, 1.5, 1.0), (1.5, CALL_S + 0.1, 1.0), (1.5, 1.5, AGAIN_S + 0.1)],
    ids=["первая длинная", "вторая длинная", "давно"])
def test_talk_is_not_a_second_call(first, second, gap):
    apart = _apart()
    assert apart.keeps(FAR, IGOREK, _said(100.0, first))
    assert apart.keeps(FAR, IGOREK, _said(100.0 + gap + second, second))


def test_what_was_said_before_the_name_is_recalled_once():
    apart = _apart()
    for ended in (70.0, 85.0, 90.0, 95.0):
        assert apart.keeps(FAR, IGOREK, _said(ended))
    assert [said.ended for said in apart.recall(80.0)] == [85.0, 90.0, 95.0]
    assert apart.recall(0.0) == []


def test_only_the_last_phrases_are_remembered():
    apart = _apart()
    for ended in range(10):
        apart.keeps(FAR, IGOREK, _said(float(ended)))
    assert [said.ended for said in apart.recall(0.0)] == [7.0, 8.0, 9.0]
