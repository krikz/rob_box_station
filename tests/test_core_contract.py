"""Контракт хоста с ядром диалога по пину ``scripts/core_ref.txt``.

Хост колонки держится за внутренности ядра: дописывает тулы в каталог, подменяет обработчики стенда и порты речи,
правит окно ходов. Ядро живёт в своём репозитории и меняется без оглядки на колонку. Этот тест собирает бандл ядра
тем же ``tools/build_core.py``, что и релиз, строит стенд настоящим ``station_host.make_stand`` и сверяет то, на что
хост опирается. Ключи провайдеров — заглушки: стенд собирается без сети, ходов нет.

Запуск — когда задан чекаут ядра с тегом пина и стоят библиотеки ядра (``openai``, ``httpx``, ``pydantic``,
``PyYAML``, ``certifi``)::

    RBX_CORE_REPO=../rob_box_dialog_core python -m pytest tests/test_core_contract.py -q

Без ``RBX_CORE_REPO`` тесты пропускаются. В CI это задача ``core-contract`` (``.github/workflows/tests.yml``) —
с библиотеками тех же версий, что в рунтайме колонки (``tools/runtime.lock``); там стоит ``RBX_CONTRACT_REQUIRED=1``,
и пропуск считается провалом: зелёная галочка за тест, который не запускался, хуже красной.

Другой тег вместо пина — ``RBX_CORE_REF=v0.7.36``: проверить подъём ядра до того, как менять ``core_ref.txt``.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PIN = (ROOT / "scripts" / "core_ref.txt").read_text(encoding="utf-8").split()[0]
#: Тулы, без которых колонка не колонка: время, поиск, память, громкость, свой статус.
REQUIRED_TOOLS = {"get_current_time", "search_web", "memory_save", "memory_search", "set_volume", "get_robot_status",
                  "get_battery_level"}
#: Движение, лицо, камера, музыка — владельцев у колонки нет (ADR-0160 §8 К3): модель этих тулов видеть не должна.
FORBIDDEN_TOOLS = {"navigate_to_waypoint", "move_direction", "stop_navigation", "play_animation", "people_list",
                   "get_perception_context", "request_music", "dj_set", "play_sound"}

#: Выполняется отдельным интерпретатором: хост при импорте ставит пути ядра в ``sys.path`` по ``RBX_BASE``.
PROBE = r'''
import argparse
import json
import os
import sys
from pathlib import Path

base = Path(os.environ["RBX_BASE"])
sys.path.insert(0, os.environ["RBX_SCRIPTS"])
import station_host as sh
import station_setup as setup

lines = []
sh.log = lines.append
os.makedirs(base / "work", exist_ok=True)
os.chdir(sh.CORE)  # как run_host
chat, stand = sh.make_stand(argparse.Namespace(db="", workdir=str(base / "work"), turn="", say="", selftest=None))

from rob_box_core import tool_catalog as tc

offered = sorted(sh.offered_tools(setup.PROFILE_OWNERS))
source = dict(line.split(" ", 1) for line in (base / "core" / "SOURCE").read_text(encoding="utf-8").splitlines())
report = {
    "core_ref": source.get("ref"),
    "offered": offered,
    "in_catalog": sorted(name for name in (sh.REPORT_TOOL, sh.PHONE_TOOL) if name in tc._BY_NAME),
    "handlers": {name: callable(getattr(stand.tools, "_t_" + name, None))
                 for name in ("get_robot_status", "get_battery_level", "set_volume", "search_web", sh.REPORT_TOOL)},
    "seams": {
        "ports.stage": callable(getattr(stand.ports, "stage", None)),
        "speech.say": callable(getattr(stand.speech, "say", None)),
        "engine.log._max_tokens": getattr(stand.engine.log, "_max_tokens", 0) >= sh.WINDOW_TOKENS,
        "engine.log.window/tokens": callable(getattr(stand.engine.log, "window", None))
        and callable(getattr(stand.engine.log, "tokens", None)),
        "session.snapshot.voice.applied": hasattr(stand.session.snapshot.voice, "applied"),
        "stand.hear": callable(getattr(stand, "hear", None)),
        "chat.CONSOLE_VOICE/SOURCE_VOICE": hasattr(chat, "CONSOLE_VOICE") and hasattr(chat, "SOURCE_VOICE"),
        "wake": list(stand.wake) == list(sh.WAKE_WORDS),
    },
    "facts": sh.device_facts(offered),
    "log": lines,
}
stand.close()
print("CONTRACT " + json.dumps(report, ensure_ascii=False))
'''


def _unavailable(reason: str) -> None:
    """Контракт проверить нечем: на ПК — пропуск, в CI (``RBX_CONTRACT_REQUIRED=1``) — провал."""
    if os.environ.get("RBX_CONTRACT_REQUIRED") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="module")
def contract(tmp_path_factory):
    """Собрать бандл ядра, построить стенд хоста в отдельном процессе, вернуть его отчёт."""
    core_repo = os.environ.get("RBX_CORE_REPO", "").strip()
    if not core_repo:
        _unavailable("нет RBX_CORE_REPO — чекаута krikz/rob_box_dialog_core с тегом пина")
    libs = ("openai", "httpx", "pydantic", "yaml", "certifi")
    missing = [name for name in libs if importlib.util.find_spec(name) is None]
    if missing:
        _unavailable(f"нет библиотек ядра: {', '.join(missing)}")
    ref = os.environ.get("RBX_CORE_REF", "").strip() or PIN
    work = tmp_path_factory.mktemp("core")
    bundle = work / "station-core.tar.gz"
    subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "build_core.py"), core_repo, str(bundle), "--ref", ref],
                   check=True, capture_output=True)
    with tarfile.open(bundle) as archive:
        try:
            archive.extractall(work, filter="data")
        except TypeError:  # Питон до 3.12 без фильтра распаковки
            archive.extractall(work)
    env = dict(os.environ, RBX_BASE=str(work / "rbx"), RBX_SCRIPTS=str(ROOT / "scripts"), PYTHONUTF8="1",
               DEEPSEEK_API_KEY="contract-test-no-network", MINIMAX_API_KEY="contract-test-no-network",
               MINIMAX_GROUP_ID="0", RBX_HFP="1")
    for name in ("YANDEX_API_KEY", "GH_ISSUE_TOKEN", "GITHUB_TOKEN", "RBX_WAKE", "ROBBOX_LLM_PROVIDERS"):
        env.pop(name, None)
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", PROBE], env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)
    marked = [line for line in done.stdout.splitlines() if line.startswith("CONTRACT ")]
    assert done.returncode == 0 and marked, (
        f"хост не собрал стенд на ядре {ref}:\n{done.stdout[-1500:]}\n{done.stderr[-3000:]}")
    report = json.loads(marked[-1][len("CONTRACT "):])
    report["asked_ref"] = ref
    return report


def test_host_builds_the_stand_on_the_core(contract):
    """Профиль колонки читается ядром, тулы хоста регистрируются, стенд собирается — на ядре из пина."""
    assert contract["core_ref"] == contract["asked_ref"]
    assert any("ядро готово" in line for line in contract["log"])


def test_seams_the_host_relies_on_exist(contract):
    """Имена ядра, за которые держится хост: обработчики тулов стенда, порты речи, окно ходов, голос сессии."""
    assert contract["in_catalog"] == ["phone_call", "report_issue"]
    assert all(contract["handlers"].values()), contract["handlers"]
    assert all(contract["seams"].values()), contract["seams"]


def test_model_gets_the_station_slice_of_tools(contract):
    """Срез тулов колонки: своё есть, чужого (движение, лицо, камера, музыка) нет."""
    offered = set(contract["offered"])
    assert REQUIRED_TOOLS <= offered, sorted(REQUIRED_TOOLS - offered)
    assert not FORBIDDEN_TOOLS & offered, sorted(FORBIDDEN_TOOLS & offered)


def test_device_facts_promise_only_tools_the_model_gets(contract):
    """Факты устройства велят вызвать тул, только если ядро отдаёт его модели. 07.12 было не так: ``report_issue``
    и ``phone_call`` срез по владельцам отрезал, а факты говорили «never say you cannot»."""
    offered, facts = set(contract["offered"]), contract["facts"]
    for tool in ("report_issue", "phone_call"):
        assert (f"`{tool}` tool" in facts) == (tool in offered), tool
    assert ("You have no tool for it" in facts) == (not {"report_issue", "phone_call"} <= offered)
