"""Жалоба в GitHub из колонки: разбор фразы, тело issue без секретов, пауза между жалобами (без сети)."""
import json
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_report as sr  # noqa: E402


@pytest.fixture
def posted(monkeypatch):
    """Подмена сети: запоминает запросы и отвечает как GitHub на созданную issue."""
    calls = []

    def fake_post(url, token, payload, _timeout=20):
        calls.append({"url": url, "token": token, "payload": payload})
        return 201, {"number": len(calls), "html_url": f"https://github.com/krikz/rob_box_station/issues/{len(calls)}"}

    monkeypatch.setattr(sr, "_post", fake_post)
    return calls


def _reporter(tmp_path, token="gh-token", log_paths=(), logs=None, format_with=None):
    (tmp_path / "VERSION").write_text("v0.1.9\n", encoding="utf-8")
    logs = [] if logs is None else logs
    return sr.Reporter(tmp_path, lambda: token, logs.append, log_paths=list(log_paths), format_with=format_with)


MODEL_TITLE = "колонка: не слышит после вопроса про новости"
MODEL_BODY = (
    "Жалоба с колонки, голосом:\n\n> не слышит после вопроса про новости\n\n"
    "## Что случилось\nПосле вопроса про новости колонка переспросила, о чём речь.\n\n"
    "## Что видно в логе\n```\nход: переспросила, о чём речь\n```\n\n"
    "## Устройство\n- версия: v0.1.9\n- громкость: 230\n"
)


def test_draft_uses_model_when_answer_passes_checks(tmp_path, monkeypatch):
    """Модель оформила — берём её заголовок и тело (жалоба в теле дословно, числа из фактов)."""
    import json as _json

    monkeypatch.setenv("RBX_VOLUME", "230")
    answer = _json.dumps({"title": MODEL_TITLE, "body": MODEL_BODY}, ensure_ascii=False)
    title, body = _reporter(tmp_path, format_with=lambda facts: answer).draft("не слышит после вопроса про новости",
                                                                              with_log=False)

    assert title == MODEL_TITLE
    assert "## Что случилось" in body and "> не слышит после вопроса про новости" in body


def test_draft_rejects_invented_numbers(tmp_path):
    """Число, которого нет в фактах, — повод не верить всему ответу и взять шаблон."""
    import json as _json

    logs = []
    answer = _json.dumps({"title": MODEL_TITLE,
                          "body": MODEL_BODY.replace("громкость: 230", "громкость: 199")}, ensure_ascii=False)
    title, body = _reporter(tmp_path, logs=logs, format_with=lambda facts: answer).draft(
        "не слышит после вопроса про новости", with_log=False)

    assert title == "колонка: не слышит после вопроса про новости" and "199" not in body
    assert any("числа не из фактов" in line for line in logs)


def test_draft_rejects_answer_without_verbatim_complaint(tmp_path):
    import json as _json

    body = MODEL_BODY.replace("> не слышит после вопроса про новости", "> колонка глючит")
    answer = _json.dumps({"title": MODEL_TITLE, "body": body}, ensure_ascii=False)
    title, _ = _reporter(tmp_path, format_with=lambda facts: answer).draft(
        "не слышит после вопроса про новости", with_log=False)

    assert title == "колонка: не слышит после вопроса про новости"


def test_draft_falls_back_on_broken_json(tmp_path):
    title, body = _reporter(tmp_path, format_with=lambda facts: "сейчас всё оформим").draft("не слышит",
                                                                                            with_log=False)

    assert title == "колонка: не слышит" and body.startswith("Жалоба с колонки")


def test_draft_falls_back_when_model_fails(tmp_path):
    def boom(_facts):
        raise TimeoutError("deepseek не ответил")

    title, body = _reporter(tmp_path, format_with=boom).draft("не слышит", with_log=False)

    assert title == "колонка: не слышит" and body.startswith("Жалоба с колонки")


