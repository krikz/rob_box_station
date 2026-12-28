#!/usr/bin/env bash
# Сборка voice: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# Программа для колонки лежит готовой в assets/voice/voice; CI (voice.yml) сверяет, что она собрана из этого исходника.
# Сам Opus — исходники libopus из выпуска OPUS, без ассемблера: речь в один канал процессору колонки не нагрузка.
#
#   bash tools/voice/build.sh   →  out/voice.aarch64, out/voice.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /w -e OPUS=1.4 python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  mkdir /opus
  python -c "import sys, urllib.request as net; sys.stdout.buffer.write(net.urlopen(sys.argv[1], timeout=60).read())" \
    "https://codeload.github.com/xiph/opus/tar.gz/refs/tags/v$OPUS" | tar xz -C /opus --strip-components=1
  parts=$(ls /opus/{celt,silk,silk/float,src}/*.c | grep -v -E "demo|compare|train")
  defines="-DOPUS_BUILD -DUSE_ALLOCA -DHAVE_ALLOCA_H -DHAVE_LRINT -DHAVE_LRINTF -DPACKAGE_VERSION=\"$OPUS\""
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    zig="-target $1-linux-musl -mcpu=$2 -Os -fno-sanitize=undefined -ffunction-sections -fdata-sections"
    python -m ziglang cc $zig -Wall -Wextra -I/opus/include -c voice.c -o /tmp/voice.o
    python -m ziglang cc $zig -static -s -w -Wl,--gc-sections $defines \
      -I/opus/include -I/opus/celt -I/opus/silk -I/opus/silk/float -o "out/voice.$1" /tmp/voice.o $parts -lm
  done
  cp /opus/COPYING out/COPYING
  chown "$0" out/voice.* out/COPYING
' "$(id -u):$(id -g)"
ls -l out/voice.*
