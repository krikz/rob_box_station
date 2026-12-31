"""Записи для своей модели имени: промахи облака — в ``miss``, трудные чужие фразы — в ``neg``, у видов свои квоты.

09.11 на 10.1.1.13 сбор стоял с 08.11: общий кап 10 МБ съели «чужие» (264 против 14 «вейков»), а попытки, где
облако «Игорька» не разобрало, не сохранялись вовсе.
"""
import array
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_kws as sk  # noqa: E402

WAKE = ["игорёк", "игорек"]
PCM = array.array("h", [1300, -1300] * 24000).tobytes()  # 3 с голоса: медиана пика обращений 23.12 — 1288
NOISE = array.array("h", [340, -340] * 24000).tobytes()  # 3 с шума комнаты: медиана ложных «имён» — 344


def _files(folder: Path, kind: str) -> list:
    return sorted((folder / kind).glob("*.wav")) if (folder / kind).exists() else []


def _rows(folder: Path) -> list:
    return [json.loads(line) for line in (folder / "index.jsonl").read_text(encoding="utf-8").splitlines()]


def test_pos_saved_with_index(tmp_path):
    kws = sk.KwsCollector(tmp_path, print)
    assert kws.observe(PCM, "Игорёк, ты здесь?", WAKE, 0.97, "minimax", now=100) == "pos"

    assert len(_files(tmp_path, "pos")) == 1
    row = _rows(tmp_path)[0]
    assert row["kind"] == "pos" and row["text"] == "Игорёк, ты здесь?" and row["name"] == 0.97


def test_failed_tries_before_wake_become_miss_not_neg(tmp_path):
    """«Горек, который час» → «» → «Игорёк, который час»: две первые — попытки позвать, а не «чужое»."""
    kws = sk.KwsCollector(tmp_path, print)
    kws.observe(PCM, "Горек, который час", WAKE, 0.4, now=100)
    kws.observe(PCM, "", WAKE, 0.3, now=104)
    kws.observe(PCM, "Игорёк, который час", WAKE, 0.9, now=108)

    assert kws.promote_misses(now=108) == 2
    assert len(_files(tmp_path, "miss")) == 2
    assert _files(tmp_path, "neg") == []


def test_talk_before_a_call_is_not_a_try(tmp_path):
    """«Молоко купил?» — «Игорёк, который час»: имени в первой фразе не слышно, это разговор, а не попытка позвать."""
    kws = sk.KwsCollector(tmp_path, print)
    kws.observe(PCM, "Молоко купил", WAKE, 0.05, now=100)
    kws.observe(PCM, "Игорёк, который час", WAKE, 0.9, now=104)

    assert kws.promote_misses(now=104) == 0
    assert [path.parent.name for path in tmp_path.glob("*/*.wav")] == ["pos"]


def test_name_found_by_the_code_is_a_miss_of_the_cloud_but_not_a_try(tmp_path):
    """«Чек, выведи часы» — имя услышала своя модель, колонка ответила сразу: облако промахнулось, но звали раз."""
    kws = sk.KwsCollector(tmp_path, print)
    kws.observe(PCM, "Чек, выведи часы", WAKE, 0.95, now=100)

    assert kws.promote_misses(now=100) == 0
    assert [(row["kind"], row["text"], row["gap_s"]) for row in _rows(tmp_path)] == [("miss", "Чек, выведи часы", 0)]


@pytest.mark.parametrize("name, kept", [(0.0, ""), (0.1, ""), (sk.HARD, "neg"), (0.6, "neg"), (0.9, "miss")])
def test_only_hard_strangers_are_kept(tmp_path, name, kept):
    """Чужая фраза — только когда следом не звали, и только если модели почудилось имя: прочим разговорам дома на
    диске делать нечего. А имя, которое модель слышит уверенно, — может, и не почудилось: пусть решит человек."""
    kws = sk.KwsCollector(tmp_path, print)
    assert kws.observe(PCM, "передай соль", WAKE, name, now=100) == "pending"
    assert not list(tmp_path.glob("*/*.wav"))
    kws.observe(PCM, "и ещё хлеб", WAKE, 0.0, now=100 + sk.MISS_WINDOW_S + 1)  # первая состарилась

    assert [path.parent.name for path in tmp_path.glob("*/*.wav")] == ([kept] if kept else [])