def test_facts_carry_complaint_version_and_no_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("RBX_VOICE", "English_Jovialman")
    facts = _reporter(tmp_path).facts("не слышит", with_log=False)

    assert "не слышит" in facts and "v0.1.9" in facts and "English_Jovialman" in facts
    assert "TOKEN" not in facts.upper() and "KEY" not in facts.upper()


def test_title_cut_by_word_not_mid_word():
    """08.11 в #13 заголовок кончился на «запро» — режем по границе слова."""
    complaint = "в гитхабе по текущей ситуации, ты не смог ответить на предыдущий запрос"

    title = sr.Reporter.title(complaint)

    assert len(title) <= 79 and not title.endswith("запро") and title.startswith("колонка: ")


def test_formatter_is_none_without_deepseek_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    assert sr.deepseek_formatter(lambda msg: None) is None


def test_file_posts_model_drafted_title(tmp_path, posted, monkeypatch):
    import json as _json

    monkeypatch.setenv("RBX_VOLUME", "230")
    answer = _json.dumps({"title": MODEL_TITLE, "body": MODEL_BODY}, ensure_ascii=False)
    _reporter(tmp_path, format_with=lambda facts: answer).file("не слышит после вопроса про новости")

    assert posted[0]["payload"]["title"] == MODEL_TITLE


def test_command_words():
    """Команду жалобы узнаёт код по словам, остальное — обычный ход модели."""
    assert sr.report_command("пожалуйся, что не слышишь меня") == ("file", "что не слышишь меня")
    assert sr.report_command("заведи баг: музыка обрывается") == ("file", "музыка обрывается")
    assert sr.report_command("передай разработчику: кольцо залипло") == ("file", "кольцо залипло")
    assert sr.report_command("пожалуйся без лога, что долго думаешь") == ("bare", "что долго думаешь")
    assert sr.report_command("расскажи сказку") == ("", "")
    assert sr.report_command("") == ("", "")


def test_command_without_complaint_keeps_empty_text():
    """«Пожалуйся» без слов — жалобы нет: колонка спросит, на что жаловаться."""
    assert sr.report_command("пожалуйся") == ("file", "")


def test_mask_secrets_keeps_names_hides_values():
    assert sr.mask_secrets("MINIMAX_API_KEY=abc123") == "MINIMAX_API_KEY=***"
    assert sr.mask_secrets("GH_ISSUE_TOKEN: ghp_abcdefghijklmnopqrstuvwx") == "GH_ISSUE_TOKEN=***"
    assert sr.mask_secrets("Authorization: Bearer abcdef") == "Authorization: ***"
    assert sr.mask_secrets("ключ sk-abcdefghijklmnopqrst") == "ключ ***"
    assert sr.mask_secrets("🎤 1.1 с → STT 1.58 с: «Игорёк, ты здесь?»").endswith("«Игорёк, ты здесь?»")


def test_log_lines_take_both_files_in_order_and_skip_noise(tmp_path):
    old = tmp_path / "station.log.1"
    cur = tmp_path / "station.log"
    old.write_text("🎤 1.1 с → STT 1.58 с: «Игорёк, ты здесь?»\nкольцо: анимации Алисы\n", encoding="utf-8")
    cur.write_text("ход 3.20 с: []\nSTT 429 — пауза 20 с\n⚙ страница настроек: порт 8080\n"
                   "ход 2.10 с: MINIMAX_API_KEY=zzz\n", encoding="utf-8")

    lines = _reporter(tmp_path, log_paths=[old, cur]).log_lines()

    assert lines[0].startswith("🎤 1.1 с")
    assert "кольцо: анимации" not in "\n".join(lines)
    assert "⚙ страница настроек" not in "\n".join(lines)
    assert lines[-1] == "ход 2.10 с: MINIMAX_API_KEY=***"


