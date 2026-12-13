#!/usr/bin/env bash
# Corre el arnés para 1, 2, 4 y 8 hilos sobre la imagen de medición y deja
# la tabla en mediciones/motor.csv (columnas filtro,hilos,repeticion,milisegundos).
#
#   bash bench/medir.sh /tmp/medicion.ppm             # todos los filtros
#   bash bench/medir.sh /tmp/medicion.ppm gris caja   # solo los que se pidan
#
# Se puede correr desde cualquier carpeta. Reescribe el CSV completo, así que
# si se mide un subconjunto hay que volver a medir el resto.
set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "uso: bash bench/medir.sh <imagen.ppm> [filtro...]" >&2
    exit 2
fi

motor_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
imagen="$1"
shift

filtros=("$@")
if [[ ${#filtros[@]} -eq 0 ]]; then
    filtros=(gris caja
             gaussiano_directo gaussiano gaussiano_bloques
             sobel
             histograma_atomic histograma_sin_relleno histograma_con_relleno
             ecualizar otsu
             cadena)
fi

salida="${SALIDA:-$motor_dir/../mediciones/motor.csv}"
repeticiones=5

if [[ ! -x "$motor_dir/arnes" ]]; then
    echo "falta $motor_dir/arnes: corre 'make -C motor' primero" >&2
    exit 1
fi

echo "filtro,hilos,repeticion,milisegundos" > "$salida"
for filtro in "${filtros[@]}"; do
    for hilos in 1 2 4 8; do
        OMP_NUM_THREADS="$hilos" "$motor_dir/arnes" "$filtro" "$imagen" "$repeticiones" >> "$salida"
    done
done

echo "escrito $salida con $(( $(wc -l < "$salida") - 1 )) filas"
