#!/usr/bin/env bash
# Análisis de calidad con SonarQube en un contenedor local (punto 9).
#
#   bash calidad/analizar.sh            # levanta el servidor, analiza, exporta y apaga
#   MANTENER=1 bash calidad/analizar.sh # igual, pero deja el servidor en http://127.0.0.1:9000
#   bash calidad/analizar.sh apagar     # apaga y borra el servidor
#
# Usa la imagen oficial `sonarqube:community` y el escáner oficial `sonar-scanner-cli`,
# configurados por sonar-project.properties. No hay ningún secreto en el repositorio: la
# contraseña del administrador y el token se generan en cada ejecución, viven solo en
# esta máquina (calidad/sonar-token.local, ignorado por git) y mueren con el contenedor.
#
# Escribe la evidencia en calidad/evidencia/ (conteo y lista de hallazgos en JSON).
# Etiqueta opcional: ETIQUETA=antes|despues (nombre de los archivos de evidencia).
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f calidad/docker-compose.yml -p ipd-sonar)
SERVIDOR="http://127.0.0.1:9000"
# Imagen oficial del escáner, fijada por digest (la etiqueta `latest` se mueve).
ESCANER="sonarsource/sonar-scanner-cli@sha256:8bb84373f00346f9a579adb7ccb2999f8cd050ab7167fa9ae08a16069de03c84"
ETIQUETA="${ETIQUETA:-analisis}"
SALIDA="calidad/evidencia"
ARCHIVO_TOKEN="calidad/sonar-token.local"
CLAVE="$(sed -n 's/^sonar.projectKey=//p' sonar-project.properties)"

if [ "${1:-}" = "apagar" ]; then
    "${COMPOSE[@]}" down --volumes
    rm -f "$ARCHIVO_TOKEN"
    exit 0
fi

mkdir -p "$SALIDA"
"${COMPOSE[@]}" up -d

echo "== esperando a que SonarQube esté listo (puede tardar 1-2 minutos) =="
for _ in $(seq 1 90); do
    estado="$(curl -s "$SERVIDOR/api/system/status" | sed -n 's/.*"status":"\([A-Z_]*\)".*/\1/p' || true)"
    [ "$estado" = "UP" ] && break
    sleep 4
done
[ "$estado" = "UP" ] || { echo "SonarQube no llegó a UP (último estado: ${estado:-sin respuesta})" >&2; exit 1; }

# Contraseña de administrador aleatoria y desechable (el servidor nace con admin/admin).
if [ ! -s "$ARCHIVO_TOKEN" ]; then
    clave_admin="$(head -c 18 /dev/urandom | base64 | tr -d '/+=' | cut -c1-20)Aa1!"
    curl -fsS -u admin:admin -X POST "$SERVIDOR/api/users/change_password" \
        --data-urlencode "login=admin" --data-urlencode "previousPassword=admin" \
        --data-urlencode "password=$clave_admin" >/dev/null
    token="$(curl -fsS -u "admin:$clave_admin" -X POST "$SERVIDOR/api/user_tokens/generate" \
        --data-urlencode "name=analisis-local" | sed -n 's/.*"token":"\([^"]*\)".*/\1/p')"
    [ -n "$token" ] || { echo "no se pudo generar el token" >&2; exit 1; }
    umask 077
    printf '%s\n' "$token" > "$ARCHIVO_TOKEN"
fi
token="$(cat "$ARCHIVO_TOKEN")"

echo "== ejecutando sonar-scanner =="
docker run --rm --network host \
    -e SONAR_HOST_URL="$SERVIDOR" -e SONAR_TOKEN="$token" \
    -v "$PWD:/usr/src" "$ESCANER"

echo "== esperando el procesamiento del análisis =="
# La tarea queda en la cola ("queue") hasta que el servidor la procesa; el análisis
# existe cuando la cola está vacía y la última tarea terminó con SUCCESS.
for _ in $(seq 1 60); do
    tarea="$(curl -fsS -H "Authorization: Bearer $token" "$SERVIDOR/api/ce/component?component=$CLAVE")"
    if printf '%s' "$tarea" | grep -q '"queue":\[\]' && printf '%s' "$tarea" | grep -q '"status":"SUCCESS"'; then
        break
    fi
    sleep 3
done

echo "== exportando la evidencia a $SALIDA/ =="
api() { curl -fsS -H "Authorization: Bearer $token" "$SERVIDOR$1"; }
# SonarQube copia a cada hallazgo el autor del commit (su correo). La evidencia se versiona,
# así que se quitan esos datos personales antes de guardarla.
anonimo() {
    python3 -c 'import json,sys
def limpiar(x):
    if isinstance(x, dict):
        return {k: limpiar(v) for k, v in x.items() if k not in ("author", "authors")}
    if isinstance(x, list):
        return [limpiar(v) for v in x]
    return x
json.dump(limpiar(json.load(sys.stdin)), sys.stdout, ensure_ascii=False, indent=1, sort_keys=True)
print()'
}
api "/api/issues/search?componentKeys=$CLAVE&ps=500&resolved=false" | anonimo > "$SALIDA/$ETIQUETA-hallazgos.json"
api "/api/hotspots/search?project=$CLAVE&ps=500" | anonimo > "$SALIDA/$ETIQUETA-hotspots.json"
api "/api/measures/component?component=$CLAVE&metricKeys=bugs,vulnerabilities,security_hotspots,code_smells,ncloc,duplicated_lines_density,reliability_rating,security_rating,sqale_rating,cognitive_complexity" \
    | anonimo > "$SALIDA/$ETIQUETA-medidas.json"
api "/api/qualitygates/project_status?projectKey=$CLAVE" | anonimo > "$SALIDA/$ETIQUETA-puerta.json"
echo "listo: $SALIDA/$ETIQUETA-*.json"

if [ "${MANTENER:-0}" = "1" ]; then
    echo "servidor encendido en $SERVIDOR (apáguelo con: bash calidad/analizar.sh apagar)"
else
    "${COMPOSE[@]}" down --volumes
    rm -f "$ARCHIVO_TOKEN"
fi
