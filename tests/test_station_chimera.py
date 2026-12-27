"""Крики зверей: набор цел, крик — по словам человека, громкость домашняя."""

import audioop
import hashlib
import json
import sys
import types
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_chimera as sc  # noqa: E402
import station_offline  # noqa: E402

CRIES = sc.load_cries(ROOT)


def test_every_cry_of_the_profile_is_in_the_kit():
    """Файлы те, что записаны в профиле робота, и по три крика на зверя."""
    rows = json.loads((ROOT / "assets" / "chimera" / "profile.json").read_text(encoding="utf-8"))["calls"]
    assert len(CRIES) == len(rows) == 12
    for cry, row in zip(CRIES, rows):
        assert hashlib.sha256(cry.path.read_bytes()).hexdigest() == row["sha256"], cry.name
        with wave.open(str(cry.path)) as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
    assert [sum(cry.creature == creature for cry in CRIES) for creature in dict.fromkeys(c.creature for c in CRIES)] \
        == [3, 3, 3, 3]
    assert {path.name for path in (ROOT / "assets" / "chimera").glob("*.wav")} == {cry.path.name for cry in CRIES}


@pytest.mark.parametrize("creature, text, name", [
    ("аллигатор", "пошипи крокодилом", "шипение"),
    ("аллигатор", "ПОРЫЧИ, как аллигатор!", "рык"),
    ("аллигатор", "как аллигатор ревёт", "рёв"),
    ("слон", "затруби слоном", "труба"),
    ("тюлень", "полай тюленем", "лай"),
    ("птица", "как птица чирикает", "щебет"),
])
def test_words_choose_the_cry(creature, text, name):
    assert sc.pick(CRIES, creature, text, "").name == name
    assert sc.pick(CRIES, creature, text, name).name == name, "назвали тот же крик — он и звучит"


def test_unnamed_cry_does_not_repeat():
    last, heard = "", []
    for _ in range(40):
        last = sc.pick(CRIES, "слон", "изобрази слона", last).name
        heard.append(last)
    assert set(heard) == {"труба", "гудок", "визг"} and all(a != b for a, b in zip(heard, heard[1:]))
    assert sc.pick(CRIES, "кот", "изобрази кота", "") is None


def test_cry_sounds_like_the_ready_phrases_and_quieter_than_on_the_robot():
    for cry in CRIES:
        with wave.open(str(cry.path)) as wav:
            frames, seconds = wav.readframes(wav.getnframes()), wav.getnframes() / wav.getframerate()
        pcm = cry.pcm()
        assert len(pcm) / (2 * station_offline.RATE) == pytest.approx(seconds, abs=0.01), cry.name
        assert 0.35 < audioop.rms(pcm, 2) / audioop.rms(frames, 2) < 0.51, cry.name


def _stand(live=True):
    stand, lines = types.SimpleNamespace(tools=types.SimpleNamespace()), []
    if live:
        played = []
        stand.rbx_live = types.SimpleNamespace(sound=lambda pcm, what: played.append((what, len(pcm))), played=played)
    sc.install_tool(stand, CRIES, lines.append)
    return stand, lines


def test_tool_cries_and_says_which_cry_it_was():
    stand, lines = _stand()
    done, answer = stand.tools._t_chimera_perform({"creature": "слон", "text": "затруби слоном"})
    assert done and answer == {"status": "done", "call": "труба"}
    assert [what for what, _size in stand.rbx_live.played] == ["слон: труба"] and lines == ["🐘 слон: труба"]


def test_unknown_animal_and_no_speaker_are_refused():
    stand, _lines = _stand()
    assert stand.tools._t_chimera_perform({"creature": "кот"}) == (
        False, {"status": "rejected", "reason": "unknown_creature"})
    silent, _lines = _stand(live=False)
    assert silent.tools._t_chimera_perform({"creature": "слон"})[0] is False
