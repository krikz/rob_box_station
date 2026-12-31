#!/bin/sh
# Свой центр сертификации и по сертификату сайту и серверам. Один раз: серверы прочли их, когда поднялись.
set -eu
cd /keys
[ ! -e proxy.pem ] || exit 0
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj /CN=stand -keyout ca.key -out ca.pem \
  -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign
for name in site proxy; do
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -subj "/CN=$name.test" -keyout "$name.key" -out "$name.csr"
  printf 'subjectAltName=DNS:%s.test\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' "$name" > "$name.ext"
  openssl x509 -req -in "$name.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -days 3650 -extfile "$name.ext" -out "$name.pem"
done
chmod a+r ./*
