#!/usr/bin/env bash
# Сборка hearing для колонки: 32-битный ARM и её glibc 2.30 — такой же, как библиотека прошивки. Нужен только docker.
# Готовая программа лежит в assets/hearing/hearing; CI (kws.yml) сверяет, что она собрана из этого исходника.
#
#   bash tools/hearing/build.sh   →  out/hearing
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /w python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.15.1
  python -m ziglang cc -target arm-linux-gnueabihf.2.30 -mcpu=cortex_a7 -O2 -s -Wall -Wextra -Werror \
    -Wl,--disable-new-dtags,-rpath,/system/vendor/quasar/libs -o out/hearing hearing.c -ldl
  chown "$0" out/hearing
' "$(id -u):$(id -g)"
ls -l out/hearing
