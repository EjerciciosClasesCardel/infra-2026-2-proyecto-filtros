#!/usr/bin/env bash
# Toda la evidencia del motor en una sola corrida y en una sola máquina:
# pruebas, mediciones, perfilado con callgrind y tablas del informe.
# Se corre desde la raíz del repositorio, dentro de un contenedor:
#
#   docker run --rm -v "$PWD:/repo" -w /repo gcc:14 bash motor/bench/entrega.sh
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

if ! command -v valgrind >/dev/null || ! command -v python3 >/dev/null; then
    apt-get update -qq && apt-get install -y -qq valgrind python3 >/dev/null
fi

make clean >/dev/null
make
make pruebas | tee ../mediciones/pruebas.txt

./generar /tmp/medicion.ppm 4096 4096

{
    lscpu | grep -E '^(Model name|CPU\(s\)|Thread|Core|Socket|L1d|L2|L3)'
    grep MemTotal /proc/meminfo
    g++ --version | head -1
    uname -sr
} | tee ../mediciones/maquina.txt

bash bench/medir.sh /tmp/medicion.ppm

# Evidencia de identidad byte a byte sobre la imagen de medición
{
    ./motor gris,gaussiano,sobel,otsu /tmp/medicion.ppm /tmp/sec.pgm --secuencial
    sha256sum /tmp/sec.pgm
    for p in 1 8; do
        OMP_NUM_THREADS=$p ./motor gris,gaussiano,sobel,otsu /tmp/medicion.ppm /tmp/par$p.pgm
        sha256sum /tmp/par$p.pgm
    done
} | tee ../mediciones/identidad.txt

# Perfilado: caché simulada de 32 KiB (L1) y 8 MiB (último nivel)
./generar /tmp/perfil.ppm 2048 2048
: > ../mediciones/perfil.txt
for filtro in gaussiano gaussiano_bloques; do
    OMP_NUM_THREADS=1 valgrind --tool=callgrind --cache-sim=yes \
        --D1=32768,8,64 --LL=8388608,16,64 \
        --callgrind-out-file=/tmp/cg.$filtro ./arnes $filtro /tmp/perfil.ppm 1 >/dev/null 2>/tmp/log.$filtro
    {
        echo "=== $filtro (2048x2048, 1 hilo) ==="
        grep -E '(refs|misses|miss rate):' /tmp/log.$filtro | sed 's/^==[0-9]*== //'
        echo
    } >> ../mediciones/perfil.txt
done
cat ../mediciones/perfil.txt

python3 bench/resumen.py --actualizar ../docs/02-motor.md --actualizar ../docs/04-conclusiones.md
make clean >/dev/null
