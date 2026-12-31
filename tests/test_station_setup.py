"""Первая настройка колонки: Wi-Fi с телефона и смена сети, проверка формы, ``.env``, страница."""
import asyncio
import re
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_setup as ss  # noqa: E402

#: Порты ядра движения, лица и камеры (ADR-0160 §8 К3) — в срезе колонки их нет.
MOTION_FACE_CAMERA_OWNERS = ("navigation", "mapping", "face", "people", "perception")


def _rpc(command: int, data: bytes) -> bytes:
    packet = bytes([command, len(data)]) + data
    return packet + bytes([ss.checksum(packet)])


def _wifi(ssid: str, password: str) -> bytes:
    s, p = ssid.encode(), password.encode()
    return bytes([len(s)]) + s + bytes([len(p)]) + p


def test_wifi_packet_roundtrip():
    cmd, data = ss.parse_rpc(_rpc(ss.CMD_WIFI, _wifi("Мастерская", "secret123")))
    assert cmd == ss.CMD_WIFI and ss.parse_wifi(data) == ("Мастерская", "secret123")


def test_partial_packet_waits_for_the_rest():
    packet = _rpc(ss.CMD_WIFI, _wifi("ROS2", "password1"))
    assert ss.parse_rpc(packet[:5]) is None
    assert ss.parse_rpc(packet) is not None


def test_bad_checksum_is_rejected():
    packet = bytearray(_rpc(ss.CMD_IDENTIFY, b""))
    packet[-1] ^= 0xFF
    with pytest.raises(ValueError):
        ss.parse_rpc(bytes(packet))


def test_result_packet_matches_spec():
    res = ss.build_result(ss.CMD_WIFI, ["http://10.1.1.13:8080/"])
    assert res[0] == 1 and res[1] == len(res) - 3 and res[2] == len("http://10.1.1.13:8080/")
    assert res[-1] == ss.checksum(res[:-1])


@pytest.mark.parametrize("password", ["short", "x" * 64, 'with"quote'])
def test_psk_rules(password):
    with pytest.raises(ValueError):
        ss.psk_value(password)


def test_psk_ok():
    assert ss.psk_value("good pass 1") == '"good pass 1"'


def test_check_settings_ok():
    out = ss.check_settings({"wake": "Игорёк, игорек", "volume": "230", "led": "60", "voice": "Russian_ReliableMan"},
                            {"Russian_ReliableMan": "Надёжный мужчина"})
    assert out == {"RBX_WAKE": "игорёк,игорек", "RBX_VOLUME": "230", "RBX_LED": "60",
                   "RBX_VOICE": "Russian_ReliableMan", "RBX_USUAL_VOICE": "Russian_ReliableMan",
                   "RBX_RING_STYLE": "color"}


def test_ring_style_on_the_page():
    """09.11: кольцо разноцветное по умолчанию, «как у Алисы» — выбором; чужое значение не сохраняется."""
    base = {"wake": "игорёк", "volume": "230", "led": "60", "voice": ""}
    assert ss.check_settings({**base, "ring": "alice"})["RBX_RING_STYLE"] == "alice"
    with pytest.raises(ValueError):
        ss.check_settings({**base, "ring": "disco"})
    page = ss.render_page({"RBX_RING_STYLE": "alice"}, {})
    assert '<option value="alice" selected>' in page and "разноцветное" in page


def test_timezone_on_the_page():
    """23.12: пояс выбирается на странице. Чужая строка не сохраняется; поля нет — прежний пояс остаётся."""
    base = {"wake": "игорёк", "volume": "230", "led": "60", "voice": ""}
    assert ss.check_settings({**base, "tz": "YEKT-5"})["RBX_TZ"] == "YEKT-5"
    assert "RBX_TZ" not in ss.check_settings(base)
    assert "RBX_TZ" not in ss.check_settings({**base, "tz": ""})
    with pytest.raises(ValueError, match="часовой пояс"):
        ss.check_settings({**base, "tz": "Europe/Moscow"})  # базы поясов на колонке нет — было бы UTC молча
    assert '<option value="MSK-3" selected>Москва (UTC+3)</option>' in ss.render_page({}, {})
    assert '<option value="YEKT-5" selected>' in ss.render_page({"RBX_TZ": "YEKT-5"}, {})


def test_place_for_the_weather():
    """Город вписывают на странице, а не вписан — это первый город её часового пояса."""
    base = {"wake": "игорёк", "volume": "230", "led": "60", "voice": ""}
    assert ss.check_settings({**base, "place": "  Нижний   Новгород "})["RBX_PLACE"] == "Нижний Новгород"
    assert ss.check_settings({**base, "place": ""})["RBX_PLACE"] == "" and "RBX_PLACE" not in ss.check_settings(base)
    for settings, place in (({}, "Москва"), ({"RBX_TZ": "KRAT-7"}, "Новосибирск"), ({"RBX_TZ": "IST-5:30"}, "Москва"),
                            ({"RBX_TZ": "SAMT-4", "RBX_PLACE": "Ижевск"}, "Ижевск"), ({"RBX_TZ": "SAMT-4"}, "Самара")):
        assert ss.home_place(settings) == place
    page = ss.render_page({"RBX_TZ": "SAMT-4", "RBX_PLACE": 'Ижевск"'}, {})
    assert "пусто — Самара" in page and 'value="Ижевск&quot;"' in page


def test_new_years_eve_on_the_page():
    """Как встречать Новый год, выбирают и здесь; не выбирали — колонка молчит."""
    base = {"wake": "игорёк", "volume": "230", "led": "60", "voice": ""}
    assert ss.check_settings({**base, "midnight": "loud"})["RBX_NEW_YEAR"] == "loud"
    assert "RBX_NEW_YEAR" not in ss.check_settings(base)
    with pytest.raises(ValueError, match="Новый год"):
        ss.check_settings({**base, "midnight": "fireworks"})
    assert '<option value="off" selected>молчать</option>' in ss.render_page({}, {})
    assert '<option value="loud" selected>' in ss.render_page({"RBX_NEW_YEAR": "loud"}, {})


def test_timezone_written_by_hand_survives_the_page():
    """Пояса нет в списке — страница показывает его первым с пустым значением, и «Сохранить» его не меняет."""
    page = ss.render_page({"RBX_TZ": "IST-5:30"}, {})
    select = re.search(r'<select name="tz">(.*?)</select>', page, re.S).group(1)
    assert select.startswith('<option value="" selected>IST-5:30, вписан руками</option>')
    assert select.count(" selected>") == 1


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="на Windows нет tzset")
def test_timezone_strings_mean_what_the_page_says(monkeypatch):
    """Знак в строке POSIX обратный: «Екатеринбург (UTC+5)» — это плюс пять часов, а не минус."""
    winter = 1798027200  # 2026-12-23 12:00 UTC
    try:
        for zone, label in ss.TIMEZONES.items():
            monkeypatch.setenv("TZ", zone)
            time.tzset()
            hours = int(re.search(r"UTC\+(\d+)", label).group(1))
            assert time.localtime(winter).tm_gmtoff == hours * 3600, label
    finally:
        monkeypatch.undo()
        time.tzset()


