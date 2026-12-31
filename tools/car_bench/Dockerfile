# Стенд Bluetooth без Bluetooth: Linux с настоящим BlueZ (guest) и машина, в которой он запустится (qemu).
FROM debian:bookworm AS guest
RUN apt-get update -qq \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    linux-image-amd64 bluez bluez-test-tools dbus python3 python3-pip kmod iproute2 procps >/dev/null
RUN pip install -q --break-system-packages dbus-next==0.2.3
# от ядра нужны только само оно, Bluetooth и шифры
RUN cp /boot/vmlinuz-* /kernel && cd /lib/modules/*/kernel \
 && rm -rf drivers/gpu drivers/net drivers/media drivers/infiniband drivers/scsi drivers/staging drivers/iio \
    drivers/usb drivers/ata drivers/md drivers/hwmon drivers/input sound fs \
 && depmod "$(ls /lib/modules)" \
 && rm -rf /boot/* /var/lib/apt /var/cache/apt /usr/share/doc /usr/share/locale

FROM debian:bookworm AS qemu
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends qemu-system-x86 seabios cpio >/dev/null
