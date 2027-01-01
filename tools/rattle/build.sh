#!/usr/bin/env bash
# Сборка rattle: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# Программа для колонки лежит готовой в assets/rattle/rattle; CI (rattle.yml) сверяет, что она собрана из этого исходника.
#
#   bash tools/rattle/build.sh   →  out/rattle.aarch64, out/rattle.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /w python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    python -m ziglang cc -target "$1-linux-musl" -mcpu="$2" -O3 -ffast-math -static -s -Wall -Wextra \
      -o "out/rattle.$1" rattle.c -lm
  done
  chown "$0" out/rattle.*
' "$(id -u):$(id -g)"
ls -l out/rattle.*