def test_voice_on_the_page_is_the_one_that_speaks(tmp_path, monkeypatch):
    """Голос выбрали словами, а на странице его не было: она показывала «по умолчанию», и любое «Сохранить» меняло
    голос. Теперь он там есть всегда, чужого же не выбрать."""
    import asyncio

    server = _server(tmp_path, voices={"English_Jovialman": "Весельчак"})

    async def no_wifi():
        return {}

    monkeypatch.setattr(server, "_wifi_info", no_wifi)
    for voice, name in (("English_Jovialman", "Весельчак"), ("", "по умолчанию"), ("female-shaonv", "female-shaonv")):
        monkeypatch.setenv("RBX_VOICE", voice)
        server.settings_path.unlink(missing_ok=True)
        assert f'<option value="{voice}" selected>{name}</option>' in asyncio.run(server._page())
        assert server._save({**_FORM, "voice": voice}) == "Сохранено."
    with pytest.raises(ValueError):
        server._save({**_FORM, "voice": "Hacker"})
    assert ss.load_settings(server.settings_path)["RBX_VOICE"] == "female-shaonv"


@pytest.mark.parametrize("form", [
    {"wake": "", "volume": "230", "led": "60", "voice": ""},
    {"wake": "игорёк", "volume": "999", "led": "60", "voice": ""},
    {"wake": "игорёк", "volume": "230", "led": "x", "voice": ""},
    {"wake": "игорёк", "volume": "230", "led": "60", "voice": "Hacker"},
    {"wake": "игорёк", "volume": "230", "led": "60", "voice": "Jovialman"},
])
def test_check_settings_rejects(form):
    with pytest.raises(ValueError):
        ss.check_settings(form)


def test_update_env_keeps_other_keys_and_skips_blank(tmp_path):
    env = tmp_path / ".env"
    env.write_text("MINIMAX_API_KEY=old\nJEV_MODEL=x\n", encoding="utf-8")
    changed = ss.update_env(env, {"MINIMAX_API_KEY": "new", "DEEPSEEK_API_KEY": " ", "EVIL": "1"})
    assert changed == ["MINIMAX_API_KEY"]
    assert ss.read_env(env) == {"MINIMAX_API_KEY": "new", "JEV_MODEL": "x"}


def test_page_never_shows_full_keys():
    page = ss.render_page({"RBX_WAKE": "игорёк"}, {"DEEPSEEK_API_KEY": "sk-abcdef123456"})
    assert "sk-abcdef123456" not in page and "…3456" in page


def test_prompts_own_copy_and_reset(tmp_path):
    p = ss.Prompts(tmp_path / "own", default_persona="You are Игорёк.\n\nХарактер.\n")
    assert p.persona() == "You are Игорёк.\n\nХарактер.\n" and not p.is_own()
    p.save("You are Колян.\r\n\r\nБолтливый.\r\n", "Говори коротко.", reset=False)
    assert p.is_own() and p.persona() == "You are Колян.\n\nБолтливый.\n"
    assert p.extra() == "Говори коротко."
    patched = p.system_patch(facts="- IP: 10.1.1.13.\n")("SYSTEM")
    assert patched.startswith("SYSTEM") and "STATION" in patched and "Говори коротко." in patched
    assert "DEVICE FACTS" in patched and "10.1.1.13" in patched
    p.save("anything", "", reset=True)
    assert not p.is_own() and p.persona() == "You are Игорёк.\n\nХарактер.\n"


def test_prompt_does_not_ask_for_a_face(tmp_path):
    """Лица у колонки нет: из основы ядра и из персоны уходит ровно предложение о нём, соседние остаются."""
    base = ("- A performance goes in `perform`. Emotions and gestures go in the same command\n"
            "  (`expression`). A sound is an action.\n" + ss.DEFAULT_PERSONA)
    patched = ss.Prompts(tmp_path).system_patch()(base)
    assert "expression" not in patched
    assert patched.startswith("- A performance goes in `perform`. A sound is an action.\n")
    assert "call yourself «Игорёк».\n- Roleplay" in patched


def test_a_joke_is_as_long_as_it_is(tmp_path):
    """«Упор упал» — и конец: сколько кусков в анекдоте, решает анекдот. Сказке длину оставляем."""
    rule = "- Asked to tell a joke — perform it, in `perform` (joke ≥ 4 segments, story 5–7, poem one per stanza)."
    assert "(story 5–7, poem one per stanza)" in ss.Prompts(tmp_path).system_patch()(rule)


def test_prompt_equal_to_factory_keeps_no_copy(tmp_path):
    p = ss.Prompts(tmp_path / "own", default_persona="base\n\ncharacter\n")
    p.save("base\n\ncharacter\n", "", reset=False)
    assert not p.is_own()


def test_empty_persona_without_reset_is_refused(tmp_path):
    with pytest.raises(ValueError):
        ss.Prompts(tmp_path / "own").save("  ", "", reset=False)


def test_profile_owners_omit_motion_face_camera():
    """ADR-0160 §8 К3: срез колонки — без движения, лица и камеры; новых владельцев не добавляем."""
    assert ss.PROFILE_OWNERS == ("speech", "memory", "clock", "web", "battery")
    assert not set(MOTION_FACE_CAMERA_OWNERS) & set(ss.PROFILE_OWNERS)


def test_page_has_issue_token_but_no_update_token():
    """08.11: токен для карточек клали в поле обновлений и ломали обновления — поля обновлений на странице нет."""
    page = ss.render_page({"RBX_WAKE": "игорёк"}, {})

    assert "GH_ISSUE_TOKEN" in page
    assert "GITHUB_TOKEN" not in page
    assert "GH_ISSUE_TOKEN" in ss.KEY_NAMES and "GITHUB_TOKEN" not in ss.KEY_NAMES


def test_scan_ssids_sorted_unique_no_hidden():
    text = ("bssid / frequency / signal level / flags / ssid\n"
            "aa\t2412\t-70\t[WPA2]\tROS2\nbb\t2437\t-40\t[WPA2]\tМастерская\ncc\t2412\t-50\t[WPA2]\tROS2\n"
            "dd\t2412\t-30\t[WPA2]\t\n")
    assert ss.scan_ssids(text) == ["Мастерская", "ROS2"]


