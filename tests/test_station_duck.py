"""DuckSidian со стороны колонки: связать пару кодом, спросить, забрать разрешённое и отдать один раз — куда можно.

Контракт v1 — GOODWORKRINKZ/DuckSidian, docs/igorek.md. Сервер здесь поддельный, данные вымышлены."""

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_duck as sd  # noqa: E402

URL, CODE, KEY = "https://duck.example", "ExampleOnlyNotARealCode1", "k" * 43
SUMMARY = "Потрачено: 12 345 рублей."


class _Server:
    """DuckSidian: ``answers`` — что ответить на ``next`` по очереди: (код, вещь) или сбой связи."""

    def __init__(self) -> None:
        self.calls, self.answers, self.acks = [], [], []
        self.pair = (201, {"token": KEY, "pair_id": "5a7bd38a19", "targets": ["voice", "chat"]})
        self.query = (202, {"status": "pending"})
        self.ack = [204]

    def __call__(self, url, method, body, token="", seconds=0) -> tuple:
        self.calls.append((method, body, token))
        assert url == URL and CODE not in json.dumps([body, token]) or method == "pair"
        if method == "pair":
            return self.pair
        assert token == KEY
        if method == "query":
            return self.query
        if method == "ack":
            self.acks.append((body["request_id"], body["status"]))
            answer = self.ack.pop(0) if self.ack else 204
            if answer == "сбой":
                raise sd.DuckError("ConnectError")
            return answer, None
        assert body == {"wait": sd.WAIT_S}
        answer = self.answers.pop(0) if self.answers else (401, None)
        if answer == "сбой":
            raise sd.DuckError("ReadTimeout")
        return answer


class _Home:
    """Колонка: что сказали вслух, что ушло в чаты, журнал и время."""

    def __init__(self, tmp_path, *pairs, server=None) -> None:
        self.server, self.log, self.said, self.cards, self.now = server or _Server(), [], [], [], 0.0
        self.outcome, self.naps = "spoken", []
        if pairs:
            (tmp_path / "duck.json").write_text(json.dumps({"pairs": [pair._asdict() for pair in pairs]}),
                                                encoding="utf-8")
        self.duck = sd.Duck(tmp_path, self.log.append, dial=lambda: self.server, clock=lambda: self.now,
                            pause=self.nap)
        self.duck._say, self.duck._card = self.say, self.card

    def nap(self, seconds: float) -> None:
        self.naps.append(seconds)
        self.now += seconds

    def say(self, words, until, asked) -> str:
        self.said.append((words, asked))
        return self.outcome

    def card(self, chat, words) -> bool:
        self.cards.append((chat, words))
        return self.outcome != "failed"

    def whole_log(self) -> str:
        return "\n".join(map(str, self.log))


def _pair(who="Папа", chat=11, targets=("voice", "chat")) -> sd.Pair:
    return sd.Pair(who, chat, URL, KEY, "5a7bd38a19", targets)


def _packet(target, number="m1", **news) -> dict:
    body = {"voice": {"speech": SUMMARY}, "chat": {"card": {"title": "Траты", "lines": [SUMMARY, "", "Трат: 7"]}}}
    return {"status": "ok", "request_id": number, "target": target, "ttl_s": 15, **body.get(target, {}), **news}


# ------------------------------------------------------------------ связать


def test_a_code_from_the_chat_becomes_a_key_and_nobody_else_sees_it(tmp_path):
    home = _Home(tmp_path)
    said = home.duck.private("Папа", 11, f"свяжи с DuckSidian {URL} {CODE}")
    assert "5a7bd38a19" in said and home.duck.pairs == (_pair(),)
    assert home.server.calls == [("pair", {"code": CODE, "targets": ["voice", "chat"]}, "")]
    assert CODE not in home.whole_log() and KEY not in home.whole_log()
    assert _Home(tmp_path).duck.pairs == (_pair(),)  # после перезапуска связь на месте


def test_the_address_is_remembered(tmp_path):
    home = _Home(tmp_path, _pair())
    home.duck.private("Мама", 12, f"Свяжи с DuckSidian {CODE}")
    assert home.server.calls[0][0] == "pair" and {pair.who for pair in home.duck.pairs} == {"Папа", "Мама"}


