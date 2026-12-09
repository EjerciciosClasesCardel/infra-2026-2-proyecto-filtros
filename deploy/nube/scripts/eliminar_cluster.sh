#!/usr/bin/env bash
# Guardar antes todos los artifacts. Desactivar GKE_ENABLED y esperar workflows.
set -euo pipefail
: "${PROJECT_ID:?}"
ZONE=${ZONE:-us-central1-a}
CLUSTER=${CLUSTER:-filtros-gke}
mkdir -p evidencias-gke
echo "Se borrará únicamente el clúster $PROJECT_ID/$ZONE/$CLUSTER y su namespace filtros."
read -r -p 'Escribe ELIMINAR para confirmar: ' confirmacion
[[ "$confirmacion" == ELIMINAR ]] || exit 1
{
  gcloud container clusters get-credentials "$CLUSTER" --project="$PROJECT_ID" --zone="$ZONE"
  kubectl get pvc -n filtros -o wide
  kubectl delete namespace filtros --ignore-not-found --timeout=300s
  kubectl get pv
  gcloud container clusters delete "$CLUSTER" --project="$PROJECT_ID" --zone="$ZONE" --quiet
  gcloud container clusters list --project="$PROJECT_ID"
  gcloud compute disks list --project="$PROJECT_ID"
  gcloud artifacts repositories list --project="$PROJECT_ID"
} 2>&1 | tee evidencias-gke/eliminacion.txt
