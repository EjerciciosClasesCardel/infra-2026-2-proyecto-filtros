#!/usr/bin/env bash
# Identidad con la que GitHub Actions se autentica en Google Cloud, sin llaves.
#
#   bash deploy/nube/identidad-ci.sh crear      # crea todo y imprime las 4 variables de GitHub
#   bash deploy/nube/identidad-ci.sh estado     # muestra lo que existe y las variables
#   bash deploy/nube/identidad-ci.sh eliminar   # quita la identidad (al terminar el proyecto)
#
# Qué crea (nada de esto cuesta dinero ni queda facturando):
#   - una cuenta de servicio `github-despliegue` con el mínimo necesario:
#       roles/artifactregistry.writer  solo sobre el repositorio de imágenes
#       roles/container.developer      desplegar en GKE y conectar por el punto DNS
#   - un Workload Identity Pool y un proveedor OIDC de GitHub, restringido a ESTE
#     repositorio y a la rama `main`: ningún otro repositorio, bifurcación ni rama
#     puede obtener credenciales, aunque conozca los nombres de este archivo.
#   - el permiso para que esa identidad externa actúe como la cuenta de servicio.
#
# No se crea ninguna llave JSON: GitHub emite en cada ejecución un token OIDC de vida
# corta que Google cambia por credenciales temporales. No hay nada que guardar ni filtrar.
#
# Variables (con valores por defecto): PROYECTO, REGION, REPO_AR, REPO_GITHUB
set -euo pipefail

PROYECTO="${PROYECTO:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
REPO_AR="${REPO_AR:-filtros}"
REPO_GITHUB="${REPO_GITHUB:-diego-11/infra-2026-2-proyecto-filtros}"
RAMA="${RAMA:-refs/heads/main}"
CUENTA="github-despliegue"
POOL="github"
PROVEEDOR="github-oidc"
[ -n "$PROYECTO" ] || { echo "defina PROYECTO o ejecute: gcloud config set project <id>" >&2; exit 2; }

CORREO="${CUENTA}@${PROYECTO}.iam.gserviceaccount.com"
NUMERO="$(gcloud projects describe "$PROYECTO" --format='value(projectNumber)')"
PROVEEDOR_RUTA="projects/${NUMERO}/locations/global/workloadIdentityPools/${POOL}/providers/${PROVEEDOR}"

variables() {
    echo
    echo "== Variables de GitHub (Settings > Secrets and variables > Actions > Variables) =="
    echo "   Son variables, NO secretos: ninguna es una credencial."
    echo "GCP_PROJECT_ID=${PROYECTO}"
    echo "WIF_PROVIDER=${PROVEEDOR_RUTA}"
    echo "WIF_SERVICE_ACCOUNT=${CORREO}"
    echo "GCP_REGION=${REGION}                 (opcional, por defecto us-central1)"
    echo
    echo "Con la CLI de GitHub (autenticada con 'gh auth login'):"
    echo "  gh variable set GCP_PROJECT_ID --body '${PROYECTO}'"
    echo "  gh variable set WIF_PROVIDER --body '${PROVEEDOR_RUTA}'"
    echo "  gh variable set WIF_SERVICE_ACCOUNT --body '${CORREO}'"
}

