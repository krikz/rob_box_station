"""Ключи облаков: негодный колонка не сохраняет и говорит, что с ним не так."""
import json
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_keys  # noqa: E402


@pytest.fixture
def clouds(monkeypatch):
    """Облака: чем отвечает каждое и о чём его спросили."""
    codes, asked = {}, {}

    def ask(url: str, headers: dict, body: bytes = b"") -> int:
        host = urllib.parse.urlsplit(url).hostname
        asked[host] = headers["Authorization"], body
        return codes.get(host, 200)

    monkeypatch.setattr(station_keys, "_ask", ask)
    return codes, asked


def test_a_key_the_cloud_does_not_know_is_named(clouds):
    """31.12: с опечаткой в ключе колонка перезапускалась и замолкала — и что не так, было не узнать."""
    codes, asked = clouds
    codes.update({"api.minimax.io": 401, "api.deepseek.com": 200})
    (said,) = station_keys.refused({"MINIMAX_API_KEY": "sk-tpyo", "DEEPSEEK_API_KEY": "sk-good"}, {})
    assert said.startswith("MiniMax этот ключ не узнаёт")
    assert asked["api.minimax.io"][0] == "Bearer sk-tpyo" and json.loads(asked["api.minimax.io"][1])["max_tokens"] == 1


@pytest.mark.parametrize("code", [0, 200, 402, 429, 500, 403])
def test_a_silent_or_busy_cloud_is_no_reason_to_refuse(clouds, code):
    """Связи нет, лимит кончился, из этой страны нельзя — про сам ключ это не говорит ничего."""
    clouds[0]["api.minimax.io"] = code
    assert station_keys.refused({"MINIMAX_API_KEY": "sk"}, {}) == []


def test_yandex_wants_its_folder(clouds):
    """Поменяли только каталог — спросить со старым ключом: пара должна подходить вместе."""
    codes, asked = clouds
    codes["tts.api.cloud.yandex.net"] = 403
    (said,) = station_keys.refused({"YANDEX_FOLDER_ID": "b1gnew"}, {"YANDEX_API_KEY": "AQVN", "MINIMAX_API_KEY": "sk"})
    assert "идентификатор каталога" in said and list(asked) == ["tts.api.cloud.yandex.net"]
    assert asked["tts.api.cloud.yandex.net"][0] == "Api-Key AQVN" and b"folderId=b1gnew" in asked["tts.api.cloud.yandex.net"][1]
    assert station_keys.refused({"YANDEX_FOLDER_ID": "b1gnew"}, {}) == []  # ключа ещё нет — спрашивать не с чем


def test_every_cloud_says_what_it_is_for():
    for cloud in station_keys.CLOUDS:
        assert cloud.gives.endswith(".") and cloud.where.startswith("https://") and cloud.fields
    assert len(set(station_keys.NAMES)) == len(station_keys.NAMES)
