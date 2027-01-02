"""Обновление колонки: установка из архива тега, prev/ для отката, проверка места (без сети и без сторожа)."""
import contextlib
import gzip
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import types
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_update as su  # noqa: E402


ABOUT = su.Updater.about


@pytest.fixture(autouse=True)
def no_list(monkeypatch):
    """Выпуск старый, списка ``release.json`` у него нет: обо всём спрашивают API."""
    monkeypatch.setattr(su.Updater, "about", lambda self, tag="": {})


@pytest.fixture
def listed(no_list, monkeypatch):
    """А у этого — есть."""
    monkeypatch.setattr(su.Updater, "about", ABOUT)


def _tarball(files: dict, prefix: str = "krikz-rob_box_station-abc123") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"{prefix}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _updater(tmp_path, monkeypatch, raw: bytes):
    monkeypatch.setattr(su, "_get", lambda url, token, accept="": raw)
    monkeypatch.setattr(su.Updater, "_watchdog", lambda self: None)
    monkeypatch.setattr(su, "OK_MARK", tmp_path / "ok")
    return su.Updater(tmp_path, lambda: "token", lambda msg: None)


def test_install_places_scripts_keeps_prev_and_user_files(tmp_path, monkeypatch):
    (tmp_path / "station_host.py").write_text("old", encoding="utf-8")
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "persona.txt").write_text("моя персона", encoding="utf-8")
    raw = _tarball({"scripts/station_host.py": b"new", "assets/heard.raw": b"\x00\x01",
                    "prompts/persona.txt": b"repo persona", "README.md": b"x"})
    up = _updater(tmp_path, monkeypatch, raw)
    up.install("v0.2.0")
    assert (tmp_path / "station_host.py").read_text(encoding="utf-8") == "new"
    assert (tmp_path / "prev" / "station_host.py").read_text(encoding="utf-8") == "old"
    assert (tmp_path / "assets" / "heard.raw").read_bytes() == b"\x00\x01"
    assert (tmp_path / "prompts" / "persona.txt").read_text(encoding="utf-8") == "моя персона"
    assert not (tmp_path / "README.md").exists()
    assert up.current() == "v0.2.0"


def _disk(monkeypatch, base: Path, size: int) -> None:
    """Диск на столько байт: занято то, что лежит в ``base``."""
    def usage(_path):
        return types.SimpleNamespace(free=size - sum(f.stat().st_size for f in base.rglob("*") if f.is_file()))

    monkeypatch.setattr(su.shutil, "disk_usage", usage)


def test_install_refuses_without_space(tmp_path, monkeypatch):
    up = _updater(tmp_path, monkeypatch, _tarball({"scripts/station_host.py": b"new"}))
    _disk(monkeypatch, tmp_path, 1024)
    assert up.install("v0.2.0") == "Не хватает места для обновления: нужно 2 мегабайт, свободно 0."
    assert up.current() == "без версии"


def test_what_has_not_changed_needs_no_space(tmp_path, monkeypatch):
    """27.12: свободно 7,6 МБ, архив — 2,4 МБ, а требовалось втрое больше: колонка не поставила бы и правку в строку."""
    voice = os.urandom(2 * 2**20)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/voice").write_bytes(voice)
    up = _updater(tmp_path, monkeypatch, _tarball({"scripts/station_host.py": b"new", "assets/voice": voice}))
    _disk(monkeypatch, tmp_path, len(voice) + su.SPARE + 100)
    assert up.install("v0.2.0").startswith("Обновляюсь")


@pytest.mark.parametrize("spare, left", [(100, ["core.prev", "prev"]), (-100, ["core.prev"]), (-2**20 - 100, [])])
def test_the_past_makes_room_for_the_new(tmp_path, monkeypatch, spare, left):
    """Мало места — уходит прошлая версия, потом прежнее ядро: с нынешними колонка уже прожила."""
    for past in ("prev", "core.prev"):
        (tmp_path / past).mkdir()
        (tmp_path / past / "file").write_bytes(b"x" * 2**20)
    up = _updater(tmp_path, monkeypatch, b"")
    _disk(monkeypatch, tmp_path, 2 * 2**20 + 5000 + spare)
    assert up._room(5000, "prev", "core.prev") >= 5000
    assert sorted(path.name for path in tmp_path.iterdir()) == left


def test_no_room_for_the_core(tmp_path, monkeypatch):
    up, _ = _release_with_core(tmp_path, monkeypatch)
    (tmp_path / "prev").mkdir()
    (tmp_path / "prev/station_host.py").write_text("older", encoding="utf-8")
    _disk(monkeypatch, tmp_path, su.SPARE + 2000)
    monkeypatch.setattr(su, "PACKED", 1000)  # ядро в этом тесте — две строки
    assert up.install("v0.2.4") == "Не хватает места для обновления: ядру нужно 7 мегабайт."
    assert (tmp_path / "station_host.py").read_text(encoding="utf-8") == "old"
    assert (tmp_path / "prev/station_host.py").exists()  # на первом старте его ждёт сторож отката


@pytest.mark.parametrize("free, left", [(4 * 2**20, 0), (8 * 2**20, 2)])
def test_what_python_can_compile_again_makes_room_for_the_core(tmp_path, monkeypatch, free, left):
    """31.12: ядру нужно было 4,1 МБ, свободно 3,4 — и больше ни одно новое ядро на колонку бы не встало."""
    up, _ = _release_with_core(tmp_path, monkeypatch)
    compiled = [tmp_path / place / "__pycache__/x.cpython-312.pyc" for place in ("core/src", "site/openai")]
    for path in compiled:
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x" * 2**20)
    (tmp_path / "site/openai/x.py").write_text("x = 1\n", encoding="utf-8")
    _disk(monkeypatch, tmp_path, free + 2 * 2**20 + 1000)
    monkeypatch.setattr(su, "PACKED", 4 * 2**20 / 20)  # ядро в этом тесте — две строки, а нужно ему пять мегабайт
    assert up.install("v0.2.4").startswith("Обновляюсь")
    assert sum(path.exists() for path in compiled) == left and (tmp_path / "site/openai/x.py").exists()


