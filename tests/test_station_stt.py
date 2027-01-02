"""Цепочка STT колонки: MiniMax → Яндекс (#4550), хедж молчащего провайдера, отказ — не тишина."""
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_stt as st  # noqa: E402

PCM = b"\x00\x00" * 1600


class _Fake:
    def __init__(self, name: str, answers: list, delay: float = 0.0) -> None:
        self.name, self.answers, self.delay, self.calls = name, list(answers), delay, 0

    def recognize(self, _pcm: bytes) -> str:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_first_provider_answers():
    a, b = _Fake("minimax", ["Игорёк, ты здесь?"]), _Fake("yandex", ["не нужен"])
    heard = st.SttChain([a, b], hedge_s=5).hear(PCM)

    assert (heard.text, heard.provider, heard.ok) == ("Игорёк, ты здесь?", "minimax", True)
    assert b.calls == 0


@pytest.mark.parametrize("heard, text", [
    ("（笑声）", ""), ("你这个是第五集。", ""), ("включи 音乐 радио", "включи радио"), ("Игорёк, ты здесь?", "Игорёк, ты здесь?"),
    ("Voice of Korea", "Voice of Korea"), ("38", "38"), ("…", "…"), ("", "")])
def test_hieroglyphs_are_not_words(monkeypatch, heard, text):
    """28.12: на смех из телевизора MiniMax ответил «（笑声）», и в открытом окне это сошло бы за просьбу."""
    provider = types.ModuleType("rob_box_llm.stt_providers.minimax_provider")
    provider.ensure_wav_container = lambda pcm, sample_rate: pcm
    provider.MiniMaxSTTRateLimitError = provider.MiniMaxSTTAuthError = type("No", (Exception,), {})
    package = types.ModuleType("rob_box_llm.stt_providers")
    package.minimax_provider = provider
    for name, module in (("rob_box_llm", types.ModuleType("rob_box_llm")), (package.__name__, package),
                         (provider.__name__, provider)):
        monkeypatch.setitem(sys.modules, name, module)
    sent: list = []
    cloud = types.SimpleNamespace(transcribe=lambda sound: sent.append(sound) or types.SimpleNamespace(text=heard))
    for pack in (None, lambda pcm: b"OggS", lambda pcm: b""):  # сжимать нечем, сжалась, не вышло
        assert st.MiniMaxSTT(cloud, pack).recognize(PCM) == text
    assert sent == [PCM, b"OggS", PCM]


def test_429_goes_to_fallback_without_pause():
    """08.11: 429 у MiniMax — хост молчал 20 с. Теперь сразу Яндекс."""
    a = _Fake("minimax", [st.SttError("limited", "HTTP 429")])
    b = _Fake("yandex", ["игорёк который час"])
    heard = st.SttChain([a, b], hedge_s=5).hear(PCM)

    assert (heard.text, heard.provider) == ("игорёк который час", "yandex")
    assert any("minimax: limited" in n for n in heard.notes)


def test_single_provider_retries_429_once():
    a = _Fake("minimax", [st.SttError("limited"), "текст"])
    heard = st.SttChain([a], hedge_s=0, limited_retry_s=0).hear(PCM)

    assert heard.text == "текст" and a.calls == 2


def test_slow_provider_is_hedged():
    """08.11: MiniMax отвечал 10–19 с. Молчит дольше хеджа — Яндекс параллельно, берётся первый ответ."""
    a = _Fake("minimax", ["поздно"], delay=1.0)
    b = _Fake("yandex", ["быстро"])
    t0 = time.time()
    heard = st.SttChain([a, b], hedge_s=0.1).hear(PCM)

    assert (heard.text, heard.provider) == ("быстро", "yandex")
    assert time.time() - t0 < 0.8
    assert any("хедж" in n for n in heard.notes)


def test_all_failed_is_error_not_silence():
    a = _Fake("minimax", [st.SttError("offline", "timeout")])
    b = _Fake("yandex", [st.SttError("offline", "dns")])
    heard = st.SttChain([a, b], hedge_s=5).hear(PCM)

    assert heard.ok is False and heard.error == "offline" and heard.text == ""


