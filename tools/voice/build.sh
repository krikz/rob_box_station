#!/usr/bin/env bash
# Сборка voice: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# Программа для колонки лежит готовой в assets/voice/voice; CI (voice.yml) сверяет, что она собрана из этого исходника.
# Сам Opus — исходники libopus из выпуска OPUS, без ассемблера: речь в один канал процессору колонки не нагрузка. MP3
# разбирает minimp3, один файл (CC0), тот же, что у tools/player; сверяется по хешу.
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
  python - <<EOF
import hashlib, urllib.request
data = urllib.request.urlopen("https://raw.githubusercontent.com/lieff/minimp3/43ca0d8b20ff6a03c69de11f355364fc290c0cb7/minimp3.h", timeout=60).read()
assert hashlib.sha256(data).hexdigest() == "fd0653dd2fc64a508013bf1069259a1d83dd225ebbebc2971295f1249603bd4e", "чужой minimp3.h"
open("/opus/minimp3.h", "wb").write(data)
EOF
  parts=$(ls /opus/{celt,silk,silk/float,src}/*.c | grep -v -E "demo|compare|train")
  defines="-DOPUS_BUILD -DUSE_ALLOCA -DHAVE_ALLOCA_H -DHAVE_LRINT -DHAVE_LRINTF -DPACKAGE_VERSION=\"$OPUS\""
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    zig="-target $1-linux-musl -mcpu=$2 -Os -fno-sanitize=undefined -ffunction-sections -fdata-sections"
    python -m ziglang cc $zig -Wall -Wextra -I/opus/include -isystem /opus -c voice.c -o /tmp/voice.o
    python -m ziglang cc $zig -static -s -w -Wl,--gc-sections $defines \
      -I/opus/include -I/opus/celt -I/opus/silk -I/opus/silk/float -o "out/voice.$1" /tmp/voice.o $parts -lm
  done
  cp /opus/COPYING out/COPYING
  chown "$0" out/voice.* out/COPYING
' "$(id -u):$(id -g)"
ls -l out/voice.*
