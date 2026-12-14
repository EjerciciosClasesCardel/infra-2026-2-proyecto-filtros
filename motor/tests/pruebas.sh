#!/usr/bin/env bash
# Pruebas de corrección del motor. Cada filtro se compara contra la salida
# que el repositorio trae calculada, y después la versión paralela contra la
# secuencial sobre una imagen grande, donde el reparto entre hilos sí tiene
# efecto.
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

echo "Gaussiano separable y directo 5x5:"
comparar_filtro() {
    local filtro="$1" entrada="$2" esperado="$3"
    shift 3
    ./motor "$filtro" "$entrada" "$trabajo/resultado" "$@" &&
        ./comparar "$trabajo/resultado" "$esperado"
}

probar_gaussiano() {
    local caso="$1" entrada="$2" esperado="$3"
    local hilos
    revisar "$caso: separable secuencial" comparar_filtro \
        gaussiano "$entrada" "$esperado" --secuencial
    for hilos in 1 8; do
        OMP_NUM_THREADS="$hilos" OMP_DYNAMIC=false revisar \
            "$caso: separable paralelo con $hilos hilo(s)" comparar_filtro \
            gaussiano "$entrada" "$esperado"
    done
    revisar "$caso: directo 5x5" comparar_filtro gaussiano-directo "$entrada" "$esperado"
}

# Con bordes replicados, los píxeles resultan 2.5 y 5.5 antes de redondear.
printf 'P5\n2 1\n255\n\x00\x08' > "$trabajo/empates.pgm"
printf 'P5\n2 1\n255\n\x03\x06' > "$trabajo/empates-esperado.pgm"
probar_gaussiano "PGM horizontal con empates" "$trabajo/empates.pgm" "$trabajo/empates-esperado.pgm"

# La mayor respuesta es 121/256. Redondear entre pasadas daría un 1 en la esquina.
printf 'P5\n2 2\n255\n\x01\x00\x00\x00' > "$trabajo/impulso.pgm"
printf 'P5\n2 2\n255\n\x00\x00\x00\x00' > "$trabajo/impulso-esperado.pgm"
probar_gaussiano "PGM con impulso en un borde" "$trabajo/impulso.pgm" "$trabajo/impulso-esperado.pgm"

printf 'P6\n1 1\n255\n\x00\x80\xff' > "$trabajo/pixel.ppm"
probar_gaussiano "PPM de un píxel" "$trabajo/pixel.ppm" "$trabajo/pixel.ppm"

./motor gaussiano "$trabajo/grande.ppm" "$trabajo/gaussiano-sec.ppm" --secuencial
for hilos in 1 8; do
    OMP_NUM_THREADS="$hilos" OMP_DYNAMIC=false revisar \
        "PPM de 512x512: paralelo con $hilos hilo(s) idéntico al secuencial" \
        comparar_filtro gaussiano "$trabajo/grande.ppm" "$trabajo/gaussiano-sec.ppm"
done
revisar "PPM de 512x512: directo 5x5 idéntico al secuencial" comparar_filtro \
    gaussiano-directo "$trabajo/grande.ppm" "$trabajo/gaussiano-sec.ppm"

probar_filtro() {
    local filtro="$1" caso="$2" entrada="$3" esperado="${4:-}"
    local secuencial="$trabajo/secuencial.pgm" hilos
    revisar "$filtro, $caso: genera salida secuencial" \
        ./motor "$filtro" "$entrada" "$secuencial" --secuencial
    if [[ -n "$esperado" ]]; then
        revisar "$filtro, $caso: salida esperada" ./comparar "$secuencial" "$esperado"
    fi
    for hilos in 1 8; do
        OMP_NUM_THREADS="$hilos" OMP_DYNAMIC=false revisar \
            "$filtro, $caso: paralelo con $hilos hilo(s) idéntico al secuencial" \
            comparar_filtro "$filtro" "$entrada" "$secuencial"
    done
}

echo "Sobel, ecualización, Otsu y cadena contra resultados calculados aparte:"
# Con bordes replicados, gx=40 y gy=80 en los cuatro píxeles.
printf 'P5\n2 2\n255\n\x00\x0a\x14\x1e' > "$trabajo/rampa.pgm"
printf 'P5\n2 2\n255\n\x59\x59\x59\x59' > "$trabajo/sobel-esperado.pgm"
probar_filtro sobel "rampa diagonal en un borde" "$trabajo/rampa.pgm" "$trabajo/sobel-esperado.pgm"

