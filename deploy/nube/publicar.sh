#!/usr/bin/env bash
# Construye las dos imágenes y las publica en Artifact Registry con el SHA del
# commit como etiqueta. El repositorio se crea con --immutable-tags: una etiqueta
# publicada no se puede sobrescribir, así que lo que se despliega es exactamente
# lo que se construyó. Exige el árbol limpio para que el SHA describa lo publicado.
#
#   bash deploy/nube/publicar.sh        # imprime REGISTRO y ETIQUETA para los demás scripts
set -euo pipefail

PROYECTO="${PROYECTO:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-filtros}"
[ -n "$PROYECTO" ] || { echo "defina PROYECTO o ejecute: gcloud config set project <id>" >&2; exit 2; }

cd "$(git rev-parse --show-toplevel)"
if [ -n "$(git status --porcelain)" ]; then
    echo "publicar.sh: hay cambios sin commit; la etiqueta (SHA) no describiría lo publicado" >&2
    exit 1
fi
ETIQUETA="$(git rev-parse --short=12 HEAD)"
REGISTRO="${REGION}-docker.pkg.dev/${PROYECTO}/${REPO}"

for componente in trabajador despachador; do
    imagen="${REGISTRO}/${componente}:${ETIQUETA}"
    if gcloud artifacts docker images describe "$imagen" >/dev/null 2>&1; then
        echo "== $imagen ya existe (inmutable): no se reconstruye =="
        continue
    fi
    # GKE usa nodos amd64: se fija la plataforma aunque se construya en otra máquina.
    docker build --platform linux/amd64 -f "${componente}/Dockerfile" -t "$imagen" .
    docker push "$imagen"
done

echo
echo "export REGISTRO=${REGISTRO}"
echo "export ETIQUETA=${ETIQUETA}"
