"""Сборщики ассетов установки: ядро из коммита, рунтайм по lock (#4547, #4549 rob_box_project)."""
import hashlib
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_core as bc  # noqa: E402
import build_release as bl  # noqa: E402
import build_runtime as br  # noqa: E402

ENTRIES = ["src/pkg/pkg/", "tools/one.py", "migrations/"]


def test_wanted_filters_tests_cache_docs_env():
    assert bc.wanted("src/pkg/pkg/mod.py", ENTRIES)
    assert bc.wanted("src/pkg/pkg/data/phrases.yaml", ENTRIES)
    assert bc.wanted("tools/one.py", ENTRIES)
    assert not bc.wanted("src/pkg/pkg/tests/test_x.py", ENTRIES)
    assert not bc.wanted("src/pkg/pkg/__pycache__/m.cpython-312.pyc", ENTRIES)
    assert not bc.wanted("src/pkg/pkg/README.md", ENTRIES)
    assert not bc.wanted("scripts/dialogue/.env", ENTRIES)
    assert not bc.wanted("tools/other.py", ENTRIES)
    assert not bc.wanted("src/pkg/pkg2/x.py", ENTRIES)


def test_manifest_covers_what_host_imports():
    names = bc.manifest()
    assert names == [f"src/{p}/{p}/" for p in ("rob_box_core", "rob_box_dialog", "rob_box_dialog_host",
                                               "rob_box_harness", "rob_box_llm", "rob_box_mcp_tools")]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "rbp"
    for rel, text in (("src/pkg/pkg/mod.py", "x = 1\n"), ("src/pkg/pkg/tests/test_mod.py", "t\n"),
                      ("tools/one.py", "one\n"), ("scripts/dialogue/.env", "KEY=secret\n"),
                      ("migrations/001_init.sql", "create;\n"), ("other/big.bin", "zz\n")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode())
    _git(root.parent, "init", "-q", str(root))
    _git(root, "-c", "core.autocrlf=false", "add", "-A", "-f")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init")
    return root


def test_list_of_the_release(tmp_path):
    """По нему колонка решает, что качать: отпечатки — те, какими файлы зовёт гит, «что нового» — из тега."""
    root, core = tmp_path / "station", tmp_path / "core.tar.gz"
    for rel, text in (("scripts/a.py", "hello\n"), ("scripts/core_ref.txt", "v0.7.8  # ядро\n"), ("assets/б.txt", "b\n"), ("README.md", "r\n")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode())
    core.write_bytes(b"core")
    _git(root.parent, "init", "-q", str(root))
    who = ("-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.autocrlf=false")
    _git(root, *who, "add", "-A")
    _git(root, *who, "commit", "-q", "-m", "init")
    _git(root, *who, "tag", "-a", "v0.2.0", "-m", "Новая игра.\nИ голос.")
    _git(root, "tag", "v0.1.0")
    (root / "scripts/a.py").write_bytes(b"later\n")
    _git(root, *who, "commit", "-q", "-a", "-m", "дальше")

    told = bl.build(root, "v0.2.0", core)

    assert told["tag"] == "v0.2.0" and told["notes"] == "Новая игра. И голос."
    assert set(told["files"]) == {"scripts/a.py", "scripts/core_ref.txt", "assets/б.txt"}
    assert told["files"]["scripts/a.py"] == "ce013625030ba8dba906f756967f9e9ca394464a"  # git hash-object тогдашнего файла
    assert told["core"] == {"ref": "v0.7.8", "size": 4, "sha256": hashlib.sha256(b"core").hexdigest()}
    assert bl.build(root, "v0.1.0", core)["notes"] == ""  # у простого тега слов нет, а слова коммита — не о новом
    assert bl.build(root, "", core)["files"]["scripts/a.py"] != told["files"]["scripts/a.py"]


def test_core_bundle_from_commit_is_deterministic(repo, tmp_path):
    a, b = tmp_path / "a.tar.gz", tmp_path / "b.tar.gz"
    info = bc.build(repo, a, "HEAD", ENTRIES)
    bc.build(repo, b, "HEAD", ENTRIES)

    assert a.read_bytes() == b.read_bytes()
    with tarfile.open(a) as t:
        names = t.getnames()
        source = t.extractfile("rbx/core/SOURCE").read().decode()
    assert names == sorted(n for n in names if n != "rbx/core/SOURCE") + ["rbx/core/SOURCE"]
    assert set(names) == {"rbx/core/migrations/001_init.sql", "rbx/core/tools/one.py",
                          "rbx/core/src/pkg/pkg/mod.py", "rbx/core/SOURCE"}
    assert f"commit {info['commit']}" in source and info["files"] == 3


def test_core_bundle_takes_commit_not_worktree(repo, tmp_path):
    """Правка в рабочем дереве (как CRLF-копия на колонке) в бандл не попадает — только то, что в коммите."""
    (repo / "src/pkg/pkg/mod.py").write_text("x = 2  # не закоммичено\n", encoding="utf-8")
    out = tmp_path / "c.tar.gz"
    bc.build(repo, out, "HEAD", ENTRIES)
    with tarfile.open(out) as t:
        assert t.extractfile("rbx/core/src/pkg/pkg/mod.py").read() == b"x = 1\n"


def _file(name: str, kind: str = "bdist_wheel") -> dict:
    return {"filename": name, "packagetype": kind}


def test_pick_prefers_armv7_cp312_within_station_glibc():
    files = [_file("jiter-1-cp312-cp312-manylinux_2_34_armv7l.whl"),
             _file("jiter-1-cp312-cp312-manylinux2014_armv7l.manylinux_2_17_armv7l.whl"),
             _file("jiter-1-cp312-cp312-manylinux2014_aarch64.whl"), _file("jiter-1.tar.gz", "sdist")]

    assert br._pick(files)["filename"] == "jiter-1-cp312-cp312-manylinux2014_armv7l.manylinux_2_17_armv7l.whl"


def test_pick_rejects_too_new_glibc_and_falls_back():
    """glibc колонки 2.30: колесо manylinux_2_31 не загрузится — лучше чистое колесо или sdist."""
    files = [_file("x-1-cp312-cp312-manylinux_2_31_armv7l.whl"), _file("x-1.tar.gz", "sdist")]
    assert br._pick(files)["filename"] == "x-1.tar.gz"
    files.append(_file("x-1-py3-none-any.whl"))
    assert br._pick(files)["filename"] == "x-1-py3-none-any.whl"


def test_lock_pins_python_and_every_package():
    rows = br.read_lock()
    assert rows[0][0] == "python" and rows[0][2] == br.PYTHON[1]
    pinned = {r[0] for r in rows[1:]}
    assert pinned == set(br.PINS)
    assert all(len(r[2]) == 64 for r in rows)