@pytest.mark.parametrize("free, left", [(su.SPARE - 2**20 // 2, 0), (su.SPARE + 2**20, 1)])
def test_what_python_can_compile_again_makes_room_for_the_files(tmp_path, monkeypatch, free, left):
    """31.12 на стенде: файлам большого выпуска не хватило двух десятых мегабайта, а рядом лежало пять мегабайт кешей."""
    cache = tmp_path / "site/openai/__pycache__/x.cpython-312.pyc"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"x" * 2**20)
    up = _updater(tmp_path, monkeypatch, _tarball({"scripts/station_host.py": b"new"}))
    _disk(monkeypatch, tmp_path, free + 2**20 + 1000)
    assert up.install("v0.2.0").startswith("Обновляюсь")
    assert cache.exists() == left


def test_core_is_smaller_on_the_disk_than_in_its_files(tmp_path, monkeypatch):
    """Диск сжимает сам: 28.12 каталог ядра в 8,1 МБ занял на нём 5,0."""
    files = {"core/SOURCE": b"ref v0.7.8\n", f"core/{su.CORE_HEART.as_posix()}": b"# turn\n" * 2**20}
    raw = _tarball(files, prefix="rbx")
    _disk(monkeypatch, tmp_path, 7 * 2**20)
    su._extract_core(raw, tmp_path / "core.next", "v0.7.8")
    assert (tmp_path / "core.next" / su.CORE_HEART).is_file()
    _disk(monkeypatch, tmp_path / "other", 5 * 2**20)
    with pytest.raises(su.NoRoom):
        su._extract_core(raw, tmp_path / "other/core.next", "v0.7.8")


@pytest.mark.parametrize("past, free, cramped", [
    (True, su.CORE_ROOM - 1, True), (True, su.CORE_ROOM, False), (False, 0, False)], ids=["тесно", "просторно", "ядро одно"])
def test_python_keeps_nothing_while_two_cores_lie_side_by_side(tmp_path, monkeypatch, past, free, cramped):
    """Кеши нового ядра и прежнее ядро вместе на флешку не лезут: осталось бы 116 КБ."""
    if past:
        (tmp_path / "core.prev").mkdir()
    _disk(monkeypatch, tmp_path, free)
    assert su.Updater(tmp_path, lambda: "", print).cramped() is cramped


def test_previous_core_goes_when_the_new_version_has_settled(tmp_path):
    (tmp_path / "core.prev/src").mkdir(parents=True)
    (tmp_path / "core").mkdir()
    told = []
    updater = su.Updater(tmp_path, lambda: "", told.append)
    updater.settle()
    updater.settle()  # второй раз убирать нечего
    assert [path.name for path in tmp_path.iterdir()] == ["core"] and len(told) == 1


@pytest.mark.parametrize("own_client", [True, False], ids=["ядро со своим клиентом", "прежнее ядро"])
def test_libraries_the_core_needs_no_more_go_too(tmp_path, own_client):
    """Рунтайм обновление не ставит: на прежних колонках ``openai`` лежал бы вечно, а места на диске — считанные мегабайты."""
    for name in ("openai/lib", "openai-3.46.0.dist-info", "pydantic_core", "pydantic_core-2.50.4.dist-info", "httpx", "httpcore",
                 "httpx-0.28.1.dist-info"):
        (tmp_path / "site" / name).mkdir(parents=True)
    if own_client:
        (tmp_path / "core" / su.CORE_CHAT).parent.mkdir(parents=True)
        (tmp_path / "core" / su.CORE_CHAT).touch()
    told = []
    updater = su.Updater(tmp_path, lambda: "", told.append)
    updater.settle()
    updater.settle()
    left = sorted(path.name for path in (tmp_path / "site").iterdir())
    assert left == ["httpcore", "httpx", "httpx-0.28.1.dist-info"] if own_client else len(left) == 7
    assert len(told) == own_client


def test_release_carries_only_what_the_station_needs():
    """Архив тега колонка держит в памяти и качает по домашней сети: проверкам и сборке в нём делать нечего."""
    root = Path(__file__).resolve().parents[1]
    names = ["tests/x.py", "docs/x.png", "tools/x/y.c", "training/x.py", ".github/workflows/x.yml",
             "scripts/station_host.py", "assets/x", "prompts/persona.txt", "README.md"]
    told = subprocess.run(["git", "-C", str(root), "check-attr", "export-ignore", "--", *names],
                          capture_output=True, text=True, check=True).stdout
    assert [line.endswith(": set") for line in told.splitlines()] == [True] * 5 + [False] * 4


def test_install_does_not_arm_watchdog(tmp_path, monkeypatch):
    """Сторож взводится хостом в момент перезапуска, а не распаковкой: иначе озвучка съедает окно отката."""
    spawned = []
    monkeypatch.setattr(su.subprocess, "Popen", lambda *a, **kw: spawned.append(a))
    up = _updater(tmp_path, monkeypatch, _tarball({"scripts/station_host.py": b"new"}))

    up.install("v0.2.0")

    assert spawned == []


def test_arm_watchdog_spawns_rollback_timer(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(su.subprocess, "Popen", lambda *a, **kw: spawned.append(a))
    monkeypatch.setattr(su, "OK_MARK", tmp_path / "ok")

    su.Updater(tmp_path, lambda: "", lambda msg: None).arm_watchdog()

    assert len(spawned) == 1
    script = spawned[0][0][3]
    assert f"sleep {su.WATCH_S}" in script and "prev" in script and "S99zzzrbxhost restart" in script


def test_get_retries_anonymous_when_token_rejected(monkeypatch):
    """08.11: отозванный токен в поле давал 401 и обновление «не проверялось». Публичный репо читаем анонимно."""
    seen = []

    def fake_read(url, headers):
        seen.append(dict(headers))
        if "Authorization" in headers:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
        return b"[]"

    monkeypatch.setattr(su, "_read", fake_read)

    assert su._get("https://api.github.com/x", "revoked-token") == b"[]"
    assert "Authorization" in seen[0] and "Authorization" not in seen[1]


def test_get_does_not_retry_without_token(monkeypatch):
    def fake_read(url, headers):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(su, "_read", fake_read)
    with pytest.raises(urllib.error.HTTPError):
        su._get("https://api.github.com/x", "")


def test_get_does_not_retry_on_server_error(monkeypatch):
    calls = []

    def fake_read(url, headers):
        calls.append(headers)
        raise urllib.error.HTTPError(url, 500, "Server Error", {}, None)

    monkeypatch.setattr(su, "_read", fake_read)
    with pytest.raises(urllib.error.HTTPError):
        su._get("https://api.github.com/x", "token")
    assert len(calls) == 1


def test_latest_speaks_bad_token(tmp_path, monkeypatch):
    def boom(*_a, **_kw):
        raise urllib.error.HTTPError("https://api.github.com/x", 401, "Unauthorized", {}, None)

    monkeypatch.setattr(su, "_get", boom)
    tag, phrase = su.Updater(tmp_path, lambda: "token", lambda msg: None).latest()

    assert tag is None and "не принял токен" in phrase


@pytest.mark.parametrize("asked, news", [
    ("какая у тебя версия", True), ("А какая версия прошивки?", True), ("чему ты научился?", True),
    ("чему ты научился за ночь", True), ("что ты нового умеешь", True), ("что нового у тебя", True),
    ("что нового в этой версии", True), ("что в тебе изменилось", True), ("чему новому тебя научили", True),
    ("что нового", False), ("какие новости", False), ("что ты умеешь", False), ("что нового в мире", False),
    ("какая версия андроида последняя", False), ("чему ты научился у Пушкина", False), ("", False)])
def test_what_is_a_question_about_itself(asked, news):
    """29.12: «какая у тебя версия» — «не знаю», «что нового ты научился» — «всё по-старому»."""
    assert su.asks_news(asked) is news


def test_it_tells_its_version_and_its_news(tmp_path, monkeypatch):
    up = _updater(tmp_path, monkeypatch, b"")
    asked = []
    monkeypatch.setattr(up, "notes", lambda tag: asked.append(tag) or "Научился звонить Деду Морозу.")
    assert up.news() == "Номера версии у меня нет: ставили вручную." and not asked
    (tmp_path / "VERSION").write_text("v0.21.0\n", encoding="utf-8")
    assert up.news() == "У меня версия v0.21.0. Что нового: Научился звонить Деду Морозу." and asked == ["v0.21.0"]
    monkeypatch.setattr(up, "notes", lambda tag: "")
    assert up.news() == "У меня версия v0.21.0."


def test_update_command_words():
    assert su.update_command("проверь обновление") == "check"
    assert su.update_command("есть ли обновления") == "check"
    assert su.update_command("обновись") == "install"
    assert su.update_command("обнови прогноз погоды") == ""


@pytest.mark.parametrize("text, command", [
    ("обновить", "install"), ("Обновить.", "install"), ("давай обновляться", "install"), ("обнови", "install"),
    ("ну обновитесь уже, пожалуйста", "install"), ("обновление", "check"), ("обновления", "check"),
    ("обновить список покупок", ""), ("обновлённый прогноз", ""), ("обнови лампу", ""), ("не обновляйся", "")])
def test_update_is_understood_as_the_cloud_writes_it(text, command):
    """1.01, 00:15: «Игорёк, обновись» облако записало «обновить», и модель попросила повторить «точно»."""
    assert su.update_command(text) == command


def _core_archive(ref: str) -> bytes:
    return _tarball({"core/SOURCE": f"ref {ref}\n".encode(), f"core/{su.CORE_HEART.as_posix()}": b"# turn"}, prefix="rbx")


def _core_upgrade(tmp_path, monkeypatch, archive_ref="v0.7.8", digest=None):
    (tmp_path / "VERSION").write_text("v0.2.3\n", encoding="utf-8")
    (tmp_path / "core_ref.txt").write_text("v0.7.8\n", encoding="utf-8")
    core = tmp_path / "core"
    env = core / "scripts/dialogue/.env"
    env.parent.mkdir(parents=True)
    env.write_bytes(b"EXAMPLE=local-test-value\n")
    (core / "SOURCE").write_text("ref v0.7.2\n", encoding="utf-8")
    (core / "old-only").write_bytes(b"old")
    raw = _core_archive(archive_ref)
    metadata = {"assets": [{"name": "station-core.tar.gz", "id": 123,
                            "digest": "sha256:" + (digest or hashlib.sha256(raw).hexdigest())}]}
    requests = []

    def get(url, token, accept=""):
        requests.append(url.rsplit("/", 1)[-1])
        return json.dumps(metadata).encode() if url.endswith("/releases/tags/v0.2.3") else raw

    monkeypatch.setattr(su, "_get", get)
    return su.Updater(tmp_path, lambda: "token", lambda msg: None), env, requests


def test_boot_syncs_core_from_current_release_after_legacy_update(tmp_path, monkeypatch):
    up, env, requests = _core_upgrade(tmp_path, monkeypatch)
    assert up.sync_core()
    assert (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.8\n"
    assert env.read_bytes() == b"EXAMPLE=local-test-value\n"
    assert not (tmp_path / "core/old-only").exists()
    assert not up.sync_core()
    assert requests == ["v0.2.3", "123"]


@pytest.mark.parametrize("archive_ref,digest", [("v0.7.2", None), ("v0.7.8", "0" * 64)])
def test_bad_release_core_leaves_current_core_intact(tmp_path, monkeypatch, archive_ref, digest):
    up, env, _ = _core_upgrade(tmp_path, monkeypatch, archive_ref, digest)
    with pytest.raises(ValueError):
        up.sync_core()
    assert (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.2\n"
    assert env.is_file()
    assert (tmp_path / "core/old-only").is_file()


def _release_with_core(tmp_path, monkeypatch, pin="v0.7.8", offline=False):
    """Выпуск v0.2.4, которому нужно ядро ``pin``: сам архив, а ядро — как у :func:`_core_upgrade`."""
    up, env, requests = _core_upgrade(tmp_path, monkeypatch)
    (tmp_path / "core_ref.txt").write_text("v0.7.2\n", encoding="utf-8")
    (tmp_path / "station_host.py").write_text("old", encoding="utf-8")
    files = _tarball({"scripts/station_host.py": b"new", "scripts/core_ref.txt": f"{pin}\n".encode()})
    core = su._get

    def get(url, token, accept=""):
        if url.endswith("/tarball/v0.2.4"):
            return files
        if offline:
            raise urllib.error.URLError("[Errno -3] Temporary failure in name resolution")
        return core(url.replace("tags/v0.2.4", "tags/v0.2.3"), token, accept)

    monkeypatch.setattr(su, "_get", get)
    monkeypatch.setattr(su, "OK_MARK", tmp_path / "ok")
    return up, requests


def test_core_comes_with_the_release_and_restart_needs_no_network(tmp_path, monkeypatch):
    """27.12: файлы выпуска легли, а ядро старту скачать не дала сеть — и сторож откатил бы удачное обновление."""
    up, requests = _release_with_core(tmp_path, monkeypatch)
    assert up.install("v0.2.4").startswith("Обновляюсь")
    assert (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.2\n"  # пока жив старый хост — старое
    monkeypatch.setattr(su, "_get", lambda *_: pytest.fail("на старте сеть не нужна"))
    assert up.sync_core() and (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.8\n"
    assert not (tmp_path / "core.next").exists() and (tmp_path / "core/scripts/dialogue/.env").is_file()


def test_no_core_no_update(tmp_path, monkeypatch):
    up, _ = _release_with_core(tmp_path, monkeypatch, offline=True)
    assert su.install_phrase(up.install("v0.2.4")) == "Не смог скачать обновление, попробуй позже."
    assert (tmp_path / "station_host.py").read_text(encoding="utf-8") == "old" and up.current() == "v0.2.3"
    assert not (tmp_path / "core.next").exists()


def test_core_that_is_here_is_not_downloaded_again(tmp_path, monkeypatch):
    up, requests = _release_with_core(tmp_path, monkeypatch, pin="v0.7.2")
    assert up.install("v0.2.4").startswith("Обновляюсь") and requests == ["v0.2.4?recursive=1"]  # только список файлов


@pytest.mark.parametrize("failures, answer", [(2, b"[]"), (su.TRIES, None)])
def test_network_that_blinks_is_tried_again(monkeypatch, failures, answer):
    """Имя гитхаба на колонке нашлось с третьего раза, а «обновись» сдавалось на первом."""
    left, naps = [urllib.error.URLError("[Errno -3]")] * failures, []

    def fetch(_url, _headers):
        if left:
            raise left.pop()
        return b"[]"

    monkeypatch.setattr(su, "_fetch", fetch)
    monkeypatch.setattr(su, "sleep", naps.append)
    if answer:
        assert su._read("https://api.github.com/x", {}) == answer and naps == [su.AGAIN_S] * 2
    else:
        with pytest.raises(urllib.error.URLError):
            su._read("https://api.github.com/x", {})
        assert len(naps) == su.TRIES - 1


def test_answer_cut_in_the_middle_is_tried_again(monkeypatch):
    left = [su.http.client.IncompleteRead(b"ab", 4)]
    monkeypatch.setattr(su, "_fetch", lambda _url, _headers: b"abcdef" if not left else (_ for _ in ()).throw(left.pop()))
    monkeypatch.setattr(su, "sleep", lambda _seconds: None)
    assert su._read("https://api.github.com/x", {}) == b"abcdef"


def test_refusal_is_not_tried_again(monkeypatch):
    calls = []

    def fetch(url, _headers):
        calls.append(url)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(su, "_fetch", fetch)
    with pytest.raises(urllib.error.HTTPError):
        su._read("https://api.github.com/x", {})
    assert len(calls) == 1


def test_core_rollback_restores_previous_tree_without_network(tmp_path, monkeypatch):
    up, env, requests = _core_upgrade(tmp_path, monkeypatch)
    up.sync_core()
    (tmp_path / "core_ref.txt").write_text("v0.7.2\n", encoding="utf-8")
    assert up.sync_core()
    assert (tmp_path / "core/old-only").read_bytes() == b"old"
    assert not (tmp_path / "core" / su.CORE_HEART).exists()
    assert env.is_file()
    assert requests == ["v0.2.3", "123"]


def test_latest_waits_for_published_core_asset(tmp_path, monkeypatch):
    (tmp_path / "VERSION").write_text("v0.2.2", encoding="utf-8")
    asset = {"name": "station-core.tar.gz", "state": "uploaded", "digest": "sha256:" + "0" * 64}
    releases = [
        {"tag_name": "v0.2.5", "draft": True, "assets": [asset]},
        {"tag_name": "v0.2.4", "prerelease": True, "assets": [asset]},
        {"tag_name": "v0.2.3", "assets": []},
        {"tag_name": "v0.2.2", "assets": [asset]},
    ]

    def get(url, token, accept=""):
        assert url.endswith("/releases?per_page=20")
        return json.dumps(releases).encode()

    monkeypatch.setattr(su, "_get", get)
    monkeypatch.setattr(su.Updater, "notes", lambda self, tag: "")
    up = su.Updater(tmp_path, lambda: "", lambda msg: None)
    assert up.latest()[0] is None

    releases[2]["assets"] = [asset]
    assert up.latest()[0] == "v0.2.3"


def test_slow_core_download_leaves_current_core_for_legacy_watchdog(tmp_path, monkeypatch):
    up, env, _ = _core_upgrade(tmp_path, monkeypatch)
    now = iter((0.0, 100.0))
    monkeypatch.setattr(su, "monotonic", lambda: next(now), raising=False)
    with pytest.raises(TimeoutError):
        up.sync_core()
    assert (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.2\n"
    assert env.is_file()


def test_boot_recovers_old_core_if_interrupted_between_renames(tmp_path, monkeypatch):
    up, env, requests = _core_upgrade(tmp_path, monkeypatch)
    (tmp_path / "core").rename(tmp_path / "core.prev")
    (tmp_path / "core_ref.txt").write_text("v0.7.2\n", encoding="utf-8")
    assert not up.sync_core()
    assert (tmp_path / "core/old-only").read_bytes() == b"old"
    assert env.is_file()
    assert not requests


def test_same_version_is_not_newer():
    """Совпала — не катим. Старше тоже не катим. Новее — катим."""
    assert su.newer_than("v0.2.5", "v0.2.5") is False
    assert su.newer_than("v0.2.4", "v0.2.5") is False
    assert su.newer_than("v0.2.5", "v0.2.4") is True
    assert su.newer_than("v0.3.0", "v0.2.9") is True
    assert su.newer_than("без версии", "v0.2.4") is False
    assert su.newer_than("v0.2.5", "без версии") is False


def test_install_phrase_comes_from_result():
    """Фраза — из того, что вернула установка. Пусто — отказ, не выдуманный успех."""
    placed = "Обновляюсь до v0.2.5, через минуту вернусь."
    no_room = "Не хватает места для обновления: нужно 3 мегабайт, свободно 1."
    assert su.install_phrase(placed) == placed
    assert su.install_phrase("") == "Не смог скачать обновление, попробуй позже."
    assert su.install_phrase(no_room) == no_room
    assert su.should_restart(placed) is True
    assert su.should_restart("") is False
    assert su.should_restart(no_room) is False


def test_offer_suffix_only_when_check_has_newer_tag():
    assert su.offer_suffix("v0.2.5", "check") == " Скажи «Игорёк, обновись», чтобы поставить."
    assert su.offer_suffix(None, "check") == ""
    assert su.offer_suffix("v0.2.5", "install") == ""


def test_latest_same_version_does_not_offer_install(tmp_path, monkeypatch):
    """Опубликованный тег равен VERSION — latest не отдаёт тег, install звать не с чем."""
    (tmp_path / "VERSION").write_text("v0.2.5\n", encoding="utf-8")
    asset = {"name": "station-core.tar.gz", "state": "uploaded", "digest": "sha256:" + "ab" * 32}
    releases = [{"tag_name": "v0.2.5", "assets": [asset]}, {"tag_name": "v0.2.4", "assets": [asset]}]
    monkeypatch.setattr(su, "_get", lambda url, token, accept="": json.dumps(releases).encode())
    monkeypatch.setattr(su.Updater, "notes", lambda self, tag: "не должны читать")
    tag, phrase = su.Updater(tmp_path, lambda: "", lambda msg: None).latest()
    assert tag is None
    assert phrase == "Обновлений нет, у меня версия v0.2.5."
    assert su.newer_than(tag or "", "v0.2.5") is False


# ---------------------------------------------------------------- сбой посреди установки (ревью 07.12)


def test_install_restores_everything_when_archive_breaks_midway(tmp_path, monkeypatch):
    """Архив сломался на третьем файле: первый возвращён из prev/, второй (новый) убран, VERSION прежняя.
    Раньше исключение уходило наружу, и на диске оставалась смесь двух версий без сторожа отката."""
    (tmp_path / "station_host.py").write_text("old host", encoding="utf-8")
    (tmp_path / "station_stt.py").write_text("old stt", encoding="utf-8")
    (tmp_path / "VERSION").write_text("v0.2.4\n", encoding="utf-8")
    logs = []
    up = _updater(tmp_path, monkeypatch, _tarball({"scripts/station_host.py": b"new host",
                                                   "scripts/station_new.py": b"new module",
                                                   "scripts/station_stt.py": b"new stt"}))
    up.log = logs.append
    real, seen = tarfile.TarFile.extractfile, []

    def broken(self, member):
        seen.append(member.name)
        if member.name.endswith("station_stt.py") and seen.count(member.name) > 1:  # место посчитано, пошла запись
            raise tarfile.ReadError("unexpected end of data")
        return real(self, member)

    monkeypatch.setattr(tarfile.TarFile, "extractfile", broken)

    phrase = up.install("v0.2.5")

    assert phrase.startswith("Не смог поставить обновление") and not su.should_restart(phrase)
    assert su.install_phrase(phrase) == phrase  # человеку говорится отказ, а не «обновляюсь»
    assert (tmp_path / "station_host.py").read_text(encoding="utf-8") == "old host"
    assert (tmp_path / "station_stt.py").read_text(encoding="utf-8") == "old stt"
    assert not (tmp_path / "station_new.py").exists()
    assert up.current() == "v0.2.4"
    assert any("прежние файлы возвращены" in line for line in logs)


def test_install_restores_file_whose_write_was_cut_short(tmp_path, monkeypatch):
    """Запись оборвалась на полфайле (место кончилось): файл возвращается целиком, а не остаётся огрызком."""
    (tmp_path / "station_host.py").write_text("old host", encoding="utf-8")
    (tmp_path / "VERSION").write_text("v0.2.4\n", encoding="utf-8")
    up = _updater(tmp_path, monkeypatch, _tarball({"scripts/station_host.py": b"new host, much longer"}))
    real = Path.write_bytes

    def cut(self, data):
        if self.name.startswith("station_host.py") and self.parent == tmp_path:
            real(self, data[:3])
            raise OSError(28, "No space left on device")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", cut)

    assert up.install("v0.2.5").startswith("Не смог поставить обновление")
    assert (tmp_path / "station_host.py").read_text(encoding="utf-8") == "old host"
    assert up.current() == "v0.2.4" and not list(tmp_path.glob("*.new"))


@pytest.fixture
def ear(tmp_path):
    """Программа установки, которая работает прямо сейчас."""
    if os.name == "nt":
        pytest.skip("на Windows занятость файла устроена иначе")
    program = tmp_path / "assets" / "kws" / "kws_run"
    program.parent.mkdir(parents=True)
    shutil.copy2("/bin/sleep", program)
    running = subprocess.Popen([str(program), "60"])
    yield program
    alive = running.poll() is None
    running.kill()
    running.wait()
    assert alive, "обновление не должно ронять работающую программу"


def test_running_program_is_replaced(tmp_path, monkeypatch, ear):
    """v0.3.2 обновиться сама не могла: своё ухо и echo работают всё время, и запись поверх кончалась ETXTBSY."""
    before = ear.read_bytes()
    up = _updater(tmp_path, monkeypatch, _tarball({"assets/kws/kws_run": b"new ear", "scripts/station_ear.py": b"new"}))

    assert su.should_restart(up.install("v0.3.4")) and up.current() == "v0.3.4"
    assert ear.read_bytes() == b"new ear" and os.access(ear, os.X_OK)
    assert (tmp_path / "prev" / "assets" / "kws" / "kws_run").read_bytes() == before


def test_running_program_comes_back_when_install_fails(tmp_path, monkeypatch, ear):
    before = ear.read_bytes()
    up = _updater(tmp_path, monkeypatch, _tarball({"assets/kws/kws_run": b"new ear", "scripts/station_ear.py": b"new"}))
    real = tarfile.TarFile.extractfile

    def broken(self, member):
        if member.name.endswith("station_ear.py"):
            raise tarfile.ReadError("unexpected end of data")
        return real(self, member)

    monkeypatch.setattr(tarfile.TarFile, "extractfile", broken)

    assert not su.should_restart(up.install("v0.3.4"))
    assert ear.read_bytes() == before and os.access(ear, os.X_OK)


def test_same_file_is_left_alone(tmp_path, monkeypatch):
    """Из семидесяти файлов выпуск меняет десяток: остальные ни переписывать, ни хранить дважды незачем."""
    (tmp_path / "station_words.py").write_bytes(b"same")
    (tmp_path / "station_host.py").write_bytes(b"old")
    logs: list = []
    raw = _tarball({"scripts/station_words.py": b"same", "scripts/station_host.py": b"new"})
    up = _updater(tmp_path, monkeypatch, raw)
    up.log = logs.append
    up.install("v0.3.4")

    assert not (tmp_path / "prev" / "station_words.py").exists() and (tmp_path / "prev" / "station_host.py").exists()
    assert logs[-1] == "⬆ поставлена v0.3.4: 1 файлов, старое — в prev/"


def test_install_refuses_corrupt_archive_without_touching_files(tmp_path, monkeypatch):
    """Скачалось не то (обрезанный или чужой ответ): ничего не тронуто, фраза — отказ."""
    (tmp_path / "station_host.py").write_text("old host", encoding="utf-8")
    (tmp_path / "VERSION").write_text("v0.2.4\n", encoding="utf-8")
    up = _updater(tmp_path, monkeypatch, b"<html>502 Bad Gateway</html>" * 50)

    assert up.install("v0.2.5").startswith("Не смог поставить обновление")
    assert (tmp_path / "station_host.py").read_text(encoding="utf-8") == "old host" and up.current() == "v0.2.4"


class _Github:
    """GitHub для колонки: список файлов выпуска, сами файлы и архив целиком. ``cut`` — на каком файле рвётся связь."""

    def __init__(self, files: dict) -> None:
        self.files, self.asked, self.cut, self.refuse, self.spoil = files, [], None, None, False

    def get(self, url: str, _token: str, accept: str = "") -> bytes:
        kind = "список" if "/git/trees/" in url else "архив" if "codeload" in url else url.rpartition("/v0.2.0/")[2]
        self.asked.append(kind)
        if kind == self.refuse:
            raise su.urllib.error.HTTPError(url, 403, "limit", {}, None)
        if kind == self.cut:
            raise TimeoutError("связь пропала")
        if kind == "список":
            rows = [{"path": path, "type": "blob", "sha": su._blob_sha(data)} for path, data in self.files.items()]
            return json.dumps({"tree": [{"path": "scripts", "type": "tree", "sha": "0"}, *rows], "truncated": False}).encode()
        return _tarball(self.files) if kind == "архив" else self.files[kind] + b"?" * self.spoil


OLD = {"scripts/a.py": b"a1", "scripts/b.py": b"b1", "assets/c.bin": bytes(range(9)), "README.md": b"r1"}
NEW = {**OLD, "scripts/a.py": b"a2", "assets/d.bin": b"d1", "README.md": b"r2"}


def _on_old(tmp_path, monkeypatch) -> tuple:
    """Колонка с прежним выпуском — и GitHub с новым."""
    log: list = []
    monkeypatch.setattr(su, "OK_MARK", tmp_path / "ok")
    monkeypatch.setattr(su, "AT_ONCE", 1)  # по порядку: видно, что уже скачано
    updater = su.Updater(tmp_path / "rbx", lambda: "", log.append)
    for path, data in OLD.items():
        if path.startswith(su.UPDATED):
            target = updater.base / path.removeprefix("scripts/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    github = _Github(NEW)
    monkeypatch.setattr(su, "_get", github.get)
    return updater, github, log


def _stands(updater: su.Updater) -> dict:
    return {path: (updater.base / path.removeprefix("scripts/")).read_bytes() for path in NEW if path.startswith(su.UPDATED)}


def test_only_what_has_changed_is_downloaded(tmp_path, monkeypatch):
    """30.12 в машине связь рвалась раз в минуту, а выпуск одним куском — пять мегабайт сначала."""
    updater, github, log = _on_old(tmp_path, monkeypatch)
    assert updater.install("v0.2.0").startswith("Обновляюсь до v0.2.0")
    assert github.asked == ["список", "scripts/a.py", "assets/d.bin"]
    assert _stands(updater) == {path: data for path, data in NEW.items() if path.startswith(su.UPDATED)}
    assert updater.current() == "v0.2.0" and (updater.base / "prev" / "a.py").read_bytes() == b"a1"
    assert "⬆ v0.2.0: новых файлов 2 из 4, 0 КБ" in log


def test_what_came_before_the_break_is_not_downloaded_again(tmp_path, monkeypatch):
    updater, github, _log = _on_old(tmp_path, monkeypatch)
    github.cut = "assets/d.bin"
    assert updater.install("v0.2.0") == "" and updater.current() == "без версии"
    assert (updater.base / "a.py").read_bytes() == b"a1"  # пока не скачано всё, ничего не тронуто
    github.cut, github.asked = None, []
    assert updater.install("v0.2.0") and github.asked == ["список", "assets/d.bin"] and not updater._pieces


def test_brought_beforehand_it_is_installed_without_the_network(tmp_path, monkeypatch):
    """Докачала сама, а поставит, когда с ней перестанут говорить: сети к тому времени может и не быть."""
    updater, github, _log = _on_old(tmp_path, monkeypatch)
    assert not updater.bring()  # никто не просил
    updater.owe("v0.2.0")
    github.cut = "assets/d.bin"
    assert not updater.bring() and updater.owed == "v0.2.0"
    github.cut, github.asked = None, []
    assert updater.bring() and github.asked == ["список", "assets/d.bin"]
    assert updater.bring() and len(github.asked) == 2  # спросить ещё раз ничего не стоит
    assert (updater.base / "a.py").read_bytes() == b"a1" and updater.current() == "без версии"
    monkeypatch.setattr(su, "_get", lambda *_: pytest.fail("всё уже здесь"))
    assert updater.install("v0.2.0").startswith("Обновляюсь до v0.2.0") and updater.current() == "v0.2.0"
    assert not updater.owed and not updater._pieces and updater._raw == ("", b"")


def test_refusal_is_told_once(tmp_path, monkeypatch):
    """Места нет — качать больше нечего: сказать об этом один раз, а не каждые четверть минуты."""
    up, _requests = _release_with_core(tmp_path, monkeypatch)
    monkeypatch.setattr(su.Updater, "_download_core", lambda *_args: (_ for _ in ()).throw(su.NoRoom("тесно")))
    up.owe("v0.2.4")
    assert up.bring() and up.owed
    assert up.install("v0.2.4").startswith("Не хватает места") and not up.owed


def test_core_is_brought_once(tmp_path, monkeypatch):
    up, requests = _release_with_core(tmp_path, monkeypatch)
    up.owe("v0.2.4")
    assert up.bring() and len(requests) > 1
    assert (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.2\n"
    monkeypatch.setattr(su, "_get", lambda *_: pytest.fail("всё уже здесь"))
    assert up.install("v0.2.4").startswith("Обновляюсь") and up.sync_core()
    assert (tmp_path / "core/SOURCE").read_text(encoding="utf-8") == "ref v0.7.8\n"


def _told_by_list(tmp_path, monkeypatch, tag="v0.2.0", pin="v0.7.8"):
    """Колонка с прежним выпуском и GitHub, у которого есть список нового: (обновлятор, адреса запросов, поломки —
    кусок адреса → чем ответить)."""
    core = _core_archive(pin)
    new = {**NEW, "scripts/core_ref.txt": f"{pin}\n".encode()}
    about = {"tag": tag, "notes": "кольцо светится", "files": {path: su._blob_sha(data) for path, data in new.items()},
             "core": {"ref": pin, "sha256": hashlib.sha256(core).hexdigest(), "size": len(core)}}
    asked, broken = [], {}

    def get(url, _token, accept=""):
        asked.append(url.removeprefix("https://").replace("krikz/rob_box_station/", ""))
        for part, answer in broken.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        assert "api.github.com" not in url, url
        if url.endswith("/release.json"):
            assert f"/releases/download/{tag}/" in url or "/releases/latest/download/" in url
            return json.dumps(about).encode()
        return core if url.endswith("station-core.tar.gz") else new[url.rpartition(f"/{tag}/")[2]]

    updater, _github, _log = _on_old(tmp_path, monkeypatch)
    monkeypatch.setattr(su, "_get", get)
    (updater.base / "VERSION").write_text("v0.1.9\n", encoding="utf-8")
    return updater, asked, broken


def test_one_file_tells_all_about_the_release(tmp_path, monkeypatch, listed):
    """1.01 с домашнего адреса кончился лимит API: шестьдесят запросов в час, а «обновись» — это пять. Список — один."""
    updater, asked, _broken = _told_by_list(tmp_path, monkeypatch)
    assert updater.latest() == ("v0.2.0", "Есть новая версия v0.2.0, у меня v0.1.9. Что нового: кольцо светится")
    assert asked == ["github.com/releases/latest/download/release.json"] and updater.reached
    assert updater.install("v0.2.0").startswith("Обновляюсь до v0.2.0")
    assert sorted(asked[1:]) == ["github.com/releases/download/v0.2.0/station-core.tar.gz",
                                 "raw.githubusercontent.com/v0.2.0/assets/d.bin", "raw.githubusercontent.com/v0.2.0/scripts/a.py",
                                 "raw.githubusercontent.com/v0.2.0/scripts/core_ref.txt"]
    assert _stands(updater) == {path: data for path, data in NEW.items() if path.startswith(su.UPDATED)}
    assert su._core_ref(updater.base / "core.next") == "v0.7.8"


def test_list_that_lies_is_forgotten(tmp_path, monkeypatch, listed):
    """1.01 к выпуску приложили список другого: часть файлов уже скачалась, а один — не тот. Продолжать незачем: архив
    целиком, а список в следующий раз спросить заново."""
    updater, asked, broken = _told_by_list(tmp_path, monkeypatch)
    monkeypatch.setattr(updater, "_stage_core", lambda *_args: None)
    broken["/scripts/a.py"], broken["codeload"] = b"<html>", _tarball(NEW)
    updater._pieces["скачанный раньше"] = b"1"
    assert updater.install("v0.2.0").startswith("Обновляюсь") and not updater._list
    assert asked[-1] == "codeload.github.com/tar.gz/refs/tags/v0.2.0"
    assert _stands(updater)["scripts/a.py"] == b"a2"


def test_core_that_is_not_as_listed_is_refused(tmp_path, monkeypatch, listed):
    updater, _asked, broken = _told_by_list(tmp_path, monkeypatch)
    broken["station-core"] = b"<html>"
    assert updater.install("v0.2.0") == "" and updater.current() == "v0.1.9"


@pytest.mark.parametrize("answer", [urllib.error.HTTPError("x", 404, "Not Found", {}, None), b"<html>", b"[]", b'{"tag": "v0.2.0"}'])
def test_without_the_list_the_api_is_asked(tmp_path, monkeypatch, listed, answer):
    """Выпуск старше списка, закрытый репозиторий, страница провайдера вместо файла."""
    updater, asked, broken = _told_by_list(tmp_path, monkeypatch)
    broken["release.json"], broken["api.github.com"] = answer, b"[]"
    assert updater.latest() == (None, "Опубликованных обновлений с ядром пока нет.")
    assert asked == ["github.com/releases/latest/download/release.json", "api.github.com/repos/releases?per_page=20"]


def test_limit_of_requests_is_not_a_bad_token(tmp_path, monkeypatch):
    """1.01: «Гитхаб не принял токен» — а токена и не было. Лимит пройдёт сам, и узнает она об этом сама."""
    updater = su.Updater(tmp_path, lambda: "", lambda _line: None)
    monkeypatch.setattr(su, "_get", lambda *_: (_ for _ in ()).throw(urllib.error.HTTPError("x", 403, "limit", {}, None)))
    assert updater.latest() == (None, "Не смог проверить обновление: гитхаб не ответил.") and not updater.reached


def test_which_is_the_newest_it_learns_by_itself(tmp_path, monkeypatch, listed):
    """«Обновись», а связи нет даже спросить, какая версия последняя."""
    updater, _asked, broken = _told_by_list(tmp_path, monkeypatch)
    broken["release.json"] = TimeoutError("связь пропала")
    assert updater.latest()[0] is None and not updater.reached
    updater.owe(su.NEWEST)
    assert not updater.bring() and updater.owed == su.NEWEST
    broken.clear()
    assert updater.bring() and updater.owed == "v0.2.0"
    (updater.base / "VERSION").write_text("v0.2.0\n", encoding="utf-8")
    updater.owe(su.NEWEST)
    assert not updater.bring() and not updater.owed  # новее и нет


def test_debt_has_its_term(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(su, "monotonic", lambda: now[0])
    updater = su.Updater(tmp_path, lambda: "", lambda _line: None)
    assert not updater.owed
    updater.owe("v0.2.0")
    now[0] += su.OWED_S - 1
    assert updater.owed == "v0.2.0"
    (tmp_path / "VERSION").write_text("v0.1.9", encoding="utf-8")
    assert updater.news() == "У меня версия v0.1.9, докачиваю v0.2.0."
    now[0] += 2
    assert not updater.owed
    updater.owe("v0.2.0")
    updater.owe("")
    assert not updater.owed


@pytest.mark.parametrize("text, told", [
    ("не обновляйся", True), ("нет, не надо обновляться", True), ("отмени обновление", True), ("отложи обновление пока", True),
    ("обновление не нужно", True), ("обновись", False), ("не обновляй прогноз погоды", False), ("проверь обновление", False),
    ("не надо", False)])
def test_told_not_to(text, told):
    assert su.told_not_to(text) is told
    assert not (told and su.update_command(text) == "install")


class _Cutting(http.server.BaseHTTPRequestHandler):
    """Сервер на дороге: отдаёт по ``step`` байт и рвёт связь, а остаток — с того места, с какого просят."""

    body, step, mark, asked = bytes(range(256)) * 400, 40_000, '"abc"', []

    def do_GET(self) -> None:  # noqa: N802
        begin = int(self.headers.get("Range", "bytes=0-")[6:-1])
        type(self).asked.append(begin)
        if begin >= len(self.body):
            self.send_error(416)
            return
        self.send_response(206 if begin else 200)
        self.send_header("Content-Length", str(len(self.body) - begin))
        self.send_header("ETag", self.mark)
        self.end_headers()
        self.wfile.write(self.body[begin:begin + self.step])

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def road(monkeypatch):
    """Адрес файла на таком сервере; обращения к нему — в ``_Cutting.asked``."""
    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=lambda: None))
    monkeypatch.setattr(su, "sleep", lambda _seconds: None)
    monkeypatch.setattr(_Cutting, "asked", [])
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Cutting)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/core"
    yield url
    server.shutdown()
    server.server_close()
    su._HALF.pop(url, None)


@pytest.mark.parametrize("mark", ['"abc"', 'W/"abc"'])
def test_cut_file_goes_on_from_the_same_place(monkeypatch, road, mark):
    """Ядро — полтора мегабайта одним куском: через связь, что живёт по полминуты, оно иначе не пролезет. Сжатым файлам
    GitHub даёт слабую метку."""
    monkeypatch.setattr(_Cutting, "mark", mark)
    assert su._read(road, {}) == _Cutting.body
    assert _Cutting.asked == [0, 40_000, 80_000] and road not in su._HALF


def test_what_has_come_waits_for_the_next_request(monkeypatch, road):
    """Не вышло за пять попыток — через четверть часа продолжит с того же места."""
    monkeypatch.setattr(_Cutting, "step", 10_000)
    with pytest.raises(su.http.client.IncompleteRead):
        su._read(road, {})
    assert su._HALF[road] == ('"abc"', _Cutting.body[:50_000])
    monkeypatch.setattr(_Cutting, "step", 10**9)
    assert su._read(road, {}) == _Cutting.body and _Cutting.asked[-1] == 50_000


@pytest.mark.parametrize("old", [b"prefix", bytes(200_000)])
def test_changed_file_is_taken_anew(monkeypatch, road, old):
    """Пока связи не было, файл на сервере сменился — и, может быть, стал короче: его начало уже ни к чему."""
    monkeypatch.setattr(_Cutting, "step", 10**9)
    su._HALF[road] = ('"old"', old)
    assert su._read(road, {}) == _Cutting.body and _Cutting.asked == [len(old), 0]


@pytest.mark.parametrize("trouble, at", [("refuse", "список"), ("refuse", "scripts/a.py"), ("cut", "список"),
                                         ("cut", "scripts/a.py")])
def test_no_single_files_no_harm(tmp_path, monkeypatch, trouble, at):
    """Лимит запросов, закрытый адрес у провайдера: берём архив целиком, как раньше."""
    updater, github, _log = _on_old(tmp_path, monkeypatch)
    setattr(github, trouble, at)
    assert updater.install("v0.2.0").startswith("Обновляюсь") and github.asked[-1] == "архив"
    assert _stands(updater)["scripts/a.py"] == b"a2"


def test_a_file_that_came_wrong_is_not_installed(tmp_path, monkeypatch):
    updater, github, _log = _on_old(tmp_path, monkeypatch)
    github.spoil = True  # страница провайдера вместо файла
    assert updater.install("v0.2.0") and github.asked[-1] == "архив" and _stands(updater)["scripts/a.py"] == b"a2"


def test_nothing_new_is_still_the_new_version(tmp_path, monkeypatch):
    updater, github, _log = _on_old(tmp_path, monkeypatch)
    github.files = OLD
    assert updater.install("v0.2.0") and github.asked == ["список"] and updater.current() == "v0.2.0"


def test_file_is_known_by_its_git_name():
    assert su._blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"  # git hash-object


@pytest.mark.parametrize("packed", [True, False])
def test_packed_answer_is_unpacked(monkeypatch, packed):
    sound = io.BytesIO(gzip.compress(b"text") if packed else b"text")
    answer = types.SimpleNamespace(read1=sound.read1, status=200, length=None,
                                   headers={"Content-Encoding": "gzip"} if packed else {})
    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=lambda: None))
    monkeypatch.setattr(su.urllib.request, "urlopen", lambda *_args, **_more: contextlib.nullcontext(answer))
    assert su._fetch("https://x/y", {"Accept-Encoding": "gzip"}) == b"text"
