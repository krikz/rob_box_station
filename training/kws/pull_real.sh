#!/usr/bin/env bash
# С ПК (Git Bash): забрать живые примеры, накопленные колонкой, на песочницу и очистить колонку.
#   pos (облако записало имя) → data/real/igorek, neg (чужая фраза, где модели почудилось имя) → data/real/_unknown_
#   miss (облако имя потеряло или звали ещё раз следом) → data/miss: где звали и правда — вписать имя файла в
#   data/calls.txt (текст облака — в index.jsonl); остальное train.py возьмёт как шум комнаты
# Переменные: STATION (root@10.1.1.13, порт 2222), SANDBOX (ros2@10.1.1.250), KWS (~/kws на песочнице).
set -euo pipefail
STATION="${STATION:-root@10.1.1.13}"
SANDBOX="${SANDBOX:-ros2@10.1.1.250}"
KWS="${KWS:-kws}"
SSH_ST=(ssh -o BatchMode=yes -p 2222 "$STATION")
SSH_SB=(ssh -o BatchMode=yes "$SANDBOX")
n=$("${SSH_ST[@]}" 'ls /data/opt/rbx/kws_real/pos /data/opt/rbx/kws_real/neg /data/opt/rbx/kws_real/miss 2>/dev/null | grep -c real__ || true')
echo "на колонке примеров: $n"
[ "$n" -gt 0 ] || exit 0
"${SSH_ST[@]}" 'cd /data/opt/rbx/kws_real && tar cf - $(ls -d pos neg miss index.jsonl 2>/dev/null)' | "${SSH_SB[@]}" "set -e; command -v ffmpeg > /dev/null; t=\$(mktemp -d); tar xf - -C \$t;
  for f in \$t/*/*.ogg; do
    [ -f \$f ] || continue;
    ffmpeg -v error -i \$f -ar 16000 -ac 1 -bitexact -map_metadata -1 \${f%.ogg}.wav < /dev/null && rm \$f;
  done;
  [ -f \$t/index.jsonl ] && sed -i 's/\.ogg\"/.wav\"/' \$t/index.jsonl || true;
  mkdir -p $KWS/data/real/igorek $KWS/data/real/_unknown_ $KWS/data/miss;
  [ -d \$t/pos ] && mv \$t/pos/*.wav $KWS/data/real/igorek/ 2>/dev/null || true;
  [ -d \$t/neg ] && mv \$t/neg/*.wav $KWS/data/real/_unknown_/ 2>/dev/null || true;
  [ -d \$t/miss ] && mv \$t/miss/*.wav $KWS/data/miss/ 2>/dev/null || true;
  [ -f \$t/index.jsonl ] && cat \$t/index.jsonl >> $KWS/data/index.jsonl || true;
  rm -rf \$t; echo \"на песочнице: вейк \$(ls $KWS/data/real/igorek | wc -l), чужие \$(ls $KWS/data/real/_unknown_ | wc -l), промахи \$(ls $KWS/data/miss | wc -l)\""
"${SSH_ST[@]}" 'rm -f /data/opt/rbx/kws_real/*/real__* /data/opt/rbx/kws_real/index.jsonl'
