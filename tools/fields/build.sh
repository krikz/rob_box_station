#!/usr/bin/env bash
# Сборка fields: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# Программа для колонки лежит готовой в assets/fields/fields; CI (fields.yml) сверяет, что она собрана из этого исходника.
#
#   bash tools/fields/build.sh   →  out/fields.aarch64, out/fields.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /w python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    python -m ziglang cc -target "$1-linux-musl" -mcpu="$2" -O3 -ffast-math -fno-finite-math-only -static -s -w \
      -o "out/fields.$1" fields.c -lm
  done
  chown "$0" out/fields.*
' "$(id -u):$(id -g)"
ls -l out/fields.*
