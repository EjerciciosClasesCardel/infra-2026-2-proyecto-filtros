#!/usr/bin/env bash
# Corre el arnés para 1, 2, 4 y 8 hilos sobre la imagen de medición y deja
# la tabla en mediciones/motor.csv.
#
#   bash bench/medir.sh imagen.ppm gaussiano sobel=suavizada.pgm otsu=bordes.pgm gris,gaussiano,sobel,otsu
# MEDICION_SALIDA permite conservar corridas distintas en archivos separados.
set -euo pipefail

if [ $# -lt 2 ]; then
    echo "uso: bash bench/medir.sh <imagen> <filtro[=imagen]> [filtro[=imagen] ...]" >&2
    exit 2
fi

imagen="$1"
shift
directorio_motor="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
salida="${MEDICION_SALIDA:-$directorio_motor/../mediciones/motor.csv}"
repeticiones=5

temporal="$(mktemp -- "${salida}.XXXXXX")"
trap 'rm -f -- "$temporal"' EXIT
echo "filtro,hilos,repeticion,milisegundos" > "$temporal"
for especificacion in "$@"; do
    filtro="${especificacion%%=*}"
    entrada="$imagen"
    if [[ "$especificacion" == *=* ]]; then
        entrada="${especificacion#*=}"
    fi
    for hilos in 1 2 4 8; do
        OMP_NUM_THREADS="$hilos" OMP_DYNAMIC=false \
            "$directorio_motor/arnes" "$filtro" "$entrada" "$repeticiones" >> "$temporal"
    done
done

mv -- "$temporal" "$salida"
echo "escrito $salida con $(( $(wc -l < "$salida") - 1 )) filas"