def test_all_limited_marked_limited():
    a = _Fake("minimax", [st.SttError("limited")])
    b = _Fake("yandex", [st.SttError("limited")])

    assert st.SttChain([a, b], hedge_s=5).hear(PCM).error == "limited"


def test_empty_text_is_ok_silence():
    """Пустой текст от провайдера — тишина/шум, а не отказ: запасного не зовём."""
    a, b = _Fake("minimax", [""]), _Fake("yandex", ["x"])
    heard = st.SttChain([a, b], hedge_s=5).hear(PCM)

    assert heard.ok and heard.text == "" and b.calls == 0


def test_order_from_env_skips_missing(monkeypatch):
    monkeypatch.setenv("RBX_STT_ORDER", "yandex,minimax")
    y = _Fake("yandex", ["a"])
    chain = st.SttChain.from_env({"minimax": None, "yandex": y})

    assert chain.names() == ["yandex"]


def test_yandex_rest_request_and_result():
    seen = {}

    def transport(url, body, headers):
        seen.update(url=url, body=body, headers=headers)
        return 200, json.dumps({"result": "Игорёк, привет"}).encode()

    text = st.YandexSTT("KEY", "FOLDER", transport=transport).recognize(PCM)

    assert text == "Игорёк, привет"
    assert "format=lpcm" in seen["url"] and "sampleRateHertz=16000" in seen["url"] and "folderId=FOLDER" in seen["url"]
    assert seen["headers"]["Authorization"] == "Api-Key KEY"
    assert seen["body"] == PCM


def test_yandex_is_paid_for_every_answer_even_an_empty_one():
    paid: list = []
    for status, body in ((200, b'{"result": ""}'), (200, b'{"result": "yes"}'), (429, b"{}")):
        yandex = st.YandexSTT("K", transport=lambda *a, s=status, b=body: (s, b), spent=paid.append)
        try:
            yandex.recognize(PCM)
        except st.SttError:
            pass
    assert paid == [0.1, 0.1]


def test_yandex_strips_wav_header_and_maps_errors():
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(PCM)
    got = {}

    def ok(url, body, headers):
        got["body"] = body
        return 200, b'{"result": ""}'

    st.YandexSTT("K", transport=ok).recognize(buf.getvalue())
    assert got["body"] == PCM

    for status, kind in ((429, "limited"), (401, "auth"), (500, "error")):
        try:
            st.YandexSTT("K", transport=lambda *a, s=status: (s, b'{"error_code":"X"}')).recognize(PCM)
        except st.SttError as exc:
            assert exc.kind == kind
        else:
            raise AssertionError(f"нет отказа на {status}")


def test_yandex_absent_without_key():
    assert st.YandexSTT.maybe_from_env({}) is None
    assert st.YandexSTT.maybe_from_env({"YANDEX_API_KEY": "k"}, transport=print).api_key == "k"


def test_hedge_loser_does_not_block_return():
    release = threading.Event()

    class _Hang:
        name = "minimax"

        def recognize(self, _pcm):
            release.wait(2)
            return "поздно"

    heard = st.SttChain([_Hang(), _Fake("yandex", ["есть"])], hedge_s=0.05).hear(PCM)
    release.set()
    assert heard.text == "есть"


def test_called_phrase_asks_both_at_once():
    """Колонку звали: Яндекс отвечает втрое быстрее, и ждать молчания MiniMax незачем — какой бы длины ни была фраза."""
    slow, y = _Fake("minimax", ["поздно"], delay=0.8), _Fake("yandex", ["быстро"])
    t0 = time.time()
    heard = st.SttChain([slow, y], hedge_s=5).hear(LONG, rush=True)

    assert (heard.text, heard.provider) == ("быстро", "yandex")
    assert time.time() - t0 < 0.6
    assert (slow.calls, y.calls) == (1, 1)  # запрос платный: второй раз хедж его не зовёт
    assert st.SttChain([y], hedge_s=5).hear(LONG, rush=True).text == "быстро"  # запасного нет — как обычно


