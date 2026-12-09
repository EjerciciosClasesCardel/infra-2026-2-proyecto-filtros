#!/usr/bin/env bash
set -euo pipefail
: "${PROJECT_ID:?}"
ZONE=${ZONE:-us-central1-a}
CLUSTER=${CLUSTER:-filtros-gke}
NODE_SA="filtros-nodos@$PROJECT_ID.iam.gserviceaccount.com"
echo "Se creará un clúster facturable $CLUSTER en $PROJECT_ID/$ZONE. Revisa crédito, cuota y presupuesto."
read -r -p 'Escribe CREAR para confirmar: ' confirmacion
[[ "$confirmacion" == CREAR ]] || exit 1
gcloud container clusters create "$CLUSTER" --project="$PROJECT_ID" --zone="$ZONE" --service-account="$NODE_SA" --flags-file=deploy/nube/scripts/cluster-flags.yaml
gcloud container clusters get-credentials "$CLUSTER" --project="$PROJECT_ID" --zone="$ZONE"
kubectl get nodes -o wide
