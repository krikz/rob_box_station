#!/usr/bin/env bash
# Программа tunnel — дверь к Телеграму через сервер, с которого он виден: статически, aarch64 для колонки и x86-64 для
# проверки. Нужен только docker.
#
#   bash tools/tunnel/build.sh   →  out/tunnel.aarch64, out/tunnel.x86_64, out/LICENSES
#
# Программа для колонки и лицензии её библиотек лежат готовыми в assets/tunnel; CI (tunnel.yml) сверяет, что они — из
# этого исходника. Поэтому всё закреплено: Rust — образом, библиотеки — Cargo.lock, компилятор Си для ring — Zig по хешу.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
mkdir -p out
# shellcheck disable=SC2016  # подставляется внутри контейнера
docker run --rm -v "$PWD:/tunnel" -v tunnel-cargo:/usr/local/cargo/registry -w /tunnel rust:1.91.1 bash -euo pipefail -c '
  python3 - <<EOF
import hashlib, io, urllib.request, zipfile
wheel = urllib.request.urlopen("https://files.pythonhosted.org/packages/0c/b7/ecfdce6368cc3664d301f7f52db4fe1004aa7da7a12c4a9bf1de534ff6ab/ziglang-0.13.0-py3-none-manylinux_2_12_x86_64.manylinux2010_x86_64.musllinux_1_1_x86_64.whl").read()
assert hashlib.sha256(wheel).hexdigest() == "3ce0c9f16547e5d61b32e0d226926e9a2552ef4b91fccf7ab5ea1a623a77824b", "чужой Zig"
zipfile.ZipFile(io.BytesIO(wheel)).extractall("/zig")
EOF
  chmod +x /zig/ziglang/zig
  printf "#!/bin/sh\nexec /zig/ziglang/zig ar \"\$@\"\n" > /zig/ar
  chmod +x /zig/ar
  for machine in "aarch64 cortex-a53 cortex_a53" "x86_64 x86-64-v2 x86_64_v2"; do
    set -- $machine
    target=$1-unknown-linux-musl
    rustup target add "$target"
    # cargo сам говорит компилятору, для какой машины собирать, но на языке clang: Zig понимает по-своему.
    cat > "/zig/cc-$1" <<EOF
#!/bin/sh
for word; do
  shift
  case "\$word" in --target=*) ;; *) set -- "\$@" "\$word" ;; esac
done
exec /zig/ziglang/zig cc -target $1-linux-musl -mcpu=$3 "\$@"
EOF
    chmod +x "/zig/cc-$1"
    export "CC_${target//-/_}=/zig/cc-$1" "AR_${target//-/_}=/zig/ar"
    # rust-lld и свой musl: чужого компоновщика не нужно.
    export RUSTFLAGS="-C target-cpu=$2 -C linker=rust-lld -C link-self-contained=yes -C target-feature=+crt-static"
    CARGO_TARGET_DIR=/build cargo build --release --locked --target "$target"
    cp "/build/$target/release/tunnel" "out/tunnel.$1"
  done
  python3 licenses.py > out/LICENSES
  chown "$0" out/*
' "$(id -u):$(id -g)"
ls -l out
