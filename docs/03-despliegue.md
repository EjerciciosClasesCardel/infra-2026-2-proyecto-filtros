# Despliegue del Servicio

Este documento detalla la configuración de los contenedores para el despliegue local, así como las mediciones de rendimiento obtenidas.

## 1. Despliegue Local con Docker Compose

El servicio se levantó con una sola orden mediante Docker Compose. Los contenedores se comunican por la red interna y el despachador reparte el lote usando concurrencia de 8 peticiones en vuelo.

### 1.1 Componentes
- **Trabajador:** Contenedor basado en Python 3.11 con el binario del motor C++ compilado (OpenMP). Expone el contrato HTTP (`POST /procesar`, `GET /healthz`, `GET /readyz`).
- **Despachador:** Contenedor Python que lee de `/datos/entrada`, reparte las imágenes y escribe en `/datos/salida`. Usa la librería estándar `urllib` para evitar dependencias externas.
- **Almacenamiento:** Volumen mapeado a las carpetas locales `entrada/` y `salida/`. Solo el despachador lo monta.

### 1.2 Dockerfiles

#### 1.2.1 Dockerfile del Trabajador (`trabajador/Dockerfile`)
Se utiliza una compilación en dos etapas (multi-stage build) para mantener la imagen final ligera. La primera etapa compila el motor de C++ con soporte para OpenMP. La segunda etapa usa una imagen base de Python e instala únicamente las dependencias necesarias.

```dockerfile
# Etapa 1: Compilar el motor C++
FROM gcc:latest AS builder
WORKDIR /build
COPY motor/ ./motor/
WORKDIR /build/motor
RUN make motor

# Etapa 2: Imagen final de Python
FROM python:3.11-slim
WORKDIR /app

# Instalar la librería de OpenMP requerida por el motor
RUN apt-get update && apt-get install -y libgomp1 && rm -rf /var/lib/apt/lists/*

# Copiar el binario compilado y el código Python
COPY --from=builder /build/motor/motor /app/motor/motor
COPY trabajador/app.py /app/app.py

EXPOSE 8000
CMD ["python", "app.py"]
```

### 1.2.2 Dockerfile del Despachador (`despachador/Dockerfile`)
```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY despachador/despachador.py /app/despachador.py
CMD ["python", "despachador.py"]
```

## 1.3 Archivo de docker-compose

`docker compose up --build` es la única orden. `generar-lote` crea las 64 imágenes si faltan, cada trabajador se declara sano cuando `/readyz` responde y solo entonces arranca el despachador.

```yml
services:
  # Crea el lote de 64 imágenes de 1024x1024 si no existe y termina.
  generar-lote:
    build:
      context: ../../
      dockerfile: deploy/nube/Dockerfile.generador
    command:
      - sh
      - -c
      - |
        mkdir -p /datos/entrada
        for i in $$(seq -w 1 64); do
          [ -f /datos/entrada/img_$$i.ppm ] || generar /datos/entrada/img_$$i.ppm 1024 1024
        done
    volumes:
      - ./entrada:/datos/entrada

  trabajador:
    build:
      context: ../../
      dockerfile: trabajador/Dockerfile
    environment:
      OMP_NUM_THREADS: "2"
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/readyz')"]
      interval: 2s
      timeout: 5s
      retries: 15

  despachador:
    build:
      context: ../../
      dockerfile: despachador/Dockerfile
    environment:
      URL_TRABAJADOR: "http://trabajador:8000"
      CONCURRENCIA: "8"
      ENTORNO: "local"
    volumes:
      - ./entrada:/datos/entrada
      - ./salida:/datos/salida
      - ../../mediciones:/app/mediciones
    depends_on:
      generar-lote:
        condition: service_completed_successfully
      trabajador:
        condition: service_healthy
```

## 1.4 Medición de Throughput (Local)

Lote de 64 imágenes de 1024x1024. 
Máquina de medición: Intel Core i7-1165G7 @ 2.80GHz (4 núcleos físicos, 8 hilos lógicos), 16 GB de RAM. Compilador: g++ 11+ con OpenMP.

