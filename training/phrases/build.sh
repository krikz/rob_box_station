#!/usr/bin/env bash
# Сборка phrases_run: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# Программа для колонки лежит готовой в assets/phrases/phrases_run; CI (kws.yml) сверяет, что она собрана из этого исходника.
#
#   bash training/phrases/build.sh   →  out/phrases_run.aarch64, out/phrases_run.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /w python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    python -m ziglang cc -target "$1-linux-musl" -mcpu="$2" -O3 -ffast-math -static -s -w -o "out/phrases_run.$1" phrases_run.c -lm
  done
  chown "$0" out/phrases_run.*
' "$(id -u):$(id -g)"
ls -l out/phrases_run.*