def test_name_without_text_is_miss_immediately(tmp_path):
    kws = sk.KwsCollector(tmp_path, print)
    assert kws.observe(PCM, "", WAKE, 0.8, now=100) == "miss"
    assert kws.promote_misses(now=105) == 0  # второй раз не сохраняется


def test_noise_taken_for_the_name_does_not_fill_the_misses(tmp_path):
    """23.12: из 65 «промахов» без слов 62 — шум, в котором имя услышала только своя модель; они и заняли потолок."""
    kws = sk.KwsCollector(tmp_path, print)
    assert kws.observe(NOISE, "", WAKE, 0.97, now=100) == "pending"
    kws.settle(now=200)

    assert _files(tmp_path, "miss") == []


def test_quiet_try_before_a_real_call_is_still_a_miss(tmp_path):
    """Тихо и без слов, но следом позвали — это была попытка: она ждёт обращения наравне с прочими."""
    kws = sk.KwsCollector(tmp_path, print)
    kws.observe(NOISE, "", WAKE, 0.97, now=100)

    assert kws.promote_misses(now=105) == 1
    assert len(_files(tmp_path, "miss")) == 1


def test_empty_noise_is_forgotten(tmp_path):
    kws = sk.KwsCollector(tmp_path, print)
    kws.observe(PCM, "", WAKE, 0.1, now=100)
    kws.settle(now=200)

    assert not any(_files(tmp_path, k) for k in ("pos", "neg", "miss"))


def test_full_neg_does_not_block_pos(tmp_path, monkeypatch):
    """Свой потолок у каждого вида: забитый «чужими» каталог больше не останавливает сбор вейка."""
    monkeypatch.setenv("RBX_KWS_CAP_NEG_MB", "0")
    logs = []
    kws = sk.KwsCollector(tmp_path, logs.append)
    kws.observe(PCM, "чужая фраза", WAKE, 0.4, now=100)
    kws.settle(now=200)
    kws.settle(now=300)
    assert kws.observe(PCM, "Игорёк, привет", WAKE, now=300) == "pos"

    assert _files(tmp_path, "neg") == [] and len(_files(tmp_path, "pos")) == 1
    assert sum("neg больше не копится" in line for line in logs) == 1


@pytest.mark.parametrize("small, name", [(b"OggS" + bytes(996), "*.ogg"), (b"", "*.wav")], ids=["сжалась", "не сжалась"])
def test_phrase_is_kept_whole_when_it_is_packed(tmp_path, small, name):
    """30.12 на флешке было меньше 8 МБ, и из целой дороги просьб не сохранилось ни одной."""
    given = []
    kws = sk.KwsCollector(tmp_path, print, pack=lambda pcm: given.append(len(pcm)) or small)
    assert kws.min_free == 4 * 2 ** 20 and kws.observe(PCM, "Игорёк, какой расход", WAKE, 0.97) == "pos"
    kws.close()

    (path,) = (tmp_path / "pos").glob(name)
    assert given == [len(PCM)] and _rows(tmp_path)[0]["file"] == f"pos/{path.name}"
    assert path.stat().st_size == (len(small) or 44 + int(sk.RATE * sk.CLIP_S) * 2) == kws.used("pos")


def test_request_the_cloud_has_not_heard_is_kept(tmp_path):
    """Просьба в дороге без связи: текста нет, но именно на таких и учится своё ухо."""
    kws = sk.KwsCollector(tmp_path, print)
    kws.unheard(PCM, 0.91, "какой расход")
    row = _rows(tmp_path)[0]
    assert (row["kind"], row["text"], row["why"], row["own"]) == ("pos", "", "no_cloud", "какой расход")


def test_counts_existing_files(tmp_path, monkeypatch):
    (tmp_path / "pos").mkdir()
    (tmp_path / "pos" / "real__1.wav").write_bytes(b"x" * 2000)
    monkeypatch.setenv("RBX_KWS_CAP_POS_MB", "0.001")  # ~1 КБ — уже полно

    assert sk.KwsCollector(tmp_path, print).observe(PCM, "Игорёк, да", WAKE) == ""
