"""Судья, ей ли сказано (``station_to_me``): что ему говорят, что попадает в журнал и что он ничему не мешает."""

import sys
import threading
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_setup as ss  # noqa: E402
import station_to_me as stm  # noqa: E402


@pytest.fixture
def judge(monkeypatch):
    """``asked`` — что ему рассказали, ``sure`` — что он ответит: число или ошибка."""
    monkeypatch.setenv(stm.KEY, " secret-key ")
    made = types.SimpleNamespace(asked=[], sure=0.93, lines=[], now=100.0)

    def ask(key: str, state: dict) -> float:
        made.asked.append((key, state))
        made.now += 0.6
        if isinstance(made.sure, Exception):
            raise made.sure
        return made.sure

    made.to_me = stm.ToMe(made.lines.append, ask=ask, clock=lambda: made.now)
    others = set(threading.enumerate())  # потоки соседних тестов: их не ждём, иначе по пять секунд на каждый
    made.wait = lambda: [thread.join(5) for thread in set(threading.enumerate()) - others]
    return made


def test_he_is_told_what_was_said_before_and_why_it_listened(judge):
    judge.to_me.said("Какой подкаст включить?")
    judge.to_me.wonder("второй", awaited=True)
    judge.wait()
    ((key, state),) = judge.asked
    assert key == "secret-key" and state["heard phrase (Russian)"] == "второй"
    assert state["what the speaker said just before (Russian)"] == "Какой подкаст включить?"
    assert "asked a question" in state["why the speaker is listening"]
    assert judge.lines == ["⚖ «второй» — мне, 0.93 за 0.6 с; слушала без имени"]


@pytest.mark.parametrize("before, awaited, why", [
    ("Включаю радио.", True, "has just answered"), ("Включаю радио.", False, "half-heard"), ("", False, "half-heard")])
def test_the_reason_is_the_true_one(judge, before, awaited, why):
    if before:
        judge.to_me.said(before)
    judge.to_me.wonder("передай соль", awaited)
    judge.wait()
    assert why in judge.asked[0][1]["why the speaker is listening"]


def test_old_words_are_not_told(judge):
    judge.to_me.said("Включаю радио.")
    judge.now += stm.LATELY_S + 1
    judge.sure = 0.07
    judge.to_me.wonder("передай соль", awaited=False)
    judge.wait()
    assert not any("before" in name for name in judge.asked[0][1])
    assert judge.lines == ["⚖ «передай соль» — не мне, 0.07 за 0.6 с; имя послышалось"]
    assert "соль" not in ss.mask_speech(judge.lines[0])  # журнал уходит с жалобой в открытый GitHub


def test_without_a_key_nobody_is_asked(judge, monkeypatch):
    monkeypatch.delenv(stm.KEY)
    judge.to_me.wonder("передай соль", awaited=True)
    judge.wait()
    assert judge.asked == judge.lines == []


def test_a_silent_judge_is_not_a_trouble(judge):
    judge.sure = TimeoutError("https://api.typesafe.ai")
    judge.to_me.wonder("передай соль", awaited=True)
    judge.wait()
    assert judge.lines == ["⚖ судья не ответил: TimeoutError"]


def test_the_question_is_a_choice_and_the_answer_is_a_share(monkeypatch):
    asked = []

    def post(url: str, **how):
        asked.append((url, how))
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"answers": {"whom": {
            "choice": "people", "confidence": 0.6, "probabilities": {"speaker": 0.2, "people": 0.8}}}})

    monkeypatch.setattr(stm.station_net, "steady", lambda kind, timeout: types.SimpleNamespace(post=post))
    assert stm._judged("secret-key", {"heard phrase (Russian)": "второй"}) == 0.2
    ((url, how),) = asked
    assert url.startswith("https://") and how["headers"] == {"Authorization": "Bearer secret-key"}
    question = how["json"]["questions"]["whom"]
    assert question["type"] == "choice" and set(question["criteria"]) == {"speaker", "people"}
