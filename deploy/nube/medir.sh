#!/usr/bin/env bash
# Mide el lote con N réplicas del trabajador: escala el Deployment, espera a que
# todas estén listas, lanza el Job del despachador R veces y anexa cada fila a
# mediciones/servicio.csv. Se detiene al primer fallo para no gastar crédito.
#
#   REGISTRO=... ETIQUETA=... [HILOS=2] bash deploy/nube/medir.sh <réplicas> [repeticiones=5]
#
# HILOS (por defecto 2) son los hilos OpenMP de cada réplica. Fija a la vez
# OMP_NUM_THREADS, los `requests`/`limits` de CPU del trabajador (pide h CPU y limita
# a 1.25 h, el mismo 25 % extra para la capa Python que con h=2) y la etiqueta
# `entorno` de la fila: `gke` con 2 hilos y `gke-hN` con otro valor. Así cada
# corrida deja el Deployment en un estado conocido, no el de la corrida anterior.
# Con nodos de 4 vCPU (~3.9 asignables) no caben réplicas de más de 2 hilos junto al
# despachador (1 CPU): se rechaza esa combinación en vez de dejar el Job en Pending.
# EXIGIR_NODOS_DISTINTOS=0 desactiva la comprobación de un pod por nodo (solo para
# probar en un clúster de un nodo, nunca para medir).
set -euo pipefail

: "${REGISTRO:?defina REGISTRO}" "${ETIQUETA:?defina ETIQUETA}"
[ "$ETIQUETA" != "latest" ] || { echo "medir.sh: ETIQUETA no puede ser 'latest'" >&2; exit 2; }
[ $# -ge 1 ] || { echo "uso: medir.sh <réplicas> [repeticiones]" >&2; exit 2; }
replicas="$1"
repeticiones="${2:-5}"
hilos="${HILOS:-2}"
case "$hilos" in ''|*[!0-9]*|0) echo "medir.sh: HILOS debe ser un entero >= 1" >&2; exit 2;; esac
if [ "$replicas" -gt 1 ] && [ "$hilos" -gt 2 ]; then
    echo "medir.sh: $replicas réplicas de $hilos hilos no caben en nodos de 4 vCPU junto al despachador" >&2
    exit 2
fi
if [ "$hilos" = 2 ]; then entorno=gke; else entorno="gke-h$hilos"; fi
limite_s="${LIMITE_JOB_S:-600}"

cd "$(dirname "$0")"
csv="${CSV_SALIDA:-../../mediciones/servicio.csv}"
evidencias="${EVIDENCIAS_SALIDA:-../../mediciones/evidencias}"
mkdir -p "$evidencias"
[ -s "$csv" ] || echo "entorno,trabajadores,concurrencia,imagenes,segundos" > "$csv"

# Un solo parche: hilos, entorno, CPU, réplicas y una anotación que cambia siempre la
# plantilla para que los pods se reinicien y lean el ConfigMap nuevo.
kubectl -n filtros patch configmap filtros-config --type merge \
    -p "{\"data\":{\"OMP_NUM_THREADS\":\"$hilos\",\"ENTORNO\":\"$entorno\"}}"
kubectl -n filtros patch deployment trabajador --type strategic -p "{\"spec\":{\"replicas\":$replicas,\"template\":{\"metadata\":{\"annotations\":{\"medir/reinicio\":\"$(date -u +%s)\"}},\"spec\":{\"containers\":[{\"name\":\"trabajador\",\"resources\":{\"requests\":{\"cpu\":\"$hilos\"},\"limits\":{\"cpu\":\"$((hilos * 1250))m\"}}}]}}}}"
kubectl -n filtros rollout status deployment/trabajador --timeout=300s
listas=$(kubectl -n filtros get deployment trabajador -o jsonpath='{.status.readyReplicas}')
if [ "${listas:-0}" != "$replicas" ]; then
    echo "medir.sh: hay ${listas:-0} réplicas listas y se pidieron $replicas; no se mide" >&2
    exit 1
fi
echo "== $replicas réplica(s) de $hilos hilo(s) listas (entorno=$entorno) =="
kubectl -n filtros get pods -l app=trabajador -o wide
# Un pod por nodo: si dos réplicas compartieran nodo, la medición sería de otra cosa.
if [ "${EXIGIR_NODOS_DISTINTOS:-1}" = 1 ]; then
    vivos=$(kubectl -n filtros get pods -l app=trabajador -o wide --no-headers | grep -v Terminating || true)
    pods=$(printf '%s\n' "$vivos" | grep -c . || true)
    nodos=$(printf '%s\n' "$vivos" | awk 'NF{print $7}' | sort -u | grep -c . || true)
    if [ "$pods" != "$replicas" ] || [ "$nodos" != "$replicas" ]; then
        echo "medir.sh: $pods pods en $nodos nodos; se esperaba un pod por nodo ($replicas). No se mide" >&2
        exit 1
    fi
fi

for r in $(seq 1 "$repeticiones"); do
    echo "== réplicas=$replicas · corrida $r/$repeticiones =="
    kubectl -n filtros delete job despachador --ignore-not-found --wait=true
    TRABAJADORES="$replicas" envsubst '${REGISTRO} ${ETIQUETA} ${TRABAJADORES}' \
        < 05-despachador-job.yaml | kubectl apply -f -

    inicio=$SECONDS
    while :; do
        ok=$(kubectl -n filtros get job despachador -o jsonpath='{.status.succeeded}')
        mal=$(kubectl -n filtros get job despachador -o jsonpath='{.status.failed}')
        [ "${ok:-0}" -ge 1 ] && break
        if [ "${mal:-0}" -ge 1 ] || [ $((SECONDS - inicio)) -gt "$limite_s" ]; then
            echo "medir.sh: el Job falló o superó ${limite_s}s; se detiene. Últimos registros:" >&2
            kubectl -n filtros logs job/despachador --tail=40 >&2 || true
            kubectl -n filtros describe job/despachador | tail -20 >&2 || true
            exit 1
        fi
        sleep 3
    done

    registro="$evidencias/gke-despachador-${replicas}r-${hilos}h-corrida${r}.log"
    kubectl -n filtros logs job/despachador | tee "$registro" | grep -E "throughput|segundos|tiempo del motor|FILA_CSV"
    fila=$(grep -h "FILA_CSV " "$registro" | tail -1 | sed 's/.*FILA_CSV //')
    [ -n "$fila" ] || { echo "medir.sh: el log no trae FILA_CSV" >&2; exit 1; }
    echo "$fila" >> "$csv"
done
echo "== listo: $repeticiones fila(s) con $replicas réplica(s) anexadas a $csv =="
