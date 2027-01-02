"""Офлайн-фразы: синтез заранее, пересинтез при смене голоса, сбой синтеза не роняет и не стирает старое."""
import array
import asyncio
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_offline as so  # noqa: E402


def _speech(voice: str, text: str) -> bytes:
    """Вместо речи — свой тон у каждого голоса и текста, пятая доля секунды."""
    turn = 2 * math.pi * (200 + sum(map(ord, voice + text)) % 400) / so.RATE
    return array.array("h", (round(8000 * math.sin(turn * at)) for at in range(4800))).tobytes()


def _sounds_like(heard: bytes, voice: str, text: str) -> bool:
    """Тот же звук, с потерями сжатия: ошибка не больше десятой доли сигнала."""
    got, want = array.array("h", heard), array.array("h", _speech(voice, text))
    return abs(len(got) - len(want)) < 4 and sum(abs(a - b) for a, b in zip(got, want)) < 0.1 * sum(map(abs, want))


def _synth(log: list, fail_after: int = 99):
    async def synth(text: str, voice: str) -> bytes:
        if len(log) >= fail_after:
            raise OSError("нет сети")
        log.append((text, voice))
        return _speech(voice, text)
    return synth


def test_refresh_synthesizes_missing_once(tmp_path):
    calls: list = []
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Раз.", "b": "Два."})

    assert asyncio.run(cache.refresh(_synth(calls), "V1")) == 2
    assert _sounds_like(cache.pcm("a"), "V1", "Раз.") and not _sounds_like(cache.pcm("b"), "V1", "Раз.")
    assert asyncio.run(cache.refresh(_synth(calls), "V1")) == 0
    assert len(calls) == 2


def test_voice_change_resynthesizes_and_keeps_old_until_done(tmp_path):
    calls: list = []
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Раз.", "b": "Два."})
    asyncio.run(cache.refresh(_synth(calls), "V1"))

    assert cache.missing("V2") == ["a", "b"]
    asyncio.run(cache.refresh(_synth(calls, fail_after=3), "V2"))  # «a» новым голосом, на «b» сеть пропала
    assert _sounds_like(cache.pcm("a"), "V2", "Раз.")
    assert _sounds_like(cache.pcm("b"), "V1", "Два.")  # старым голосом лучше, чем тишина
    assert cache.missing("V2") == ["b"] and cache.cut
    asyncio.run(cache.refresh(_synth(calls), "V2"))
    assert cache.missing("V2") == [] and not cache.cut


def test_text_change_resynthesizes(tmp_path):
    calls: list = []
    asyncio.run(so.OfflinePhrases(tmp_path, print, {"a": "Раз."}).refresh(_synth(calls), "V"))
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Один."})

    assert cache.missing("V") == ["a"]


def _older(folder: Path, phrases: dict) -> None:
    """Каталог, каким его оставила версия до 26.12: те же фразы, несжатые."""
    asyncio.run(so.OfflinePhrases(folder, print, phrases).refresh(_synth([]), "V"))
    for path in folder.glob("*.ima"):
        path.with_suffix(".raw").write_bytes(_speech("V", phrases[path.stem]))
        path.unlink()


def test_phrases_take_a_quarter_of_the_room(tmp_path):
    """26.12 на колонке из 87 МБ свободны восемь, а фразы занимали шесть с половиной."""
    phrases, log = {"a": "Раз.", "b": "Два."}, []
    _older(tmp_path, phrases)
    before = sum(path.stat().st_size for path in tmp_path.glob("*.raw"))
    cache = so.OfflinePhrases(tmp_path, log.append, phrases)
    assert _sounds_like(cache.pcm("a"), "V", "Раз.") and cache.missing("V") == []  # звучат и до сжатия

    calls: list = []
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 0 and calls == []  # синтез не нужен
    assert not list(tmp_path.glob("*.raw")) and len(log) == 1
    assert sum(path.stat().st_size for path in tmp_path.glob("*.ima")) * 4 == before
    assert _sounds_like(cache.pcm("a"), "V", "Раз.") and _sounds_like(cache.pcm("b"), "V", "Два.")


