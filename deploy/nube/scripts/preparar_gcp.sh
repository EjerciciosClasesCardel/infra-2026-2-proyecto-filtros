#!/usr/bin/env bash
# Ejecutar en Cloud Shell desde la raíz del fork. No ejecutar sin crédito activo.
set -euo pipefail
: "${PROJECT_ID:?}" "${GITHUB_REPO:?formato propietario/repositorio}"
REGION=${REGION:-us-central1}
ZONE=${ZONE:-us-central1-a}
CLUSTER=${CLUSTER:-filtros-gke}
REPOSITORY=${REPOSITORY:-filtros}
BRANCH=${BRANCH:-main}
[[ "$ZONE" == "$REGION"-* ]]
[[ "$BRANCH" == main || "$BRANCH" == master ]]
[[ "$GITHUB_REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]
POOL=filtros-github
PROVIDER=github
CI_NAME=filtros-ci
NODE_NAME=filtros-nodos
CI_SA="$CI_NAME@$PROJECT_ID.iam.gserviceaccount.com"
NODE_SA="$NODE_NAME@$PROJECT_ID.iam.gserviceaccount.com"
# No cambia la configuración por defecto de gcloud.
gc() { gcloud --project "$PROJECT_ID" "$@"; }
gc services enable container.googleapis.com artifactregistry.googleapis.com compute.googleapis.com iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com cloudresourcemanager.googleapis.com
NUMBER=$(gc projects describe "$PROJECT_ID" --format='value(projectNumber)')
for nombre in "$CI_NAME" "$NODE_NAME"; do
  if ! gc iam service-accounts describe "$nombre@$PROJECT_ID.iam.gserviceaccount.com" >/dev/null 2>&1; then
    gc iam service-accounts create "$nombre" --display-name="$nombre"
  fi
done
# CI publica imágenes y administra objetos K8s. No se le otorga Owner.
gc projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$CI_SA" --role=roles/container.developer --condition=None
gc projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$NODE_SA" --role=roles/container.defaultNodeServiceAccount --condition=None
if ! gc artifacts repositories describe "$REPOSITORY" --location="$REGION" >/dev/null 2>&1; then
  gc artifacts repositories create "$REPOSITORY" --repository-format=docker --location="$REGION" --immutable-tags
fi
gc artifacts repositories add-iam-policy-binding "$REPOSITORY" --location="$REGION" --member="serviceAccount:$CI_SA" --role=roles/artifactregistry.writer
gc artifacts repositories add-iam-policy-binding "$REPOSITORY" --location="$REGION" --member="serviceAccount:$NODE_SA" --role=roles/artifactregistry.reader
if ! gc iam workload-identity-pools describe "$POOL" --location=global >/dev/null 2>&1; then
  gc iam workload-identity-pools create "$POOL" --location=global --display-name="GitHub filtros"
fi
# Usar el ID numérico del repositorio para proteger contra reutilización de nombres.
REPO_ID=$(python3 - "$GITHUB_REPO" <<'PY'
import json,sys,urllib.request
with urllib.request.urlopen('https://api.github.com/repos/'+sys.argv[1], timeout=20) as r:
    print(json.load(r)['id'])
PY
)
COND="assertion.repository_id == '$REPO_ID' && assertion.ref == 'refs/heads/$BRANCH'"
if ! gc iam workload-identity-pools providers describe "$PROVIDER" --workload-identity-pool="$POOL" --location=global >/dev/null 2>&1; then
  gc iam workload-identity-pools providers create-oidc "$PROVIDER" --workload-identity-pool="$POOL" --location=global --issuer-uri=https://token.actions.githubusercontent.com --attribute-mapping='google.subject=assertion.sub,attribute.repository_id=assertion.repository_id' --attribute-condition="$COND"
else
  gc iam workload-identity-pools providers update-oidc "$PROVIDER" --workload-identity-pool="$POOL" --location=global --attribute-mapping='google.subject=assertion.sub,attribute.repository_id=assertion.repository_id' --attribute-condition="$COND"
fi
gc iam service-accounts add-iam-policy-binding "$CI_SA" --role=roles/iam.workloadIdentityUser --member="principalSet://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/$POOL/attribute.repository_id/$REPO_ID"
cat <<EOF
Configura Settings > Secrets and variables > Actions en GitHub:
Variables:
GCP_PROJECT=$PROJECT_ID
GCP_REGION=$REGION
GKE_ZONE=$ZONE
GKE_CLUSTER=$CLUSTER
AR_REPOSITORY=$REPOSITORY
GKE_ENABLED=false (cambiar a true solo después de crear GKE)
Secrets:
WIF_PROVIDER=projects/$NUMBER/locations/global/workloadIdentityPools/$POOL/providers/$PROVIDER
GCP_SA=$CI_SA
Cuenta de nodos: $NODE_SA
EOF
# Crear el clúster es un paso separado y facturable.
