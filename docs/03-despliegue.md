# Despliegue

## 1. Alcance
 
Este documento describe el despliegue local de la fase 2 mediante Docker Compose y el despliegue de la fase 3 mediante Kubernetes. En local se compara el throughput del lote con uno y cuatro trabajadores; en la nube se ejecuta el mismo lote con una y tres réplicas.

Antes del despliegue en Google Kubernetes Engine (GKE) se comprobó la configuración de Kubernetes en Minikube. El despliegue definitivo se realiza mediante GitHub Actions y el análisis estático se ejecuta en SonarQube desde el equipo local. Los resultados de rendimiento se presentan en la sección 13; los registros de ejecución requeridos se reúnen en las secciones 11, 12 y 14.

## 2. Componentes Docker
 
### 2.1. Imagen del trabajador
 
El archivo `trabajador/Dockerfile` utiliza una construcción de varias etapas:
 
1. La etapa `compilacion` parte de `ubuntu:24.04`, instala `build-essential` y `make`, copia el directorio `motor/` y compila el ejecutable mediante `make motor`.
2. La etapa final parte de `python:3.12-slim`, instala `libgomp1` para la ejecución de OpenMP, instala Flask desde `trabajador/requirements.txt`, copia `trabajador/app.py` y copia el ejecutable compilado a `/usr/local/bin/motor`.
 
La construcción en dos etapas deja en la imagen final solo el binario y sus bibliotecas de ejecución, sin el compilador. Las instrucciones están ordenadas para aprovechar la caché de capas: primero se copian e instalan las dependencias (`requirements.txt`) y al final el código de la aplicación, que es lo que más cambia.
 
Las dos etapas parten de distribuciones distintas (Ubuntu 24.04 y la que trae `python:3.12-slim`, Debian 13 en el momento de las pruebas), por lo que el binario compilado depende de que la biblioteca C y la de C++ de la imagen final sean al menos tan recientes como las de la etapa de compilación. Se verificó dentro del contenedor con `ldd /usr/local/bin/motor` (sin bibliotecas faltantes) y ejecutando el motor.
 
El contenedor ejecuta `python app.py`. La aplicación Flask escucha en `0.0.0.0:8000` con el servidor de desarrollo de Flask, suficiente para las pruebas de este proyecto. El puerto 8000 se utiliza dentro de la red de Compose; el archivo Compose de esta fase no publica ese puerto en el equipo anfitrión.
 
### 2.2. Imagen del despachador
 
El archivo `despachador/Dockerfile` utiliza dos etapas a partir de `python:3.12-slim`. En la primera instala las herramientas de compilación y ejecuta `make generar`. En la segunda instala `libstdc++6`, `libgomp1` y las dependencias definidas en `despachador/requirements.txt`, copia `despachador/app.py` y `despachador/preparar_lote.py`, e incorpora el generador en `/usr/local/bin/generar`. La dependencia HTTP utilizada es `requests`. El generador se reutiliza en Kubernetes para preparar el lote sin depender de archivos del anfitrión.
 
El contenedor ejecuta `python app.py`. El despachador es un proceso de ejecución por lote: termina cuando procesa todas las imágenes de entrada, con código `0` si todas se procesaron y `1` si alguna falló.
 
### 2.3. Usuario de ejecución

En ambos Dockerfiles se crea el grupo y usuario `appuser`, con GID y UID 10001, y se declara `USER appuser` antes de `CMD`. De esta forma las aplicaciones no se ejecutan como root. El cambio responde a dos hallazgos de SonarQube, descritos en la sección 12.

## 3. Configuración de Docker Compose
 
El archivo de despliegue es `deploy/local/docker-compose.yml`. Se invoca desde la raíz del repositorio con `-f deploy/local/docker-compose.yml`.
 
La configuración define dos servicios:
 
- `trabajador`: construye la imagen desde `trabajador/Dockerfile`, establece `OMP_NUM_THREADS=2` y tiene un *healthcheck* que consulta `/readyz`.
- `despachador`: construye la imagen desde `despachador/Dockerfile`, se comunica con `http://trabajador:8000`, utiliza concurrencia `8`, registra el entorno como `local` y monta las carpetas de datos y mediciones.
 
El despachador depende de que el trabajador esté saludable (`condition: service_healthy`). De esta manera, Compose espera a que la comprobación de disponibilidad del trabajador sea satisfactoria antes de iniciar el despachador. Con `depends_on` simple solo se esperaría a que el contenedor arranque, no a que Flask esté atendiendo.
 
### 3.1. Compose comentado
 
El siguiente fragmento corresponde a la configuración del repositorio, con comentarios explicativos:
 
