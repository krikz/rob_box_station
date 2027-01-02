"""«Послушай, что шумит»: полминуты звука мимо обработки, рядом — обороты и скорость, и всё это — в Телеграм."""
import asyncio
import io
import json
import shutil
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_rattle as sr  # noqa: E402
from station_opus import Opus  # noqa: E402

#: Гул салона: тихий, но не тишина.
HUM = (b"\x40\x00" * 20 + b"\xc0\xff" * 20) * 400
ROWS = [(100.0 + second, 1500 + 40 * second, 60.0) for second in range(31)]


class _Live:
    """Ход колонки: что сказала и в каком порядке, что рассказала модели."""

    def __init__(self, base: Path, sound: bytes = HUM * 30, rows=ROWS, here: bool = True, chat: str = "Хозяин") -> None:
        self.done, self.deeds, self.parcels, self.hushes, self._ring, self.press = [], [], [], 0, None, False
        self.player = SimpleNamespace(pause=lambda: self.done.append("пауза"))
        self.rows, self.sound, self.chat = list(rows), sound, chat
        self.car = SimpleNamespace(here=here, base=base, watch=self._watch, log=self.done.append,
                                   trace=SimpleNamespace(deliver=self._deliver))
        self._mic = SimpleNamespace(raw=self._raw)

    def _watch(self, seconds, enough):
        return self.rows

    def _raw(self, seconds, enough):
        assert seconds == sr.SECONDS
        self.done.append("слушает")
        self.hushes += self.press
        return 101.0, self.sound

    def _deliver(self, words, files):
        self.parcels.append((words, files))
        return self.chat

    def earcon(self):
        self.done.append("сигнал")

    def speak(self, line):
        self.done.append(line)

    def did(self, *deed):
        self.deeds.append(deed)

    async def drain(self):
        self.done.append("договорила")

    def asked(self, words="послушай, что шумит") -> list:
        asyncio.run(sr.listen(self, words))
        return [line for line in self.done if line in sr.SAYS]


@pytest.fixture(autouse=True)
def _packs(monkeypatch):
    monkeypatch.setattr(Opus, "message", lambda self, sound: b"OggS" + sound[:4])


def test_half_a_minute_goes_to_the_owner_with_what_the_engine_did(tmp_path):
    live = _Live(tmp_path)
    assert live.asked() == [sr.BEGIN, sr.SENT, sr.LEARNS]
    assert live.done[:5] == ["пауза", "сигнал", sr.BEGIN, "договорила", "слушает"]  # сначала договорить: себя не писать
    (words, files), = live.parcels
    assert words.startswith("Что шумит, ") and words.endswith(" · 30 с · 1500–2700 об/мин · 60 км/ч")
    assert files == [(files[0][0], b"OggS" + HUM[:4])] and files[0][0].endswith(".ogg")
    assert live.deeds == [("послушай, что шумит", "car", {"what": "noise"}, f"{sr.SENT} {sr.LEARNS}", "")]
    written = json.loads(next((tmp_path / sr.FOLDER).glob("*.json")).read_text(encoding="utf-8"))
    assert written["columns"] == ["second", "rpm", "kmh"] and written["rows"][0] == [-1.0, 1500, 60.0]
    with wave.open(io.BytesIO(next((tmp_path / sr.FOLDER).glob("*.wav")).read_bytes())) as sound:
        assert (sound.getframerate(), sound.getnchannels()) == (16000, 1) and sound.readframes(-1) == HUM * 30


def test_what_it_is_comes_first_and_the_numbers_go_under_the_recording(tmp_path, monkeypatch):
    seen = {}

    def heard(sound, rows, base, log, path):
        seen.update(sound=sound, rows=rows, base=base, path=path)
        return sr.ear.BRAKES, "свист на тормозах 2897 Гц"

    monkeypatch.setattr(sr.ear, "heard", heard)
    live = _Live(tmp_path)
    assert live.asked() == [sr.BEGIN, sr.ear.BRAKES, sr.SHOWN]
    assert live.parcels[0][0].split("\n")[1:] == [sr.ear.BRAKES, "свист на тормозах 2897 Гц"]
    assert seen["sound"] == HUM * 30 and seen["rows"][0] == [-1.0, 1500, 60.0] and seen["path"].suffix == ".wav" and seen["path"].exists()
    assert live.deeds[0][3] == f"{sr.ear.BRAKES} {sr.SHOWN}"  # модель знает, что сказано: «а что такое колодки?»
    live = _Live(tmp_path, chat="")
    assert live.asked() == [sr.BEGIN, sr.ear.BRAKES]  # нести некому — и обещать нечего