def test_phrases_that_are_gone_free_the_room(tmp_path):
    _older(tmp_path, {"a": "Раз.", "b": "Два."})
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Раз."})
    cache.prune()
    assert [path.name for path in tmp_path.glob("*.raw")] == ["a.raw"] and cache.pcm("b") is None


class _Opus:
    """Программа понарошку: «сжимает» в короткую метку, а открывает — прежним звуком."""

    def __init__(self, works=True):
        self.works, self.kept = works, {}

    def pack(self, sound, bits=0):
        if not self.works:
            return b""
        name = b"OggS%d" % len(self.kept)
        self.kept[name] = sound
        return name

    def open(self, message):
        return self.kept[message]


def test_hundreds_of_phrases_take_even_less_room(tmp_path):
    """Ответы о машине — две сотни фраз, а свободно на колонке семь мегабайт: лежат они в Opus."""
    opus, calls = _Opus(), []
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Раз."}, opus=opus)
    assert cache.learn({"car-1": "Бак полный."}) and not cache.learn({"car-1": "Бак полный."})
    assert not cache.ready("Бак полный.")
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 2
    assert sorted(path.name for path in tmp_path.glob("*.[io]*")) == ["a.ogg", "car-1.ogg"]
    assert cache.ready("Бак полный.") and cache.key_for("Бак полный.") == "car-1" and not cache.ready("Бак пустой.")
    assert len(cache.pcm("car-1")) == len(_speech("V", "Бак полный.")) // 3 * 2  # 16 кГц вместо 24
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 0 and len(calls) == 2


def test_index_is_not_rewritten_for_every_phrase(tmp_path, monkeypatch):
    """Семьсот фраз — семьсот раз по сотне килобайт: зря тереть флешку. Сеть пропала посреди пачки — озвученное записано."""
    saves, keep = [], so.keep
    monkeypatch.setattr(so, "keep", lambda path, data: (path.name == "index.json" and saves.append(path)) or keep(path, data))
    cache = so.OfflinePhrases(tmp_path, print, {f"a{number}": f"Номер {number}." for number in range(60)})
    assert asyncio.run(cache.refresh(_synth([], fail_after=58), "V")) == 58 and cache.cut
    assert len(saves) == 58 // so.BATCH + 1
    assert so.OfflinePhrases(tmp_path, print, dict(cache.phrases)).missing("V") == ["a58", "a59"]


def test_phrase_that_goes_while_the_others_are_voiced_is_forgotten(tmp_path):
    """Анекдот рассказан, пока впрок озвучивают другие: места он больше не занимает."""
    calls: list = []
    cache = so.OfflinePhrases(tmp_path, print, {}, opus=_Opus())
    cache.learn({"joke-1": "Первый.", "joke-2": "Второй.", "joke-3": "Третий."}, "joke-")
    told = _synth(calls)

    async def synth(text: str, voice: str) -> bytes:
        if text == "Третий.":
            cache.learn({"joke-2": "Второй.", "joke-3": "Третий."}, "joke-")
        return await told(text, voice)

    assert asyncio.run(cache.refresh(synth, "V")) == 3
    assert sorted(path.name for path in tmp_path.glob("*.ogg")) == ["joke-2.ogg", "joke-3.ogg"] and cache.missing("V") == []


def test_phrase_is_put_together_of_voiced_sentences(tmp_path):
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Мимо!", "b": "Это белый медведь?", "c": "Вопросов — шесть."})
    asyncio.run(cache.refresh(_synth([], fail_after=2), "V1"))  # сеть оборвалась на третьей
    assert cache.pieces("Мимо!  Это белый медведь?") == ["Мимо!", "Это белый медведь?"]
    assert cache.pieces("Мимо! Вопросов — шесть.") == [] == cache.pieces("Мимо! Это кот?")
    assert cache.pieces("Мимо!") == [] and cache.ready("Мимо!"), "одно предложение — готово и так"