```yaml
services:
  trabajador:
    build:
      # El contexto es la raíz porque el Dockerfile necesita copiar motor/
      # y trabajador/.
      context: ../..
      dockerfile: trabajador/Dockerfile
    environment:
      # Cantidad de hilos OpenMP por ejecución del motor.
      OMP_NUM_THREADS: "2"
    healthcheck:
      # La instancia se considera saludable cuando /readyz responde 200
      # (urlopen lanza una excepción con cualquier otro código). Se usa
      # Python porque la imagen slim no incluye curl.
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 3
      start_period: 10s
 
  despachador:
    build:
      context: ../..
      dockerfile: despachador/Dockerfile
    environment:
      # Nombre DNS del servicio trabajador dentro de la red Compose.
      URL_TRABAJADOR: "http://trabajador:8000"
      # Máximo de tareas de imagen ejecutadas concurrentemente.
      CONCURRENCIA: "8"
      ENTORNO: "local"
      # Solo se registra en el CSV; debe coincidir con --scale trabajador=N.
      TRABAJADORES: "${TRABAJADORES:-1}"
      # Archivo CSV persistente en la carpeta mediciones del anfitrión.
      ARCHIVO_CSV: "/mediciones/servicio.csv"
    volumes:
      # Solo el despachador monta el almacenamiento.
      - ../../datos:/datos
      - ../../mediciones:/mediciones
    depends_on:
      trabajador:
        # Espera a que el trabajador responda /readyz, no solo a que arranque.
        condition: service_healthy
```
 
No se declara un montaje de `datos/` ni de `mediciones/` en el trabajador. El almacenamiento queda aislado en el despachador. Se usa un montaje de carpetas del anfitrión (*bind mount*) en lugar de un volumen con nombre para poder inspeccionar las entradas, las salidas y el CSV directamente desde el repositorio.
 
## 4. Ejecución local
 
### 4.1. Requisitos
 
- Docker Desktop instalado y en ejecución.
- Docker Compose disponible desde la terminal.
- El repositorio descargado.
- Las imágenes de entrada ubicadas en `datos/entrada/` (las imágenes no se versionan; el `README.md` de la raíz indica cómo generarlas).
 
Los comandos siguientes se ejecutan en PowerShell desde la carpeta raíz del repositorio. Se define una variable con la ruta del archivo Compose para abreviarlos:
 
```powershell
$c = "deploy/local/docker-compose.yml"
```
 
### 4.2. Levantar el servicio con un trabajador
 
La variable `TRABAJADORES` se usa para registrar la configuración en el CSV. `--scale` establece la cantidad real de contenedores trabajador. Ambos valores deben coincidir.
 
```powershell
$env:TRABAJADORES = "1"
docker compose -f $c up --build --scale trabajador=1
```
 
Compose construye las imágenes si es necesario, inicia el trabajador, espera a que esté saludable y después inicia el despachador. El despachador procesa el lote y termina. El trabajador permanece activo atendiendo el servicio hasta detener el despliegue.
 
### 4.3. Levantar el servicio con cuatro trabajadores
 
Para cambiar la configuración, se detiene primero el despliegue anterior:
 
```powershell
docker compose -f $c down
```
 
Después se establece el valor correspondiente y se levanta el servicio escalado:
 
```powershell
$env:TRABAJADORES = "4"
docker compose -f $c up --build --scale trabajador=4
```
 
Compose crea cuatro instancias del servicio `trabajador`. El despachador sigue utilizando el mismo nombre `http://trabajador:8000`; no necesita conocer las direcciones individuales de las réplicas.
 
### 4.4. Detener el despliegue
 
Para detener y retirar los contenedores y la red creada por Compose:
 
```powershell
docker compose -f $c down
Remove-Item Env:TRABAJADORES
```
 
Las carpetas `datos/` y `mediciones/` son carpetas del repositorio montadas desde el equipo anfitrión, por lo que sus archivos permanecen allí al retirar los contenedores.
 
## 5. Datos de entrada y salida
 
El despachador busca archivos `.ppm`, `.pgm` y `.pnm` en `/datos/entrada`. Para cada imagen procesada escribe un archivo `.pgm` en `/datos/salida`.
 
En el repositorio, las carpetas corresponden a:
 
| Ruta del anfitrión | Ruta dentro del despachador | Uso |
|---|---|---|
| `datos/entrada/` | `/datos/entrada/` | Imágenes de entrada. |
| `datos/salida/` | `/datos/salida/` | Resultados PGM. |
| `mediciones/` | `/mediciones/` | Registro CSV del servicio. |
 
Los trabajadores no tienen montados estos directorios. Reciben la imagen por HTTP y utilizan archivos temporales dentro de su propio contenedor.
 
## 6. Medición del throughput local
 
La medición solicitada para la fase 2 utiliza un lote de 64 imágenes de 1024 × 1024 píxeles. Se compara la ejecución con uno y cuatro trabajadores, manteniendo la concurrencia del despachador en 8 y dos hilos OpenMP por ejecución del motor.
 
El despachador mide el tiempo total del lote y calcula:
 
$$
\text{Throughput} = \frac{\text{imágenes procesadas}}{\text{tiempo total en segundos}}
$$
 
Cada ejecución correcta agrega una fila en `mediciones/servicio.csv`, con las columnas:
 
```text
entorno,trabajadores,concurrencia,imagenes,segundos
```
 
### 6.1. Metodología
 
Se usa la misma que en la medición del motor: cinco repeticiones por configuración, se descarta la primera y se reporta la mediana de las cuatro restantes. El CSV se reinició antes de las cinco corridas originales de cada configuración, y cada configuración se midió con los contenedores ya levantados y saludables.
 
