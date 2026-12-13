#!/usr/bin/env bash
# Mide el throughput local con 1 y 4 trabajadores (o los que se pasen) y
# agrega una fila por corrida a mediciones/servicio.csv.
#
#   bash deploy/local/medir.sh            # 1 y 4 trabajadores, 3 corridas cada uno
#   REPETICIONES=5 bash deploy/local/medir.sh 1 2 4
#
# Cada corrida levanta N trabajadores, espera a que estén sanos, corre el
# despachador una vez y lee su línea RESULTADO. La concurrencia del
# despachador es igual al número de trabajadores, para que cada uno tenga
# siempre una imagen en proceso sin que se formen colas largas.
set -euo pipefail
cd "$(dirname "$0")/../.."
COMPOSE=(docker compose -f deploy/local/docker-compose.yml)
CSV=mediciones/servicio.csv
REPETICIONES="${REPETICIONES:-3}"
CANTIDADES=("$@")
[[ ${#CANTIDADES[@]} -eq 0 ]] && CANTIDADES=(1 4)

[[ -s "$CSV" ]] || echo "entorno,trabajadores,concurrencia,imagenes,segundos" > "$CSV"

"${COMPOSE[@]}" build
"${COMPOSE[@]}" run --rm generador
for n in "${CANTIDADES[@]}"; do
    "${COMPOSE[@]}" up -d --wait --scale trabajador="$n" trabajador
    for r in $(seq 1 "$REPETICIONES"); do
        # --no-deps: los trabajadores ya están arriba con la escala pedida, y
        # sin esta bandera "run" los volvería a la escala por defecto.
        linea=$("${COMPOSE[@]}" run --rm --no-deps -e CONCURRENCIA="$n" despachador \
                | tee /dev/stderr | grep 'RESULTADO' | tail -n 1)
        imagenes=$(sed -E 's/.*imagenes=([0-9]+).*/\1/' <<<"$linea")
        segundos=$(sed -E 's/.*segundos=([0-9.]+).*/\1/' <<<"$linea")
        echo "local,$n,$n,$imagenes,$segundos" >> "$CSV"
        echo ">> $n trabajadores, corrida $r: $imagenes imágenes en $segundos s"
    done
done
"${COMPOSE[@]}" down
echo "filas agregadas a $CSV"