def test_told_joke_leaves_and_the_next_one_takes_its_place(tmp_path):
    calls: list = []
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Раз."}, opus=_Opus())
    cache.learn({"joke-1": "— Кто там?\n— Первый.", "joke-2": "Второй."}, "joke-")
    cache.learn({"car-1": "Бак полный."})
    asyncio.run(cache.refresh(_synth(calls), "V"))
    assert cache.ready("— Кто там?\n— Первый.") and cache.ready("Второй.")  # разговор в анекдоте — с новой строки
    assert cache.learn({"joke-2": "Второй.", "joke-3": "Третий."}, "joke-") and not cache.ready("— Кто там?\n— Первый.")
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 1 and len(calls) == 5
    assert sorted(path.name for path in tmp_path.glob("*.ogg")) == ["a.ogg", "car-1.ogg", "joke-2.ogg", "joke-3.ogg"]
    again = so.OfflinePhrases(tmp_path, print, {"a": "Раз."}, opus=_Opus())  # перезапуск: о прежних знает только каталог
    again.learn({"joke-3": "Третий."}, "joke-")
    assert sorted(path.name for path in tmp_path.glob("*.ogg")) == ["a.ogg", "car-1.ogg", "joke-3.ogg"]


@pytest.mark.parametrize("older", ["raw", "ima"])
def test_phrases_of_older_versions_are_packed_without_a_synthesis(tmp_path, older):
    """30.12: 137 фраз в IMA — четыре мегабайта, а свободно на колонке пять."""
    phrases, log, calls = {"a": "Раз.", "b": "Два."}, [], []
    if older == "raw":
        _older(tmp_path, phrases)
    else:
        asyncio.run(so.OfflinePhrases(tmp_path, print, phrases).refresh(_synth([]), "V"))
    cache = so.OfflinePhrases(tmp_path, log.append, phrases, opus=_Opus())
    assert len(cache.pcm("a")) == len(_speech("V", "Раз."))  # звучит и до того
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 0 and not calls and len(log) == 1
    assert sorted(path.name for path in tmp_path.glob("*.[iro]*")) == ["a.ogg", "b.ogg"]
    assert len(cache.pcm("a")) == len(_speech("V", "Раз.")) // 3 * 2 and cache.missing("V") == []
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 0 and len(log) == 1


