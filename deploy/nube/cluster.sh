#!/usr/bin/env bash
# Ciclo de vida del clúster, con la orden exacta de cada paso para que quede como
# evidencia. El clúster cuesta dinero mientras exista: `eliminar` es obligatorio.
#
#   bash deploy/nube/cluster.sh crear      # crea el clúster zonal y configura kubectl
#   bash deploy/nube/cluster.sh estado     # qué sigue facturando (clústeres, VMs, discos, IPs)
#   bash deploy/nube/cluster.sh eliminar   # borra namespace (y su disco), luego el clúster, y verifica
#
# Variables (con valores por defecto): PROYECTO, ZONA, CLUSTER, TIPO_NODO, NODOS
# Obligatoria al crear: REDES_AUTORIZADAS, la IP pública desde donde corre kubectl en
# formato CIDR (p. ej. 203.0.113.7/32). Con nodos privados el clúster crea la lista de
# redes autorizadas vacía y, sin ella, kubectl da `i/o timeout` contra el plano de control.
set -euo pipefail

PROYECTO="${PROYECTO:-$(gcloud config get-value project 2>/dev/null)}"
ZONA="${ZONA:-us-central1-a}"
CLUSTER="${CLUSTER:-filtros}"
TIPO_NODO="${TIPO_NODO:-e2-standard-4}"
NODOS="${NODOS:-3}"
REGION="${ZONA%-*}"
RED="${RED:-default}"
[ -n "$PROYECTO" ] || { echo "defina PROYECTO o ejecute: gcloud config set project <id>" >&2; exit 2; }

estado() {
    echo "--- proyecto: $PROYECTO"
    echo "--- clústeres GKE:";            gcloud container clusters list --project "$PROYECTO"
    echo "--- VMs (nodos):";              gcloud compute instances list --project "$PROYECTO"
    echo "--- discos persistentes:";      gcloud compute disks list --project "$PROYECTO"
    echo "--- reglas de balanceo:";       gcloud compute forwarding-rules list --project "$PROYECTO"
    echo "--- IPs reservadas:";           gcloud compute addresses list --project "$PROYECTO"
    echo "--- routers/NAT:";              gcloud compute routers list --project "$PROYECTO"
}

case "${1:-}" in
crear)
    # Zonal (no regional): 1 clúster zonal entra en la capa gratuita de la tarifa de
    # administración y los nodos no se triplican. Sin Spot: una VM que se interrumpe
    # a mitad de la medición la invalida. Disco de 30 GB por nodo (el defecto es 100).
    #
    # Nodos privados: la política de la organización (compute.vmExternalIpAccess)
    # prohíbe VMs con IP pública. Sin IP pública, los nodos llegan a Artifact Registry
    # por Private Google Access y al resto de Internet por Cloud NAT. El plano de
    # control conserva su endpoint público, así que kubectl funciona desde el portátil.
    #
    # Punto de acceso DNS (--enable-dns-access): las redes autorizadas de arriba solo
    # dejan pasar la IP de quien crea el clúster, y un ejecutor de GitHub Actions tiene
    # otra IP distinta en cada ejecución. El punto DNS se autoriza con IAM
    # (container.clusters.connect), no con la IP de origen; es lo que usa el flujo de
    # despliegue (.github/workflows/ci-cd.yml). kubectl local sigue usando el punto IP.
    [ -n "${REDES_AUTORIZADAS:-}" ] || { echo "defina REDES_AUTORIZADAS=<su IP pública>/32 (sin ella kubectl no podrá conectar)" >&2; exit 2; }
    set -x
    gcloud compute networks subnets update "$RED" --region "$REGION" \
        --project "$PROYECTO" --enable-private-ip-google-access
    gcloud compute routers describe filtros-router --region "$REGION" --project "$PROYECTO" >/dev/null 2>&1 ||
        gcloud compute routers create filtros-router --network "$RED" \
            --region "$REGION" --project "$PROYECTO"
    gcloud compute routers nats describe filtros-nat --router filtros-router \
        --region "$REGION" --project "$PROYECTO" >/dev/null 2>&1 ||
        gcloud compute routers nats create filtros-nat --router filtros-router \
            --region "$REGION" --project "$PROYECTO" \
            --auto-allocate-nat-external-ips --nat-all-subnet-ip-ranges
    gcloud container clusters create "$CLUSTER" \
        --project "$PROYECTO" --zone "$ZONA" --network "$RED" \
        --enable-private-nodes --enable-ip-alias --master-ipv4-cidr 172.16.0.32/28 \
        --enable-master-authorized-networks --master-authorized-networks "$REDES_AUTORIZADAS" \
        --enable-dns-access \
        --num-nodes "$NODOS" --machine-type "$TIPO_NODO" \
        --disk-type pd-balanced --disk-size 30 \
        --logging=SYSTEM --monitoring=SYSTEM
    gcloud container clusters get-credentials "$CLUSTER" --project "$PROYECTO" --zone "$ZONA"
    # Evidencia: el punto DNS debe aparecer habilitado para el flujo de GitHub Actions.
    gcloud container clusters describe "$CLUSTER" --project "$PROYECTO" --zone "$ZONA" \
        --format="yaml(controlPlaneEndpointsConfig.dnsEndpointConfig)"
    # Sin este permiso los pods quedan en ErrImagePull (403 al pedir el token): en un
    # proyecto con la política de la organización, la cuenta de servicio de los nodos
    # no recibe acceso de lectura al repositorio por sí sola.
    NUMERO="$(gcloud projects describe "$PROYECTO" --format='value(projectNumber)')"
    gcloud artifacts repositories add-iam-policy-binding filtros \
        --location "$REGION" --project "$PROYECTO" \
        --member="serviceAccount:${NUMERO}-compute@developer.gserviceaccount.com" \
        --role=roles/artifactregistry.reader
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
    gcloud compute routers nats delete filtros-nat --router filtros-router \
        --region "$REGION" --project "$PROYECTO" --quiet || true
    gcloud compute routers delete filtros-router --region "$REGION" \
        --project "$PROYECTO" --quiet || true
    set +x
    echo "== verificación (todo debe aparecer vacío) =="
    estado
    ;;
*)
    echo "uso: cluster.sh {crear|estado|eliminar}" >&2
    exit 2
    ;;
esac