def test_log_page_masks_secrets_and_shows_newest_first(tmp_path):
    """#17: лог на странице — свежее сверху, ключи скрыты, без ?all=1 — только значимое."""
    import station_setup as ss_mod

    log = tmp_path / "station.log"
    (tmp_path / "station.log.1").write_text("09:00:00 🎤 старый прогон\n", encoding="utf-8")
    log.write_text("10:00:00 🎤 первая\nкольцо кадр\n10:00:05 ход 1 с: MINIMAX_API_KEY=sk-abcdefghijklmnopqrstu\n",
                   encoding="utf-8")
    page = ss_mod.render_log(log)

    assert page.index("ход 1 с") < page.index("первая") < page.index("старый прогон")
    assert "sk-abcdefghijklmnopqrstu" not in page and "кольцо кадр" not in page
    assert "кольцо кадр" in ss_mod.render_log(log, everything=True)


def test_log_page_keeps_provider_failure_line_by_default(tmp_path):
    """#29: вид «только значимое» не прячет строку, по которой видно, почему ход закрылся фразой."""
    import station_setup as ss_mod

    log = tmp_path / "station.log"
    log.write_text("19:09:01 🧭 [turn-v2] провайдер не ответил: -: ProviderError: 402 turn=abc\n"
                   "19:09:01 ⏱ [provider_latency] provider=- kind=llm latency_ms=1470 status=error\n"
                   "19:09:01    ядро: violation fields_dropped\n"
                   "19:09:01 🔎 LLM RESPONSE: content='' finish=None\n"
                   "19:09:01 кольцо кадр\n", encoding="utf-8")
    page = ss_mod.render_log(log)

    assert "🧭 [turn-v2] провайдер не ответил" in page
    assert "⏱ [provider_latency]" in page and "ядро:" in page and "🔎 LLM RESPONSE" in page
    assert "кольцо кадр" not in page
# ---------------------------------------------------------------- «Завести баг» (#30)


_BUG_LOG = (
    "18:47:12 🎤 4.2 с → STT yandex 1.42 с: «открой дверь пожалуйста»  🔑 kws igorek 0.99\n"
    "18:47:12 🔎 LLM REQUEST START provider=deepseek DEEPSEEK_API_KEY=sk-supersecretkeyvalue1\n"
    "18:49:03 🧭 [turn-v2] провайдер не ответил: timeout\n"
    "18:49:03 ⏱ [provider_latency] provider=deepseek status=error\n"
    "18:49:07 ход 3.53 с: ['ответ колонки']\n"
    "18:49:07 ядро: violation=bad_command\n"
    "18:49:12 🔊 синтез: «Что-то я долго думаю — повтори, пожалуйста.»\n"
    "18:49:20 chat_id=123456789 пользователь сказал «привет»\n"
    "кольцо кадр 5\n"
)


def _bug_log(tmp_path):
    log = tmp_path / "station.log"
    (tmp_path / "station.log.1").write_text("09:00:00 🎤 старый прогон: «старая реплика»\n", encoding="utf-8")
    log.write_text(_BUG_LOG, encoding="utf-8")
    return log


def test_log_page_has_bug_button():
    """#30: на /log кнопка «Завести баг» рядом с переключателем вида."""
    page = ss.render_log(Path("/no/such.log"))

    assert 'href="/bug"' in page and "Завести баг" in page
    assert page.index("Завести баг") > page.index("все строки")


def test_bug_preview_shows_exactly_what_will_be_sent(tmp_path):
    """Предпросмотр — ровно текст черновика, и сам по себе ничего не публикует (это GET-форма)."""
    log = _bug_log(tmp_path)
    title, body = ss.bug_draft(log, tmp_path)
    page = ss.render_bug(title, body, everything=False)

    assert "Завести баг" in page and 'method="post" action="/bug"' in page
    assert title in page and "версия ядра" in page
    assert "sk-supersecretkeyvalue1" not in page and "открой дверь пожалуйста" not in page
    assert "полный лог" in page


def test_without_a_token_the_bug_goes_by_hand(tmp_path):
    """31.12, чужая колонка: токена нет — кнопка открывает GitHub с этим же текстом, и в ссылку он помещается."""
    import asyncio

    import station_report

    log = _bug_log(tmp_path)
    log.write_text(_BUG_LOG + "18:50:00 ⚙ настройки сохранены\n" * 300, encoding="utf-8")
    server = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, lambda *a: None,
                               base=tmp_path, log_path=log, token=lambda: "")
    status, page = asyncio.run(server._handle("GET", "/bug", b""))
    title, body = ss.bug_draft(log, tmp_path, by_hand=True)

    assert status == "200 OK" and 'method="get" action="https://github.com/krikz/rob_box_station/issues/new"' in page
    assert 'action="/bug"><label class="check">' in page and 'name="all" value="0"' not in page  # галочка — своя форма
    assert title in page and body.count("⚙") > 5 and len(station_report.link(title, body)) <= station_report.LINK_MOST


def test_bug_draft_strips_secrets_and_speech(tmp_path, monkeypatch):
    """Черновик по умолчанию: только служебные строки, ключи и реплики вырезаны, версии на месте."""
    log = _bug_log(tmp_path)
    (tmp_path / "VERSION").write_text("v0.7.10\n", encoding="utf-8")
    monkeypatch.setattr(ss, "station_version", lambda repo=None: "station-test")

    title, body = ss.bug_draft(log, tmp_path)

    assert title.startswith("Колонка: ")
    assert "v0.7.10" in body and "station-test" in body
    assert "sk-supersecretkeyvalue1" not in body and "DEEPSEEK_API_KEY=***" in body
    assert "открой дверь пожалуйста" not in body and "старая реплика" not in body
    assert "123456789" not in body  # строка с chat_id не служебная — вырезана целиком
    assert "🧭" in body and "ядро:" in body and "кольцо кадр" not in body
    assert "«…»" in body


def test_bug_draft_full_log_still_masked(tmp_path, monkeypatch):
    """Полный лог — только по явной галочке, и всё равно после маскировки."""
    log = _bug_log(tmp_path)
    monkeypatch.setattr(ss, "station_version", lambda repo=None: "x")

    _, body = ss.bug_draft(log, tmp_path, everything=True)

    assert "кольцо кадр" in body
    assert "sk-supersecretkeyvalue1" not in body and "открой дверь пожалуйста" not in body
    assert "123456789" not in body