def test_called_phrases_do_not_spend_the_hourly_allowance():
    """Запас «сразу, но не чаще» — на короткие фразы без имени: обращений столько, сколько человек обратился."""
    y = _Fake("yandex", [""])
    chain = st.SttChain([_Fake("minimax", [""]), y], hedge_s=5, short_s=2.0, short_per_hour=1)
    for _ in range(3):
        chain.hear(SHORT, rush=True)
    chain.hear(SHORT)
    chain.hear(SHORT)

    assert y.calls == 4  # три обращения и одна короткая из запаса; на вторую короткую запаса уже нет


def test_hanging_losers_do_not_hold_the_next_phrase():
    """MiniMax завис на десятки секунд (08.11): потоки заняты им, а следующую фразу распознать надо сразу."""
    release = threading.Event()

    class _Hang:
        name = "minimax"

        def recognize(self, _pcm):
            release.wait(5)
            return "поздно"

    chain = st.SttChain([_Hang(), _Fake("yandex", ["есть"])], hedge_s=5)
    t0 = time.time()
    said = [chain.hear(LONG, rush=True).text for _ in range(5)]
    release.set()

    assert said == ["есть"] * 5 and time.time() - t0 < 2


# -- пустой ответ — не тишина, пока спрошен кто-то ещё (07.12: голое «Игорёк» доходило с четвёртой попытки) ---------

#: Голое имя колонки: 1,3 с звука — столько длились фразы, на которые MiniMax 07.12 отвечал пусто.
SHORT = b"\x00\x00" * int(1.3 * st.RATE)
LONG = b"\x00\x00" * int(3.0 * st.RATE)


def test_seconds_of_counts_pcm_and_wav():
    assert st.seconds_of(SHORT) == 1.3
    assert st.seconds_of(b"RIFF" + b"\x00" * 40 + SHORT) == 1.3
    assert st.seconds_of(b"") == 0


def test_short_phrase_asks_the_fallback_at_once():
    """Короткая фраза: запасной стартует сразу, а не через хедж, — и его слова берутся, хотя первый ответил пусто."""
    a, b = _Fake("minimax", [""], delay=0.8), _Fake("yandex", ["игорёк"])
    t0 = time.time()
    heard = st.SttChain([a, b], hedge_s=5, short_s=2.0).hear(SHORT)

    assert (heard.text, heard.provider, heard.ok) == ("игорёк", "yandex", True)
    assert time.time() - t0 < 0.6  # не ждали ни хеджа, ни ответа первого
    assert any("короткая фраза 1.3 с: yandex сразу" in note for note in heard.notes)


def test_empty_answer_waits_for_the_words_of_the_other():
    """Быстрый ответил пусто, а запрос второму уже ушёл — ждём второго: «тише» слышал только он."""
    a, b = _Fake("minimax", ["тише"], delay=0.3), _Fake("yandex", [""])
    heard = st.SttChain([a, b], hedge_s=5, short_s=2.0).hear(SHORT)

    assert (heard.text, heard.provider) == ("тише", "minimax")
    assert any("пусто у yandex, слова у minimax" in note for note in heard.notes)


def test_both_empty_is_silence():
    a, b = _Fake("minimax", [""], delay=0.3), _Fake("yandex", [""])
    heard = st.SttChain([a, b], hedge_s=5, short_s=2.0).hear(SHORT)

    assert heard.ok and heard.text == "" and heard.provider == "yandex"  # кто первым сказал «пусто»
    assert (a.calls, b.calls) == (1, 1)


def test_empty_answer_does_not_wait_for_a_hanging_provider():
    """08.11 MiniMax отвечал по 10–19 с: после пустого ответа ждём второго недолго, колонка не глохнет на шум."""
    a, b = _Fake("minimax", ["поздно"], delay=2.0), _Fake("yandex", [""])
    t0 = time.time()
    heard = st.SttChain([a, b], hedge_s=5, short_s=2.0, empty_wait_s=0.1).hear(SHORT)

    assert heard.ok and heard.text == "" and heard.provider == "yandex"
    assert time.time() - t0 < 1.5
    assert any("minimax молчит" in note and "тишина" in note for note in heard.notes)