@pytest.mark.parametrize("words", [
    f"свяжи с DuckSidian {CODE}", "свяжи с DuckSidian", "свяжи с DuckSidian http://duck.example " + CODE,
    "свяжи с DuckSidian https://user@duck.example " + CODE])
def test_without_a_trusted_address_or_a_code_nothing_is_sent(tmp_path, words):
    home = _Home(tmp_path)
    assert home.duck.private("Папа", 11, words) and home.server.calls == [] and not home.duck.pairs


def test_the_command_of_ducksidian_is_enough_when_the_home_knows_the_address(tmp_path, monkeypatch):
    """29.12: DuckSidian показал команду без адреса, а колонка дважды ответила, как взять команду в DuckSidian."""
    words = f"свяжи с DuckSidian {CODE}"
    assert _Home(tmp_path).duck.private("Папа", 11, words) == sd._WHERE
    monkeypatch.setenv(sd.SETTING, f"{URL}/")
    home = _Home(tmp_path)
    assert "Связал" in home.duck.private("Папа", 11, words) and home.duck.pairs == (_pair(),)
    monkeypatch.setenv(sd.SETTING, "http://duck.example")
    assert _Home(tmp_path / "другой").duck.private("Мама", 12, words) == sd._WHERE, "только https"


def test_a_spent_code_does_not_replace_the_present_key(tmp_path):
    server = _Server()
    server.pair = (403, None)
    home = _Home(tmp_path, _pair(), server=server)
    assert "Код не подошёл" in home.duck.private("Папа", 11, f"свяжи с DuckSidian {CODE}")
    assert home.duck.pairs == (_pair(),)


def test_the_key_is_forgotten_on_request(tmp_path):
    home = _Home(tmp_path, _pair())
    assert home.duck.private("Папа", 11, "отвяжи DuckSidian") and not home.duck.pairs
    assert json.loads((tmp_path / "duck.json").read_text(encoding="utf-8")) == {"pairs": []}


def test_other_words_are_not_for_it(tmp_path):
    assert _Home(tmp_path, _pair()).duck.private("Папа", 11, "погаси лампу") is None


# ------------------------------------------------------------------ спросить


@pytest.mark.parametrize("words, asks", [
    ("сколько мы потратили в прошлом месяце", True), ("как с оценками за неделю", True),
    ("где лежит сервопривод", True), ("какие у Маши оценки", True), ("который час", False),
    ("спроси у DuckSidian, где лежит отвёртка", True),
    ("сколько будет дважды два", False), ("я получила пятёрку", False)])
def test_only_its_questions_go_to_it(tmp_path, words, asks):
    assert _Home(tmp_path, _pair()).duck.asks(words) is asks and not _Home(tmp_path / "пусто").duck.asks(words)


def test_a_question_aloud_waits_for_a_yes_in_ducksidian(tmp_path):
    home = _Home(tmp_path, _pair())
    assert home.duck.question("сколько мы потратили в прошлом месяце") in sd._PENDING
    method, body, _ = home.server.calls[-1]
    assert method == "query" and body["targets"] == ["voice"]
    assert body["question"] == "сколько мы потратили в прошлом месяце"
    assert "потратили" not in home.whole_log()


def test_a_question_from_the_chat_is_answered_in_that_chat(tmp_path):
    home = _Home(tmp_path, _pair(), sd.Pair("Мама", 12, URL, KEY, "b1", ("voice", "chat")))
    assert home.duck.question("как с оценками за неделю", "Мама") in sd._IN_CHAT
    assert home.server.calls[-1][1]["targets"] == ["chat"]


def test_with_two_pairs_a_question_aloud_is_nobodys(tmp_path):
    home = _Home(tmp_path, _pair(), sd.Pair("Мама", 12, URL, KEY, "b1", ("voice", "chat")))
    assert home.duck.question("сколько мы потратили") in sd._WHOSE and home.server.calls == []


@pytest.mark.parametrize("answer, said", [
    ((200, {"status": "not_found"}), None),
    ((200, {"status": "clarify", "speech": "Уточни, что найти."}), "Уточни, что найти."),
    ((403, None), sd._SHUT), ((429, None), sd._SOON), ((500, None), sd._OFFLINE)])
