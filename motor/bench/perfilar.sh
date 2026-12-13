#!/usr/bin/env bash
# Perfila con perf stat los dos pares de versiones que el informe compara y
# deja la evidencia en mediciones/perfil.txt:
#
#   gaussiano vs gaussiano_bloques               (localidad: antes y después)
#   histograma_sin_relleno vs histograma_con_relleno   (false sharing)
#
#   bash bench/perfilar.sh /tmp/medicion.ppm
#
# perf stat necesita permiso para leer contadores del hardware. En Linux
# nativo suele bastar con:   sudo sysctl kernel.perf_event_paranoid=1
# En una máquina virtual o en WSL varios contadores pueden salir como
# "<not supported>": el script deja la salida tal cual, sin esconderlo.
#
# Los conteos incluyen leer la imagen y pasarla a grises, que es igual en las
# dos versiones de cada par; lo que cambia entre ellas es la diferencia.
set -uo pipefail

if [[ $# -ne 1 ]]; then
    echo "uso: bash bench/perfilar.sh <imagen.ppm>" >&2
    exit 2
fi

motor_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
imagen="$1"
salida="${SALIDA:-$motor_dir/../mediciones/perfil.txt}"
repeticiones=6
eventos="cycles,instructions,cache-references,cache-misses,L1-dcache-load-misses"

if ! command -v perf > /dev/null 2>&1; then
    echo "perfilar: no se encontró 'perf'. En Ubuntu: sudo apt install linux-tools-generic" >&2
    echo "          (alternativa del enunciado: valgrind --tool=callgrind o /usr/bin/time -v)" >&2
    exit 1
fi

{
    echo "# perf stat -e $eventos"
    echo "# $(date -u +%Y-%m-%dT%H:%MZ)  $(uname -sr)"
    echo "# $(lscpu | sed -n 's/^Model name: *//p')"
    echo "# imagen: $imagen, $repeticiones repeticiones por corrida"
    echo
} > "$salida"

correr() {  # correr <hilos> <filtro>
    local hilos="$1" filtro="$2"
    echo "=== $filtro, OMP_NUM_THREADS=$hilos ===" >> "$salida"
    OMP_NUM_THREADS="$hilos" perf stat -e "$eventos" "$motor_dir/arnes" "$filtro" "$imagen" "$repeticiones" \
        2>&1 > /dev/null | sed -e '/^$/d' -e '/Performance counter stats/d' >> "$salida"
    echo >> "$salida"
}

for hilos in 1 8; do
    correr "$hilos" gaussiano
    correr "$hilos" gaussiano_bloques
done
correr 8 histograma_sin_relleno
correr 8 histograma_con_relleno

echo "escrito $salida"