| Entorno | Trabajadores | Hilos por trabajador (OMP) | Concurrencia | Imágenes | Segundos | Throughput (img/s) |
|---|---|---|---|---|---|---|
| Local | 1 | 2 | 8 | 64 | 3.15 | 20.32 |
| Local | 4 | 2 | 8 | 64 | 1.43 | 44.76 |

**Análisis:**
Al pasar de 1 a 4 trabajadores, el *throughput* aumentó 2,20 veces (eficiencia 0,55), no 4. La máquina tiene núcleos finitos y 4 contenedores con 2 hilos cada uno ya la ocupan: el reparto no crea capacidad nueva. La lectura detallada está en `04-conclusiones.md`, sección 1.2.

<!-- INICIO SECCIÓN NUBE (Persona D) -->

# 2. Despliegue en la Nube (GKE)

## 2.1 Visión general

Cada cambio que entra a `main` recorre el mismo camino: Actions compila y prueba el motor, lo analiza con SonarQube, construye las imágenes, las publica en Artifact Registry con el SHA del commit como etiqueta y, cuando el clúster existe, aplica los manifiestos de `deploy/nube/`.

```mermaid
flowchart LR
    A[push a main] --> B[probar: make, pruebas, SonarQube]
    B --> C[publicar: imágenes con el SHA]
    C --> D[(Artifact Registry)]
    C --> E{CLUSTER_LISTO = true}
    E -->|sí| F[desplegar: kubectl apply]
    D --> F
    F --> G[Deployment trabajador x réplicas]
    F --> H[Job despachador + initContainer generador]
    H -->|POST /procesar| S[Service trabajador]
    S --> G
```

## 2.2 Manifiestos de Kubernetes

Todo está en `deploy/nube/`. Nada se configuró desde la consola web.

| Archivo | Qué declara |
|---|---|
| `configmap.yaml` | `OMP_NUM_THREADS=2`, cadena `gris,gaussiano,sobel,otsu` y `CONCURRENCIA=8` |
| `trabajador-deployment.yaml` | Deployment del trabajador, con sondas y recursos. El archivo declara 3 réplicas; el flujo ajusta ese número en cada corrida según el parámetro `replicas` |
| `trabajador-service.yaml` | Service `ClusterIP` en el puerto 8000: el reparto entre réplicas lo hace Kubernetes |
| `pvc.yaml` | Volumen de 2 GiB para la entrada y la salida del lote |
| `despachador-job.yaml` | Job que corre el lote y termina; su `initContainer` genera las 64 imágenes de 1024x1024 |
| `crear-cluster.sh` | Clúster de 3 nodos `e2-standard-4` |

## 2.3 Justificación de requests y limits

- **CPU: 2 de request y 2 de limit.** Cada réplica corre con `OMP_NUM_THREADS=2`. Pedir exactamente 2 CPU hace que los dos hilos tengan núcleos propios; si el limit fuera menor, el planificador de Linux los frenaría y las mediciones no dirían nada sobre el paralelismo.
- **Una réplica por nodo.** Un `e2-standard-4` tiene 4 vCPU y deja cerca de 3.9 asignables. Con 2 CPU por réplica entra una por nodo, y los 3 nodos alojan las 3 réplicas sin competir entre sí.
- **Memoria: 512 MiB de request y 1 GiB de limit.** Una imagen de 1024x1024 en color pesa 3 MiB y la imagen intermedia del gaussiano, en `double`, unos 8 MiB. El trabajador atiende de a una petición, así que el uso real son decenas de MiB; el margen cubre el intérprete de Python y el binario del motor. <!-- COMPLETAR: pegar la salida de `kubectl top pod` como respaldo -->
- **Despachador y generador:** request de 250m CPU y 128 MiB, limit de 1 CPU y 512 MiB. Pasan casi todo el tiempo esperando red o escribiendo archivos, y el request pequeño no desplaza a las réplicas.
- **Sondas.** `/healthz` (liveness) y `/readyz` (readiness) con `timeoutSeconds: 5`: el trabajador usa `ThreadingHTTPServer`, así que las sondas responden mientras se procesa una imagen; un candado deja correr un solo motor a la vez por réplica.

## 2.4 Autenticación: Workload Identity Federation

