#!/usr/bin/env bash
# Escribe el lote de entrada con el generador del motor: LOTE_N imágenes PPM
# de LOTE_ANCHO x LOTE_ALTO en DESTINO. Si el lote ya está, no hace nada, así
# que repetir una medición no regenera nada.
# Lo usan el servicio "generador" de Docker Compose y el initContainer del Job
# de Kubernetes, los dos con la imagen del trabajador.
set -euo pipefail
DESTINO="${DESTINO:-/datos/entrada}"
LOTE_N="${LOTE_N:-16}"
LOTE_ANCHO="${LOTE_ANCHO:-2048}"
LOTE_ALTO="${LOTE_ALTO:-2048}"
GENERAR="${GENERAR:-/app/generar}"

mkdir -p "$DESTINO" "$(dirname "$DESTINO")/salida"
hay=$(find "$DESTINO" -maxdepth 1 -name 'img_*.ppm' | wc -l)
if [[ "$hay" -eq "$LOTE_N" ]]; then
    echo "el lote ya existe: $hay imágenes en $DESTINO"
else
    rm -f "$DESTINO"/img_*.ppm
    "$GENERAR" "$DESTINO/img_000.ppm" "$LOTE_ANCHO" "$LOTE_ALTO"
    i=1
    while [[ "$i" -lt "$LOTE_N" ]]; do
        cp "$DESTINO/img_000.ppm" "$(printf '%s/img_%03d.ppm' "$DESTINO" "$i")"
        i=$((i + 1))
    done
    echo "lote escrito: $LOTE_N imágenes de ${LOTE_ANCHO}x${LOTE_ALTO} en $DESTINO"
fi
# La salida de la corrida anterior se borra para que no se confunda con la nueva.
rm -f "$(dirname "$DESTINO")"/salida/*
# El despachador corre sin privilegios y necesita escribir la salida.
chmod -R a+rwX "$(dirname "$DESTINO")"