_HEARD_LOG = (
    "10:00:01 🎤 2.4 с → STT yandex 0.61 с: «соседка опять приходила за солью»  🔑 kws _unknown_ 0.91\n"
    "10:00:02 🔑 имя по звуку и концу слова (0.71): вместо «соседка»\n"
    "10:00:09 🎤 1.9 с → STT minimax 1.70 с: «Игорёк, пожалуйся, что долго думаешь»  🔑 kws igorek 0.97\n"
    "10:00:09 🔎 [1] user: '<system_context> ход мыслей вслух'\n"
    "10:00:12 ход 3.20 с: ['Передам разработчикам.']\n"
    "10:00:13 🔊 синтез до звука 0.63 с: «Передам разработчикам.»\n"
)


def test_log_lines_drop_recognised_speech_by_default(tmp_path, monkeypatch):
    """Репозиторий публичный: то, что колонка услышала в комнате, в issue не уходит. Служебное остаётся."""
    monkeypatch.delenv("RBX_REPORT_SPEECH", raising=False)
    log = tmp_path / "station.log"
    log.write_text(_HEARD_LOG, encoding="utf-8")

    text = "\n".join(_reporter(tmp_path, log_paths=[log]).log_lines())

    assert "соседка" not in text and "пожалуйся, что долго думаешь" not in text and "мыслей вслух" not in text
    assert "STT yandex 0.61 с: «…»" in text and "kws igorek 0.97" in text  # кто и за сколько распознал — видно
    assert "[1] user: '<…>'" in text
    assert "ход 3.20 с: ['Передам разработчикам.']" in text  # ответ колонки остаётся


def test_issue_body_and_model_facts_carry_no_overheard_speech(tmp_path, posted, monkeypatch):
    """Оба пути жалобы (фраза кодом и тул модели) и ФАКТЫ для оформления моделью — без подслушанного."""
    monkeypatch.delenv("RBX_REPORT_SPEECH", raising=False)
    log = tmp_path / "station.log"
    log.write_text(_HEARD_LOG, encoding="utf-8")
    reporter = _reporter(tmp_path, log_paths=[log])

    assert "соседка" not in reporter.facts("долго думаешь", with_log=True)
    reporter.file("долго думаешь")
    reporter.state_path.unlink()  # вторая жалоба без паузы
    reporter.file_by_model("медленно отвечаешь", "медленный ответ", "Человек спросил, колонка думала 3 с.")

    for call in posted:
        body = call["payload"]["body"]
        assert "соседка" not in body and "«…»" in body
    assert "> долго думаешь" in posted[0]["payload"]["body"]  # сама жалоба — дословно
    assert "> медленно отвечаешь" in posted[1]["payload"]["body"]


def test_speech_stays_in_log_lines_when_asked(tmp_path, monkeypatch):
    """``RBX_REPORT_SPEECH=1`` — прежнее поведение: закрытый репозиторий или разбор распознавания."""
    monkeypatch.setenv("RBX_REPORT_SPEECH", "1")
    log = tmp_path / "station.log"
    log.write_text(_HEARD_LOG, encoding="utf-8")

    text = "\n".join(_reporter(tmp_path, log_paths=[log]).log_lines())

    assert "соседка опять приходила за солью" in text and "пожалуйся, что долго думаешь" in text


def test_body_has_complaint_version_and_settings_without_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("RBX_VOICE", "English_Jovialman")
    monkeypatch.setenv("RBX_VOLUME", "230")
    monkeypatch.setenv("TZ", "CET-1")
    body = _reporter(tmp_path).body("не слышишь меня", with_log=False)

    assert "> не слышишь меня" in body and "v0.1.9" in body
    assert "голос: English_Jovialman" in body and "часовой пояс лога: CET-1" in body
    assert "```" not in body


def test_body_with_log_has_fence(tmp_path):
    cur = tmp_path / "station.log"
    cur.write_text("ход 3.20 с: []\n", encoding="utf-8")

    assert "```" in _reporter(tmp_path, log_paths=[cur]).body("долго думаешь", with_log=True)


def test_file_posts_issue_and_speaks_number(tmp_path, posted):
    """Голосом — только номер: ссылку MiniMax читает по буквам, ей место в логе."""
    logs = []
    phrase = _reporter(tmp_path, logs=logs).file("не слышишь меня")

    assert "номер 1" in phrase and "https" not in phrase
    assert posted[0]["url"] == "https://api.github.com/repos/krikz/rob_box_station/issues"
    assert posted[0]["token"] == "gh-token"
    assert posted[0]["payload"]["title"] == "колонка: не слышишь меня"
    assert "> не слышишь меня" in posted[0]["payload"]["body"]
    assert any("issues/1" in line for line in logs)