Se eligió Workload Identity Federation en vez de una llave de cuenta de servicio guardada como secreto. Google Cloud confía en los tokens que GitHub emite para este repositorio (la condición del proveedor lo restringe a `yilmar1212/infra-2026-2-proyecto-filtros`) y cada corrida recibe credenciales temporales. No hay una llave de larga vida que se pueda filtrar ni que haya que rotar. La cuenta de servicio `gha-deployer` tiene solo dos roles: `artifactregistry.writer` y `container.developer`.

## 2.5 Imágenes con etiqueta inmutable

Las tres imágenes (`trabajador`, `despachador` y `generador`) se publican solo con el SHA del commit como etiqueta; no existe `latest`. Cada imagen en el registro se rastrea hasta el commit que la produjo. <!-- COMPLETAR: captura 01-tags-sha -->

## 2.6 Flujo de GitHub Actions

| Job | Qué hace |
|---|---|
| `probar` | Compila con `-Wall -Wextra`, corre `make -C motor pruebas` y envía el análisis a SonarQube Cloud |
| `publicar` | Se autentica, construye las tres imágenes, comprueba que `generar` corre en la imagen del generador y publica con el SHA |
| `desplegar` | Solo si `CLUSTER_LISTO` es `true`: aplica los manifiestos, espera el rollout y el Job, y muestra el throughput en el log |

El despliegue se lanza con **Run workflow** y el parámetro `replicas`, para medir con 3 y con 1 réplica con el mismo código. <!-- COMPLETAR: capturas del rollout y de `kubectl get pods` -->

## 2.7 SonarQube

El análisis corre por CI desde el flujo, con `sonar-project.properties` versionado y sin la aplicación del marketplace. Hallazgos corregidos (commit `f6b8dd4`):

```diff
--- a/motor/bench/medir.sh
+++ b/motor/bench/medir.sh
-if [ $# -lt 2 ]; then
+if [[ $# -lt 2 ]]; then
--- a/motor/tests/pruebas.sh
+++ b/motor/tests/pruebas.sh
-if [ "$fallos" -eq 0 ]; then
+if [[ "$fallos" -eq 0 ]]; then
```

`[[ ... ]]` es la forma recomendada en bash: no divide palabras ni falla con variables vacías. <!-- COMPLETAR: capturas del antes y del después en SonarCloud -->

Quedan abiertos, sin corregir a propósito: una inyección en el registro de eventos de `motor/src/main.cpp` (gravedad baja) y los avisos del Dockerfile del despachador (dependencias sin versión fija y usuario root), que se anotan como límites en las conclusiones.

## 2.8 Throughput

Se mide con el mismo lote de 64 imágenes de 1024x1024. Con $X(r)$ las imágenes por segundo con $r$ trabajadores o réplicas:

$$S(r) = \frac{X(r)}{X(1)} \qquad E(r) = \frac{S(r)}{r}$$

| Entorno | Trabajadores o réplicas | Hilos por trabajador | Imágenes | Segundos | img/s | S | E |
|---|---|---|---|---|---|---|---|
| Local (Compose) | 1 | 2 | 64 | 3.15 | 20.32 | 1.00 | 1.00 |
| Local (Compose) | 4 | 2 | 64 | 1.43 | 44.76 | 2.20 | 0.55 |
| GKE | 1 | 2 | 64 | | | | |
| GKE | 3 | 2 | 64 | | | | |

Las mediciones locales se hicieron en un Intel Core i7-1165G7 (4 núcleos físicos, 8 hilos, 16 GB de RAM); los nodos de la nube son `e2-standard-4` (4 vCPU). El hardware es distinto, así que las cifras locales y las de la nube se comparan por su comportamiento al aumentar los trabajadores, no por el valor absoluto. <!-- COMPLETAR: observación de dos o tres frases sobre cuándo conviene más hilos por réplica y cuándo más réplicas -->

## 2.9 Gasto del crédito y apagado

Gasto tomado del tablero de facturación: <!-- COMPLETAR: monto y captura 11-facturacion -->.

Apagado, en este orden, con su evidencia:

```console
$ kubectl delete pvc lote
$ gcloud container clusters delete filtros --zone us-central1-a --quiet
$ gcloud container clusters list
$ gcloud compute disks list
```

<!-- COMPLETAR: salida de los dos `list` vacíos -->

<!-- FIN SECCIÓN NUBE (Persona D) -->
