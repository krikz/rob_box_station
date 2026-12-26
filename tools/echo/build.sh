#!/usr/bin/env bash
# Сборка echo: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# SpeexDSP (BSD, лицензия — assets/echo/LICENSE.speexdsp) качается по тегу и сверяется по хешу.
# Программа для колонки лежит готовой в assets/echo/echo; CI (kws.yml) сверяет, что она собрана из этого исходника.
#
#   bash tools/echo/build.sh   →  out/echo.aarch64, out/echo.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /tmp python:3.12-slim bash -euc '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  python - <<EOF
import hashlib, io, tarfile, urllib.request
data = urllib.request.urlopen("https://codeload.github.com/xiph/speexdsp/tar.gz/refs/tags/SpeexDSP-1.2.1").read()
assert hashlib.sha256(data).hexdigest() == "d17ca363654556a4ff1d02cc13d9eb1fc5a8642c90b40bd54ce266c3807b91a7", "чужой архив"
tarfile.open(fileobj=io.BytesIO(data)).extractall("/tmp", filter="data")
EOF
  cd speexdsp-SpeexDSP-1.2.1
  sed -e "s/@INCLUDE_STDINT@/#include <stdint.h>/" -e "s/@SIZE16@/int16_t/" -e "s/@USIZE16@/uint16_t/" \
      -e "s/@SIZE32@/int32_t/" -e "s/@USIZE32@/uint32_t/" include/speex/speexdsp_config_types.h.in \
      > include/speex/speexdsp_config_types.h
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    python -m ziglang cc -target "$1-linux-musl" -mcpu="$2" -O3 -ffast-math -static -s -w \
      -DFLOATING_POINT -DUSE_SMALLFT -DEXPORT= -Iinclude -Ilibspeexdsp -o "/w/out/echo.$1" \
      /w/echo.c libspeexdsp/mdf.c libspeexdsp/fftwrap.c libspeexdsp/smallft.c -lm
  done
  chown "$0" /w/out/echo.*
' "$(id -u):$(id -g)"
ls -l out/echo.*
