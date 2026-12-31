"""Лицензии библиотек, из которых собрана программа: их просят прикладывать. Печатает ``assets/tunnel/LICENSES``."""

import collections
import json
import re
import subprocess
from pathlib import Path

MACHINE = "aarch64-unknown-linux-musl"
RUST = """tunnel is built from these libraries.

Rust and its standard library: MIT, https://www.rust-lang.org
musl: MIT, Copyright (c) 2005-2020 Rich Felker, et al., https://musl.libc.org"""


def _cargo(*words: str) -> str:
    return subprocess.run(["cargo", *words], check=True, capture_output=True, text=True).stdout


def _licence(folder: Path, terms: str) -> tuple:
    """Чьё и на каких условиях. На выбор дают несколько — берём короткую; у MIT условия у всех одни и те же."""
    files = sorted(file for file in folder.iterdir() if re.match(r"(?i)(licen[sc]e|copying|copyright)", file.name))
    if " OR " in terms and " AND " not in terms:
        files = [file for file in files if re.search(r"(?i)mit|cc0", file.name)] or files
    text = "\n\n".join(file.read_text(encoding="utf-8").strip() for file in files if file.is_file()) or terms
    whose, granted, rest = text.partition("Permission is hereby granted, free of charge")
    if not granted or len(rest) > 1100:
        return "", text
    whose = " / ".join(line.strip() for line in whose.splitlines() if re.search(r"(?i)copyright", line))
    return whose, " ".join((granted + rest).split())


def main() -> None:
    folders = {(one["name"], one["version"]): (Path(one["manifest_path"]).parent, one["license"] or "")
               for one in json.loads(_cargo("metadata", "--locked", "--format-version", "1"))["packages"]}
    # Макросы работают при сборке и в программу не попадают.
    tree = _cargo("tree", "--locked", "--edges", "normal,no-proc-macro", "--prefix", "none", "--target", MACHINE)
    used = sorted({tuple(line.split()[:2]) for line in tree.splitlines() if line})
    same = collections.defaultdict(list)
    for name, version in used:
        if name != "tunnel":
            whose, terms = _licence(*folders[name, version.removeprefix("v")])
            same[terms].append(f"{name} {version}" + (f": {whose}" if whose else ""))
    print(RUST)
    for terms, names in same.items():
        print("\n" + "=" * 80, *names, "", terms, sep="\n")


main()
