#!/usr/bin/env bash
# Build chimera-live as static programs: aarch64 and armv7 for the speaker, x86-64 for a PC.
#
#   tools/chimera_live/build.sh [target...]
#
# Needs only docker. The programs land in target/<target>/release/chimera-live.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

image=rust:1.91.1
targets=("$@")
if [ ${#targets[@]} -eq 0 ]; then
  targets=(aarch64-unknown-linux-musl armv7-unknown-linux-musleabihf x86_64-unknown-linux-musl)
fi

# shellcheck disable=SC2016  # expanded inside the container
docker run --rm \
  -v "$PWD:/live" \
  -v chimera-live-cargo:/usr/local/cargo/registry \
  -w /live "$image" \
  bash -euc '
    rustup target add "$@"
    for target in "$@"; do
      case "$target" in
        aarch64-* | armv7-*) cpu=cortex-a53 ;;
        *) cpu=x86-64 ;;
      esac
      # rust-lld and the self-contained musl: no cross compiler is needed
      export RUSTFLAGS="-C target-cpu=$cpu -C linker=rust-lld -C link-self-contained=yes -C target-feature=+crt-static"
      cargo build --release --locked --target "$target"
      ls -l "target/$target/release/chimera-live"
    done
  ' build "${targets[@]}"