def test_error_after_empty_answer_is_still_silence():
    """Один ответил пусто, второй отказал — это тишина, а не сбой облака: «не слышу» говорить не о чем."""
    a, b = _Fake("minimax", [st.SttError("offline", "dns")], delay=0.2), _Fake("yandex", [""])
    heard = st.SttChain([a, b], hedge_s=5, short_s=2.0).hear(SHORT)

    assert heard.ok and heard.text == "" and heard.error == ""


def test_long_phrase_with_empty_answer_does_not_call_the_fallback():
    """Длинная пустая фраза — шум: платного запасного ради неё не зовём, как и раньше."""
    a, b = _Fake("minimax", [""]), _Fake("yandex", ["x"])
    heard = st.SttChain([a, b], hedge_s=5, short_s=2.0).hear(LONG)

    assert heard.ok and heard.text == "" and b.calls == 0


def test_hedged_request_is_not_thrown_away_for_an_empty_answer():
    """07.12 четыре раза за час: хедж уже спросил Яндекс, пустой MiniMax пришёл раньше — и ответ Яндекса выбросили."""
    a, b = _Fake("minimax", [""], delay=0.5), _Fake("yandex", ["игорёк"], delay=0.8)
    heard = st.SttChain([a, b], hedge_s=0.1).hear(LONG)  # правило коротких фраз выключено: это обычный хедж

    assert (heard.text, heard.provider) == ("игорёк", "yandex")
    assert any("хедж" in note for note in heard.notes)


def test_short_phrases_have_an_hourly_allowance():
    """Запасной платный: сразу он запускается не чаще ``short_per_hour`` раз в час, дальше — как раньше."""
    clock = [1000.0]
    a, b = _Fake("minimax", [""]), _Fake("yandex", [""])
    chain = st.SttChain([a, b], hedge_s=5, short_s=2.0, short_per_hour=2)
    chain.clock = lambda: clock[0]

    first, second, third, fourth = (chain.hear(SHORT) for _ in range(4))
    assert b.calls == 2
    assert not any("запас" in note for note in first.notes + second.notes)
    assert any("запас 2 в час вышел" in note for note in third.notes)
    assert not any("запас" in note for note in fourth.notes)  # про исчерпанный запас — один раз, а не на каждую фразу

    clock[0] += 3600
    chain.hear(SHORT)
    assert b.calls == 3


def test_short_rule_is_off_without_a_fallback_or_when_disabled():
    only = _Fake("minimax", [""])
    assert st.SttChain([only], hedge_s=5, short_s=2.0).hear(SHORT).text == "" and only.calls == 1
    a, b = _Fake("minimax", [""]), _Fake("yandex", ["x"])
    assert st.SttChain([a, b], hedge_s=5, short_s=0).hear(SHORT).text == "" and b.calls == 0


def test_from_env_turns_the_short_rule_on(monkeypatch):
    for name in ("RBX_STT_SHORT_S", "RBX_STT_SHORT_PER_HOUR", "RBX_STT_EMPTY_WAIT_S", "RBX_STT_ORDER"):
        monkeypatch.delenv(name, raising=False)
    providers = {"minimax": _Fake("minimax", [""]), "yandex": _Fake("yandex", [""])}
    chain = st.SttChain.from_env(providers)
    assert (chain.short_s, chain.short_per_hour, chain.empty_wait_s) == (3.0, 30, 1.5)

    monkeypatch.setenv("RBX_STT_SHORT_S", "0")
    monkeypatch.setenv("RBX_STT_SHORT_PER_HOUR", "5")
    off = st.SttChain.from_env(providers)
    assert (off.short_s, off.short_per_hour) == (0.0, 5)


# -- тихая фраза усиливается перед облаком (07.12: на тихий звук MiniMax отвечает пусто) ---------------------------