def test_same_complaint_not_filed_twice(tmp_path, posted):
    """Та же жалоба в окне паузы второй раз не уходит — и колонка называет номер первой."""
    reporter = _reporter(tmp_path)
    reporter.file("не слышишь меня")
    phrase = reporter.file("не слышишь меня")

    assert len(posted) == 1
    assert "уже отправил" in phrase and "номер 1" in phrase


def test_cooldown_blocks_other_complaint(tmp_path, posted):
    reporter = _reporter(tmp_path)
    reporter.file("не слышишь меня")

    assert "подожди" in reporter.file("музыка обрывается") and len(posted) == 1


def test_report_repo_is_station_by_default(tmp_path, posted):
    """По умолчанию жалоба уходит в rob_box_station (Шифу 08.11) — колонка сама репозиторий не выбирает."""
    assert sr.REPO == "krikz/rob_box_station"
    _reporter(tmp_path).file("долго думаешь")
    assert "/repos/krikz/rob_box_station/issues" in posted[0]["url"]


def test_no_token_speaks_about_settings_page(tmp_path, posted):
    phrase = _reporter(tmp_path, token="").file("не слышишь меня")

    assert "странице настроек" in phrase and posted == []


def _form(ready: str) -> tuple:
    """Что GitHub впишет в форму по ссылке: заголовок и текст."""
    where = urllib.parse.urlsplit(ready)
    assert (where.netloc, where.path) == ("github.com", "/krikz/rob_box_station/issues/new")
    fields = urllib.parse.parse_qs(where.query)
    return fields["title"][0], fields["body"][0]


@pytest.mark.parametrize("ask", [
    lambda reporter: reporter.file("не слышишь меня"),
    lambda reporter: reporter.file_by_model("не слышишь меня", title="глухая")["say"]], ids=["код", "модель"])
def test_without_a_token_the_complaint_is_a_letter(tmp_path, posted, ask):
    """31.12: токен чужому человеку взять негде — жалобу он отправит сам, готовой формой."""
    log, letters = tmp_path / "station.log", []
    noise = [f"10:00:{at % 60:02} 🔊 говорю: «проверяю длинную строку журнала номер {at}»" for at in range(300)]
    log.write_text("\n".join([*noise[:200], "09:59:00 ⚠ облако не ответило", *noise[200:],
                              "10:09:00 🎤 «тайна» RBX_KEY=sk-1"]), "utf-8")
    reporter = _reporter(tmp_path, token="", log_paths=[log])
    reporter.letter = lambda complaint, ready: letters.append((complaint, ready)) or "Записал."

    assert ask(reporter) == "Записал." and posted == []
    ((complaint, ready),) = letters
    title, body = _form(ready)
    assert (complaint, title) == ("не слышишь меня", "колонка: не слышишь меня") and len(ready) <= sr.LINK_MOST
    assert "> не слышишь меня" in body and "v0.1.9" in body and "проверяю" not in body and "тайна" not in body
    lines = body.split("```\n")[1].splitlines()
    assert lines[0] == "09:59:00 ⚠ облако не ответило" and lines[-1] == "10:09:00 🎤 «…» RBX_KEY=***"
    assert len(lines) > 10  # о сбоях — все, а место, что осталось, — последним строкам
    assert "```" not in _form(reporter.by_hand("не слышишь меня", with_log=False))[1]


def test_the_longest_letter_still_fits_the_link(tmp_path):
    ready = _reporter(tmp_path, token="").by_hand("щ" * 90 + " щука" * 102)
    assert len(ready) <= sr.LINK_MOST and _form(ready)[1].count("щука") == 102


def test_empty_complaint_asks_what_to_report(tmp_path, posted):
    phrase = _reporter(tmp_path).file("  ")

    assert "на что жаловаться" in phrase and posted == []


