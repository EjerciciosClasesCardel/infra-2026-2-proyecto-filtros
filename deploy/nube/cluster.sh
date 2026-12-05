#!/usr/bin/env bash
# Ciclo de vida del clúster, con la orden exacta de cada paso para que quede como
# evidencia. El clúster cuesta dinero mientras exista: `eliminar` es obligatorio.
#
#   bash deploy/nube/cluster.sh crear      # crea el clúster zonal y configura kubectl
#   bash deploy/nube/cluster.sh estado     # qué sigue facturando (clústeres, VMs, discos, IPs)
#   bash deploy/nube/cluster.sh eliminar   # borra namespace (y su disco), luego el clúster, y verifica
#
# Variables (con valores por defecto): PROYECTO, ZONA, CLUSTER, TIPO_NODO, NODOS
set -euo pipefail

PROYECTO="${PROYECTO:-$(gcloud config get-value project 2>/dev/null)}"
ZONA="${ZONA:-us-central1-a}"
CLUSTER="${CLUSTER:-filtros}"
TIPO_NODO="${TIPO_NODO:-e2-standard-4}"
NODOS="${NODOS:-3}"
[ -n "$PROYECTO" ] || { echo "defina PROYECTO o ejecute: gcloud config set project <id>" >&2; exit 2; }

estado() {
    echo "--- proyecto: $PROYECTO"
    echo "--- clústeres GKE:";            gcloud container clusters list --project "$PROYECTO"
    echo "--- VMs (nodos):";              gcloud compute instances list --project "$PROYECTO"
    echo "--- discos persistentes:";      gcloud compute disks list --project "$PROYECTO"
    echo "--- reglas de balanceo:";       gcloud compute forwarding-rules list --project "$PROYECTO"
    echo "--- IPs reservadas:";           gcloud compute addresses list --project "$PROYECTO"
}

case "${1:-}" in
crear)
    # Zonal (no regional): 1 clúster zonal entra en la capa gratuita de la tarifa de
    # administración y los nodos no se triplican. Sin Spot: una VM que se interrumpe
    # a mitad de la medición la invalida. Disco de 30 GB por nodo (el defecto es 100).
    set -x
    gcloud container clusters create "$CLUSTER" \
        --project "$PROYECTO" --zone "$ZONA" \
        --num-nodes "$NODOS" --machine-type "$TIPO_NODO" \
        --disk-type pd-balanced --disk-size 30 \
        --logging=SYSTEM --monitoring=SYSTEM
    gcloud container clusters get-credentials "$CLUSTER" --project "$PROYECTO" --zone "$ZONA"
    set +x
    kubectl get nodes -o wide
    kubectl describe nodes | grep -A8 "Allocated resources" | grep -E "Allocated|cpu|memory"
    ;;
estado)
    estado
    ;;
eliminar)
    # 1) Borrar el namespace elimina el PVC y, con él, el disco persistente. Si se
    #    borrara el clúster primero, ese disco podría quedar huérfano y seguir cobrando.
    set -x
    kubectl delete namespace filtros --ignore-not-found --wait=true --timeout=300s || true
    gcloud container clusters delete "$CLUSTER" --project "$PROYECTO" --zone "$ZONA" --quiet
    set +x
    echo "== verificación (todo debe aparecer vacío) =="
    estado
    ;;
*)
    echo "uso: cluster.sh {crear|estado|eliminar}" >&2
    exit 2
    ;;
esac