class _Weighed(_Opus):
    """Сжатое весит столько, сколько велено: ``bits`` бит в секунду."""

    def pack(self, sound, bits=0):
        name = b"OggS%05d" % len(self.kept)
        self.kept[name] = so.audioop.ratecv(sound, 2, 1, so.PACK_RATE, so.RATE, None)[0]
        return name + bytes(len(sound) // 2 * (bits or 32000) // 8 // so.PACK_RATE)

    def open(self, message):
        return self.kept.get(message[:9], b"")


def _roomy_before(folder: Path, phrases: dict, opus) -> None:
    """Фразы, какими их оставила версия до v0.32.0: в Opus, но вдвое просторнее."""
    cache = so.OfflinePhrases(folder, print, {}, opus=opus)
    cache.learn(phrases)
    loose = lambda pcm: opus.pack(so.audioop.ratecv(pcm, 2, 1, so.RATE, so.PACK_RATE, None)[0])  # noqa: E731
    cache._squeezed = loose
    asyncio.run(cache.refresh(_synth([]), "V"))
    index = {vid: {key: value for key, value in row.items() if key != "bits"} for vid, row in cache._index().items()}
    (folder / "index.json").write_text(json.dumps(index), encoding="utf-8")


def _weight(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.glob("*.ogg"))


def test_what_lies_loose_is_packed_tighter(tmp_path):
    """2.01: игры, загадки и анекдоты впрок — пять мегабайт из десяти свободных, а сжаты вдвое слабее, чем можно."""
    phrases, opus = {f"zoo-{number}": f"Это зверь номер {number}?" for number in range(3 * so.BATCH)}, _Weighed()
    _roomy_before(tmp_path, phrases, opus)
    before, calls, asides = _weight(tmp_path), [], []

    async def aside() -> None:
        asides.append(len([row for row in cache._index().values() if row.get("bits")]))

    cache = so.OfflinePhrases(tmp_path, print, {}, opus=opus)
    cache.learn(phrases | {"zoo-new": "А это кто?"})
    assert asyncio.run(cache.refresh(_synth(calls), "V", aside)) == 1 and [text for text, _voice in calls] == ["А это кто?"]
    assert 0.45 < _weight(tmp_path) / before < 0.6 and asides == [2 * so.BATCH + 1, 3 * so.BATCH + 1]  # пачками, пропуская вперёд
    assert _sounds_like(cache.pcm("zoo-7"), "V", phrases["zoo-7"]) and cache.missing("V") == []
    packed = len(opus.kept)
    assert asyncio.run(cache.refresh(_synth(calls), "V", aside)) == 0 and len(opus.kept) == packed and len(asides) == 2


def test_phrase_packed_just_before_the_power_went_is_not_spoilt_twice(tmp_path):
    opus = _Weighed()
    _roomy_before(tmp_path, {"zoo-1": "Это слон?"}, opus)
    cache = so.OfflinePhrases(tmp_path, print, {"zoo-1": "Это слон?"}, opus=opus)
    (tmp_path / "zoo-1.ogg").write_bytes(tight := cache._squeezed(_speech("V", "Это слон?")))  # а в указателе — по-прежнему
    asyncio.run(cache.refresh(_synth([]), "V"))
    assert (tmp_path / "zoo-1.ogg").read_bytes() == tight and cache._index()["zoo-1"]["bits"] == so.TIGHT


def test_file_that_cannot_be_read_is_left_alone(tmp_path):
    """Битое место на флешке — не повод пережимать его вечно."""
    opus = _Weighed()
    _roomy_before(tmp_path, {"zoo-1": "Это слон?", "zoo-2": "Это кит?"}, opus)
    (tmp_path / "zoo-1.ogg").unlink()
    (tmp_path / "zoo-1.ogg").mkdir()
    cache = so.OfflinePhrases(tmp_path, print, {"zoo-1": "Это слон?", "zoo-2": "Это кит?"}, opus=opus)
    asyncio.run(asyncio.wait_for(cache.refresh(_synth([]), "V"), 20))
    assert all(row["bits"] == so.TIGHT for row in cache._index().values()) and _sounds_like(cache.pcm("zoo-2"), "V", "Это кит?")


def test_tight_flash_first_packs_what_lies_loose(tmp_path, monkeypatch):
    """Места на новые фразы нет, а прежние лежат вдвое просторнее нужного."""
    opus, log = _Weighed(), []
    _roomy_before(tmp_path, {f"zoo-{number}": f"Это зверь номер {number}?" for number in range(40)}, opus)
    whole = _weight(tmp_path)
    monkeypatch.setattr(so.shutil, "disk_usage", lambda _path: type("Room", (), {"free": so.ROOM + whole // 4 * 3 - _weight(tmp_path)}))
    cache = so.OfflinePhrases(tmp_path, log.append, {}, opus=opus)
    cache.learn({f"zoo-{number}": f"Это зверь номер {number}?" for number in range(40)} | {"zoo-new": "А это кто?"})
    assert asyncio.run(cache.refresh(_synth([]), "V")) == 1 and cache.voiced("zoo-new") and not cache.tight


def test_program_that_does_not_work_leaves_them_as_they_are(tmp_path):
    asyncio.run(so.OfflinePhrases(tmp_path, print, {"a": "Раз."}).refresh(_synth([]), "V"))
    log: list = []
    cache = so.OfflinePhrases(tmp_path, log.append, {"a": "Раз."}, opus=_Opus(works=False))
    asyncio.run(cache.refresh(_synth([]), "V"))
    assert (tmp_path / "a.ima").exists() and _sounds_like(cache.pcm("a"), "V", "Раз.") and not log


def test_without_the_program_they_lie_as_the_others(tmp_path):
    cache = so.OfflinePhrases(tmp_path, print, {}, opus=_Opus(works=False))
    cache.learn({"car-1": "Бак полный."})
    asyncio.run(cache.refresh(_synth([]), "V"))
    assert (tmp_path / "car-1.ima").exists() and _sounds_like(cache.pcm("car-1"), "V", "Бак полный.")


def test_full_flash_is_left_for_what_matters(tmp_path, monkeypatch):
    monkeypatch.setattr(so.shutil, "disk_usage", lambda _path: type("Room", (), {"free": so.ROOM - 1}))
    log, calls = [], []
    cache = so.OfflinePhrases(tmp_path, log.append, {"a": "Раз."})
    cache.learn({"car-1": "Бак полный.", "car-2": "В баке половина."})
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 1 and calls == [("Раз.", "V")]
    assert any("тесно" in line for line in log) and cache.tight


def test_no_room_to_shrink_is_not_silence(tmp_path):
    _older(tmp_path, {"a": "Раз."})
    (tmp_path / "a.ima.new").mkdir()  # записать негде
    cache = so.OfflinePhrases(tmp_path, print, {"a": "Раз."})
    asyncio.run(cache.refresh(_synth([]), "V"))
    assert _sounds_like(cache.pcm("a"), "V", "Раз.")


def test_of_two_same_phrases_the_voiced_one_sounds(tmp_path):
    """2.01, долгая проба без интернета: «Раз, два, три!» из игры лежало озвученным, но то же есть среди прочих фраз, его
    ещё не озвучили — и игра начиналась молча."""
    cache = so.OfflinePhrases(tmp_path, print, {"game_count": "Раз, два, три!"})
    cache.learn({"zoo-1": "Раз, два, три!", "zoo-2": "Я уже выбрал."})
    for vid in ("zoo-1", "zoo-2"):
        (tmp_path / f"{vid}.ogg").write_bytes(b"OggS")
    assert cache.key_for("Раз, два, три!") == "zoo-1" and cache.pieces("Раз, два, три! Я уже выбрал.") == ["Раз, два, три!", "Я уже выбрал."]
    (tmp_path / "zoo-1.ogg").unlink()
    assert cache.key_for("Раз, два, три!") == "game_count" and not cache.ready("Раз, два, три!")


def test_key_for_and_missing_file(tmp_path):
    cache = so.OfflinePhrases(tmp_path, print)

    assert cache.key_for("  Слушаю. ") == "heard"
    assert cache.key_for("что-то другое") == ""
    assert cache.pcm("heard") is None


def test_tones_are_audio():
    for kind in ("error", "ok", "tick", "connect", "disconnect"):
        pcm = so.tone(kind)
        assert len(pcm) > 1000 and len(pcm) % 2 == 0


def test_phrases_cover_host_keys():
    for key in ("started", "heard", "no_net", "stt_fail", "stt_limited", "llm_fail", "tts_fail", "mic_off",
                "mic_on", "restarting", "bt_on", "bt_off"):
        assert so.PHRASES[key]


def test_variants_rotate_without_immediate_repeat(tmp_path):
    """Шифу 09.11: «делай вариации, чтоб было несколько, а не однотипно каждый раз»."""
    calls: list = []
    cache = so.OfflinePhrases(tmp_path, print, {"hi": ["Привет.", "Здравствуй.", "Хай."]})
    assert asyncio.run(cache.refresh(_synth(calls), "V")) == 3
    picked = [cache.pick("hi") for _ in range(30)]
    assert all(a[0] != b[0] for a, b in zip(picked, picked[1:]))  # подряд — не тот же
    assert {vid for vid, _ in picked} == {"hi", "hi.1", "hi.2"}
    assert _sounds_like(cache.pcm("hi.2"), "V", "Хай.") and cache.pcm("hi") is not None


def test_first_variant_reuses_old_single_file(tmp_path):
    """Нулевой вариант — прежнее имя файла: уже синтезированные фразы не пересинтезируются."""
    calls: list = []
    asyncio.run(so.OfflinePhrases(tmp_path, print, {"hi": "Привет."}).refresh(_synth(calls), "V"))
    cache = so.OfflinePhrases(tmp_path, print, {"hi": ["Привет.", "Здравствуй."]})
    assert cache.missing("V") == ["hi.1"]


def test_every_phrase_has_variants():
    assert all(len(v) >= 2 for v in so.PHRASES.values())


def test_last_variant_survives_restart(tmp_path):
    """09.11: «Я снова тут…» прозвучало два старта подряд — прошлый вариант помнился только в процессе."""
    calls: list = []
    cache = so.OfflinePhrases(tmp_path, print, {"hi": ["Привет.", "Здравствуй."]})
    asyncio.run(cache.refresh(_synth(calls), "V"))
    first = cache.pick("hi")[0]
    again = so.OfflinePhrases(tmp_path, print, {"hi": ["Привет.", "Здравствуй."]}).pick("hi")[0]  # «перезапуск»
    assert first != again
