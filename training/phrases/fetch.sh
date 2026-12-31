#!/usr/bin/env bash
# Golos (Сбер, SberDevices) в Opus: проверочные куски, вся речь издалека и шесть кусков из шестнадцати — вблизи. Кусок качается
# под именем *.part, и обучение читает его уже таким; оборвалось — продолжит с того же места.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p tar
base=https://huggingface.co/datasets/Sh1man/golos_opus/resolve/main
for path in farfield/test/test-00000 crowd/test/test-00000 farfield/train/train-0000{0,1} crowd/train/train-0000{0..5}; do
  name=tar/${path//\//_}.tar
  [ -s "$name" ] && continue
  until wget -q -c -O "$name.part" "$base/$path.tar?download=true"; do sleep 5; done
  mv "$name.part" "$name"
  echo "$name"
done
