#!/usr/bin/env python3
"""Список выпуска для колонки, ``release.json``: версия, «что нового», отпечатки файлов и ядра.

По нему колонка узнаёт об обновлении одним запросом и мимо API GitHub (``scripts/station_update.py``): у того шестьдесят
запросов в час на адрес, а адрес у мобильной связи один на многих. Собирает CI (``assets.yml``) и прикладывает к релизу:

    python -I tools/build_release.py release.json --tag v0.27.0 --core station-core.tar.gz

Отпечатки файлов — те же, какими их зовёт гит: тот ли файл стоит на колонке, видно, и не скачивая его. «Что нового» —
сообщение аннотированного тега; у простого тега его нет.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: Что берёт из выпуска обновление (``station_update.UPDATED``).
PARTS = ("scripts", "assets")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def files(repo: Path, commit: str) -> dict:
    """Путь → отпечаток, по дереву коммита."""
    rows = (row.split("\t", 1) for row in git(repo, "ls-tree", "-r", "-z", commit, "--", *PARTS).split("\0") if row)
    return {path: about.split()[2] for about, path in rows if about.split()[1] == "blob"}


def notes(repo: Path, tag: str) -> str:
    """Сообщение аннотированного тега одной строкой."""
    told = git(repo, "for-each-ref", "--format=%(objecttype)%0a%(contents)", f"refs/tags/{tag}") if tag else ""
    kind, _, words = told.partition("\n")
    return " ".join(words.split()) if kind == "tag" else ""


def build(repo: Path, tag: str, core: Path) -> dict:
    data, commit = core.read_bytes(), f"refs/tags/{tag}" if tag else "HEAD"
    return {"tag": tag, "notes": notes(repo, tag), "files": files(repo, commit),
            "core": {"ref": git(repo, "show", f"{commit}:scripts/core_ref.txt").split()[0],
                     "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--tag", default="", help="тег выпуска")
    ap.add_argument("--core", type=Path, required=True, help="собранный station-core.tar.gz")
    ap.add_argument("--repo", type=Path, default=ROOT)
    args = ap.parse_args()
    release = build(args.repo, args.tag, args.core)
    args.out.write_text(json.dumps(release, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(f"{args.out}: {release['tag'] or 'без тега'}, файлов {len(release['files'])}, ядро {release['core']['ref']}, "
          f"о новом — {len(release['notes'])} знаков")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
