#!/usr/bin/env bash
# Aplica los manifiestos (sin el Job) y espera a que el Deployment esté listo.
#
#   REGISTRO=us-central1-docker.pkg.dev/<proyecto>/filtros ETIQUETA=<sha> bash deploy/nube/aplicar.sh
#
# Solo sustituye REGISTRO y ETIQUETA en la imagen del Deployment. Rechaza `latest`:
# una etiqueta que cambia de contenido no permite saber qué se desplegó.
set -euo pipefail

: "${REGISTRO:?defina REGISTRO (p. ej. us-central1-docker.pkg.dev/<proyecto>/filtros)}"
: "${ETIQUETA:?defina ETIQUETA (el SHA del commit con el que se publicaron las imágenes)}"
if [ "$ETIQUETA" = "latest" ]; then
    echo "aplicar.sh: ETIQUETA no puede ser 'latest'; use una etiqueta inmutable (SHA del commit)" >&2
    exit 2
fi

cd "$(dirname "$0")"
kubectl apply -f 00-namespace.yaml -f 01-configmap.yaml -f 03-trabajador-service.yaml -f 04-lote-pvc.yaml
envsubst '${REGISTRO} ${ETIQUETA}' < 02-trabajador-deployment.yaml | kubectl apply -f -
kubectl -n filtros rollout status deployment/trabajador --timeout=300s
kubectl -n filtros get pods,svc,pvc -o wide
