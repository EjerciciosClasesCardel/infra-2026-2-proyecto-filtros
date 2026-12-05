#!/usr/bin/env bash
# Mide el lote con N réplicas del trabajador: escala el Deployment, espera a que
# todas estén listas, lanza el Job del despachador R veces y anexa cada fila a
# mediciones/servicio.csv. Se detiene al primer fallo para no gastar crédito.
#
#   REGISTRO=... ETIQUETA=... bash deploy/nube/medir.sh <réplicas> [repeticiones=5]
set -euo pipefail

: "${REGISTRO:?defina REGISTRO}" "${ETIQUETA:?defina ETIQUETA}"
[ "$ETIQUETA" != "latest" ] || { echo "medir.sh: ETIQUETA no puede ser 'latest'" >&2; exit 2; }
[ $# -ge 1 ] || { echo "uso: medir.sh <réplicas> [repeticiones]" >&2; exit 2; }
replicas="$1"
repeticiones="${2:-5}"
limite_s="${LIMITE_JOB_S:-600}"

cd "$(dirname "$0")"
csv="${CSV_SALIDA:-../../mediciones/servicio.csv}"
evidencias="${EVIDENCIAS_SALIDA:-../../mediciones/evidencias}"
mkdir -p "$evidencias"
[ -s "$csv" ] || echo "entorno,trabajadores,concurrencia,imagenes,segundos" > "$csv"

kubectl -n filtros scale deployment/trabajador --replicas="$replicas"
kubectl -n filtros rollout status deployment/trabajador --timeout=300s
listas=$(kubectl -n filtros get deployment trabajador -o jsonpath='{.status.readyReplicas}')
if [ "${listas:-0}" != "$replicas" ]; then
    echo "medir.sh: hay ${listas:-0} réplicas listas y se pidieron $replicas; no se mide" >&2
    exit 1
fi
echo "== $replicas réplica(s) listas =="
kubectl -n filtros get pods -l app=trabajador -o wide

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

    registro="$evidencias/gke-despachador-${replicas}r-corrida${r}.log"
    kubectl -n filtros logs job/despachador | tee "$registro" | grep -E "throughput|segundos|tiempo del motor|FILA_CSV"
    fila=$(grep -h "FILA_CSV " "$registro" | tail -1 | sed 's/.*FILA_CSV //')
    [ -n "$fila" ] || { echo "medir.sh: el log no trae FILA_CSV" >&2; exit 1; }
    echo "$fila" >> "$csv"
done
echo "== listo: $repeticiones fila(s) con $replicas réplica(s) anexadas a mediciones/servicio.csv =="