Se usó la siguiente función de PowerShell. El indicador `--no-deps` es imprescindible: sin él, `docker compose run` vuelve a aplicar la escala declarada en el archivo (una réplica) y retira los trabajadores adicionales, de modo que las corridas de «cuatro trabajadores» se ejecutarían con uno solo. La función comprueba además que el número de trabajadores activos no cambie durante la medición:
 
```powershell
function Medir($n) {
    docker compose -f $c down | Out-Null
    $env:TRABAJADORES = "$n"
    docker compose -f $c up -d --build --wait --scale trabajador=$n trabajador
    "Trabajadores activos: " + (docker compose -f $c ps --status running -q trabajador | Measure-Object).Count
    1..5 | ForEach-Object {
        docker compose -f $c run --rm --no-deps despachador | Select-String "Throughput"
        $vivos = (docker compose -f $c ps --status running -q trabajador | Measure-Object).Count
        if ($vivos -ne $n) { "AVISO: hay $vivos trabajadores, se esperaban $n" }
    }
}
 
Medir 1
Medir 4
docker compose -f $c down
```
 
La mediana se calcula a partir del CSV:
 
```powershell
$f = Import-Csv mediciones/servicio.csv
foreach ($n in "1","4") {
    $t = $f | Where-Object { $_.entorno -eq "local" -and $_.trabajadores -eq $n } | Select-Object -First 5 | Select-Object -Skip 1 |
         ForEach-Object { [double]$_.segundos } | Sort-Object
    $med = ($t[1] + $t[2]) / 2
    "{0} trabajador(es): mediana {1:N4} s -> {2:N2} imagenes/s" -f $n, $med, (64 / $med)
}
```
 
### 6.2. Máquina de las mediciones
 
| Elemento | Valor |
|---|---|
| Procesador | 13th Gen Intel(R) Core(TM) i5-13420H |
| Núcleos físicos / hilos | 8 / 12 |
| Memoria | 15,6 GB |
| Sistema | Windows con Docker Desktop (version 29.10.1, build c48360f) |
 
Todas las mediciones de esta fase salen de la misma máquina.
 
### 6.3. Resultados
 
Throughput impreso por el despachador en cada una de las cinco corridas (la primera se descarta):
 
| Configuración | Corridas (imágenes/s) |
|---|---|
| 1 trabajador | 43.17 (descartada), 33.15, 34.34, 37.48, 44.47 |
| 4 trabajadores | 46.23 (descartada), 38.13, 41.08, 49.65, 46.96 |
 
Medianas de las cuatro corridas restantes:
 
| Configuración | Tiempo mediano del lote | Throughput |
|---|---:|---:| 
| 1 trabajador | 1.79 s | 35.84 imágenes/s |
| 4 trabajadores | 1.46 s | 43.82 imágenes/s |
 
Con cuatro trabajadores el tiempo mediano del lote es un 18 % menor y el throughput es 1.22 veces el de un solo trabajador, muy por debajo del factor 4 que correspondería a un escalado ideal.
 
La variación entre corridas de una misma configuración es grande (de 33 a 44 imágenes/s con un trabajador y de 38 a 50 con cuatro) y los rangos se solapan, por lo que la mejora es real pero modesta y no debe leerse con más precisión de la que permiten cuatro corridas.
 
**Interpretación.** Cada ejecución del motor solicita dos hilos OpenMP. Como el despachador permite ocho peticiones concurrentes y Flask puede atender varias simultáneamente, el número de hilos solicitados puede superar los 12 hilos lógicos de la máquina. Multiplicar las instancias no crea capacidad física adicional: una vez que el cómputo ocupa la máquina, las réplicas adicionales compiten por los mismos núcleos y la memoria, y se suman el costo de Docker y el del reparto de peticiones. El reparto entre cuatro procesos de servicio puede mejorar el aprovechamiento de los recursos, pero la cifra por sí sola no permite atribuir la mejora a una única causa.
 
**Reparto entre réplicas.** Para comprobar que el nombre de servicio reparte las peticiones, se contaron las líneas `POST /procesar` de los registros de cada trabajador tras las cinco corridas con cuatro réplicas (320 peticiones en total):
 
| Réplica | Peticiones | Proporción |
|---|---:|---:|
| `trabajador-1` | 91 | 28 % |
| `trabajador-2` | 84 | 26 % |
| `trabajador-3` | 72 | 23 % |
| `trabajador-4` | 73 | 23 % |
 
Las cuatro réplicas atendieron peticiones, de modo que el reparto lo hace la resolución de nombres de Compose sin que el despachador cambie, aunque no lo hace de forma exactamente uniforme.
 
### 6.4. Alcance de las cifras
 
Los resultados anteriores corresponden a las cinco corridas originales de cada configuración de la fase 2. Las corridas de comprobación añadidas posteriormente al CSV no se mezclan con esa serie. La comparación con GKE se presenta en la sección 13.
 
## 7. Evidencia de funcionamiento
 
Las sondas del trabajador se comprobaron con el servicio levantado:
 
