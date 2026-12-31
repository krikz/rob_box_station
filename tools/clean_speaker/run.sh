#!/bin/sh
# Чужой человек ставит колонку: чистая, как после рута, рядом — его компьютер. Всё по инструкции из README: установка одной
# строкой, первые слова, страница, кнопка, ключ. Нужны docker и qemu для arm (`docker run --rm --privileged
# tonistiigi/binfmt --install arm`); на колонке ничего не трогает.
#
#   tools/clean_speaker/run.sh          последний выпуск, как у людей
#   tools/clean_speaker/run.sh here     он же, а поверх — код и звуки из этой папки
#   KEEP=1 …                            не убирать за собой: docker exec -it clean-speaker sh
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
RBX=/data/opt/rbx
speaker() { docker exec -i clean-speaker "$@"; }
computer() { docker exec -i clean-computer "$@"; }
clean() { docker rm -f clean-speaker clean-computer >/dev/null 2>&1 || true; docker network rm clean-home >/dev/null 2>&1 || true; }
say() { printf '\n=== %s\n' "$*"; }
fail() { printf '=== НЕ ГОДЕН: %s\n' "$*"; speaker tail -n 30 /tmp/station.log | cut -c1-300; exit 1; }
# Ждать, пока в журнале колонки появится слово: $1 — слово, $2 — сколько раз по пять секунд.
waits() { n=0; until speaker grep -a -q "$1" /tmp/station.log 2>/dev/null; do n=$((n + 1)); [ $n -lt "$2" ] || fail "в журнале нет «$1»"; sleep 5; done; }
page() { computer curl -s -m 40 "$@"; }

[ "${KEEP:-0}" = 1 ] || trap clean EXIT
clean
docker build -q --platform linux/arm/v7 -t clean-speaker "$here/speaker" >/dev/null
docker build -q -t clean-computer "$here/computer" >/dev/null
docker network create clean-home >/dev/null
docker run -d --platform linux/arm/v7 --name clean-speaker --hostname igorek --network clean-home clean-speaker >/dev/null
docker run -d --name clean-computer --network clean-home clean-computer sleep infinity >/dev/null
computer cat /root/.ssh/id_ed25519.pub | speaker sh -c 'cat > /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys'
address=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' clean-speaker)

say "установка одной строкой на $address"
began=$(date +%s)
computer sh -s -- "$address" < "$root/install.sh"
echo "заняла $(($(date +%s) - began)) с, стоит $(speaker cat $RBX/VERSION)"
if [ "${1:-}" = here ]; then
    say "поверх — код из $root"
    ref=$(speaker cat $RBX/core_ref.txt)
    tar cf - -C "$root/scripts" --exclude=__pycache__ --exclude='S99*' . -C "$root" assets | speaker tar xf - -C $RBX
    echo "$ref" | speaker sh -c "cat > $RBX/core_ref.txt"  # ядро — какое поставили: новое ещё не выпущено
    speaker sh -c 'rm -f /tmp/heard/*; DELAY=0 setsid /etc/init.d/S99zzzrbxhost restart </dev/null >/dev/null 2>&1'
fi

say "первые слова"
waits 'первый день: hello no_keys' 40
speaker grep -a 'первый день' /tmp/station.log

say "страница без порта, кнопка, ключ с опечаткой"
page "http://$address/" | grep -q 'Хватит одного, MiniMax' || fail "страница не здоровается"
speaker press
waits 'первый день: save' 6
key() { page -w ' HTTP %{http_code}' --data-urlencode "wake=игорёк,игорек" -d volume=200 -d led=255 -d voice= -d ring=color -d tz=MSK-3 \
            --data-urlencode "MINIMAX_API_KEY=$1" "http://$address/save"; }
key sk-oops | grep -o 'MiniMax этот ключ не узнаёт' || fail "негодный ключ взяла"
speaker grep -q '^MINIMAX_API_KEY=$' $RBX/core/scripts/dialogue/.env || fail "негодный ключ записала"

say "ключ, о котором спросить некого, — беседа"
speaker sh -c 'echo 127.0.0.1 api.minimax.io >> /etc/hosts; press'
key sk-looks-like-a-key | grep -o 'Сохранено[^<]*' || fail "страница не ответила: перезапустилась раньше"
waits 'первый день: saved' 6
waits 'слушаю' 40
speaker sh -c 'ls /tmp/heard | wc -l' | xargs echo "прозвучало кусков:"
say ГОДЕН
