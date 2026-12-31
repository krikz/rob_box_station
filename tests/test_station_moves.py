"""Хореограф: образец → позы → взгляд со стороны → поправка. Модели и сеть здесь из списков, съёмка настоящая."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_moves as moves  # noqa: E402

ORDER = {"who": "кошка Мурка", "does": "танцует гангнам-стайл", "find": "gangnam style dance steps description"}
STEP = {"arm1": [3, 3], "leg1": [4, 6]}
SHEET = {"essence": "скачет, как на лошади", "poses": [{"face": "front", "leg1": [4, 7], "leg2": [8, 5]}, STEP]}
BETTER = {**SHEET, "look": {"hat": "cat gray"}}
SCREEN = {"tall": 16, "rim": False}


class _Studio:
    """Модель, зрячая модель и поиск: отвечают по списку и помнят, о чём их спросили."""

    def __init__(self, base: Path, *written, seen='{"wrong": []}', pages=()) -> None:
        self.written, self.seen, self.pages = list(written), seen, pages
        self.asked, self.looked, self.searched, self.lines = [], [], [], []
        self.stage = moves.Choreographer(base, self.lines.append, self._write, self._look, self._search, run=_film)

    def _write(self, question: str) -> str:
        self.asked.append(question)
        answer = self.written.pop(0)
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

    def _look(self, picture: bytes, question: str) -> str:
        self.looked.append((picture[:4], question))
        if isinstance(self.seen, Exception):
            raise self.seen
        return self.seen

    def _search(self, query: str) -> list:
        self.searched.append(query)
        if isinstance(self.pages, Exception):
            raise self.pages
        return list(self.pages)


def _film(command: list, **how) -> subprocess.CompletedProcess:
    """Та же программа съёмки, что на колонке, но без ``nice``: на Windows его нет."""
    assert command[:3] == ["nice", "-n", "10"]
    return subprocess.run(command[3:], **how)


def test_the_sample_from_the_web_comes_before_the_poses(tmp_path):
    """29.12: без образца «кофин дэнс» модель поставила как танец скелета в гробу, с образцом — носильщиков."""
    pages = [{"title": "Horse dance", "body": "bounce as if riding, wrists crossed"}]
    studio = _Studio(tmp_path, SHEET, pages=pages)
    staged = studio.stage.stage(ORDER, "нарисуй мурка танцует гангнам стайл", SCREEN)
    assert studio.searched == [ORDER["find"]] and "wrists crossed" in studio.asked[0]
    assert "мурка танцует гангнам стайл" in studio.asked[0] and "кошка Мурка" in studio.asked[0]
    assert staged.act == {**ORDER, **SHEET} and len(staged.film.frames) > 5


def test_silent_web_and_blind_critic_do_not_stop_the_dance(tmp_path):
    studio = _Studio(tmp_path, SHEET, seen=OSError("облако молчит"), pages=OSError("сети нет"))
    assert studio.stage.stage(ORDER, "гангнам", SCREEN).act["poses"] == SHEET["poses"]
    assert "образца не нашёл" in studio.lines[0] and "без поправки" in studio.lines[-1]


def test_what_the_critic_noticed_is_corrected_once(tmp_path):
    studio, drafts = _Studio(tmp_path, SHEET, BETTER, seen='Вот: {"poses": ["стоит"], "wrong": ["нет ушей"]}'), []
    staged = studio.stage.stage(ORDER, "гангнам", SCREEN,
                                draft=lambda first: drafts.append((first, len(studio.looked))))
    [(first, looked)] = drafts
    assert first.act == {**ORDER, **SHEET} and first.film != staged.film and looked == 0, "первый вариант видно сразу"
    assert studio.looked[0][0] == b"\x89PNG" and "скачет, как на лошади" in studio.looked[0][1]
    assert "- нет ушей" in studio.asked[1] and json.dumps(SHEET, ensure_ascii=False) in studio.asked[1]
    assert staged.act["look"] == BETTER["look"] and len(studio.asked) == 2 and len(studio.looked) == 1


def test_the_first_sheet_stays_if_the_correction_cannot_be_played(tmp_path):
    studio = _Studio(tmp_path, SHEET, *["не лист"] * 3, seen='{"wrong": ["нет ушей"]}')
    assert studio.stage.stage(ORDER, "гангнам", SCREEN).act["poses"] == SHEET["poses"]


def test_a_sheet_that_cannot_be_played_goes_back_with_the_reason(tmp_path):
    studio = _Studio(tmp_path, {"poses": []}, SHEET)
    assert studio.stage.stage(ORDER, "гангнам", SCREEN)
    assert "хотя бы две разные позы" in studio.asked[1] and studio.asked[1].startswith(studio.asked[0])


def test_no_poses_after_all_tries_means_no_dance(tmp_path):
    studio = _Studio(tmp_path, *["не лист"] * 3)
    assert studio.stage.stage(ORDER, "гангнам", SCREEN) is None
    assert "не поставил" in studio.lines[-1] and not (tmp_path / "lamp_moves.json").exists()


# ------------------------------------------------------------------ память


def test_the_same_dance_is_ready_at_once_and_survives_a_restart(tmp_path):
    _Studio(tmp_path, SHEET).stage.stage(ORDER, "гангнам", SCREEN)
    said_otherwise = {"who": "Мурка кошка", "does": "пляшет гангнам", "find": "gangnam style"}
    again = _Studio(tmp_path).stage.known(said_otherwise, SCREEN)
    assert again.act["poses"] == SHEET["poses"] and again.act["does"] == "пляшет гангнам"
    assert _Studio(tmp_path).stage.known({**ORDER, "who": "кошка"}, SCREEN)
    for other in ("собака", "рыжая кошка Мурка"):
        assert _Studio(tmp_path).stage.known({**ORDER, "who": other}, SCREEN) is None
    lambada = {**ORDER, "does": "танцует ламбаду", "find": "lambada dance steps"}
    assert _Studio(tmp_path).stage.known(lambada, SCREEN) is None


def test_another_hero_learns_from_the_dance_we_already_know(tmp_path):
    _Studio(tmp_path, SHEET).stage.stage(ORDER, "гангнам", SCREEN)
    studio = _Studio(tmp_path, BETTER)
    studio.stage.stage({**ORDER, "who": "собака"}, "собака танцует гангнам", SCREEN)
    assert "ты уже ставил" in studio.asked[0] and json.dumps(SHEET, ensure_ascii=False) in studio.asked[0]
    kept = json.loads((tmp_path / "lamp_moves.json").read_text(encoding="utf-8"))
    assert [move["who"] for move in kept] == ["собака", "кошка Мурка"]


def test_what_was_disliked_is_forgotten_and_corrected_from_the_sheet_on_the_lamp(tmp_path):
    _Studio(tmp_path, SHEET).stage.stage(ORDER, "гангнам", SCREEN)
    studio = _Studio(tmp_path, BETTER)
    studio.stage.forget(ORDER)
    assert studio.stage.known(ORDER, SCREEN) is None
    studio.stage.stage(ORDER, "гангнам", SCREEN, {**ORDER, **SHEET}, "ерунда получилась")
    assert "Просьба: «гангнам»" in studio.asked[0]
    assert "«ерунда получилась». Что не так, он не сказал" in studio.asked[0]
    assert json.dumps(SHEET, ensure_ascii=False) in studio.asked[0]
    for before, words in (({**ORDER, **SHEET}, "«подними руки». Исправь именно это"),
                          (None, "уточнил: «подними руки»")):
        studio.written = [BETTER]
        studio.stage.stage({**ORDER, "fix": "подними руки"}, "гангнам", SCREEN, before, "пусть он их поднимет")
        assert words in studio.asked[-1]


def test_a_dance_already_on_the_lamp_needs_no_model_even_if_the_book_is_lost(tmp_path):
    """«Добавь луну» — не повод ставить танец заново."""
    now = {**ORDER, **SHEET}
    assert _Studio(tmp_path).stage.known(ORDER, SCREEN, now).act == now
    assert _Studio(tmp_path).stage.known({**ORDER, "does": "спит", "find": "sleeping"}, SCREEN, now) is None


def test_only_the_latest_dances_are_kept_and_a_broken_book_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(moves, "_KEPT", 2)
    (tmp_path / "lamp_moves.json").write_text("{", encoding="utf-8")
    for number, find in enumerate(("lambada", "waltz", "polka")):
        _Studio(tmp_path, SHEET).stage.stage({"who": "кот", "does": f"танец {number}", "find": find}, "танец", SCREEN)
    kept = json.loads((tmp_path / "lamp_moves.json").read_text(encoding="utf-8"))
    assert [move["find"] for move in kept] == ["polka", "waltz"]


@pytest.mark.parametrize(("one", "two", "same"), [
    ("coffin dance ghana pallbearers", "coffin dance meme choreography", False),  # общего мало: лучше поставить заново
    ("gangnam style dance moves", "how to dance gangnam style", True),
    ("moonwalk", "michael jackson moonwalk steps", False), ("", "", False),
])
def test_the_same_move_is_known_by_its_search_words(one, two, same):
    assert moves._same_move({"find": one, "does": "а"}, {"find": two, "does": "б"}) is same


# ------------------------------------------------------------------ на колонке


def test_there_is_a_choreographer_only_with_rules_and_a_key(tmp_path, monkeypatch):
    for key in ("MINIMAX_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    assert moves.choreographer_here(tmp_path, print, list) is None
    assert moves.choreographer_here(ROOT, print, list) is None
    monkeypatch.setenv("MINIMAX_API_KEY", "key")
    assert moves.choreographer_here(ROOT, print, list)


def test_the_critic_gets_the_picture_in_an_ordinary_chat(monkeypatch):
    asked = []

    def answer(path, body, within):
        asked.append((path, body))
        return {"choices": [{"message": {"content": "вижу"}}]}

    monkeypatch.setattr(moves.station_artist, "asked", answer)
    assert moves._seeing(b"PNG", "что это?") == "вижу"
    (path, body), content = asked[0], asked[0][1]["messages"][0]["content"]
    assert path == "chat/completions" and content[0]["image_url"]["url"] == "data:image/png;base64,UE5H"
    assert content[1]["text"] == "что это?" and body["thinking"] == {"type": "disabled"}
