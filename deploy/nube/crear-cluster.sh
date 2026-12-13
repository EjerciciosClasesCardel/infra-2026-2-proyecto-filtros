#!/usr/bin/env bash
# Crea el clúster de GKE. Se borra al terminar la medición (ver informe).
gcloud container clusters create filtros \
  --zone us-central1-a --num-nodes 3 --machine-type e2-standard-4
