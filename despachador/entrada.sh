#!/bin/sh
set -e
mkdir -p /datos/entrada
if [ -z "$(ls -A /datos/entrada)" ]; then
  echo "generando 64 imagenes de 1024x1024..."
  for i in $(seq -w 1 64); do /app/generar /datos/entrada/img$i.ppm 1024 1024 > /dev/null; done
fi
exec python despachar.py