def _voice(peak: int, seconds: float = 0.5) -> bytes:
    """PCM s16le: меандр с заданным пиком — «речь» нужной громкости."""
    import array

    half = [peak] * 40 + [-peak] * 40
    samples = array.array("h", (half * (int(seconds * st.RATE) // len(half) + 1))[:int(seconds * st.RATE)])
    return samples.tobytes()


def _peak(pcm: bytes) -> int:
    import array

    samples = array.array("h", pcm)
    return max(max(samples), -min(samples))


def test_loud_brings_a_quiet_phrase_to_full_scale():
    """Пик настоящих обращений с колонки — 850–1550 из 32767; облаку уходит звук с пиком у полной шкалы."""
    quiet = _voice(1200)
    amplified = st.loud(quiet)

    assert len(amplified) == len(quiet)
    assert 28500 <= _peak(amplified) <= st.GAIN_PEAK
    assert st.seconds_of(amplified) == st.seconds_of(quiet)  # короткая фраза остаётся короткой


def test_loud_has_a_ceiling_and_leaves_loud_and_silent_audio_alone():
    assert _peak(st.loud(_voice(100))) == 100 * st.GAIN_MAX  # шёпот шума: не больше чем в GAIN_MAX раз
    already = _voice(26000)
    assert st.loud(already) is already  # и так громко
    assert st.loud(PCM) is PCM  # тишина
    assert st.loud(b"") == b""
    quiet = _voice(1200)
    assert st.loud(quiet, top=1) is quiet and st.loud(quiet, top=0) is quiet  # выключено


def test_loud_keeps_the_wav_header_and_an_odd_tail():
    header = b"RIFF" + b"\x01" * 40
    amplified = st.loud(header + _voice(1200) + b"\x7f")

    assert amplified[:44] == header
    assert 28500 <= _peak(amplified[44:]) <= st.GAIN_PEAK


def test_chain_sends_the_amplified_phrase_to_every_provider():
    """Усиленный звук получают все, кого спросили; выключатель — ``gain_max``."""
    got = {}

    class _Ear:
        def __init__(self, name):
            self.name = name

        def recognize(self, pcm):
            got.setdefault(self.name, []).append(_peak(pcm))
            return "" if self.name == "minimax" else "игорёк"

    quiet = _voice(1200, seconds=1.3)
    chain = st.SttChain([_Ear("minimax"), _Ear("yandex")], hedge_s=5)
    assert chain.hear(quiet, rush=True).text == "игорёк"
    while "minimax" not in got:  # ответил Яндекс, а второй поток мог ещё и не начаться
        time.sleep(0.01)
    assert got["minimax"][0] >= 28500 and got["yandex"][0] >= 28500

    off = st.SttChain([_Ear("minimax")], hedge_s=5, gain_max=0)
    off.hear(quiet)
    assert got["minimax"][-1] == 1200


def test_from_env_reads_the_gain_ceiling(monkeypatch):
    providers = {"minimax": _Fake("minimax", [""]), "yandex": _Fake("yandex", [""])}
    monkeypatch.delenv("RBX_STT_GAIN_MAX", raising=False)
    assert st.SttChain.from_env(providers).gain_max == st.GAIN_MAX == 60.0
    monkeypatch.setenv("RBX_STT_GAIN_MAX", "0")
    assert st.SttChain.from_env(providers).gain_max == 0


# -- плохая связь (30.12, колонка в машине: шесть просьб подряд — «распознавание не отвечает») -----------------------


@pytest.fixture
def road(monkeypatch):
    """Облако берёт трубку за полсекунды."""
    pace = st.station_net.Pace()
    pace.note(0.5)
    monkeypatch.setattr(st.station_net, "PACE", pace)
    return pace


def _yandex(answer: str = "игорёк", status: int = 200, packed: bytes = b"OggS", delay: float = 0.0):
    """Яндекс с упаковщиком; помнит, что ему послали."""
    sent: list = []

    def transport(url, body, _headers):
        sent.append((url, body))
        time.sleep(delay)
        return status, json.dumps({"result": answer}).encode()

    return st.YandexSTT("KEY", transport=transport, pack=lambda pcm: packed), sent


def test_on_the_road_the_phrase_goes_packed_and_to_one(road):
    yandex, sent = _yandex()
    other = _Fake("minimax", ["не нужен"])
    heard = st.SttChain([other, yandex], hedge_s=5, short_s=2.0).hear(SHORT, rush=True)

    assert (heard.text, heard.provider) == ("игорёк", "yandex") and other.calls == 0
    (url, body), = sent
    assert "format=oggopus" in url and "sampleRateHertz" not in url and body == b"OggS"
    assert any("связь медленная" in note for note in heard.notes)


def test_on_the_road_the_other_is_asked_when_the_first_failed(road):
    yandex, _ = _yandex(status=500)
    heard = st.SttChain([_Fake("minimax", ["есть"]), yandex], hedge_s=5).hear(LONG, rush=True)
    assert (heard.text, heard.provider) == ("есть", "minimax")


def test_on_the_road_silence_is_longer(road):
    """Второй вопрос по медленной связи мешает первому — зовём его втрое позже, но зовём."""
    yandex, _ = _yandex(delay=0.2)
    assert st.SttChain([_Fake("minimax", ["рано"]), yandex], hedge_s=0.1).hear(LONG).provider == "yandex"
    yandex, _ = _yandex(delay=1.0)
    assert st.SttChain([_Fake("minimax", ["есть"]), yandex], hedge_s=0.1).hear(LONG).provider == "minimax"


def test_what_did_not_pack_goes_as_it_is(road):
    yandex, sent = _yandex(packed=b"")
    assert st.SttChain([yandex], gain_max=0).hear(PCM).text == "игорёк"
    assert sent[0][1] == PCM and "format=lpcm" in sent[0][0]


@pytest.mark.parametrize("answers, waits, asked", [
    ({}, 5, 0), ({"status": 500}, 5, 1), ({"delay": 1.0}, 0.1, 1)], ids=["ответил", "отказал", "молчит"])
def test_called_phrase_goes_packed_and_to_one_at_home_too(pace, answers, waits, asked):
    """2.01 связь казалась быстрой, и просьба шла шестнадцать секунд: несжатая и сразу двоим. Второй — если первый не смог."""
    yandex, sent = _yandex(**answers)
    other = _Fake("minimax", ["запасной"])
    heard = st.SttChain([other, yandex], hedge_s=waits, short_s=2.0).hear(SHORT, rush=True)
    assert heard.text == ("запасной" if asked else "игорёк") and other.calls == asked
    assert sent[0][1] == b"OggS" and not any("связь медленная" in note for note in heard.notes)


@pytest.mark.parametrize("lost", [False, True])
def test_phrase_that_did_not_get_through_means_a_narrow_net(pace, lost):
    """Трубку облако берёт быстро, а фраза не дошла: связь узкая. Интернета нет вовсе — это другое."""
    pace.lost = lost
    broken = _Fake("minimax", [st.SttError("offline", "timeout")])
    assert st.SttChain([broken], hedge_s=5).hear(LONG, rush=True).error == "offline" and pace.slow is not lost


def test_on_the_road_without_a_swift_one_both_are_asked_as_before(road):
    slow, y = _Fake("minimax", ["поздно"], delay=0.5), _Fake("yandex", ["быстро"])
    assert st.SttChain([slow, y], hedge_s=5).hear(LONG, rush=True).provider == "yandex" and slow.calls == 1


def test_silent_cloud_makes_the_guard_look_at_the_net(road):
    """Облако молчит дольше обычного: нет ли обрыва? Сторож оборвёт ждущих, и отказ придёт сразу."""
    broken = threading.Event()
    road.hurry = broken.set

    class _Waits:
        name, swift = "yandex", True

        def recognize(self, _pcm):
            assert broken.wait(5)
            raise st.SttError("offline", "оборвано")

    began = time.monotonic()
    heard = st.SttChain([_Waits(), _Fake("minimax", [st.SttError("offline")])], hedge_s=0.1).hear(LONG)
    assert heard.error == "offline" and time.monotonic() - began < 2
