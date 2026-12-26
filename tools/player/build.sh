#!/usr/bin/env bash
# Сборка player: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# minimp3 (CC0) качается по хешу коммита и сверяется. Программа для колонки лежит готовой в assets/player/player;
# CI (kws.yml) сверяет, что она собрана из этого исходника.
#
#   bash tools/player/build.sh   →  out/player.aarch64, out/player.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /tmp python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  python - <<EOF
import hashlib, urllib.request
data = urllib.request.urlopen("https://raw.githubusercontent.com/lieff/minimp3/43ca0d8b20ff6a03c69de11f355364fc290c0cb7/minimp3.h").read()
assert hashlib.sha256(data).hexdigest() == "fd0653dd2fc64a508013bf1069259a1d83dd225ebbebc2971295f1249603bd4e", "чужой minimp3"
open("/tmp/minimp3.h", "wb").write(data)
EOF
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    python -m ziglang cc -target "$1-linux-musl" -mcpu="$2" -O3 -ffast-math -static -s -Wall -Wextra -isystem /tmp \
      -o "/w/out/player.$1" /w/player.c -lm
  done
  chown "$0" /w/out/player.*
' "$(id -u):$(id -g)"
ls -l out/player.*