def test_file_bug_posts_and_returns_link(monkeypatch):
    """Подтверждение создаёт issue и возвращает номер со ссылкой."""
    sent = {}

    def fake_post(url, token, payload, timeout=20):
        sent["url"], sent["token"], sent["payload"] = url, token, payload
        return 201, {"number": 31, "html_url": "https://github.com/krikz/rob_box_station/issues/31"}

    monkeypatch.setattr("station_report._post", fake_post)
    note, url = ss.file_bug("ghp_exampletokenvalue1234567890", "Колонка: тест", "тело")

    assert sent["url"].endswith("/repos/krikz/rob_box_station/issues")
    assert sent["payload"]["title"] == "Колонка: тест"
    assert note == "Завёл баг: issue номер 31"
    assert url == "https://github.com/krikz/rob_box_station/issues/31"


def test_file_bug_shows_error_instead_of_swallowing(monkeypatch):
    """Нет токена, сеть, 4xx — честная ошибка, не тишина."""
    note, url = ss.file_bug("", "t", "b")
    assert "нет токена" in note and url == ""

    def boom(url, token, payload, timeout=20):
        raise TimeoutError("timed out")

    monkeypatch.setattr("station_report._post", boom)
    note, url = ss.file_bug("token", "t", "b")
    assert note.startswith("не смог завести баг") and "TimeoutError" in note and url == ""

    monkeypatch.setattr("station_report._post", lambda *a, **k: (401, {}))
    note, url = ss.file_bug("token", "t", "b")
    assert "401" in note and url == ""


def test_file_bug_masks_what_it_sends(monkeypatch):
    """Даже правка текста руками не протащит ключ или реплику в issue."""
    sent = {}
    monkeypatch.setattr("station_report._post",
                        lambda url, token, payload, timeout=20: sent.update(payload) or (201, {"number": 1}))

    ss.file_bug("token", "Колонка: ключ", "DEEPSEEK_API_KEY=sk-leakvalue1234567890\nчеловек: «секретная реплика»")

    assert "sk-leakvalue1234567890" not in sent["body"] and "секретная реплика" not in sent["body"]


def test_bug_page_preview_publishes_nothing(tmp_path):
    """GET /bug собирает черновик и не трогает сеть."""
    import asyncio

    log = _bug_log(tmp_path)
    server = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, lambda *a: None,
                               base=tmp_path, log_path=log, token=lambda: "should-not-be-used")

    status, page = asyncio.run(server._handle("GET", "/bug", b""))

    assert status == "200 OK" and "Завести баг" in page and 'method="post"' in page
    assert "sk-supersecretkeyvalue1" not in page and "should-not-be-used" not in page


def test_bug_page_shows_api_error(tmp_path, monkeypatch):
    """POST /bug: ошибка GitHub показывается на странице, а не глотается."""
    import asyncio

    monkeypatch.setattr("station_report._post", lambda *a, **k: (403, {}))
    server = ss.SettingsServer(tmp_path / "s.json", tmp_path / ".env", ss.Auth(), lambda *a: None, lambda *a: None,
                               base=tmp_path, log_path=_bug_log(tmp_path), token=lambda: "tok")

    status, page = asyncio.run(server._handle("POST", "/bug", "title=Колонка:+тест&body=текст+лога".encode()))

    assert status == "200 OK"
    assert "не смог завести баг" in page and "403" in page


def test_bug_lines_mask_user_dump_in_single_quotes(tmp_path):
    """#30: дамп запроса LLM ``[N] user: '…'`` — речь человека в одинарных кавычках; вырезается и в полном логе."""
    log = tmp_path / "station.log"
    log.write_text(
        "18:49:03 🔎 LLM REQUEST START\n"
        "  [1] user: '<system_context>\\n\\nсекретная реплика человека'\n"
        "  [2] assistant: 'фраза колонки остаётся'\n"
        "18:49:07 ход 4.01 с: ['ответ колонки']\n",
        encoding="utf-8")

    lines = ss.bug_lines(log, everything=True)

    text = "\n".join(lines)
    assert "секретная реплика человека" not in text
    assert "[1] user: '<…>'" in text
    assert "[2] assistant: 'фраза колонки остаётся'" in text
    assert "ход 4.01 с: ['ответ колонки']" in text


def test_file_bug_masks_user_dump(monkeypatch):
    """Тот же путь на отправке: правка текста руками не протащит дамп ``[N] user:`` в issue."""
    sent = {}
    monkeypatch.setattr("station_report._post",
                        lambda url, token, payload, timeout=20: sent.update(payload) or (201, {"number": 1}))

    ss.file_bug("token", "Колонка: тест", "  [3] user: '[говорит: голос без имени, запомнен] секретная реплика'")

    assert "секретная реплика" not in sent["body"]
    assert "[3] user: '<…>'" in sent["body"]


def test_bug_hold_threshold_is_twenty_seconds():
    """Удержание заводит баг с порога, не раньше: 19 с — нет, 20 с — да. Порог — константа, дефолт 20."""
    assert ss.BUG_HOLD_S == 20.0

    assert ss.bug_hold_reached(19.0, 20.0) is False
    assert ss.bug_hold_reached(19.999, 20.0) is False
    assert ss.bug_hold_reached(20.0, 20.0) is True
    assert ss.bug_hold_reached(25.0, 20.0) is True


def test_hold_files_same_bug_with_log_tail_and_no_speech(tmp_path, monkeypatch):
    """Удержание идёт тем же file_bug: хвост лога в теле, реплики и дамп ``[N] user:`` вырезаны."""
    log = _bug_log(tmp_path)
    log.write_text(
        log.read_text(encoding="utf-8")
        + "18:49:30 🔎 LLM REQUEST START\n"
        + "18:49:30 🔎 [1] user: '<system_context> секретная реплика человека'\n"
        + "  [2] assistant: 'фраза колонки остаётся'\n"
        + "18:49:31 🧭 [turn-v2] провайдер не ответил\n",
        encoding="utf-8")
    (tmp_path / "VERSION").write_text("v0.7.10\n", encoding="utf-8")
    monkeypatch.setattr(ss, "station_version", lambda repo=None: "station-test")
    sent = {}
    monkeypatch.setattr("station_report._post",
                        lambda url, token, payload, timeout=20: sent.update(payload) or (201, {"number": 40}))

    note, url = ss.file_bug_from_hold(log, tmp_path, "token")

    assert note == "Завёл баг: issue номер 40"
    body = sent["body"]
    assert "удержанием кнопки" in body and "v0.7.10" in body and "station-test" in body
    assert "🧭" in body  # хвост лога на момент удержания — в теле
    assert "секретная реплика человека" not in body and "[1] user: '<…>'" in body
    assert "открой дверь пожалуйста" not in body and "sk-supersecretkeyvalue1" not in body
    assert "кольцо кадр" not in body  # полный лог в удержании не уходит, только служебные строки


