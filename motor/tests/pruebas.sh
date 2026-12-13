#!/usr/bin/env bash
# Pruebas de corrección del motor. Cada filtro se compara contra la salida
# que el repositorio trae calculada, y después la versión paralela contra la
# secuencial sobre una imagen grande, donde el reparto entre hilos sí tiene
# efecto.
#
# Cubre los filtros nuevos (gaussiano, sobel, ecualizar, otsu) y la cadena
# completa: salida esperada calculada aparte por tests/referencia.py, paralelo
# idéntico al secuencial con 1 y con 8 hilos, tamaños que no dividen el reparto,
# y las pruebas de las reducciones.
set -uo pipefail

cd "$(dirname "$0")/.."
fallos=0
trabajo=$(mktemp -d)
trap 'rm -rf "$trabajo"' EXIT

revisar() {
    local nombre="$1"
    shift
    if "$@" > "$trabajo/salida.txt" 2>&1; then
        echo "  ok    $nombre"
    else
        echo "  FALLA $nombre"
        sed 's/^/        /' "$trabajo/salida.txt"
        fallos=$((fallos + 1))
    fi
}

# idem <cadena> <imagen> <hilos>: la salida paralela con ese número de hilos
# tiene que ser idéntica byte a byte a la secuencial.
idem() {
    local cadena="$1" imagen="$2" hilos="$3"
    OMP_NUM_THREADS="$hilos" ./motor "$cadena" "$imagen" "$trabajo/par.out" || return 1
    ./motor "$cadena" "$imagen" "$trabajo/sec.out" --secuencial || return 1
    ./comparar "$trabajo/par.out" "$trabajo/sec.out"
}

# igual <cadena_a> <cadena_b> <imagen>: dos filtros distintos, una misma salida.
igual() {
    ./motor "$1" "$3" "$trabajo/a.out" --secuencial || return 1
    ./motor "$2" "$3" "$trabajo/b.out" || return 1
    ./comparar "$trabajo/a.out" "$trabajo/b.out"
}

echo "Salida esperada, calculada aparte:"
./motor gris tests/datos/entrada.ppm "$trabajo/gris.pgm"
revisar "gris sobre la imagen de prueba" ./comparar "$trabajo/gris.pgm" tests/datos/gris.pgm
./motor caja tests/datos/entrada.ppm "$trabajo/caja.ppm"
revisar "caja sobre la imagen de prueba" ./comparar "$trabajo/caja.ppm" tests/datos/caja.ppm

echo "Lectura y escritura:"
./motor gris tests/datos/gris.pgm "$trabajo/vuelta.pgm" 2> "$trabajo/err.txt"
if grep -q "tres canales" "$trabajo/err.txt"; then
    echo "  ok    gris rechaza una imagen de un canal"
else
    echo "  FALLA gris debería rechazar una imagen de un canal"
    fallos=$((fallos + 1))
fi
./motor caja tests/datos/gris.pgm "$trabajo/caja1.pgm"
revisar "caja sobre un canal escribe P5" bash -c \
    "head -c 2 '$trabajo/caja1.pgm' | grep -q P5"

echo "Paralelo contra secuencial, imagen de 512x512:"
./generar "$trabajo/grande.ppm" 512 512 > /dev/null
for filtro in gris caja; do
    ./motor "$filtro" "$trabajo/grande.ppm" "$trabajo/$filtro-par" 
    ./motor "$filtro" "$trabajo/grande.ppm" "$trabajo/$filtro-sec" --secuencial
    revisar "$filtro idéntico con uno y con varios hilos" \
        ./comparar "$trabajo/$filtro-par" "$trabajo/$filtro-sec"
done