def test_without_the_car_the_sound_is_sent_alone(tmp_path):
    live = _Live(tmp_path, here=False)
    assert live.asked("послушай, что шумит в машине") == [sr.BEGIN, sr.SOUND_ONLY, sr.LEARNS]
    assert live.parcels[0][0].endswith(" · 30 с")


def test_without_the_chat_it_stays_on_the_speaker(tmp_path):
    assert _Live(tmp_path, chat="").asked() == [sr.BEGIN, sr.NO_CHAT, sr.LEARNS] and list((tmp_path / sr.FOLDER).glob("*.wav"))


def test_silent_microphone_is_not_a_recording(tmp_path):
    live = _Live(tmp_path, sound=b"")
    assert live.asked() == [sr.BEGIN, sr.DEAF] and not live.parcels and live.deeds[0][-1] == "failed"


def test_button_means_enough(tmp_path):
    live = _Live(tmp_path)
    live.press = True
    assert live.asked() == [sr.BEGIN] and not live.parcels and not live.deeds


def test_full_flash_does_not_stop_it(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=sr.SPARE - 1))
    live = _Live(tmp_path)
    assert live.asked() == [sr.BEGIN, sr.SENT, sr.LEARNS] and live.parcels and not list((tmp_path / sr.FOLDER).glob("*"))
    assert any("не сохранена" in line for line in live.done)


def test_recording_that_was_not_squeezed_is_sent_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(Opus, "message", lambda self, sound: b"")
    live = _Live(tmp_path)
    live.asked()
    (name, body), = live.parcels[0][1]
    assert name.endswith(".wav") and body == sr.wav(HUM * 30)


def test_only_the_last_two_are_kept(tmp_path):
    for name in ("2027-01-01_10-00-00", "2027-01-01_11-00-00", "2027-01-01_12-00-00"):
        sr.store(tmp_path, name, HUM, [])
    assert sorted(path.name for path in (tmp_path / sr.FOLDER).iterdir()) == [
        "2027-01-01_11-00-00.json", "2027-01-01_11-00-00.wav", "2027-01-01_12-00-00.json", "2027-01-01_12-00-00.wav"]


def test_on_a_tight_flash_the_old_recording_gives_way(tmp_path, monkeypatch):
    """2.01: с играми впрок на флешке останется четыре с половиной мегабайта. Второй звук за поездку важнее первого."""
    folder, sound = tmp_path / sr.FOLDER, HUM * 30
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(
        free=sr.SPARE + int(1.5 * len(sound)) - sum(one.stat().st_size for one in folder.iterdir())))
    sr.store(tmp_path, "2027-01-02_10-00-00", sound, [])
    sr.store(tmp_path, "2027-01-02_11-00-00", sound, [])
    assert sorted(path.name for path in folder.iterdir()) == ["2027-01-02_11-00-00.json", "2027-01-02_11-00-00.wav"]
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=sr.SPARE - len(sound)))
    with pytest.raises(OSError):  # и без прежней места не хватит: пусть хоть она останется
        sr.store(tmp_path, "2027-01-02_12-00-00", sound, [])
    assert (folder / "2027-01-02_11-00-00.wav").exists()


def test_readings_go_by_the_clock_of_the_recording():
    assert sr.beside([(99.0, 1, 2), (101.5, 3, None), (140.0, 5, 6)], 101.0, 30.0) == [[0.5, 3, None]]


def test_caption_keeps_silent_about_what_is_not_known():
    at = time.mktime((2027, 1, 2, 14, 5, 0, 0, 0, -1))
    assert sr.caption(at, 29.6, [[0.0, 850, None], [1.0, 850, None]]) == "Что шумит, 02.01 14:05 · 30 с · 850 об/мин"
