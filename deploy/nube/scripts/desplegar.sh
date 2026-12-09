#!/usr/bin/env bash
# Se ejecuta en Actions después de autenticar y publicar las imágenes.
set -euo pipefail
: "${IMAGEN_TRABAJADOR:?}" "${IMAGEN_DESPACHADOR:?}" "${CORRIDA:?}"
EVIDENCIA="${EVIDENCIA:-evidencias-gke}"
mkdir -p "$EVIDENCIA"
NS=filtros
actual_job=''
fallo() {
  kubectl get pods,deploy,svc,pvc,jobs -n "$NS" -o wide > "$EVIDENCIA/diagnostico.txt" 2>&1 || true
  kubectl get events -n "$NS" --sort-by=.lastTimestamp >> "$EVIDENCIA/diagnostico.txt" 2>&1 || true
  if [[ -n "$actual_job" ]]; then
    kubectl describe job "$actual_job" -n "$NS" >> "$EVIDENCIA/diagnostico.txt" 2>&1 || true
    kubectl logs "job/$actual_job" -c preparar-lote -n "$NS" >> "$EVIDENCIA/diagnostico.txt" 2>&1 || true
    kubectl logs "job/$actual_job" -c despachador -n "$NS" >> "$EVIDENCIA/diagnostico.txt" 2>&1 || true
  fi
}
trap fallo ERR
# Los experimentos son secuenciales. El estado final queda en tres réplicas.
for replicas in 1 3; do
  dir="$EVIDENCIA/yaml-r$replicas"
  python3 deploy/nube/scripts/render.py --salida "$dir" --trabajador "$IMAGEN_TRABAJADOR" --despachador "$IMAGEN_DESPACHADOR" --corrida "$CORRIDA" --replicas "$replicas"
  kubectl apply -f "$dir/namespace.yaml"
  kubectl apply -f "$dir/configmap.yaml" -f "$dir/pvc.yaml" -f "$dir/service.yaml" -f "$dir/deployment.yaml"
  kubectl rollout status deployment/trabajador -n "$NS" --timeout=600s | tee "$EVIDENCIA/rollout-r$replicas.txt"
  # Comprueba también que el número de réplicas listas coincide con el experimento.
  [[ "$(kubectl get deployment trabajador -n "$NS" -o jsonpath='{.status.readyReplicas}')" == "$replicas" ]]
  kubectl get pods -l app=trabajador -n "$NS" -o wide | tee "$EVIDENCIA/trabajadores-r$replicas.txt"
  actual_job="despachador-$CORRIDA-r$replicas"
  kubectl apply -f "$dir/job.yaml"
  # Esperar en bucle permite detectar Job Failed inmediatamente.
  limite=$((SECONDS+1000))
  while :; do
    condiciones=$(kubectl get job "$actual_job" -n "$NS" -o jsonpath='{range .status.conditions[*]}{.type}={.status}{"\n"}{end}')
    if grep -q '^Complete=True$' <<< "$condiciones"; then break; fi
    if grep -q '^Failed=True$' <<< "$condiciones" || (( SECONDS >= limite )); then
      echo "Job fallido o vencido: $actual_job" >&2; false
    fi
    sleep 5
  done
  kubectl logs "job/$actual_job" -n "$NS" -c preparar-lote | tee "$EVIDENCIA/preparacion-r$replicas.txt"
  kubectl logs "job/$actual_job" -n "$NS" -c despachador | tee "$EVIDENCIA/job-r$replicas.txt"
  kubectl get deploy,pods,svc,pvc,jobs -n "$NS" -o wide | tee "$EVIDENCIA/recursos-r$replicas.txt"
  python3 deploy/nube/scripts/extraer_medicion.py --logs "$EVIDENCIA/job-r$replicas.txt" --replicas "$replicas" --csv "$EVIDENCIA/servicio-gke.csv" | tee "$EVIDENCIA/throughput-r$replicas.txt"
done
kubectl get nodes -o wide | tee "$EVIDENCIA/nodos.txt"
kubectl get deployment trabajador -n "$NS" -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}' | tee "$EVIDENCIA/imagen.txt"