```powershell
docker compose -f $c ps
docker compose -f $c exec trabajador python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/healthz').read()); print(u.urlopen('http://127.0.0.1:8000/readyz').read())"
```
 
```text
NAME                 IMAGE              COMMAND           SERVICE      CREATED          STATUS                    PORTS
local-trabajador-1   local-trabajador   "python app.py"   trabajador   12 seconds ago   Up 11 seconds (healthy)   8000/tcp

b'{"estado":"activo"}\n'
b'{"estado":"listo"}\n'
```

El trabajador figura como `(healthy)`, de modo que el *healthcheck* sobre `/readyz` se cumple, y las dos sondas responden: `/healthz` con `activo` y `/readyz` con `listo`.
 
La respuesta ante una cadena que no se puede aplicar se comprobó con un trabajador de prueba con el puerto publicado:
 
```powershell
docker compose -f $c run -d --build --name w-prueba -p 8001:8000 trabajador
curl.exe -s -w "`nHTTP %{http_code}`n" -X POST -H "Content-Type: application/octet-stream" --data-binary "@datos/referencia/prueba.ppm" "http://localhost:8001/procesar?filtros=sobel"
docker rm -f w-prueba
```
 
Resultado: `HTTP 400` con el cuerpo `{"error":"motor: sobel necesita una imagen de un canal"}`, y en los registros del trabajador la línea `motor falló (código 1): ...`.
 
El manejo de fallos del despachador se comprobó añadiendo una imagen dañada (`mala.ppm`) a `datos/entrada/`: las 64 imágenes válidas se procesaron, se informó `FALLO: mala.ppm: 400 Client Error`, el despachador terminó con código `1` y no se agregó ninguna fila al CSV.
 
## 8. Archivos principales de esta fase
 
| Archivo o carpeta | Propósito |
|---|---|
| `trabajador/Dockerfile` | Construcción de la imagen del trabajador y compilación del motor C++. |
| `trabajador/app.py` | API HTTP del trabajador. |
| `despachador/Dockerfile` | Construcción de la imagen del despachador. |
| `despachador/app.py` | Lectura del lote, envío concurrente, guardado y medición. |
| `deploy/local/docker-compose.yml` | Orquestación del servicio local. |
| `datos/entrada/` | Imágenes que se procesan (no versionadas). |
| `datos/salida/` | Imágenes resultantes (no versionadas). |
| `mediciones/servicio.csv` | Tiempos y cantidades procesadas por ejecución. |
 

## 9. Despliegue en Kubernetes

Los manifiestos se encuentran en `deploy/nube/` y están versionados junto al código. A diferencia de Compose, Kubernetes mantiene el estado deseado declarado en los YAML: el Deployment administra las réplicas y el Job representa una tarea que termina.

### 9.1. Manifiestos

| Archivo | Configuración y propósito |
|---|---|
| `namespace.yaml` | Namespace `filtros`, que agrupa los recursos del servicio. |
| `deployment.yaml` | Deployment `trabajador`, tres réplicas, puerto 8000, etiqueta `app: trabajador`, sondas y recursos. |
| `service.yaml` | Service `trabajador`, tipo `ClusterIP`, puerto 8000 dirigido al puerto `http` del trabajador. Selecciona los Pods mediante `app: trabajador`. |
| `configmap.yaml` | ConfigMap `configuracion-filtros` con dos hilos OpenMP, cadena de filtros, concurrencia 8 y URL del trabajador. |
| `pvc.yaml` | PVC `lote`, 1 GiB, modo `ReadWriteOnce`. |
| `job.yaml` | Job del despachador, con dos init containers y un contenedor principal que comparten el PVC. |

El Service no se publica hacia Internet porque solamente se necesita comunicación dentro del clúster. El PVC permite conservar los archivos más allá de la ejecución del Job. No se monta en las réplicas del trabajador.

El Deployment consulta `/healthz` cada 10 segundos y `/readyz` cada 5 segundos. La primera sonda reinicia el contenedor después de fallos repetidos; la segunda retira el Pod no disponible del tráfico normal del Service. El Job se configura con `restartPolicy: Never`, `backoffLimit: 0` y `activeDeadlineSeconds: 900`: una corrida fallida no se reintenta automáticamente ni se registra como medición válida.

### 9.2. Recursos solicitados y límites

| Contenedor | CPU solicitada | Límite CPU | Memoria solicitada | Límite memoria |
|---|---:|---:|---:|---:|
| Trabajador (por réplica) | 500m | 2 | 128Mi | 512Mi |
| `preparar-permisos` | 50m | 200m | 32Mi | 64Mi |
| `preparar-lote` | 100m | 1 | 64Mi | 128Mi |
| Despachador | 200m | 1 | 128Mi | 256Mi |

Los *requests* son utilizados por el scheduler para decidir en qué nodo puede ejecutar cada Pod. Los *limits* restringen el consumo de cada contenedor: al alcanzar el límite de CPU puede producirse throttling y al superar el de memoria el proceso puede ser terminado.