case "${1:-}" in
crear)
    set -x
    gcloud services enable iam.googleapis.com iamcredentials.googleapis.com \
        sts.googleapis.com cloudresourcemanager.googleapis.com --project "$PROYECTO"

    gcloud iam service-accounts describe "$CORREO" --project "$PROYECTO" >/dev/null 2>&1 ||
        gcloud iam service-accounts create "$CUENTA" --project "$PROYECTO" \
            --display-name="Despliegue desde GitHub Actions"

    # Escribir imágenes: solo en el repositorio, no en todo el proyecto.
    gcloud artifacts repositories add-iam-policy-binding "$REPO_AR" \
        --location "$REGION" --project "$PROYECTO" \
        --member="serviceAccount:${CORREO}" --role=roles/artifactregistry.writer
    # Desplegar en GKE. Incluye container.clusters.connect, el permiso del punto DNS.
    gcloud projects add-iam-policy-binding "$PROYECTO" \
        --member="serviceAccount:${CORREO}" --role=roles/container.developer --condition=None

    gcloud iam workload-identity-pools describe "$POOL" --location=global --project "$PROYECTO" >/dev/null 2>&1 ||
        gcloud iam workload-identity-pools create "$POOL" --location=global --project "$PROYECTO" \
            --display-name="GitHub Actions"

    # La condición se evalúa en Google: un token de otro repositorio o de otra rama se
    # rechaza aquí, antes de poder usar ninguna cuenta de servicio.
    gcloud iam workload-identity-pools providers describe "$PROVEEDOR" \
        --workload-identity-pool="$POOL" --location=global --project "$PROYECTO" >/dev/null 2>&1 ||
        gcloud iam workload-identity-pools providers create-oidc "$PROVEEDOR" \
            --workload-identity-pool="$POOL" --location=global --project "$PROYECTO" \
            --display-name="GitHub OIDC" \
            --issuer-uri="https://token.actions.githubusercontent.com" \
            --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
            --attribute-condition="assertion.repository=='${REPO_GITHUB}' && assertion.ref=='${RAMA}'"

    # Una cuenta recién creada tarda unos segundos en ser visible para IAM: sin reintentos,
    # este paso falla con PERMISSION_DENIED aunque el usuario sea propietario.
    for intento in 1 2 3 4 5 6; do
        gcloud iam service-accounts add-iam-policy-binding "$CORREO" --project "$PROYECTO" \
            --role=roles/iam.workloadIdentityUser \
            --member="principalSet://iam.googleapis.com/projects/${NUMERO}/locations/global/workloadIdentityPools/${POOL}/attribute.repository/${REPO_GITHUB}" \
            && break
        [ "$intento" -lt 6 ] || { echo "no se pudo enlazar tras $intento intentos" >&2; exit 1; }
        echo "reintento $intento/6 en 20 s (propagación de IAM)..." >&2
        sleep 20
    done
    set +x
    variables
    echo
    echo "Los cambios de IAM pueden tardar unos minutos en propagarse."
    ;;
estado)
    echo "--- cuenta de servicio:";   gcloud iam service-accounts list --project "$PROYECTO" --filter="email=${CORREO}" --format="table(email,disabled)"
    echo "--- pool:";                 gcloud iam workload-identity-pools list --location=global --project "$PROYECTO" --format="table(name,state)"
    echo "--- proveedor:";            gcloud iam workload-identity-pools providers list --workload-identity-pool="$POOL" --location=global --project "$PROYECTO" --format="table(name,state,attributeCondition)" || true
    echo "--- llaves de la cuenta (debe estar vacío salvo la gestionada por Google):"
    gcloud iam service-accounts keys list --iam-account "$CORREO" --project "$PROYECTO" --managed-by=user 2>&1 || true
    variables
    ;;
eliminar)
    set -x
    gcloud iam workload-identity-pools providers delete "$PROVEEDOR" --workload-identity-pool="$POOL" \
        --location=global --project "$PROYECTO" --quiet || true
    # Un pool borrado queda 30 días en estado "eliminado" y su nombre no se puede reutilizar
    # hasta entonces (se recupera con `undelete`).
    gcloud iam workload-identity-pools delete "$POOL" --location=global --project "$PROYECTO" --quiet || true
    gcloud artifacts repositories remove-iam-policy-binding "$REPO_AR" --location "$REGION" --project "$PROYECTO" \
        --member="serviceAccount:${CORREO}" --role=roles/artifactregistry.writer || true
    gcloud projects remove-iam-policy-binding "$PROYECTO" \
        --member="serviceAccount:${CORREO}" --role=roles/container.developer --condition=None || true
    gcloud iam service-accounts delete "$CORREO" --project "$PROYECTO" --quiet || true
    set +x
    ;;
*)
    echo "uso: identidad-ci.sh {crear|estado|eliminar}" >&2
    exit 2
    ;;
esac