def test_what_it_answered_is_what_is_said(tmp_path, answer, said):
    server = _Server()
    server.query = answer
    heard = _Home(tmp_path, _pair(), server=server).duck.question("сколько мы потратили")
    assert heard == said if said is None or isinstance(said, str) else heard in said


def test_a_revoked_key_is_forgotten_at_the_question(tmp_path):
    server = _Server()
    server.query = (401, None)
    home = _Home(tmp_path, _pair(), server=server)
    assert home.duck.question("сколько мы потратили") in sd._GONE and not home.duck.pairs


# ------------------------------------------------------------------ забрать и отдать


def _run(home) -> None:
    home.duck._poll(home.duck.pairs[0])


def test_a_summary_is_said_once_and_confirmed(tmp_path):
    home = _Home(tmp_path, _pair())
    home.server.answers = [(204, None), (200, _packet("voice", in_reply_to="q1"))]
    _run(home)
    assert home.said == [(SUMMARY, True)] and home.server.acks == [("m1", "spoken")]
    assert SUMMARY not in home.whole_log() and "🦆 voice: spoken" in home.log
    assert not home.duck.pairs and home.cards[-1][1] in sd._GONE  # кончилось отзывом ключа


def test_a_card_goes_to_the_owner_only(tmp_path):
    home = _Home(tmp_path, _pair())
    home.server.answers = [(200, _packet("chat"))]
    _run(home)
    assert home.cards[0] == (11, f"Траты\n{SUMMARY}\nТрат: 7") and home.server.acks == [("m1", "sent")]


@pytest.mark.parametrize("packet, done", [
    (_packet("matrix", matrix={"text": "1521"}), "failed"), (_packet("voice", ttl_s=0), "failed"),
    (_packet("voice", speech="д" * 601), "failed"), (_packet("chat", card={}), "failed")])
def test_what_cannot_be_shown_is_said_to_have_failed(tmp_path, packet, done):
    home = _Home(tmp_path, _pair())
    home.server.answers = [(200, packet)]
    home.duck._clock = iter([0.0] + [1.0] * 9).__next__
    _run(home)
    assert home.server.acks == [("m1", done)] and not home.said and len(home.cards) == 1  # только «отозвана»


def test_a_voice_that_is_busy_is_not_repeated(tmp_path):
    home = _Home(tmp_path, _pair())
    home.outcome = "busy"
    home.server.answers = [(200, _packet("voice"))]
    _run(home)
    assert home.server.acks == [("m1", "busy")] and len(home.said) == 1


def test_a_lost_ack_is_sent_again_but_the_summary_is_not(tmp_path):
    home = _Home(tmp_path, _pair())
    home.server.answers, home.server.ack = [(200, _packet("voice"))], ["сбой", 409]
    _run(home)
    assert home.server.acks == [("m1", "spoken")] * 2 and len(home.said) == 1


def test_after_failures_it_asks_less_and_less_often(tmp_path):
    home = _Home(tmp_path, _pair())
    home.server.answers = ["сбой"] * 8 + [(403, None)]
    _run(home)
    assert home.naps[:8] == [1, 2, 4, 8, 16, 32, 60, 60] and home.naps[8] == sd.SHUT_S


def test_an_unpaired_owner_gets_nothing_that_came_meanwhile(tmp_path):
    home = _Home(tmp_path, _pair())
    pair = home.duck.pairs[0]

    def late(url, method, body, token="", seconds=0):
        home.duck.private("Папа", 11, "отвяжи DuckSidian")
        return 200, _packet("voice")

    home.duck._post = late
    home.duck._poll(pair)
    assert not home.said and home.server.acks == []


def test_book_with_a_strange_address_is_not_used(tmp_path):
    (tmp_path / "duck.json").write_text(json.dumps({"pairs": [_pair()._asdict() | {"url": "http://duck.example"}]}),
                                        encoding="utf-8")
    assert sd.Duck(tmp_path, print).pairs == ()


def test_polls_start_for_every_pair(tmp_path, monkeypatch):
    started: list = []
    monkeypatch.setattr(sd.threading, "Thread", lambda target, args, daemon, name: types.SimpleNamespace(
        start=lambda: started.append(args[0].who)))
    home = _Home(tmp_path, _pair(), sd.Pair("Мама", 12, URL, KEY, "b1", ("chat",)))
    home.duck.start(home.say, home.card)
    assert started == ["Папа", "Мама"]