def test_log_page_hold_does_not_fire_before_threshold():
    """Короткое нажатие остаётся ссылкой на предпросмотр; страница шлёт POST только на пороге."""
    page = ss.render_log(Path("/no/such.log"))

    assert 'href="/bug"' in page and 'id="bugbtn"' in page
    assert 'fetch("/bug/hold"' in page
    assert f"var hold={ss.BUG_HOLD_S:.0f}*1000" in page
    assert "if(k>=1 && !fired)" in page  # до порога (k<1) запрос не уходит


# ---------------------------------------------------------------- защита страницы (ревью 07.12)


@pytest.mark.parametrize("word", ["[друг", "'эй", '"эй"', "эй: ты", "#бро", "эй!"])
def test_check_settings_rejects_wake_with_punctuation(word):
    """Скобка, кавычка, двоеточие в вейке — опечатка: такого слова STT не выдаст. Отказ словами, а не «сохранено»."""
    with pytest.raises(ValueError, match="лишние знаки"):
        ss.check_settings({"wake": f"игорёк, {word}", "volume": "230", "led": "60", "voice": ""})


def test_update_env_refuses_line_break_in_key(tmp_path):
    """Значение ключа — одна строка ``.env``: перенос внутри вписывал вторую, чужую переменную."""
    env = tmp_path / ".env"
    env.write_text("DEEPSEEK_API_KEY=old\n", encoding="utf-8")

    for value in ("sk-new\nHTTPS_PROXY=http://10.1.1.99:8080", "sk-new\rX=1", "sk\x00new"):
        with pytest.raises(ValueError, match="перенос строки"):
            ss.update_env(env, {"DEEPSEEK_API_KEY": value})

    assert env.read_text(encoding="utf-8") == "DEEPSEEK_API_KEY=old\n"
    assert ss.update_env(env, {"DEEPSEEK_API_KEY": "  sk-new  "}) == ["DEEPSEEK_API_KEY"]  # пробелы по краям — не беда
    assert ss.read_env(env) == {"DEEPSEEK_API_KEY": "sk-new"}


_FORM = {"wake": "игорёк", "volume": "200", "led": "60", "voice": "", "ring": "color"}


def _server(tmp_path, saved=None, token="tok", voices=None):
    return ss.SettingsServer(tmp_path / "settings.json", tmp_path / ".env", ss.Auth(),
                             lambda new, keys: (saved if saved is not None else []).append((new, keys)),
                             lambda *a: None, base=tmp_path, log_path=_bug_log(tmp_path), token=lambda: token,
                             voices=voices)


def test_page_shows_the_timezone_in_force(tmp_path, monkeypatch):
    """Пояс не выбирали: страница показывает тот, что в силе у хоста (``RBX_TZ`` окружения), а не первый в списке."""
    import asyncio

    monkeypatch.setenv("RBX_TZ", "YEKT-5")
    server = _server(tmp_path)

    async def no_wifi():
        return {}

    monkeypatch.setattr(server, "_wifi_info", no_wifi)
    assert '<option value="YEKT-5" selected>' in asyncio.run(server._page())


def test_save_keeps_settings_that_are_not_in_the_form(tmp_path):
    """«Сохранить» дополняет ``settings.json``: настройки, которых нет в форме, остаются (раньше стирались)."""
    import json

    saved = []
    server = _server(tmp_path, saved)
    server.settings_path.write_text(json.dumps({"RBX_WAKE": "старый", "RBX_STT_HEDGE_S": "6",
                                                "ROBBOX_LLM_PROVIDERS": "deepseek"}), encoding="utf-8")

    assert server._save(dict(_FORM)) == "Сохранено."

    data = json.loads(server.settings_path.read_text(encoding="utf-8"))
    assert data["RBX_STT_HEDGE_S"] == "6" and data["ROBBOX_LLM_PROVIDERS"] == "deepseek"
    assert data["RBX_WAKE"] == "игорёк" and data["RBX_VOLUME"] == "200"
    assert saved == [(ss.check_settings(_FORM), [])]  # хосту уходят только поля формы, как раньше


def test_save_with_bad_key_changes_nothing(tmp_path):
    """Негодный ключ отклоняется ДО записи: ни настройки, ни ``.env`` не сохраняются наполовину."""
    saved = []
    server = _server(tmp_path, saved)
    server.settings_path.write_text('{"RBX_WAKE": "старый"}', encoding="utf-8")
    server.env_path.write_text("DEEPSEEK_API_KEY=old\n", encoding="utf-8")

    with pytest.raises(ValueError):
        server._save({**_FORM, "DEEPSEEK_API_KEY": "sk-new\nRBX_UPDATE_REPO=evil/repo"})

    assert server.settings_path.read_text(encoding="utf-8") == '{"RBX_WAKE": "старый"}'
    assert server.env_path.read_text(encoding="utf-8") == "DEEPSEEK_API_KEY=old\n" and saved == []


@pytest.mark.parametrize("code, status, kept", [(401, "400", "old"), (200, "200", "sk-new"), (0, "200", "sk-new")],
                         ids=["не узнали", "подошёл", "облако молчит"])
def test_a_key_is_shown_to_its_cloud_first(tmp_path, monkeypatch, code, status, kept):
    """С негодным ключом колонка перезапускалась и замолкала. Теперь его не берёт сама страница — и говорит почему."""
    import asyncio

    monkeypatch.setattr(ss.station_keys, "_ask", lambda *question: code)
    saved = []
    server = _server(tmp_path, saved)
    server.env_path.write_text("MINIMAX_API_KEY=old\n", encoding="utf-8")
    server.auth.grant()

    async def no_wifi():
        return {}

    monkeypatch.setattr(server, "_wifi_info", no_wifi)
    form = ss.urllib.parse.urlencode({**_FORM, "MINIMAX_API_KEY": "sk-new"}).encode()
    answer, page = asyncio.run(server._handle("POST", "/save", form))
    assert answer.startswith(status) and ss.read_env(server.env_path) == {"MINIMAX_API_KEY": kept}
    assert ("Не сохранено: MiniMax этот ключ не узнаёт" in page) is (not saved) is (code == 401)


def test_a_clean_speaker_asks_for_a_key_first():
    """Чужой человек открывает страницу впервые: сперва — какой ключ, что он даёт и где его взять."""
    fresh, known = ss.render_page({}, {}), ss.render_page({}, {"MINIMAX_API_KEY": "sk-1234567890"})
    assert fresh.index("Хватит одного, MiniMax") < fresh.index("MINIMAX_API_KEY") < fresh.index("Основное")
    assert known.index("Основное") < known.index("MINIMAX_API_KEY") and "Привет!" not in known
    for page in (fresh, known):
        assert [page.count(f'name="{name}"') for name in ss.KEY_NAMES] == [1] * len(ss.KEY_NAMES)
        assert "MINIMAX_GROUP_ID" not in page and "JEV" not in page