printf 'P5\n2 1\n255\n\x00\xff' > "$trabajo/salto.pgm"
printf 'P5\n2 1\n255\n\xff\xff' > "$trabajo/saturado.pgm"
probar_filtro sobel "saturación" "$trabajo/salto.pgm" "$trabajo/saturado.pgm"

printf 'P5\n4 1\n255\n\x10\x10\x20\x40' > "$trabajo/contraste.pgm"
printf 'P5\n4 1\n255\n\x00\x00\x80\xff' > "$trabajo/ecualizacion-esperada.pgm"
probar_filtro ecualizacion "acumulado con empate de redondeo" \
    "$trabajo/contraste.pgm" "$trabajo/ecualizacion-esperada.pgm"

printf 'P5\n7 1\n255\n\x00\x01\x02\x28\x32\x3c\xc8' > "$trabajo/clases.pgm"
printf 'P5\n7 1\n255\n\x00\x00\x00\x00\x00\x00\xff' > "$trabajo/otsu-esperado.pgm"
probar_filtro otsu "umbral óptimo en 60" "$trabajo/clases.pgm" "$trabajo/otsu-esperado.pgm"

printf 'P5\n3 1\n255\n\x00\x0a\x14' > "$trabajo/otsu-empate.pgm"
printf 'P5\n3 1\n255\n\x00\xff\xff' > "$trabajo/otsu-empate-esperado.pgm"
probar_filtro otsu "empate entre particiones" "$trabajo/otsu-empate.pgm" "$trabajo/otsu-empate-esperado.pgm"
printf 'P5\n2 1\n255\n\xfe\xff' > "$trabajo/otsu-254.pgm"
probar_filtro otsu "último umbral válido en 254" "$trabajo/otsu-254.pgm" "$trabajo/salto.pgm"

printf 'P5\n2 1\n255\n\x2a\x2a' > "$trabajo/constante.pgm"
printf 'P5\n2 1\n255\n\x00\x00' > "$trabajo/negro.pgm"
probar_filtro sobel "imagen constante" "$trabajo/constante.pgm" "$trabajo/negro.pgm"
probar_filtro ecualizacion "imagen constante" "$trabajo/constante.pgm" "$trabajo/constante.pgm"
probar_filtro otsu "imagen constante" "$trabajo/constante.pgm" "$trabajo/negro.pgm"
probar_filtro otsu "imagen blanca" "$trabajo/saturado.pgm" "$trabajo/saturado.pgm"

# Cuatro píxeles negros seguidos de cuatro blancos, en RGB.
{
    printf 'P6\n8 1\n255\n'
    printf '\x00\x00\x00%.0s' {1..4}
    printf '\xff\xff\xff%.0s' {1..4}
} > "$trabajo/escalon.ppm"
printf 'P5\n8 1\n255\n\x00\x00\xff\xff\xff\xff\x00\x00' > "$trabajo/cadena-esperada.pgm"
probar_filtro gris,gaussiano,sobel,otsu "escalón en RGB" "$trabajo/escalon.ppm" "$trabajo/cadena-esperada.pgm"

echo "Igualdad byte a byte en imágenes de 512x512:"
revisar "genera PGM de 512x512" ./motor gris "$trabajo/grande.ppm" "$trabajo/grande.pgm" --secuencial
for filtro in sobel ecualizacion otsu; do
    probar_filtro "$filtro" "PGM de 512x512" "$trabajo/grande.pgm"
done
probar_filtro gris,gaussiano,sobel,otsu "PPM de 512x512" "$trabajo/grande.ppm"

echo "Histogramas contra la referencia secuencial del arnés:"
for hilos in 1 8; do
    for modo in histograma-privado histograma-compartido; do
        OMP_NUM_THREADS="$hilos" OMP_DYNAMIC=false revisar \
            "$modo con $hilos hilo(s)" ./arnes "$modo" "$trabajo/grande.pgm" 1
    done
done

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
for caso in "sobel:un canal" "gris,gris:tres canales" "otsu:un canal" "ecualizacion:un canal"; do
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
if [ "$fallos" -eq 0 ]; then
    echo "todas las pruebas pasaron"
else
    echo "$fallos prueba(s) fallaron"
fi
exit "$fallos"
