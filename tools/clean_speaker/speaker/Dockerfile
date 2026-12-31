# Колонка сразу после рута: armv7, busybox, ssh на 2222 — и ничего нашего. Звук, сеть, микрофон и кнопки подставные.
FROM --platform=linux/arm/v7 debian:bookworm-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends openssh-server busybox procps ca-certificates >/dev/null \
 && mkdir -p /run/sshd /bb /data/opt /root/.ssh /etc/profile.d && busybox --install -s /bb
COPY fake/ /fake/
RUN chmod +x /fake/* && printf 'Port 2222\nPermitRootLogin yes\nHostKey /etc/ssh/ssh_host_ed25519_key\nSetEnv PATH=/fake:/bb:/usr/sbin:/usr/bin:/sbin:/bin\n' > /etc/ssh/sshd_config
ENV PATH=/fake:/bb:/usr/sbin:/usr/bin:/sbin:/bin
CMD ["/fake/power"]
