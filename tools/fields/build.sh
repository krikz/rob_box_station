#!/usr/bin/env bash
# Сборка fields: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# Программа для колонки лежит готовой в assets/fields/fields; CI (fields.yml) сверяет, что она собрана из этого исходника.
# Движок картинок берётся у самой лампы, из её выпуска (LAMP): новый выпуск меняет язык — меняем и номер здесь.
#
#   bash tools/fields/build.sh   →  out/fields.aarch64, out/fields.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /w -e LAMP=v0.4.0 python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  mkdir /lamp
  python -c "import sys, urllib.request as net; sys.stdout.buffer.write(net.urlopen(sys.argv[1], timeout=60).read())" \
    "https://codeload.github.com/GOODWORKRINKZ/mylamp/tar.gz/refs/tags/$LAMP" | tar xz -C /lamp --strip-components=1
  engine=$(ls /lamp/src/live/dsl/*.cpp /lamp/src/live/runtime/{Compiler,Executor,PixelFont}.cpp \
              /lamp/src/{FrameBuffer,MatrixLayout,effects/ClockOverlay}.cpp)
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    zig="-target $1-linux-musl -mcpu=$2"
    python -m ziglang cc $zig -O3 -ffast-math -fno-finite-math-only -c fields.c -o /tmp/fields.o
    python -m ziglang c++ $zig -O2 -std=c++17 -fno-exceptions -fno-rtti -static -s -w -I/lamp/include \
      -o "out/fields.$1" /tmp/fields.o lux.cpp $engine
  done
  chown "$0" out/fields.*
' "$(id -u):$(id -g)"
ls -l out/fields.*