def test_http_error_does_not_save_state(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "_post", lambda *a, **kw: (401, {}))
    reporter = _reporter(tmp_path)

    assert "401" in reporter.file("не слышишь меня")
    assert reporter.state() == {}


def test_network_failure_does_not_raise(tmp_path, monkeypatch):
    """Сеть легла — хост колонки не падает, человек слышит честный отказ."""

    def boom(*_a, **_kw):
        raise TimeoutError("codeload не ответил")

    monkeypatch.setattr(sr, "_post", boom)

    assert "не ответил" in _reporter(tmp_path).file("не слышишь меня")


def test_state_file_survives_new_process(tmp_path, posted):
    """Пауза переживает перезапуск хоста: состояние лежит в файле рядом с VERSION."""
    _reporter(tmp_path).file("не слышишь меня")
    state = json.loads((tmp_path / "report_state.json").read_text(encoding="utf-8"))

    assert state["hash"] and state["at"] > 0 and state["issue"].endswith("/issues/1")
    assert "уже отправил" in _reporter(tmp_path).file("не слышишь меня")
    assert len(posted) == 1


def test_other_complaint_allowed_after_short_gap(tmp_path, posted, monkeypatch):
    """#16: другая жалоба через 2 мин получила «подожди 8 мин» и потерялась. Разные — после короткой паузы."""
    reporter = _reporter(tmp_path)
    reporter.file("не слышишь меня")
    state = reporter.state()
    reporter.save({**state, "at": state["at"] - sr.GAP_S - 1})

    assert "номер 2" in reporter.file("музыка обрывается") and len(posted) == 2


def test_developers_plural_and_complain_forms_trigger():
    """#16: «передай разработчикам, что…» не ловилось (только «разработчику») и ушло модели — та «запомнила»."""
    assert sr.report_command("передай разработчикам, что нет звонков по Bluetooth") == (
        "file", "что нет звонков по Bluetooth")
    assert sr.report_command("я тебе жалуюсь на твою работу")[0] == "file"
    assert sr.report_command("скажи разработчику что лога нет")[0] == "file"
    assert sr.report_command("расскажи про разработчиков игр") == ("", "")


def test_tool_path_builds_body_without_second_model_call(tmp_path, posted):
    """Тул модели: заголовок и суть от модели, цитата, версия и лог — кодом; второго вызова LLM нет."""
    log = tmp_path / "station.log"
    log.write_text("10:00:01 🎤 1.0 с → STT 1 с: «Игорёк, покажи логи»\n10:00:02 кольцо кадр\n", encoding="utf-8")
    called = []
    reporter = _reporter(tmp_path, log_paths=[log], format_with=lambda facts: called.append(facts) or "{}")
    data = reporter.file_by_model("нельзя посмотреть логи на странице", "логи на странице настроек",
                                  "Человек попросил показать логи, колонка ответила, что страницы у неё нет.")

    assert data["status"] == "done" and data["issue_number"] == 1 and "номер 1" in data["say"]
    assert called == []
    body = posted[0]["payload"]["body"]
    assert posted[0]["payload"]["title"] == "колонка: логи на странице настроек"
    assert "> нельзя посмотреть логи на странице" in body and "страницы у неё нет" in body
    assert "v0.1.9" in body and "кольцо кадр" not in body
    assert "STT 1 с: «…»" in body and "покажи логи" not in body  # строка лога есть, распознанной речи в ней нет


def test_tool_path_refusals_are_data_for_model(tmp_path, posted):
    assert _reporter(tmp_path, token="").file_by_model("x")["reason"] == "no_token"
    assert _reporter(tmp_path).file_by_model("  ")["reason"] == "no_complaint"
    reporter = _reporter(tmp_path)
    reporter.file_by_model("одно и то же")
    again = reporter.file_by_model("одно и то же")
    assert again["status"] == "rejected" and again["reason"] == "cooldown" and "уже отправил" in again["say"]
    assert len(posted) == 1
