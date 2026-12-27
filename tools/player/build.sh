#!/usr/bin/env bash
# Сборка player: статически, без зависимостей (musl) — aarch64 для колонки и x86-64 для проверки. Нужен только docker.
# minimp3 (CC0) и FFmpeg (LGPL 2.1+) качаются и сверяются по хешу; архив FFmpeg — с подписью авторов, проверена 27.12.2026
# (ключ FCF9 86EA 15E6 E293 A564 4F10 B432 2F04 D676 58D8). Из FFmpeg берутся только разборщики звука: AAC, Ogg, Opus, FLAC
# и коробки, в которых их шлют. Программа для колонки лежит готовой в assets/player/player; CI (player.yml) сверяет, что она
# собрана из этого исходника. Захотели другой FFmpeg — поменяйте здесь адрес и хеш и соберите снова: так велит LGPL.
#
#   bash tools/player/build.sh   →  out/player.aarch64, out/player.x86_64
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/w" -v kws-run-pip:/root/.cache/pip -w /tmp python:3.12-slim bash -euo pipefail -c '
  pip install --quiet --root-user-action=ignore --disable-pip-version-check ziglang==0.13.0
  (apt-get update && apt-get install -y --no-install-recommends make xz-utils) > apt.log 2>&1 || { tail apt.log; exit 1; }
  python - <<EOF
import hashlib, urllib.request
for name, url, known in (
    ("minimp3.h", "https://raw.githubusercontent.com/lieff/minimp3/43ca0d8b20ff6a03c69de11f355364fc290c0cb7/minimp3.h",
     "fd0653dd2fc64a508013bf1069259a1d83dd225ebbebc2971295f1249603bd4e"),
    ("ffmpeg.tar.xz", "https://ffmpeg.org/releases/ffmpeg-8.1.4.tar.xz",
     "8155bdaf6640bfcec206d543a152832d1737a225eb64edf7d9e4f912f0f04bac")):
    data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "rob_box_station"})).read()
    assert hashlib.sha256(data).hexdigest() == known, "чужой " + name
    open("/tmp/" + name, "wb").write(data)
EOF
  tool() { printf "#!/bin/sh\nexec python -m ziglang %s \"\$@\"\n" "$2" > "/tmp/$1"; chmod +x "/tmp/$1"; }
  tool ar ar; tool ranlib ranlib; tool host-cc "cc -target x86_64-linux-musl"
  for target in "aarch64 cortex_a53" "x86_64 x86_64_v2"; do
    set -- $target
    tool cc "cc -target $1-linux-musl -mcpu=$2"
    rm -rf src && mkdir src && tar xJf ffmpeg.tar.xz -C src --strip-components=1
    (cd src && ./configure --enable-cross-compile --target-os=linux --arch="$1" --cc=/tmp/cc --ld=/tmp/cc --ar=/tmp/ar \
       --ranlib=/tmp/ranlib --nm=true --strip=true --host-cc=/tmp/host-cc --host-ld=/tmp/host-cc --prefix="/tmp/av-$1" \
       --disable-everything --disable-autodetect --disable-programs --disable-doc --disable-network --disable-avdevice \
       --disable-avfilter --disable-swscale --disable-debug --disable-asm --disable-symver \
       --enable-demuxer=aac,ogg,flac,mpegts,mov --enable-parser=aac,aac_latm,opus,vorbis,flac,mpegaudio \
       --enable-decoder=aac,aac_latm,vorbis,opus,flac,mp3float,mp2float && make -j"$(nproc)" && make install) \
       > av.log 2>&1 || { tail -30 av.log; exit 1; }
    python -m ziglang cc -target "$1-linux-musl" -mcpu="$2" -O3 -ffast-math -static -s -Wall -Wextra \
      -ffunction-sections -fdata-sections -Wl,--gc-sections -isystem /tmp -isystem "/tmp/av-$1/include" -o "/w/out/player.$1" \
      /w/player.c "/tmp/av-$1/lib/libavformat.a" "/tmp/av-$1/lib/libavcodec.a" "/tmp/av-$1/lib/libswresample.a" \
      "/tmp/av-$1/lib/libavutil.a" -lm
  done
  chown "$0" /w/out/player.*
' "$(id -u):$(id -g)"
ls -l out/player.*
