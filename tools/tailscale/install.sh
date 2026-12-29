#!/bin/sh
# Поставить собранный Tailscale на колонку: tools/tailscale/install.sh 10.1.1.13 [порт SSH, 2222]
# Вход — один раз и руками: последняя строка скажет, что набрать, а Tailscale пришлёт ссылку. Ключ входа в команду не
# подставляй: он останется в истории.
set -eu
HOST="${1:?укажи IP колонки: tools/tailscale/install.sh 10.1.1.13}"
PORT="${2:-2222}"
HERE=$(cd "$(dirname "$0")" && pwd)
SSH="ssh -o ConnectTimeout=10 -p $PORT root@$HOST"
[ -f "$HERE/out/tailscaled" ] || { echo "сначала собери: tools/tailscale/build.sh"; exit 1; }
need=$(($(wc -c < "$HERE/out/tailscaled") / 1024 / 1024 + 4))
free=$($SSH -n "df -m /data | tail -1 | awk '{print \$4}'")
[ "${free%.*}" -ge "$need" ] || { echo "на колонке свободно $free МБ, а нужно $need"; exit 1; }
$SSH "mkdir -p /data/opt/tailscale /data/opt/bin && cat > /data/opt/tailscale/tailscaled.new" < "$HERE/out/tailscaled"
$SSH "cat > /data/opt/tailscale/S99ztailscale" < "$HERE/S99ztailscale"
$SSH -n 'set -e
  cd /data/opt/tailscale
  chmod 755 tailscaled.new S99ztailscale
  ./tailscaled.new --version > /dev/null
  mv tailscaled.new tailscaled
  ln -sf tailscaled tailscale
  ln -sf /data/opt/tailscale/tailscaled /data/opt/bin/tailscale
  touch on
  if ! cmp -s S99ztailscale /etc/init.d/S99ztailscale; then
    mount -o remount,rw /
    cp S99ztailscale /etc/init.d/
  fi
  /etc/init.d/S99ztailscale restart
  # Старый файл ещё могла читать служба: корень закроется, как только она его отпустит.
  tries=8
  until mount -o remount,ro / 2> /dev/null || [ $((tries -= 1)) -le 0 ]; do sleep 5; done'
echo "Стоит. Теперь войти, один раз:"
echo "  $SSH /data/opt/bin/tailscale up --accept-dns=false --netfilter-mode=off --hostname=igorek"
