#!/usr/bin/env bash
# The voice engine of chimera-live: CHIMERA at a pinned commit, made several times faster by
# engine.patch. Lands in engine/, which is not in git; does nothing when it is already there.
#
#   tools/chimera_live/engine.sh
#
# To change the patch, edit engine/, run its tests there and write the difference down:
#
#   git -C engine add -A crates && git -C engine diff --cached --full-index > engine.patch
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

source=https://github.com/jamesondh/chimera-vocal-synth
commit=caf270abf893bdc63f6342059d4468f754edf5c6

version="$commit $(sha256sum <engine.patch)"
stamp=engine/.git/chimera-live
if [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$version" ]; then
  exit 0
fi
rm -rf engine
git init --quiet engine
git -C engine fetch --quiet --depth 1 "$source" "$commit"
git -C engine -c advice.detachedHead=false checkout --quiet FETCH_HEAD
git -C engine apply --index ../engine.patch
echo "$version" >"$stamp"