Se asigna al trabajador un límite de dos CPU porque el motor utiliza dos hilos OpenMP por ejecución. El request de 500m permite ubicar varias réplicas en un nodo pequeño sin reservar dos CPU completas por cada una. El despachador necesita menos capacidad de cómputo, pues su trabajo consiste principalmente en enviar peticiones HTTP y leer y escribir archivos. Los init containers tienen límites menores porque realizan tareas de preparación que no se ejecutan al mismo tiempo que el procesamiento del lote. La memoria se asignó como margen inicial para Python, el motor y sus arreglos temporales. Son valores de configuración, no máximos de consumo medidos.

Las tres réplicas solicitan en total 1,5 CPU y 384 MiB; sus límites suman seis CPU y 1536 MiB. Esto no implica disponer de seis CPU físicas: el nodo de GKE cuenta con cuatro vCPU y las réplicas comparten esos recursos.

### 9.3. Comprobación local con Minikube

Desde PowerShell y con Docker Desktop en ejecución se construyen las dos imágenes y se inicia un clúster local de un nodo. Se asignaron cuatro CPU y 3072 MiB de memoria de acuerdo con los recursos disponibles en el equipo de pruebas.

```powershell
docker build -t trabajador-proyecto:local -f trabajador/Dockerfile .
docker build -t despachador-proyecto:local -f despachador/Dockerfile .
minikube start --driver=docker --cpus=4 --memory=3072
kubectl config use-context minikube
minikube image load trabajador-proyecto:local --overwrite=true
minikube image load despachador-proyecto:local --overwrite=true
kubectl apply -f deploy/nube/namespace.yaml
kubectl apply -f deploy/nube/configmap.yaml -f deploy/nube/pvc.yaml -f deploy/nube/service.yaml -f deploy/nube/deployment.yaml
kubectl rollout restart deployment/trabajador -n filtros
kubectl rollout status deployment/trabajador -n filtros --timeout=300s
kubectl delete job despachador -n filtros --ignore-not-found
kubectl apply -f deploy/nube/job.yaml
kubectl wait --for=condition=complete job/despachador -n filtros --timeout=900s
kubectl logs job/despachador -c despachador -n filtros
kubectl get deployments,pods,svc,pvc,jobs -n filtros
```

El Job prepara las imágenes dentro del PVC y ejecuta el lote sin utilizar las carpetas del anfitrión. La comprobación se realizó antes de repetir el despliegue en la nube. Minikube no sustituye las mediciones de GKE. Al finalizar se utiliza `minikube stop`.

## 10. Despliegue en Google Kubernetes Engine

### 10.1. Preparación del proyecto y red

`deploy/nube/scripts/preparar_gcp.sh` habilita las APIs de Google Cloud, crea las cuentas de servicio `filtros-ci` y `filtros-nodos`, configura Artifact Registry con etiquetas inmutables y prepara el proveedor de identidad federada para GitHub Actions. El clúster se crea en un paso separado para no iniciar el consumo de recursos antes de tener configurado el proyecto.

Desde Cloud Shell, en la raíz del fork, se declaran las variables:

```bash
export PROJECT_ID="infra-2026-2-proyecto-filtros"
export GITHUB_REPO="PROPIETARIO/infra-2026-2-proyecto-filtros"
export REGION="us-central1"
export ZONE="us-central1-a"
export CLUSTER="filtros-gke"
export REPOSITORY="filtros"
export BRANCH="main"
bash deploy/nube/scripts/preparar_gcp.sh
```

Se sustituye `PROPIETARIO` por el propietario real del fork. En el proyecto educativo no existía la red `default`, por lo que fue necesario crear una VPC personalizada y una subred en la región del clúster. Las siguientes órdenes corresponden a la preparación inicial; si los recursos ya existen no se crean de nuevo:

```bash
gcloud compute networks create filtros-vpc --subnet-mode=custom --project="$PROJECT_ID"
gcloud compute networks subnets create filtros-subnet --network=filtros-vpc --region="$REGION" --range=10.10.0.0/24 --project="$PROJECT_ID"
gcloud compute networks subnets update filtros-subnet --region="$REGION" --enable-private-ip-google-access --project="$PROJECT_ID"
```

La política `constraints/compute.vmExternalIpAccess` del proyecto impedía asignar IP externas a las máquinas virtuales. Se configuraron nodos privados y acceso privado a los servicios de Google para permitir, entre otras operaciones, la descarga de las imágenes de Artifact Registry. Para conectarse al plano de control desde Cloud Shell y desde GitHub Actions se habilitó el endpoint DNS. No se modificó la política de la organización ni se expuso el Service del trabajador a Internet.

### 10.2. Creación del clúster

`deploy/nube/scripts/cluster-flags.yaml` contiene la configuración utilizada:

```yaml
--num-nodes: 1
--machine-type: e2-standard-4
--disk-type: pd-balanced
--disk-size: 30
--release-channel: regular
--enable-ip-alias:
--scopes: https://www.googleapis.com/auth/cloud-platform
--network: filtros-vpc
--subnetwork: filtros-subnet
--enable-private-nodes:
--enable-dns-access:
```

Se eligió GKE Standard zonal, con un nodo `e2-standard-4` de cuatro vCPU y 16 GB de memoria, y disco de arranque de 30 GB, para limitar el gasto del crédito durante las pruebas. Los recursos de Kubernetes se despliegan sobre el mismo nodo; tres réplicas no equivalen a tres máquinas virtuales.