@pytest.mark.parametrize("headers, foreign", [
    (None, False),
    ({}, False),
    ({"host": "10.1.1.13:8080"}, False),  # не браузер или браузер без Origin — решают окно кнопки и пауза
    ({"host": "10.1.1.13:8080", "origin": "http://10.1.1.13:8080"}, False),
    ({"host": "Igorek.local:8080", "origin": "http://igorek.local:8080"}, False),
    ({"host": "10.1.1.13:8080", "origin": "http://evil.example"}, True),
    ({"host": "10.1.1.13:8080", "origin": "http://10.1.1.13"}, True),  # другой порт — другой сайт
    ({"host": "10.1.1.13:8080", "origin": "null"}, True),
    ({"origin": "http://10.1.1.13:8080"}, True),
])
def test_foreign_origin(headers, foreign):
    assert ss.foreign_origin(headers) is foreign


def test_post_from_foreign_page_is_refused(tmp_path, monkeypatch):
    """Страница другого сайта в браузере человека из той же сети не заводит баг и не меняет настройки."""
    import asyncio

    posts = []
    monkeypatch.setattr("station_report._post", lambda *a, **k: posts.append(a) or (201, {"number": 7}))
    server = _server(tmp_path)
    server.auth.grant()  # даже в открытое окно кнопки
    foreign = {"host": "10.1.1.13:8080", "origin": "http://evil.example"}

    for target, body in (("/bug/hold", b""), ("/bug", "title=x&body=y".encode()), ("/save", b"wake=x"),
                         ("/prompt", b"persona=x"), ("/wifi", b"ssid=x")):
        status, _page = asyncio.run(server._handle("POST", target, body, foreign))
        assert status == "403 Forbidden", target
    assert posts == [] and not server.settings_path.exists()

    own = {"host": "10.1.1.13:8080", "origin": "http://10.1.1.13:8080"}
    status, text = asyncio.run(server._handle("POST", "/bug/hold", b"", own))
    assert status == "200 OK" and "issue номер 7" in text and len(posts) == 1


def test_bug_from_page_is_not_filed_more_often_than_the_pause(tmp_path, monkeypatch):
    """Со страницы баг заводится без кнопки колонки (issue #30), но не чаще паузы жалоб — иначе любой в сети
    заводил бы issue в публичном репозитории подряд."""
    import asyncio

    posts = []
    monkeypatch.setattr("station_report._post", lambda *a, **k: posts.append(a) or (201, {"number": len(posts)}))
    monkeypatch.setattr(ss, "station_version", lambda repo=None: "station-test")
    server = _server(tmp_path)

    first = asyncio.run(server._handle("POST", "/bug/hold", b""))
    second = asyncio.run(server._handle("POST", "/bug/hold", b""))
    third = asyncio.run(server._handle("POST", "/bug", "title=Колонка:+тест&body=текст".encode()))

    assert first[0] == "200 OK" and len(posts) == 1
    assert second[0] == "429 Too Many Requests" and "подожди" in second[1]
    assert third[0] == "429 Too Many Requests" and "подожди" in third[1]
    assert len(posts) == 1

    server._bug_at -= 3600  # пауза прошла
    assert asyncio.run(server._handle("POST", "/bug/hold", b""))[0] == "200 OK" and len(posts) == 2


def test_failed_bug_does_not_start_the_pause(tmp_path, monkeypatch):
    """GitHub отказал — ничего не опубликовано, человек может сразу повторить."""
    import asyncio

    answers = [(502, {}), (201, {"number": 9})]
    monkeypatch.setattr("station_report._post", lambda *a, **k: answers.pop(0))
    server = _server(tmp_path)

    assert asyncio.run(server._handle("POST", "/bug/hold", b""))[0] == "502 Bad Gateway"
    assert asyncio.run(server._handle("POST", "/bug/hold", b""))[0] == "200 OK"


def test_factory_persona_file_is_not_own(tmp_path):
    """``install.sh`` кладёт заводскую персону файлом. Файл с заводским текстом — не «своя»: иначе лог и страница
    пишут «персона своя (правлена здесь)» на колонке, где её никто не трогал."""
    prompts = ss.Prompts(tmp_path)
    assert prompts.is_own() is False  # файла нет
    (tmp_path / ss.Prompts.PERSONA).write_text(ss.DEFAULT_PERSONA + "\n", encoding="utf-8")
    assert prompts.is_own() is False and "заводская колонки" in ss.render_page({}, {}, prompts=prompts)
    (tmp_path / ss.Prompts.PERSONA).write_text("You are Вася.\n\n- Говори коротко.\n", encoding="utf-8")
    assert prompts.is_own() is True and "своя (правлена здесь)" in ss.render_page({}, {}, prompts=prompts)


def test_repo_persona_file_is_the_factory_one():
    """Файл, который ставит ``install.sh``, и заводская персона в коде — один текст; разойдутся — нетронутая колонка
    снова станет «своей»."""
    shipped = (Path(__file__).resolve().parents[1] / "prompts" / "persona.txt").read_text(encoding="utf-8")
    assert shipped.strip() == ss.DEFAULT_PERSONA.strip()


def test_log_page_is_rendered_off_the_event_loop(tmp_path, monkeypatch):
    """Страница лога читает оба файла целиком и обновляется каждые 10 с — в потоке, а не в цикле событий."""
    import asyncio
    import threading

    seen = []

    def render(path, everything=False):
        seen.append(threading.current_thread())
        return "ok"

    monkeypatch.setattr(ss, "render_log", render)
    server = _server(tmp_path)

    assert asyncio.run(server._handle("GET", "/log?all=1", b"")) == ("200 OK", "ok")
    assert seen and seen[0] is not threading.main_thread()


@pytest.mark.parametrize("breaks", ["пока спрашивали", "пока отвечали"])
def test_page_closed_halfway_is_not_a_crash(tmp_path, breaks):
    """В машине связь рвётся посреди страницы: 30.12 каждый такой обрыв клал в журнал двадцать строк ошибки."""
    import asyncio

    closed = []

    class _Line:
        async def readuntil(self, _end: bytes) -> bytes:
            if breaks == "пока спрашивали":
                raise ConnectionResetError
            return b"GET /log HTTP/1.0\r\n\r\n"

        def get_extra_info(self, _what: str) -> tuple:
            return "10.0.0.2", 5000

        def write(self, data: bytes) -> None:
            pass

        async def drain(self) -> None:
            raise ConnectionResetError

        def close(self) -> None:
            closed.append(True)

    line = _Line()
    asyncio.run(_server(tmp_path)._client(line, line))
    assert closed == [True]


# ---------------------------------------------------------------- смена сети Wi-Fi