echo "Filtros nuevos contra la referencia independiente (tests/referencia.py):"
d=tests/datos
./motor gaussiano $d/medio.ppm "$trabajo/n1.ppm"
revisar "gaussiano sobre una imagen de color" ./comparar "$trabajo/n1.ppm" $d/gaussiano_medio.ppm
./motor sobel $d/medio_gris.pgm "$trabajo/n2.pgm"
revisar "sobel" ./comparar "$trabajo/n2.pgm" $d/sobel_medio.pgm
./motor ecualizar $d/medio_gris.pgm "$trabajo/n3.pgm"
revisar "ecualizar" ./comparar "$trabajo/n3.pgm" $d/ecualizar_medio.pgm
./motor otsu $d/medio_gris.pgm "$trabajo/n4.pgm"
revisar "otsu" ./comparar "$trabajo/n4.pgm" $d/otsu_medio.pgm
./motor gris,gaussiano,sobel,otsu $d/medio.ppm "$trabajo/n5.pgm"
revisar "cadena gris,gaussiano,sobel,otsu" ./comparar "$trabajo/n5.pgm" $d/cadena_medio.pgm

echo "Paralelo idéntico al secuencial, 1 y 8 hilos, imagen de 512x512:"
./motor gris "$trabajo/grande.ppm" "$trabajo/grande.pgm"
for hilos in 1 8; do
    for filtro in gaussiano gaussiano_directo gaussiano_bloques sobel ecualizar otsu; do
        revisar "$filtro con $hilos hilo(s)" idem "$filtro" "$trabajo/grande.pgm" "$hilos"
    done
    revisar "cadena completa con $hilos hilo(s)" idem gris,gaussiano,sobel,otsu "$trabajo/grande.ppm" "$hilos"
done

echo "Formas del gaussiano que tienen que coincidir:"
revisar "directo 5x5 igual a separable (512x512)" igual gaussiano gaussiano_directo "$trabajo/grande.pgm"
revisar "por bloques igual a separable (512x512)" igual gaussiano gaussiano_bloques "$trabajo/grande.pgm"

echo "Tamaños que no dividen el reparto ni el bloque, 8 hilos:"
for tam in "257 131" "1 1" "2 3" "40 1" "1 40" "17 5" "64 16"; do
    set -- $tam
    ./generar "$trabajo/t.ppm" "$1" "$2" > /dev/null
    ./motor gris "$trabajo/t.ppm" "$trabajo/t.pgm"
    for filtro in gaussiano gaussiano_bloques gaussiano_directo sobel ecualizar otsu; do
        revisar "$filtro en ${1}x${2}" idem "$filtro" "$trabajo/t.pgm" 8
    done
    revisar "gaussiano_bloques igual a separable en ${1}x${2}" igual gaussiano gaussiano_bloques "$trabajo/t.pgm"
    revisar "cadena completa en ${1}x${2}" idem gris,gaussiano,sobel,otsu "$trabajo/t.ppm" 8
done

echo "Reducciones (histograma, ecualización, Otsu):"
revisar "pruebas_reducciones" ./pruebas_reducciones

echo "Filtro desconocido:"
# El motor sale con código 1 al rechazar la cadena, así que su salida se
# recoge antes de buscar en ella: con pipefail, la tubería heredaría ese
# código y la prueba fallaría por el motivo contrario al que busca.
queja=$(./motor nosexiste tests/datos/entrada.ppm "$trabajo/x" 2>&1 || true)
if printf '%s' "$queja" | grep -q "desconocido"; then
    echo "  ok    la cadena con un filtro inexistente se rechaza"
else
    echo "  FALLA una cadena con un filtro inexistente debería rechazarse"
    fallos=$((fallos + 1))
fi

echo "Cadenas que no se pueden aplicar:"
for caso in "sobel:un canal" "gris,gris:tres canales" "otsu:un canal"; do
    cadena="${caso%%:*}"
    espera="${caso##*:}"
    queja=$(./motor "$cadena" tests/datos/entrada.ppm "$trabajo/x" 2>&1 || true)
    if printf '%s' "$queja" | grep -q "$espera"; then
        echo "  ok    $cadena se rechaza antes de aplicar nada"
    else
        echo "  FALLA $cadena debería rechazarse: $queja"
        fallos=$((fallos + 1))
    fi
done

echo
if [[ "$fallos" -eq 0 ]]; then
    echo "todas las pruebas pasaron"
else
    echo "$fallos prueba(s) fallaron"
fi
exit "$fallos"
