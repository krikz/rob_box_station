"""Крики зверей: набор цел, крик — по словам человека, громкость домашняя."""

import audioop
import hashlib
import json
import sys
import types
import wave
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_chimera as sc  # noqa: E402
import station_offline  # noqa: E402

CRIES = sc.load_cries(ROOT)


def test_every_cry_of_the_profile_is_in_the_kit():
    """Файлы те, что записаны в профиле робота, и у каждого зверя крик не один."""
    rows = json.loads((ROOT / "assets" / "chimera" / "profile.json").read_text(encoding="utf-8"))["calls"]
    assert len(CRIES) == len(rows)
    for cry, row in zip(CRIES, rows):
        assert hashlib.sha256(cry.path.read_bytes()).hexdigest() == row["sha256"], cry.name
        with wave.open(str(cry.path)) as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
    assert min(Counter(cry.creature for cry in CRIES).values()) >= 2
    assert {path.name for path in (ROOT / "assets" / "chimera").glob("*.wav")} == {cry.path.name for cry in CRIES}


@pytest.mark.parametrize("creature, text, name", [
    ("аллигатор", "пошипи крокодилом", "шипение"),
    ("тюлень", "поревИ тюленем", "рёв"),
    ("птица", "как птица чирикает", "щебет"),
    ("птица", "ПОСВИСТИ птичкой!", "свист"),
])
def test_words_choose_the_cry(creature, text, name):
    assert sc.pick(CRIES, creature, text, "").name == name
    assert sc.pick(CRIES, creature, text, name).name == name, "назвали тот же крик — он и звучит"


@pytest.mark.parametrize("creature, text", [("слон", "изобрази слона"), ("кошка", "помяукай"), ("волк", "повой волком")])
def test_the_same_animal_does_not_cry_twice_alike(creature, text):
    """Просили «помяукай» — подходят оба крика кошки, и звучат они по очереди."""
    last, heard = "", []
    for _ in range(40):
        last = sc.pick(CRIES, creature, text, last).name
        heard.append(last)
    assert set(heard) == {cry.name for cry in CRIES if cry.creature == creature}
    assert all(a != b for a, b in zip(heard, heard[1:]))
    assert sc.pick(CRIES, "ёж", "изобрази ежа", "") is None


def test_cry_sounds_like_the_ready_phrases_and_quieter_than_on_the_robot():
    for cry in CRIES:
        with wave.open(str(cry.path)) as wav:
            frames, seconds = wav.readframes(wav.getnframes()), wav.getnframes() / wav.getframerate()
        pcm = cry.pcm()
        assert len(pcm) / (2 * station_offline.RATE) == pytest.approx(seconds, abs=0.01), cry.name
        assert 0.35 < audioop.rms(pcm, 2) / audioop.rms(frames, 2) < 0.51, cry.name
        assert audioop.rms(cry.pcm(sc.TALE_GAIN), 2) < audioop.rms(pcm, 2), cry.name


def _stand(live=True):
    stand, lines = types.SimpleNamespace(tools=types.SimpleNamespace()), []
    if live:
        played = []
        stand.rbx_live = types.SimpleNamespace(sound=lambda pcm, what: played.append((what, len(pcm))), played=played)
    sc.install_tool(stand, CRIES, lines.append)
    return stand, lines


def test_tool_cries_and_says_which_cry_it_was():
    stand, lines = _stand()
    done, answer = stand.tools._t_chimera_perform({"creature": "аллигатор", "text": "пошипи крокодилом"})
    assert done and answer == {"status": "done", "call": "шипение"}
    assert [what for what, _size in stand.rbx_live.played] == ["аллигатор: шипение"]
    assert lines == ["🐘 аллигатор: шипение"]


def test_unknown_animal_and_no_speaker_are_refused():
    stand, _lines = _stand()
    assert stand.tools._t_chimera_perform({"creature": "ёж"}) == (
        False, {"status": "rejected", "reason": "unknown_creature"})
    silent, _lines = _stand(live=False)
    assert silent.tools._t_chimera_perform({"creature": "слон"})[0] is False


# ------------------------------------------------------------------ «а кошку?»

CRIED = [(sc.CRY_TOOL, {"creature": "корова"})]


@pytest.mark.parametrize("said, whole", [
    ("Игорёк, а кошку?", "Игорёк, изобрази кошку"), ("Игорёк, а как лев рычит?", "Игорёк, изобрази лев"),
    ("Игорёк, а теперь слона", "Игорёк, изобрази слона"), ("Игорёк, ну а волк?", "Игорёк, изобрази волк"),
    ("Игорёк, ещё собаку", "Игорёк, изобрази собаку"), ("Игорёк, а сверчка?", "Игорёк, изобрази сверчка"),
    ("Игорёк, а как осёл кричит?", "Игорёк, изобрази осёл")])
def test_next_beast_right_after_a_cry(said, whole):
    """29.12: «изобрази корову» — замычала; «а кошку?» — сказала словом «Мяу!»."""
    assert sc.another(said, CRIED) == whole
    assert sc.another(said, []) == said == sc.another(said, [*CRIED, ("lamp", {})])  # речь уже не о криках


@pytest.mark.parametrize("said", ["Игорёк, а сколько времени?", "Игорёк, а погромче?", "Игорёк, расскажи про кошку",
                                  "Игорёк, а кошку покормили?", "Игорёк, ещё раз", "Игорёк"])
def test_other_words_after_a_cry_are_as_they_are(said):
    assert sc.another(said, CRIED) == said
