#!/usr/bin/env bash
# Mide gaussiano_bloques con distintos tamaños de bloque (filas de salida por
# bloque) para escoger el valor de BLOQUE_FILAS en la máquina que se use.
# Compila una copia del arnés por cada tamaño; no toca los binarios del motor.
#
#   bash bench/barrido_bloque.sh /tmp/medicion.ppm
#
# Imprime la mediana de cuatro corridas (se descarta la primera) con 1 hilo y
# con 8, en milisegundos. El de referencia es `gaussiano` (dos pasadas).
set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "uso: bash bench/barrido_bloque.sh <imagen.ppm>" >&2
    exit 2
fi

motor_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
imagen="$1"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

mediana() {  # mediana <binario> <filtro> <hilos>
    OMP_NUM_THREADS="$3" "$1" "$2" "$imagen" 5 2>&1 > /dev/null | sed -n 's/.*mediana \([0-9.e+-]*\) ms.*/\1/p'
}

compilar() {  # compilar <salida> [flags extra]
    local salida="$1"
    shift
    g++ -std=c++17 -O2 -Wall -Wextra -fopenmp "$@" -I"$motor_dir/src" -o "$salida" \
        "$motor_dir/bench/arnes.cpp" "$motor_dir/src/filtros.cpp" "$motor_dir/src/imagen.cpp"
}

compilar "$tmp/base"
printf "%-26s %12s %12s\n" "versión" "T(1) ms" "T(8) ms"
printf "%-26s %12s %12s\n" "gaussiano (dos pasadas)" "$(mediana "$tmp/base" gaussiano 1)" "$(mediana "$tmp/base" gaussiano 8)"
for b in 4 8 16 32 64; do
    compilar "$tmp/b$b" -DBLOQUE_FILAS="$b"
    printf "%-26s %12s %12s\n" "bloques de $b filas" "$(mediana "$tmp/b$b" gaussiano_bloques 1)" "$(mediana "$tmp/b$b" gaussiano_bloques 8)"
done