class _Wpa:
    """``wpa_cli`` и эфир вокруг: ``around`` — сети рядом и их пароли, ``saved`` — записанные в колонку. Русские имена
    печатает кодами, как настоящий."""

    def __init__(self, around: dict, saved: dict) -> None:
        self.around, self.now, self.kept = around, 1000.0, None
        self.nets = {str(number): {"ssid": name, "psk": password, "priority": "0", "on": True}
                     for number, (name, password) in enumerate(saved.items())}

    async def __call__(self, *args) -> str:
        do, rest = args[0], args[1:]
        return getattr(self, f"_{do}", lambda *rest: "OK")(*rest) or "OK"

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    def names(self) -> list:
        return [net["ssid"] for net in self.nets.values() if net["on"]]

    @staticmethod
    def _coded(name: str) -> str:
        return "".join(chr(byte) if 32 <= byte < 127 else f"\\x{byte:02x}" for byte in name.encode("utf-8"))

    def _list_networks(self):
        return "\n".join(["network id / ssid / bssid / flags",
                          *(f"{nid}\t{self._coded(net['ssid'])}\tany\t" for nid, net in self.nets.items())])

    def _get_network(self, nid, name):
        return self.nets[nid][name]

    def _add_network(self):
        nid = str(max(map(int, self.nets), default=-1) + 1)
        self.nets[nid] = {"ssid": "", "psk": "", "priority": "0", "on": False}
        return nid

    def _set_network(self, nid, name, value):
        coded = name == "ssid" and not value.startswith('"')
        self.nets[nid][name] = bytes.fromhex(value).decode("utf-8") if coded else value.strip('"')

    def _select_network(self, nid):
        for other, net in self.nets.items():
            net["on"] = other == nid

    def _enable_network(self, _all):
        for net in self.nets.values():
            net["on"] = True

    def _remove_network(self, nid):
        del self.nets[nid]

    def _save_config(self):
        """Имя не из латиницы в файле — тоже кодом, а у сети, которую подправила Алиса, — точка доступа."""
        self.kept = self.names()
        ss.WPA_CONF.write_text("ctrl_interface=/var/run/wpa_supplicant\nupdate_config=1\n" + "".join(
            "\nnetwork={\n\tssid=" + (f'"{net["ssid"]}"' if net["ssid"].isascii() else net["ssid"].encode().hex())
            + f'\n\tbssid=a6:de:35:f5:9b:e8\n\tpsk="{net["psk"]}"\n\tpriority={net["priority"]}\n}}\n'
            for net in self.nets.values()), encoding="utf-8")

    def _scan_results(self):
        return "\n".join(["bssid / frequency / signal level / flags / ssid",
                          *(f"aa\t2412\t-50\t[WPA2]\t{self._coded(name)}" for name in self.around)])

    def _status(self):
        joined = [net for net in self.nets.values() if net["on"] and self.around.get(net["ssid"]) == net["psk"]]
        if not joined:
            return "wpa_state=SCANNING"
        name = max(joined, key=lambda net: int(net["priority"]))["ssid"]
        return f"ssid={self._coded(name)}\nwpa_state=COMPLETED\nip_address=10.0.0.{len(name)}"


@pytest.fixture
def air(monkeypatch, tmp_path):
    """Эфир: ``air(рядом, записано)`` — ``_Wpa`` вместо ``wpa_cli``, время в нём своё."""
    monkeypatch.setattr(ss, "WPA_CONF", tmp_path / "wpa_supplicant.conf")
    monkeypatch.setattr(ss, "NETWORKS", tmp_path / "networks.conf")

    def make(around: dict, saved: dict) -> _Wpa:
        wpa = _Wpa(around, saved)
        monkeypatch.setattr(ss, "wpa", wpa)
        monkeypatch.setattr(ss.asyncio, "sleep", wpa.sleep)
        monkeypatch.setattr(ss, "steady", lambda: wpa.now)
        return wpa
    return make


def _join(ssid: str, password: str) -> tuple:
    return asyncio.run(ss.connect_wifi(ssid, password, lambda line: None))


@pytest.mark.parametrize("printed, name", [
    (r"\xd0\x94\xd0\xbe\xd0\xbc", "Дом"), ("ROS2", "ROS2"), (r"a\\b \"c\"", 'a\\b "c"'), (r"\xd0", "\ufffd"), ("", "")])
def test_name_of_a_network_as_wpa_cli_prints_it(printed, name):
    assert ss.wpa_name(printed) == name


def test_russian_network_is_recognised(air):
    """До 27.12 колонка подключалась к «Мастерской», не узнавала её и через полминуты удаляла."""
    wpa = air({"ROS2": "password1", "Мастерская": "secret123"}, {"ROS2": "password1"})
    assert _join("Мастерская", "secret123") == (ss.JOINED, "10.0.0.10")
    assert wpa.names() == wpa.kept == ["ROS2", "Мастерская"]  # прежняя остаётся: вернётся домой — подключится сама
    assert _join("Мастерская", "secret123") == (ss.JOINED, "10.0.0.10") and len(wpa.nets) == 2
    assert sorted(ss.scan_ssids(wpa._scan_results())) == ["ROS2", "Мастерская"]


def test_wrong_password_is_forgotten_and_the_old_network_is_back(air):
    wpa = air({"ROS2": "password1", "Кафе": "secret123"}, {"ROS2": "password1"})
    assert _join("Кафе", "wrong-one") == (ss.REFUSED, "")
    assert wpa.names() == ["ROS2"] and ss.wpa_status(wpa._status())["ssid"] == "ROS2"


def test_network_of_the_new_place_is_written_down_at_home(air):
    """Рядом её нет — не ошибка: колонку унесут, и она подключится сама."""
    wpa = air({"ROS2": "password1"}, {"ROS2": "password1", "Дача": "old-password"})
    assert _join("Дача", "secret123") == (ss.LATER, "")
    assert wpa.kept == ["ROS2", "Дача"] and ss.wpa_status(wpa._status())["ssid"] == "ROS2"
    wpa.around = {"Дача": "secret123"}
    assert ss.wpa_status(wpa._status())["ssid"] == "Дача"


def _started(wpa: _Wpa, wiped: tuple = ()) -> list:
    """Включили в розетку: родная Алиса стёрла сети, которых не услышала, и её заглушили. Ответ — журнал."""
    log: list = []
    wpa.nets = {nid: net for nid, net in wpa.nets.items() if net["ssid"] not in wiped}
    wpa._save_config()
    asyncio.run(ss.bring_networks_back(log.append))
    return log