```bash
bash deploy/nube/scripts/crear_cluster.sh
```

El script solicita confirmación mediante la palabra `CREAR`, utiliza la cuenta `filtros-nodos` y obtiene las credenciales del clúster con `--dns-endpoint`. Al final consulta `kubectl get nodes -o wide`. La creación del clúster se comprobó nuevamente después de incorporar las correcciones al repositorio.

## 11. Automatización con GitHub Actions

### 11.1. Autenticación y permisos

Se eligió Workload Identity Federation (WIF) en lugar de una llave JSON de cuenta de servicio. GitHub emite un token OIDC y Google Cloud lo intercambia por credenciales temporales. Así no se almacena una llave privada de larga duración en el repositorio. El proveedor restringe la autenticación al identificador numérico del fork y a la rama principal configurada.

La cuenta `filtros-ci` tiene los permisos necesarios para publicar las imágenes y administrar recursos de Kubernetes (`roles/artifactregistry.writer` y `roles/container.developer`). La cuenta `filtros-nodos` dispone de los permisos necesarios para los nodos de GKE y de lectura de Artifact Registry; no es la cuenta utilizada por GitHub Actions. La configuración queda en `preparar_gcp.sh`.

| Variable de GitHub | Valor |
|---|---|
| `GCP_PROJECT` | ID del proyecto de Google Cloud |
| `GCP_REGION` | `us-central1` |
| `GKE_ZONE` | `us-central1-a` |
| `GKE_CLUSTER` | `filtros-gke` |
| `AR_REPOSITORY` | `filtros` |
| `GKE_ENABLED` | `true` durante las pruebas; `false` al finalizar |

Los secretos `WIF_PROVIDER` y `GCP_SA` contienen la referencia completa del proveedor (con el número del proyecto) y el correo de la cuenta `filtros-ci`, respectivamente. Los valores se obtienen de `preparar_gcp.sh`. El workflow solicita `id-token: write` para la autenticación federada y utiliza `use_dns_based_endpoint: true` en `google-github-actions/get-gke-credentials@v3`.

### 11.2. Flujo de compilación y despliegue

El archivo `.github/workflows/desplegar.yml` contiene dos Jobs. `pruebas` se ejecuta en pushes y pull requests hacia `main` o `master`, y también cuando se solicita una ejecución manual. Compila el motor con `-Wall -Wextra -Werror`, ejecuta las pruebas de corrección, valida los módulos de Python y ejecuta las pruebas de `deploy/nube/scripts/`.

El Job `desplegar` depende de que `pruebas` finalice correctamente, de que `GKE_ENABLED` tenga el valor `true` y de que se ejecute desde una rama principal, no desde una pull request. Se realiza la siguiente secuencia:

```mermaid
flowchart TD
    A["Push a rama principal o ejecución manual"] --> B["Compilar motor y ejecutar pruebas"]
    B --> C["Validar Python y pruebas de manifiestos"]
    C --> D{"GKE habilitado y rama autorizada"}
    D -->|No| E["Termina sin desplegar"]
    D -->|Sí| F["Construir y verificar las dos imágenes"]
    F --> G["Autenticación WIF"]
    G --> H["Publicar imágenes con SHA en Artifact Registry"]
    H --> I["Conectar a GKE mediante DNS"]
    I --> J["Aplicar YAML y esperar rollout: 1 réplica"]
    J --> K["Ejecutar Job y guardar medición"]
    K --> L["Aplicar YAML y esperar rollout: 3 réplicas"]
    L --> M["Ejecutar Job y guardar medición"]
    M --> N["Publicar artifact con CSV, logs y manifiestos"]
```

Las referencias de las imágenes tienen el formato `REGION-docker.pkg.dev/PROYECTO/filtros/trabajador:SHA` y su equivalente para el despachador. El SHA completo corresponde al commit que ejecutó el workflow. Si la etiqueta ya existe, se reutiliza; no se despliega con `latest`.

`render.py` sustituye las referencias `:local` de los manifiestos por las imágenes de Artifact Registry, ajusta el número de réplicas y asigna nombres únicos al Job y al CSV de cada experimento. `desplegar.sh` aplica los manifiestos y espera `kubectl rollout status`, comprueba el número de réplicas listas y ejecuta el Job. Las dos mediciones se realizan de forma secuencial y el Deployment queda finalmente con tres réplicas.

`test_render.py` comprueba las referencias de las imágenes (tres en el Job tras añadir el init container de permisos), el número de réplicas y la configuración generada. `extraer_medicion.py` rechaza filas que no correspondan a GKE, 64 imágenes, concurrencia 8 y el número de réplicas esperado, o que contengan un tiempo no válido.

### 11.3. Evidencia de ejecución

Se comprobó el despliegue desde GitHub Actions: el estado final observado fue de tres trabajadores en ejecución y dos Jobs completados, correspondientes a los experimentos de una y tres réplicas. La comprobación desde Cloud Shell se realiza con:

```bash
kubectl get deployments,pods,svc,pvc,jobs -n filtros
kubectl rollout status deployment/trabajador -n filtros
gcloud artifacts docker images list "$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY" --include-tags
```

El artifact `gke-<run_id>-<run_attempt>` conserva `servicio-gke.csv`, los registros `rollout-r1.txt` y `rollout-r3.txt`, las salidas de los Jobs, los YAML generados, `nodos.txt` e `imagen.txt`. La evidencia del rollout debe mostrar la disponibilidad de las réplicas de cada configuración; `imagen.txt` permite relacionarla con el commit desplegado.

**Registro de ejecución:** se incorpora al repositorio la salida de `kubectl get deployments,pods,svc,pvc,jobs -n filtros` que muestra las tres réplicas, el Service y los Jobs completados, junto con los registros de rollout de Actions y el identificador de las imágenes desplegadas. Estos registros corresponden a la misma corrida del workflow.

![kubernetes](image/03-despliegue/kubernetes.png)

## 12. Análisis estático con SonarQube

### 12.1. Configuración y ejecución

El archivo `deploy/local/sonarqube.yml` define tres servicios: PostgreSQL 16 (`db-sonar`), el servidor oficial de SonarQube (`sonarqube:community`) y el escáner oficial (`sonarsource/sonar-scanner-cli:latest`, perfil `scan`). PostgreSQL conserva los datos en un volumen con nombre; el servidor se publica en `127.0.0.1:9000`. El escáner monta el repositorio en modo de solo lectura.

`sonar-project.properties` identifica el proyecto `infra-proyecto-filtros` y establece como fuentes `trabajador`, `despachador` y `deploy/nube/scripts`. El alcance de este análisis no comprende el motor C++: su corrección se comprueba con las pruebas del motor y el perfilado descrito en `02-motor.md`.

```powershell
$env:SONAR_DB_PASSWORD = Read-Host "Contraseña de PostgreSQL"
docker compose -f deploy/local/sonarqube.yml up -d db-sonar sonarqube
docker compose -f deploy/local/sonarqube.yml logs -f sonarqube
```

Cuando el servidor informa `SonarQube is operational`, se accede a `http://localhost:9000` y se genera un token de análisis. Desde otra terminal, o después de salir de los logs con Ctrl+C, conservando la variable de contraseña:

```powershell
$env:SONAR_TOKEN = Read-Host "Token de SonarQube"
docker compose -f deploy/local/sonarqube.yml --profile scan run --rm scanner
```

El token y la contraseña se proporcionan mediante variables de entorno. Si se conserva la base de datos de una ejecución anterior, es necesario utilizar la contraseña real del usuario PostgreSQL; cambiar la variable no cambia por sí solo la contraseña almacenada en el volumen. Al terminar se ejecuta `docker compose -f deploy/local/sonarqube.yml down` sin `-v`, para conservar el historial de análisis.

### 12.2. Hallazgo 1: ejecución del trabajador como root

El análisis inicial señaló que la imagen base de Python ejecutaba el proceso con el usuario root por defecto. No se requiere ese nivel de permisos para atender peticiones HTTP en el puerto 8000 ni para escribir los archivos temporales del motor.

Antes (`trabajador/Dockerfile`, fragmento):

```dockerfile
EXPOSE 8000
CMD ["python", "app.py"]
```

Después:

```dockerfile
EXPOSE 8000
RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g 10001 -m appuser
USER appuser
CMD ["python", "app.py"]
```

### 12.3. Hallazgo 2: ejecución del despachador como root

El mismo hallazgo se presentó en el Dockerfile del despachador. El proceso solo necesita leer las imágenes de entrada, escribir las de salida y registrar el CSV.

Antes (`despachador/Dockerfile`, fragmento):

```dockerfile
CMD ["python", "app.py"]
```

Después:

```dockerfile
RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g 10001 -m appuser
USER appuser
CMD ["python", "app.py"]
```

Se verifican los usuarios de las imágenes construidas con:

```powershell
docker run --rm --entrypoint id trabajador-proyecto:local
docker run --rm --entrypoint id despachador-proyecto:local
```

El UID esperado es 10001 en ambos casos. La modificación aplica el principio de mínimo privilegio. Se mantuvo la escucha en `0.0.0.0:8000` porque el trabajador necesita recibir peticiones de otros contenedores; el Service es interno. Esta decisión no implica que la comunicación interna quede autenticada. La advertencia de CSRF se revisa en el contexto de una API binaria entre servicios sin autenticación por cookies; no se presenta como un hallazgo corregido mediante código.

### 12.4. Permisos del almacenamiento tras la corrección

El cambio de usuario provocó errores de escritura en las carpetas montadas de Compose y posteriormente en el PVC. En local se ajustaron los propietarios y permisos mediante un contenedor temporal:

```powershell
docker compose -f deploy/local/docker-compose.yml run --rm --no-deps --user 0:0 --entrypoint sh despachador -c "chown -R 10001:10001 /datos /mediciones && chmod -R u+rwX /datos /mediciones"
```

