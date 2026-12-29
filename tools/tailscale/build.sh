#!/bin/sh
# Tailscale для колонки: из исходника, одним файлом на службу и команду. Обычная сборка — 60 МБ, а у колонки на всё
# свободны девять; без того, что ей ни к чему (выходной узел, файлы, SSH, страница, облака), — 18 МБ на диске и от 23 до
# 30 МБ в памяти. Процессор у неё 64-битный, хотя программы вокруг — нет.
#
#   tools/tailscale/build.sh          → tools/tailscale/out/tailscaled (нужен docker; минуты три)
#   tools/tailscale/install.sh 10.1.1.13
#
# Проверено 27.12.2026 на колонке дома: такая и стоит.
set -eu
VERSION=1.106.6
GO=golang:1.27.5
HERE=$(cd "$(dirname "$0")" && pwd)
OMIT="
ace acme advertiseexitnode advertiseroutes androidbin androiddns appconnectors aws bird c2n capture
clientmetrics clientupdate cloud colorable completion completion_scripts conn25 connreject dbus
debugeventbus debugportmapper desktop_sessions dnsresolvecache doctor drive exitnodehealth favorites
flashappliance gro hujsonconf identityfederation kube linkspeed linuxdnsfight listenrawdisco logtail
netlog networkmanager oauthkey outboundproxy peerapiclient peerapiserver portlist posture qrcodes
relayserver remoteconfig resolved routecheck runtimemetrics sdnotify serve serviceclientprefs ssh
synology syslog syspolicy systray taildrop tailnetlock tap tpm tundevstats unixsocketidentity
useexitnode useproxy usermetrics useroutes wakeonlan webbrowser webclient
"
TAGS=ts_include_cli$(for name in $OMIT; do printf ',ts_omit_%s' "$name"; done)
mkdir -p "$HERE/out"
docker run --rm -v "$HERE/out:/out" "$GO" sh -euc "
  git clone -q --depth 1 --branch v$VERSION https://github.com/tailscale/tailscale /src
  cd /src
  CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -tags '$TAGS' -o /out/tailscaled \
    -ldflags '-s -w -X tailscale.com/version.shortStamp=$VERSION -X tailscale.com/version.longStamp=$VERSION-rbx' \
    ./cmd/tailscaled
  chown $(id -u):$(id -g) /out/tailscaled"
ls -l "$HERE/out/tailscaled"
