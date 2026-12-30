#!/bin/sh
# Проверить Bluetooth машины (scripts/station_car_link.py) на настоящем BlueZ, без адаптера и без самого Bluetooth:
# виртуальная Linux, в ней два виртуальных радио — на одном поддельный адаптер ELM327, на другом код колонки.
#
#   tools/car_bench/run.sh classic                          код 1234, порт первый
#   tools/car_bench/run.sh classic --pin 0000 --channel 5   код не с первого раза, порт пятый
#   tools/car_bench/run.sh classic --modern                 сопряжение без кода
#   tools/car_bench/run.sh le                               Bluetooth LE
#
# Нужны docker и /dev/kvm (WSL2 годится). Первый раз — минут пять, дальше — меньше минуты.
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
work=${CAR_BENCH_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/car_bench}
mkdir -p "$work"
if [ ! -s "$work/base.gz" ] || [ "$here/Dockerfile" -nt "$work/base.gz" ]; then
    docker build -q -t car-bench-guest --target guest "$here"
    docker build -q -t car-bench-qemu --target qemu "$here"
    guest=$(docker create car-bench-guest)
    docker export "$guest" | docker run --rm -i -v "$work:/out" car-bench-qemu bash -c '
        mkdir /r && tar x -C /r && mv /r/kernel /out/kernel &&
        cd /r && find . -xdev | cpio -o -H newc 2>/dev/null | gzip -1 > /out/base.new && mv /out/base.new /out/base.gz'
    docker rm "$guest" > /dev/null
fi
docker run --rm --device /dev/kvm -v "$work:/w" -v "$root:/repo:ro" -e "ARGS=$*" car-bench-qemu bash -c '
    mkdir -p /over/bench/assets && cd /over
    cp -r /repo/scripts /repo/tests bench/ && cp -r /repo/assets/car bench/assets/
    cp /repo/tools/car_bench/bench.py bench/ && cp /repo/tools/car_bench/init init && chmod +x init
    echo "$ARGS" > bench/args
    find . | cpio -o -H newc 2>/dev/null | gzip -1 > /over.gz
    cat /w/base.gz /over.gz > /all.gz
    timeout 300 qemu-system-x86_64 -enable-kvm -cpu host -m 3000 -smp 2 -nographic -no-reboot -kernel /w/kernel \
        -initrd /all.gz -append "console=ttyS0 quiet loglevel=3 sysrq_always_enabled=1"' |
    tr -d '\r' | sed -n '/=== СТЕНД/,/=== .*ГОДЕН/p' | tee "$work/last.txt"
grep -q '^=== ГОДЕН' "$work/last.txt"