En Kubernetes se añadió el `securityContext` del Pod con `runAsUser: 10001`, `runAsGroup: 10001`, `runAsNonRoot: true` y `fsGroup: 10001`. Como el generador todavía no podía escribir en el volumen de Minikube, se añadió el init container `preparar-permisos`. Este ejecuta `mkdir`, `chown` y `chmod` sobre `/datos` como root y termina antes de que se ejecute `preparar-lote`. El contenedor principal y el generador conservan el usuario no root. Se trata de una excepción administrativa limitada a la inicialización del volumen, no de una ejecución permanente de la aplicación como root.

### 12.5. Resultado del análisis

La evidencia del análisis de SonarQube se incorpora junto con los dos cambios de código descritos en las secciones 12.2 y 12.3. Se registra el resultado del análisis inicial y el posterior a las correcciones, sin atribuir al tablero resultados que no se hayan comprobado.

![1797102274077](image/03-despliegue/1797102274077.png)

Analisis inicial

![1797102310590](image/03-despliegue/1797102310590.png)

Analisis post correción

## 13. Medición del throughput en GKE

### 13.1. Metodología

Se utiliza el mismo lote determinista de 64 imágenes de 1024 x 1024, la misma cadena de filtros, concurrencia 8 y dos hilos OpenMP por ejecución del motor. El workflow realiza una corrida con una réplica y otra con tres. Se espera que el Deployment esté disponible antes de ejecutar el Job. La preparación del lote y el tiempo de despliegue no se incluyen en el tiempo medido por el despachador.

El CSV obtenido de cada Job se valida y se consolida en `servicio-gke.csv`, que se descarga desde el artifact de Actions. El throughput se calcula mediante:

$$
Q(r) = \frac{64}{T(r)}
$$

Donde $r$ es la cantidad de réplicas y $T(r)$ el tiempo del lote en segundos. El factor de mejora en GKE es $Q(3)/Q(1)=T(1)/T(3)$.

### 13.2. Comparación de los cuatro escenarios

| Entorno | Trabajadores | Concurrencia | Imágenes | Tiempo del lote (s) | Throughput (imágenes/s) |
|---|---:|---:|---:|---:|---:|
| Compose | 1 | 8 | 64 | 1.78555 | 35.84 |
| Compose | 4 | 8 | 64 | 1.46045 | 43.82 |
| GKE | 1 | 8 | 64 | 4.8855 | 13.10 |
| GKE | 3 | 8 | 64 | 2.6739 | 23.94 |

Las cifras locales corresponden a la mediana de las cuatro corridas posteriores al calentamiento de la serie original. Las de GKE corresponden a los tiempos reportados para una corrida de cada configuración, por lo que no representan medianas ni permiten evaluar la variabilidad entre corridas. También debe considerarse que las máquinas de ambos entornos son diferentes.

En GKE se obtuvo el siguiente factor de mejora:

$$
S = \frac{Q(3)}{Q(1)} = \frac{4.8855}{2.6739} = 1.8271
$$

Al pasar de una a tres réplicas el tiempo de procesamiento del lote se redujo un 45.27 %, mientras que el throughput aumentó un 82.71 %. La mejora no es proporcional al número de réplicas, ya que los trabajadores comparten los recursos del mismo nodo. Los cuatro escenarios muestran un aumento del throughput al incrementar el número de trabajadores dentro de cada entorno, aunque en las corridas reportadas el servicio local obtuvo cifras superiores a las de GKE. No se puede atribuir esta diferencia únicamente al uso de Kubernetes, puesto que las características de la infraestructura no son equivalentes.

Los tiempos de GKE se incorporan a `mediciones/servicio.csv` con los mismos campos de las corridas locales.

## 14. Gasto y eliminación del clúster

Después de conservar los registros y las mediciones de la ejecución, se cambia `GKE_ENABLED` a `false` y se comprueba que no queden ejecuciones de despliegue activas. El clúster se elimina desde Cloud Shell utilizando el script versionado:

```bash
bash deploy/nube/scripts/eliminar_cluster.sh
```

El script solicita la confirmación `ELIMINAR`, obtiene las credenciales mediante DNS, elimina el namespace `filtros` (incluido su PVC) y ejecuta la orden:

```bash
gcloud container clusters delete "$CLUSTER" --project="$PROJECT_ID" --zone="$ZONE" --quiet
```

Se comprueba el resultado consultando los clústeres y los discos restantes, y se registra la salida en `evidencias-gke/eliminacion.txt`. También se verifica la lista de instancias. Las imágenes de Artifact Registry pueden seguir generando cargos de almacenamiento aunque el clúster se haya eliminado.


![1797103420118](image/03-despliegue/1797103420118.png)

![1797103703712](image/03-despliegue/1797103703712.png)

![1797103725286](image/03-despliegue/1797103725286.png)

| Concepto | Valor |
|---|---|
| Gasto del proyecto según el tablero de facturación | $3.50 |
| Créditos aplicados | $6.54 |
| Fecha de consulta de facturación | 12/12/2026 |

La eliminación se verifica con `gcloud container clusters list --project="$PROJECT_ID"`, comprobando que `filtros-gke` ya no figura en la lista. El gasto se toma del tablero de facturación del proyecto, no de una estimación a partir de la tarifa del nodo.
