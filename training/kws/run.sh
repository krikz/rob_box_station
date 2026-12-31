#!/usr/bin/env bash
# Обучение целиком на песочнице с видеокартой: корпус → озвучка → программа → честный замер → модель для колонки.
# Готовое не переделывается: менял config.yaml — удали data/synth.npz.
#
#   ./run.sh [минута UTC, с которой записи колонки — только проверка: 2026-12-24T06:00]
set -euo pipefail
cd "$(dirname "$0")"
since="${1:-}"
mkdir -p data/real/igorek data/real/_unknown_ data/miss data/noise out
if [ ! -x venv/bin/python ]; then  # на песочнице нет ensurepip — pip ставится колесом
  python3 -m venv --without-pip venv
  wheel=/tmp/pip-24.3.1-py3-none-any.whl
  curl -fsSL -o "$wheel" https://files.pythonhosted.org/packages/py3/p/pip/pip-24.3.1-py3-none-any.whl
  venv/bin/python "$wheel/pip" install -q "$wheel"
  venv/bin/python -m pip install -q torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121
  venv/bin/python -m pip install -q numpy omegaconf pyarrow pyyaml soundfile
fi
venv/bin/python corpora.py
[ -f data/corpus_cabin.npz ] || venv/bin/python cabin.py
[ -f data/synth.npz ] || venv/bin/python synth.py
[ -x out/kws_run.x86_64 ] || bash build_kws.sh
if [ -n "$since" ]; then
  venv/bin/python train.py --holdout "$since" --out out/holdout.bin
  venv/bin/python evaluate.py --since "$since" out/holdout.bin
fi
venv/bin/python train.py --out out/igorek.bin
echo "готово: out/igorek.bin → assets/kws/igorek.bin, out/kws_run.aarch64 → assets/kws/kws_run"