def test_networks_wiped_at_the_start_come_back(air):
    """27.12: Алиса при каждом включении удаляла сети, которых не слышит, и новое место приходилось вписывать снова."""
    wpa = air({"Дача": "secret123"}, {"ROS2": "password1"})
    assert _started(wpa) == [] and _join("Дача", "secret123")[0] == ss.JOINED
    log = _started(wpa, wiped=("Дача", "ROS2"))
    assert len(log) == 1 and log[0].endswith("стёрла Алиса: 2")
    assert ss.wpa_status(wpa._status())["ssid"] == "Дача" and wpa.kept == ["ROS2", "Дача"]
    assert [(net["psk"], net["priority"], net.get("bssid")) for net in wpa.nets.values()] == [
        ("password1", "0", None), ("secret123", "1", None)]  # всё как было, но без привязки к точке доступа
    assert _started(wpa) == [] and len(wpa.nets) == 2


def test_forgotten_network_does_not_come_back(air):
    wpa = air({"Кафе": "secret123"}, {"ROS2": "password1"})
    assert _join("Кафе", "wrong-one")[0] == ss.REFUSED
    assert _started(wpa) == [] and wpa.names() == ["ROS2"]


@pytest.mark.skipif(sys.platform == "win32", reason="права как в Linux")
def test_copy_of_the_networks_is_for_the_owner_only(air):
    _started(air({}, {"ROS2": "password1"}))
    assert ss.NETWORKS.stat().st_mode & 0o777 == 0o600 and "password1" in ss.NETWORKS.read_text(encoding="utf-8")


def test_nothing_to_remember_is_not_a_crash(air):
    log: list = []
    air({}, {})
    asyncio.run(ss.bring_networks_back(log.append))
    ss.remember_networks(log.append)
    assert len(log) == 1 and not ss.NETWORKS.exists()


def test_page_tells_how_the_change_of_the_network_went(tmp_path, air):
    air({"ROS2": "password1", "Кафе": "secret123"}, {"ROS2": "password1"})
    server, told = _server(tmp_path), []
    server.on_wifi = told.append
    for ssid, password, note in (("Кафе", "wrong-one", "не вышло"), ("Дача", "secret123", "Запомнила"),
                                 ("Кафе", "secret123", "подключилась, 10.0.0.4"), ("Кафе", "short", "подключилась")):
        asyncio.run(server._connect(ssid, password))
        assert note in server.wifi_last
    assert told == [ss.REFUSED, ss.LATER, ss.JOINED, ss.JOINED]  # во второй раз она уже там: пароль не нужен


class _Phone:
    """Телефон на странице improv-wifi.com: что видит в состоянии и ошибке. ``wait`` — отложенное колонкой."""

    def __init__(self, monkeypatch, wpa: _Wpa) -> None:
        self.wpa, self.seen, self.log, self.done, self.later = wpa, [], [], [], []
        self.auth = ss.Auth()
        self.improv = ss.Improv(self.auth, lambda: None, self.log.append, self.done.append)
        chars = {uuid: types.SimpleNamespace(set=lambda value, kind=kind: self.seen.append((kind, value)))
                 for kind, uuid in (("state", ss.CHAR_STATE), ("error", ss.CHAR_ERROR), ("result", ss.CHAR_RESULT))}
        self.improv._chars = chars
        monkeypatch.setattr(ss.asyncio, "get_running_loop", lambda: types.SimpleNamespace(
            call_later=lambda seconds, what: self.later.append((wpa.now + seconds, what))))

    def send(self, ssid: str, password: str) -> None:
        asyncio.run(self.improv._run(ss.CMD_WIFI, _wifi(ssid, password)))

    def pass_time(self, seconds: float) -> None:
        self.wpa.now += seconds
        due, self.later = [one for one in self.later if one[0] <= self.wpa.now], [
            one for one in self.later if one[0] > self.wpa.now]
        for _, what in due:
            what()

    def states(self) -> list:
        return [value[0] for kind, value in self.seen if kind == "state"]

    def errors(self) -> list:
        return [value[0] for kind, value in self.seen if kind == "error" and value[0]]


@pytest.fixture
def phone(monkeypatch, air) -> _Phone:
    return _Phone(monkeypatch, air({"Дом": "secret123"}, {}))


def test_wifi_from_the_phone(phone):
    phone.auth.grant()
    phone.send("Дом", "secret123")
    assert phone.states() == [ss.AUTHORIZED, ss.PROVISIONING, ss.PROVISIONED] and not phone.errors()
    assert ("result", ss.build_result(ss.CMD_WIFI, [f"http://10.0.0.3:{ss.HTTP_PORT}/"])) in phone.seen
    assert phone.done == [ss.JOINED]


def test_without_the_button_nothing_changes_and_the_log_tells(phone):
    phone.send("Дом", "secret123")
    assert phone.errors() == [ss.ERR_NOT_AUTHORIZED] and not phone.wpa.nets and "без кнопки" in phone.log[-1]


def test_mistake_in_the_password_can_be_corrected_at_once(phone):
    phone.auth.grant()
    phone.pass_time(170)
    phone.send("Дом", "wrong-one")
    assert phone.errors() == [ss.ERR_CONNECT] and phone.states()[-1] == ss.AUTHORIZED
    phone.pass_time(100)  # от нажатия прошло пять минут, но окно после неудачи — новое
    phone.send("Дом", "secret123")
    assert phone.states()[-1] == ss.PROVISIONED and phone.done == [ss.REFUSED, ss.JOINED]


def test_every_press_opens_the_window_anew(phone):
    """Минуты на имя сети и пароль с телефона мало, а второе нажатие раньше оставляло окно открытым навсегда."""
    phone.auth.grant()
    phone.pass_time(100)
    phone.auth.grant()
    phone.pass_time(100)
    assert phone.states() == [ss.AUTHORIZED]
    phone.pass_time(100)
    assert phone.states() == [ss.AUTHORIZED, ss.AUTH_REQUIRED] and not phone.later
    phone.auth.grant()
    assert phone.auth.ok() and phone.states()[-1] == ss.AUTHORIZED
    phone.pass_time(61)
    assert not phone.auth.ok() and phone.auth.ok(ss.IMPROV_S)  # страница закрылась, а Improv ещё ждёт


@pytest.mark.parametrize("taken_off", [True, False])
def test_station_shows_itself_again_after_the_phone_has_gone(phone, taken_off):
    """27.12: после отключения телефона колонки в эфире не было, хотя BlueZ считал, что реклама идёт."""
    asked = []

    class _Adverts:
        async def call_unregister_advertisement(self, path):
            asked.append(("снять", path))
            if not taken_off:
                raise RuntimeError("org.bluez.Error.DoesNotExist")

        async def call_register_advertisement(self, path, options):
            asked.append(("объявить", path))

    phone.improv._adverts = _Adverts()
    asyncio.run(phone.improv.advertise())
    assert asked == [("снять", ss.Improv.ADV), ("объявить", ss.Improv.ADV)] and len(phone.log) == (not taken_off)
