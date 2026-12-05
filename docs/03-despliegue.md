# Despliegue

Este archivo describe cómo se construyen y se ejecutan los componentes del
servicio. Distingue lo que ya está en el repositorio y se probó de lo que
falta: lo que se midió lleva sus cifras, y lo que solo se escribió o se probó
sin medir lo dice.

| Parte | Estado |
|---|---|
| Imágenes del trabajador y del despachador (`Dockerfile`) | Hecho y construido |
| Presupuesto de CPU por réplica (`OMP_NUM_THREADS`, `MAX_EN_VUELO`) | Hecho y probado |
| `deploy/local/docker-compose.yml` y medición con 1 y 4 trabajadores | Hecho y medido (§4) |
| Manifiestos y scripts de `deploy/nube/` | Desplegados y medidos en GKE con 1 y 3 réplicas y con 1, 2 y 3 hilos por réplica (§5.5 y §5.6); clúster eliminado tras cada sesión. Gasto: USD 0.25 la primera sesión; la segunda, pendiente (§5.5) |

## 1. Imágenes

Las dos imágenes se construyen en dos etapas desde la **raíz** del
repositorio, porque las dos copian `motor/`:

```console
$ docker build -f trabajador/Dockerfile  -t ipd-trabajador  .
$ docker build -f despachador/Dockerfile -t ipd-despachador .
```

| Imagen | Etapa de compilación | Etapa final | Contenido |
|---|---|---|---|
| Trabajador | `debian:bookworm-slim` con `build-essential`; compila `motor` con `-Wall -Wextra -Werror -fopenmp` | `python:3.12-slim-bookworm` con `libgomp1` | `/usr/local/bin/motor`, `servidor.py`, `motor_cli.py` |
| Despachador | Igual; compila `generar` | Igual | `/usr/local/bin/generar`, `despachador.py` |

- El `-Werror` de la compilación hace que la imagen no se construya si
  aparece cualquier aviso.
- Las dos corren con un usuario sin privilegios: `trabajador` y
  `despachador`.
- La imagen final no lleva compilador.
- El trabajador no declara volúmenes. Su `HEALTHCHECK` consulta `GET /readyz`.
- El despachador termina cuando acaba el lote: sale con `0` si todo salió
  bien, `1` si falló alguna imagen y `2` si la configuración no es válida.
- `.dockerignore` deja fuera del contexto `.git`, `docs`, `mediciones`, los
  binarios locales del motor, `__pycache__`, `build` y `datos64`.

## 2. Presupuesto de CPU por réplica

El motor ya paraleliza con OpenMP. Si cada réplica usara todos los núcleos,
varias réplicas en la misma máquina se repartirían los mismos núcleos y la
medición de 1 contra 4 trabajadores mediría la sobresuscripción, no el
reparto. Por eso cada réplica tiene un presupuesto fijo de $h \cdot m$ hilos:

| Variable | Valor en la imagen | Significado |
|---|---|---|
| `OMP_NUM_THREADS` | `2` | $h$: hilos de OpenMP de cada proceso del motor. Llega al cliente en `X-Hilos`. |
| `MAX_EN_VUELO` | `1` | $m$: procesos del motor que una réplica ejecuta a la vez (semáforo en `servidor.py`). |
| `ESPERA_COLA_S` | `30` | Segundos que una petición espera un cupo libre. Si no se libera, responde `503` con `Retry-After: 1` y el despachador la reintenta. |

Con los valores por defecto, cada réplica ocupa 2 hilos. Cuatro réplicas en
la máquina de medición (6 núcleos físicos y 12 hilos, ver
[02-motor.md](./02-motor.md) §4) usan 8 hilos, sin sobresuscripción. Esta es
la condición $R \cdot h \cdot m \le P$ del modelo de
[01-arquitectura.md](./01-arquitectura.md) §5. Las tres variables se pueden
cambiar con `-e` en `docker run`, en Compose o en un `ConfigMap`.

El límite se prueba con `python3 trabajador/pruebas_concurrencia.py`, que usa
un motor simulado:

- con `MAX_EN_VUELO=1`, cuatro peticiones simultáneas nunca ejecutan dos
  motores a la vez;
- con `MAX_EN_VUELO=4`, sí se ejecutan en paralelo;
- si la espera supera `ESPERA_COLA_S`, la petición recibe `503` con
  `Retry-After`.

## 3. Ejecución manual con `docker run` (alternativa)

Compose (sección 4) es la forma de levantar el servicio. Esta versión manual
equivale a lo que Compose hace por dentro y sirve para depurar un componente
aislado. El alias `trabajador` hace que el nombre de la URL por defecto del
despachador (`http://trabajador:8000`) se resuelva a las réplicas:

```console
$ docker build -f trabajador/Dockerfile  -t ipd-trabajador  .
$ docker build -f despachador/Dockerfile -t ipd-despachador .
$ docker network create ipd
$ docker run -d --rm --name t1 --network ipd --network-alias trabajador ipd-trabajador
$ docker run --rm --network ipd --user "$(id -u):$(id -g)" \
    -v "$PWD/datos:/datos" -v "$PWD/mediciones:/mediciones" \
    -e ENTORNO=local -e TRABAJADORES=auto ipd-despachador
```

El contrato del trabajador se prueba contra una réplica en ejecución con
`python3 trabajador/pruebas_contrato.py http://localhost:8000`.

## 4. Docker Compose

### 4.1 Una sola orden

Desde la raíz del repositorio, sin ningún paso previo (la carpeta `datos/`
viene versionada vacía y el lote se genera solo):

```console
$ docker compose -f deploy/local/docker-compose.yml up --build \
    --scale trabajador=4 --abort-on-container-exit --exit-code-from despachador
```

- `--scale trabajador=N` crea $N$ réplicas. Cambiar $N$ no exige tocar nada
  más: la columna `trabajadores` del CSV se cuenta sola (ver 4.3).
- `--abort-on-container-exit --exit-code-from despachador` es necesario porque
  el despachador es un trabajo por lotes. Al terminar el lote, Compose baja los
  trabajadores y `up` regresa con el código de salida del despachador (`0` si
  las 64 imágenes salieron bien). Sin estas banderas, `up` no termina nunca
  porque los trabajadores siguen escuchando.
- Los archivos de `datos/` y `mediciones/` los escribe el despachador con el
  usuario `USUARIO_UID:USUARIO_GID` (por defecto `1000:1000`). Si tu usuario no
  es el 1000: `USUARIO_UID=$(id -u) USUARIO_GID=$(id -g) docker compose …`.
- Para limpiar: `docker compose -f deploy/local/docker-compose.yml down -v`.

### 4.2 Arquitectura del despliegue

```mermaid
flowchart LR
    subgraph ANF["Anfitrión (bind mounts)"]
        D[("datos/entrada<br/>datos/salida")]
        M[("mediciones/servicio.csv")]
    end
    subgraph RED["Red de Compose"]
        DESP["despachador<br/>(1 contenedor)"]
        DNS{{"DNS: trabajador"}}
        T1["trabajador 1"]
        T2["trabajador 2"]
        TN["trabajador N"]
    end
    D <--> DESP
    DESP --> M
    DESP -->|"POST /procesar"| DNS
    DNS --> T1
    DNS --> T2
    DNS --> TN
```

| Componente | Servicio de Compose | Almacenamiento | Estado |
|---|---|---|---|
| Trabajador | `trabajador` (escalable, sin `container_name` ni puertos publicados) | Ninguno | Sin estado |
| Despachador | `despachador` | `datos/` y `mediciones/` (**solo aquí**) | Progreso del lote |
| Almacenamiento | Carpetas del anfitrión montadas en el despachador | — | Persistente |

El despachador espera con `depends_on: condition: service_healthy`: el
`HEALTHCHECK` de la imagen del trabajador consulta `GET /readyz`, así que el
lote no empieza hasta que las $N$ réplicas confirman que el motor responde.

### 4.3 El archivo comentado

```yaml
# Servicio completo en local: trabajador(es) + despachador + almacenamiento.
#
# Una sola orden desde la raíz del repositorio (1 o N trabajadores):
#
#   docker compose -f deploy/local/docker-compose.yml up --build \
#       --scale trabajador=4 --abort-on-container-exit --exit-code-from despachador
#
# `--abort-on-container-exit` es necesario porque el despachador es un trabajo
# por lotes: al terminar el lote, Compose baja los trabajadores y `up` regresa
# con el código de salida del despachador (0 si todo salió bien).
#
# Variables opcionales (entorno o archivo .env en la raíz):
#   CONCURRENCIA   peticiones en vuelo del despachador        (8)
#   OMP_NUM_THREADS hilos OpenMP de cada proceso del motor    (2)
#   MAX_EN_VUELO   procesos del motor simultáneos por réplica (1)
#   FILTROS        cadena de filtros          (gris,gaussiano,sobel,otsu)
#   USUARIO_UID / USUARIO_GID  dueño de los archivos que escribe el despachador
#                  en datos/ y mediciones/ (1000/1000; use `id -u` / `id -g`)

name: filtros

services:
  trabajador:
    # Sin container_name ni puertos publicados: así `--scale trabajador=N` crea
    # N contenedores y el nombre `trabajador` resuelve (DNS de Compose) a las N
    # direcciones. No monta ningún volumen: el trabajador no tiene estado.
    build:
      context: ../..                 # la raíz: el Dockerfile copia motor/
      dockerfile: trabajador/Dockerfile
    image: ipd-trabajador:local
    environment:
      # Presupuesto de CPU por réplica: h x m hilos (ver docs/03-despliegue.md §2).
      OMP_NUM_THREADS: "${OMP_NUM_THREADS:-2}"
      MAX_EN_VUELO: "${MAX_EN_VUELO:-1}"
    # El HEALTHCHECK (GET /readyz) viene definido en el Dockerfile.
    restart: "no"

  despachador:
    build:
      context: ../..                 # la raíz: el Dockerfile compila `generar`
      dockerfile: despachador/Dockerfile
    image: ipd-despachador:local
    depends_on:
      trabajador:
        condition: service_healthy   # espera a que /readyz responda 200
    # Solo el despachador monta el almacenamiento y el CSV de mediciones.
    # Escribe como el usuario del anfitrión para que los archivos no queden de root.
    user: "${USUARIO_UID:-1000}:${USUARIO_GID:-1000}"
    volumes:
      - ../../datos:/datos                 # entrada/ y salida/ del lote
      - ../../mediciones:/mediciones       # servicio.csv
    environment:
      URL_TRABAJADOR: "http://trabajador:8000"
      CONCURRENCIA: "${CONCURRENCIA:-8}"
      FILTROS: "${FILTROS:-gris,gaussiano,sobel,otsu}"
      ENTORNO: "local"
      # `auto`: la columna `trabajadores` del CSV se cuenta por DNS, así que
      # basta con --scale y la fila no se puede etiquetar mal.
      TRABAJADORES: "auto"
      # Con entrada/ vacía genera 64 imágenes de 1024x1024 (semillas 0..63).
      PREPARAR_LOTE: "auto"
      LOTE_IMAGENES: "64"
      LOTE_ANCHO: "1024"
      LOTE_ALTO: "1024"
    restart: "no"
```

Decisiones que no se ven a simple vista:

- **`TRABAJADORES: "auto"`.** El despachador no conoce cuántos trabajadores hay
  (envía todo a `http://trabajador:8000`). Para etiquetar la fila del CSV, al
  terminar la espera de `/readyz` cuenta las direcciones IPv4 distintas que
  resuelve el nombre `trabajador`. En Compose hay una por réplica, de modo que
  el valor de `--scale` no se repite a mano y la fila no puede quedar mal
  etiquetada. El valor no interviene en el enrutamiento.
- **Una conexión nueva por petición.** El reparto lo hace el DNS de Compose
  (rotación de direcciones). Con `Connection: close` cada imagen elige réplica
  de nuevo; con conexiones persistentes cada hilo quedaría fijo a una réplica.
- **Lote automático.** Con `datos/entrada/` vacía, el despachador genera
  `img_0000.ppm … img_0063.ppm` (semillas $0\ldots63$, $1024\times1024$) con
  el binario C++ `generar`. La generación no entra en el tiempo medido y nunca
  sobrescribe imágenes existentes.
- **`datos/` se versiona vacía** (`.gitkeep`) para que Docker no la cree como
  `root` y el despachador pueda escribir en ella.

### 4.4 Medición de throughput

**Condiciones.**

- Lote de 64 imágenes PPM de $1024\times1024$ (3 MiB cada una), cadena
  `gris,gaussiano,sobel,otsu`, `CONCURRENCIA=8`.
- Cada trabajador usa `OMP_NUM_THREADS=2` y `MAX_EN_VUELO=1`, es decir, 2 hilos.
- Máquina: AMD Ryzen 5 5500U, 6 núcleos físicos y 12 hilos (2 por núcleo),
  L2 de 3 MiB y L3 de 8 MiB, 9 GiB de memoria, Ubuntu 26.04.1 LTS nativo
  (kernel 7.0.0-44), Docker 29.1.3 y Compose 5.6.0. **No es la máquina de las
  mediciones del motor** de [02-motor.md](./02-motor.md) §4 (un Ryzen 5 4600G
  sobre WSL2), así que las cifras de los dos archivos no se comparan entre sí.
- Se hicieron 5 corridas con 1 trabajador y 5 con 4, alternadas
  (1, 4, 1, 4, …). La primera medición con 1 trabajador de la sesión arrancó
  con el lote vacío, así que el lote se generó solo; esa corrida de
  comprobación (2.766 s) se descartó y la campaña se repitió desde una
  tabla vacía.
- Los datos crudos están en `mediciones/servicio.csv` y se reproducen con las
  órdenes de 4.1 cambiando `--scale trabajador=1` por `=4`.

```csv
entorno,trabajadores,concurrencia,imagenes,segundos
local,1,8,64,2.818
local,4,8,64,1.117
local,1,8,64,2.654
local,4,8,64,1.047
local,1,8,64,2.658
local,4,8,64,1.177
local,1,8,64,2.767
local,4,8,64,1.151
local,1,8,64,2.634
local,4,8,64,1.122
```

**Resultado** (mediana de las 5 corridas; throughput $X=\texttt{imagenes}/\texttt{segundos}$):

| Trabajadores | Corridas (s) | Mediana (s) | $X$ (imágenes/s) | Hilos totales |
|---:|---|---:|---:|---:|
| 1 | 2.634, 2.654, 2.658, 2.767, 2.818 | 2.658 | **24.08** | 2 |
| 4 | 1.047, 1.117, 1.122, 1.151, 1.177 | 1.122 | **57.04** | 8 |

$$S = \frac{X_4}{X_1} = \frac{2.658}{1.122} = 2.37 \qquad E = \frac{S}{4} = 0.59$$

### 4.5 A qué se atribuye la diferencia

Con 1 trabajador el servicio funciona al máximo de lo que permite su
presupuesto. Cada imagen tarda unos 43 ms dentro del motor, y con
`MAX_EN_VUELO=1` se procesa una por vez: $64 \times 43\,\text{ms} = 2.75$ s,
frente a 2.66–2.82 s medidos. El tiempo del lote es el del motor y no hay
nada más que descontar (el resto, de HTTP y E/S, es cerca del 2 %).

Con 4 trabajadores el motor deja de ser lo único que cuenta. En una corrida
adicional, con el mismo lote, el resumen del despachador (`X-Tiempo-Ms`, tiempo
medio del motor por imagen) dio estos valores:

| Trabajadores | Motor por imagen | Tiempo ideal $64\,t_m/N$ | Medido |
|---:|---:|---:|---:|
| 1 | 43.0 ms | 2.75 s | 2.79 s |
| 4 | 57.2 ms | 0.91 s | 1.14 s |

Dos efectos explican por qué se llega a $S=2.37$ y no a 4:

1. **Cada motor se vuelve un 33 % más lento** (43.0 ms → 57.2 ms) cuando corren
   4 a la vez. Con 4 trabajadores hay 8 hilos de OpenMP activos en una máquina
   de 6 núcleos físicos: como 8 > 6, al menos dos núcleos ejecutan dos hilos
   (SMT), y el despachador y Docker también necesitan CPU, y esos hilos se reparten el mismo L1/L2. Además, el
   gaussiano y el resto de la cadena son sensibles al ancho de banda de memoria
   (en la otra máquina, la cadena completa del motor llega solo a
   $S(8)=2.16$, ver [02-motor.md](./02-motor.md) §5). Este efecto solo, sin
   ningún otro costo, limitaría el speedup a
   $4 \times 43.0/57.2 \approx 3.0$.
2. **Cerca de 0.23 s (≈ 20 %) del lote no son motor**: la diferencia entre
   0.91 s y 1.14 s. A este ritmo (56 imágenes/s, unos 240 MB/s entre
   lectura, envío y escritura) el despachador, que es un único proceso de Python
   que lee, envía y escribe cada imagen, pasa a tener un peso visible. Con 1
   trabajador ese término era del 2 %. Esta fracción **no se midió por
   separado**: se obtiene por diferencia y es consistente con el despachador,
   con el arranque y la cola final del lote (las últimas peticiones no
   mantienen a los 4 trabajadores ocupados), pero no se aisló cuál pesa más.

En resumen, de los $4\times$ ideales se llega a $3.0\times$ por la
competencia de los motores por núcleos y memoria, y a los $2.37\times$
medidos al sumar el resto del lote (despachador, HTTP, arranque y cola final).
Las cifras de GKE están en §5.5.

## 5. Kubernetes (GKE)

**Estado:** los manifiestos se validaron primero en un clúster local de `kind`
y luego se desplegaron en GKE en **dos sesiones**. En la primera se midió el lote
con 1 y 3 réplicas (§5.5); en la segunda, con distintos hilos por réplica
(§5.6). El clúster se eliminó al terminar cada una y la verificación de que no
queda nada está en `mediciones/evidencias/eliminacion-cluster.txt` y
`eliminacion-cluster-2.txt`. El gasto, tomado del tablero de facturación de GCP,
se registra en §5.5; el de la segunda sesión está pendiente.

### 5.1 Qué hay en `deploy/nube/`

```mermaid
flowchart LR
    subgraph NS["namespace filtros (clúster zonal, 3 nodos e2-standard-4)"]
        CM[("ConfigMap<br/>filtros-config")]
        J["Job despachador<br/>1 CPU"]
        SVC{{"Service trabajador<br/>ClusterIP :8000"}}
        D["Deployment trabajador<br/>R réplicas, 2 CPU c/u"]
        PVC[("PVC lote 10 GiB<br/>entrada/ salida/ servicio.csv")]
    end
    AR[("Artifact Registry<br/>etiqueta = SHA, inmutable")]
    AR -.->|"imágenes"| J
    AR -.->|"imágenes"| D
    CM --> J
    CM --> D
    J -->|"POST /procesar"| SVC --> D
    J <--> PVC
```

| Archivo | Recurso | Qué declara |
|---|---|---|
| `00-namespace.yaml` | `Namespace filtros` | Borrarlo elimina el PVC y, con él, el disco de GCP. |
| `01-configmap.yaml` | `ConfigMap filtros-config` | `OMP_NUM_THREADS=2`, `MAX_EN_VUELO=1`, `FILTROS`, `CONCURRENCIA=8`, `ENTORNO=gke`, `URL_TRABAJADOR`, `ESPERA_LISTO_S=120`, tamaño del lote. |
| `02-trabajador-deployment.yaml` | `Deployment trabajador` | 3 réplicas, sondas `/healthz` (liveness) y `/readyz` (readiness), `requests` y `limits`, un pod por nodo obligatorio (`topologySpreadConstraints` con `DoNotSchedule`), usuario 10001, sistema de archivos de solo lectura, sin capacidades. **No monta volúmenes.** |
| `03-trabajador-service.yaml` | `Service trabajador` | `ClusterIP` :8000. Sin balanceador externo. |
| `04-lote-pvc.yaml` | `PersistentVolumeClaim lote` | 10 GiB `ReadWriteOnce`, clase por defecto (`standard-rwo` en GKE). Solo lo monta el Job. |
| `05-despachador-job.yaml` | `Job despachador` | Procesa el lote y termina. `backoffLimit: 0` y `activeDeadlineSeconds: 900`. |
| `publicar.sh` · `aplicar.sh` · `medir.sh` · `cluster.sh` | Scripts | Publicar imágenes, aplicar manifiestos, medir con $R$ réplicas de $h$ hilos (`HILOS`) y crear o eliminar el clúster. |

Las imágenes llevan como etiqueta el SHA del commit. `publicar.sh` crea el
repositorio de Artifact Registry con `--immutable-tags`, exige el árbol limpio
y `aplicar.sh` y `medir.sh` rechazan `latest`. `REGISTRO` y `ETIQUETA` se
sustituyen con `envsubst` solo en el campo `image`.

### 5.2 Dimensionamiento

Cada réplica ejecuta un motor de $h=2$ hilos a la vez ($m=1$), y en GCP un
vCPU es un hilo de hardware (dos vCPU son un núcleo físico con SMT).

| Recurso | `requests` | `limits` | Por qué |
|---|---|---|---|
| Trabajador, CPU | 2 | 2.5 | Los 2 hilos del motor; el 25 % extra es para la capa Python (HTTP, copia del cuerpo, sondas), que no debe quedar estrangulada mientras el motor usa sus 2 hilos. |
| Trabajador, memoria | 256 MiB | 256 MiB | Pico medido: **84 MiB** con el lote completo y 8 clientes simultáneos. |
| Despachador, CPU | 1 | 1 | Es un solo proceso de Python. |
| Despachador, memoria | 256 MiB | 1 GiB | Ver el recuadro de abajo. |

> **Un error que la prueba local evitó.** El despachador se puso primero con
> 256 MiB de límite y el Job murió con `OOMKilled`. Su memoria anónima es de unos
> 37 MiB, pero el límite del cgroup **también cuenta la caché de página** de los
> archivos que lee y escribe, y el lote son unos 270 MiB (201 MiB de entrada y
> 67 MiB de salida). Con 1 GiB hay un margen de unas 3 veces. En GKE ese fallo
> habría invalidado una corrida con el clúster ya encendido.

Los nodos son `e2-standard-4` (4 vCPU, unos 3.5 asignables tras los pods del
sistema). Una réplica (2 CPU) más el despachador (1 CPU) caben en un nodo; dos
réplicas no. Así cada réplica tiene su nodo y el reparto entre 3 réplicas no
mide una sobresuscripción. Por eso el `Deployment` usa `maxSurge: 0`: no hay
hueco para una réplica extra durante una actualización.

### 5.3 Qué se probó sin gastar crédito

En un clúster `kind` de un nodo, con imágenes construidas por los mismos
Dockerfiles:

- los 6 manifiestos se aplican y las 3 réplicas quedan listas con el usuario
  10001, el sistema de archivos de solo lectura y sin capacidades;
- el Job genera el lote de 64 imágenes en el PVC, lo procesa y termina;
- `medir.sh` escala de 3 a 1 réplica, espera a que estén listas, lanza el Job
  y anexa la fila con el número correcto de réplicas;
- `aplicar.sh` rechaza la etiqueta `latest`;
- el trabajador no monta ningún volumen.

Esa prueba **no mide rendimiento**: era un solo nodo compartido y sus cifras no
se usan. Los scripts que llaman a `gcloud` no se podían probar ahí; se probaron
por primera vez en el despliegue real, donde `cluster.sh` falló dos veces por
restricciones del proyecto y hubo que corregirlo (§5.4).

**Detrás de un `Service` el DNS devuelve una sola IP virtual**, así que
`TRABAJADORES=auto` declararía siempre 1 trabajador. En la nube el valor es
explícito: `medir.sh` lo toma del número de réplicas listas del `Deployment`.

### 5.4 Procedimiento de medición

Requisitos: `gcloud` y `kubectl` instalados, un proyecto con facturación activa,
y un presupuesto con alertas creado antes de encender nada.

```console
$ gcloud auth login && gcloud config set project filter-cloud
$ gcloud services enable container.googleapis.com artifactregistry.googleapis.com
$ gcloud artifacts repositories create filtros --repository-format=docker \
    --location=us-central1 --immutable-tags
$ gcloud auth configure-docker us-central1-docker.pkg.dev
$ bash deploy/nube/publicar.sh            # imprime REGISTRO y ETIQUETA (SHA del commit)
$ export REDES_AUTORIZADAS="<su IP pública>/32"
$ bash deploy/nube/cluster.sh crear       # el gasto empieza aquí
$ bash deploy/nube/aplicar.sh
$ bash deploy/nube/medir.sh 1 5           # 1 réplica, 5 corridas
$ bash deploy/nube/medir.sh 3 5           # 3 réplicas, 5 corridas
$ bash deploy/nube/cluster.sh eliminar    # el gasto termina aquí
```

`cluster.sh eliminar` borra primero el namespace (y con él el disco del PVC),
luego el clúster, el NAT y el router, y lista clústeres, VMs, discos, reglas de
balanceo, IPs y routers, que deben quedar vacíos. Esa salida es la evidencia del
apagado.

**Cuatro problemas del proyecto que el procedimiento ya incluye.** Aparecieron en
el despliegue real y cada uno se resolvió con una orden, no con la consola:

| Síntoma | Causa | Corrección |
|---|---|---|
| `Project has no network named "default"` | El proyecto no tenía red por defecto. | `gcloud compute networks create default --subnet-mode=auto` (una sola vez). |
| `Constraint constraints/compute.vmExternalIpAccess violated` y 0 de 3 nodos creados | La política de la organización prohíbe VMs con IP pública. | Nodos privados (`--enable-private-nodes`), Private Google Access en la subred y un Cloud NAT. `cluster.sh` los crea y los elimina. |
| `kubectl`: `i/o timeout` contra el plano de control | Con nodos privados la lista de redes autorizadas se crea vacía. | `--master-authorized-networks` con la IP desde la que se corre `kubectl` (variable `REDES_AUTORIZADAS`). |
| Pods en `ErrImagePull` con `403 Forbidden` al pedir el token | La cuenta de servicio de los nodos no podía leer el repositorio. | Rol `roles/artifactregistry.reader` sobre el repositorio `filtros`, que `cluster.sh crear` ahora concede. |

En la primera sesión las dos últimas correcciones se aplicaron a mano. En la
segunda se quitó el permiso antes de empezar y se ejecutó `cluster.sh crear` con
la versión final del script: creó el router, el NAT y el clúster con la IP
autorizada, concedió el permiso, dejó 3 nodos `Ready` y los pods bajaron las
imágenes sin errores (`mediciones/evidencias/cluster-crear-2.txt`).

### 5.5 Resultados en GKE

**Condiciones.** Clúster zonal `filtros` en `us-central1-a`, 3 nodos privados
`e2-standard-4` (4 vCPU, sin Spot), Kubernetes 1.36.4-gke.2377000. Imágenes
etiquetadas con el commit `4cc93348418a` (digest del trabajador
`sha256:4f38091d…`, del despachador `sha256:1292ef92…`). Mismo lote que en local:
64 imágenes de $1024\times1024$, cadena `gris,gaussiano,sobel,otsu`,
`CONCURRENCIA=8`, 2 hilos por réplica. Cada configuración se midió 5 veces y se
reporta la mediana. Las filas están en `mediciones/servicio.csv`
(`entorno=gke`) y los registros del despachador en
`mediciones/evidencias/gke-despachador-*.log`.

Con 3 réplicas los pods quedaron en tres nodos distintos
(`mediciones/evidencias/pods-gke.txt`), de modo que el reparto no compite por
núcleos entre réplicas.

| Entorno | Réplicas | Corridas (s) | Mediana | Imágenes/s | Speedup | Eficiencia | Motor por imagen |
|---|---:|---|---:|---:|---:|---:|---:|
| GKE | 1 | 3.087 – 3.255 | 3.157 s | 20.27 | 1.00 | 1.00 | 48.6 ms |
| GKE | 3 | 1.252 – 1.372 | 1.311 s | 48.82 | 2.41 | 0.80 | 47.5 ms |
| Local (Ryzen 5 5500U) | 1 | 2.634 – 2.818 | 2.658 s | 24.08 | 1.00 | 1.00 | 43.0 ms |
| Local (Ryzen 5 5500U) | 4 | 1.047 – 1.177 | 1.122 s | 57.04 | 2.37 | 0.59 | 57.2 ms |

Con $t_R$ la mediana del lote con $R$ réplicas,
$S(R)=t_1/t_R$ y $E(R)=S(R)/R$:

$$S_{\text{GKE}}(3)=\frac{3.157}{1.311}=2.41,\qquad E_{\text{GKE}}(3)=\frac{2.41}{3}=0.80$$

```mermaid
xychart-beta
    title "Throughput del lote (imágenes/s, mediana de 5 corridas)"
    x-axis ["local 1", "local 4", "GKE 1", "GKE 3"]
    y-axis "imágenes/s" 0 --> 60
    bar [24.08, 57.04, 20.27, 48.82]
```

Lo que dicen las cifras, y lo que no:

1. **Con una réplica, GKE es 18.8 % más lento que la máquina local** (3.157 s
   contra 2.658 s). Cada imagen tarda 48.6 ms en el motor contra 43.0 ms. Es
   consistente con que en GCP un vCPU es un hilo de hardware y los 2 hilos del
   motor comparten un núcleo físico, pero **no se aisló** esa causa: no se midió
   la misma carga con otro tipo de máquina.
2. **El tiempo del motor por imagen casi no cambia al pasar de 1 a 3 réplicas**
   (48.6 a 47.5 ms), porque cada réplica tiene su propio nodo. En local, con 4
   trabajadores en una sola máquina, subió de 43.0 a 57.2 ms.
3. **Con 1 réplica el lote coincide con $64\times$ el tiempo del motor**
   ($64\times 0.0486=3.11$ s, una diferencia de 1.5 %). Con 3 réplicas, el
   motor explicaría $64\times 0.0475/3=1.01$ s y el lote tardó 1.31 s: **unos
   0.30 s (23 %) no son motor**. Es una diferencia, no una medición: en local fue
   de 0.23 s (20 %). Son compatibles con el despachador, el reparto aleatorio
   de `kube-proxy` por conexión (una réplica puede tener cola mientras otra
   está libre) y la cola final del lote, pero no se aisló cuál pesa más.
4. **La eficiencia de 3 réplicas en GKE (0.80) es mayor que la de 4 trabajadores
   en local (0.59)**, pero los dos números no son comparables sin reservas: las
   máquinas son distintas y el número de réplicas también.

**Observación: hilos o réplicas.** Esta sesión solo varió réplicas. La
comparación con los hilos por réplica se hizo en una segunda sesión y está en
§5.6.

**Gasto del crédito.** Después de la primera sesión, según el tablero de facturación de GCP, el proyecto
`filter-cloud` (número 284132076646) acumuló un costo por uso de **USD 0.25**,
consultado el 5 de diciembre de 2026, el mismo día de la medición:

| Servicio | USD |
|---|---:|
| Compute Engine | 0.16 |
| Kubernetes Engine | 0.05 |
| Networking | 0.03 |
| **Total del tablero** | **0.25** |

Los tres renglones suman 0.24 y el total es 0.25, por redondeo de cada servicio a
centavos. El tablero de GCP actualiza sus datos con horas de retraso, así que
esta cifra es la que mostraba al consultarlo y podría ajustarse después; se
registra tal cual, sin estimar otro valor. El clúster existió unos 35 minutos
(creado hacia las 02:41 y borrado desde las 03:13 hora local, aproximado a
partir de las marcas de las salidas), con 3 nodos `e2-standard-4`, un Cloud NAT
y 3 discos de 30 GB. Un intento anterior, que falló sin crear ninguna VM, dejó
un clúster en estado `ERROR` unos 11 minutos antes de borrarse. Frente al
presupuesto de USD 50 por estudiante (el equipo dispone de entre 150 y 200), el
gasto fue de apenas **0.5 %** de un solo cupo ($0.25/50$). La cifra es del
tablero y no distingue si se aplicó algún crédito.

La segunda sesión (§5.6) sumó otro uso del clúster que **todavía no aparece** en
el tablero: su gasto se agrega aquí cuando se actualice, sin estimarlo.

**Apagado.** La orden fue `bash deploy/nube/cluster.sh eliminar`, que ejecutó
(registro completo en `mediciones/evidencias/eliminacion-cluster.txt`, inicio
2026-12-05T08:13:18Z):

```console
kubectl delete namespace filtros --ignore-not-found --wait=true --timeout=300s
gcloud container clusters delete filtros --project filter-cloud --zone us-central1-a --quiet
gcloud compute routers nats delete filtros-nat --router filtros-router --region us-central1 --project filter-cloud --quiet
gcloud compute routers delete filtros-router --region us-central1 --project filter-cloud --quiet
```

Y la verificación posterior mostró vacíos los clústeres GKE, las VMs
(`Listed 0 items`), los discos persistentes, las reglas de balanceo, las IPs
reservadas y los routers.

### 5.6 Hilos frente a réplicas

Segunda sesión, con un clúster nuevo creado con `cluster.sh crear` y las mismas
imágenes (`4cc93348418a`). `medir.sh` ahora acepta `HILOS`: fija a la vez
`OMP_NUM_THREADS`, la CPU del trabajador (pide $h$ y limita a $1.25\,h$) y la
etiqueta `entorno` de la fila (`gke` con 2 hilos, `gke-hN` con otro valor), y
comprueba que cada réplica esté en un nodo distinto. Las filas están en
`mediciones/servicio-hilos.csv` y los registros, con el sufijo `-Nh-`, en
`mediciones/evidencias/`. Misma carga que antes (64 imágenes de
$1024\times1024$, `CONCURRENCIA=8`) y mediana de 5 corridas.

Los nodos son de 4 vCPU (unos 3.9 asignables), así que no caben 3 réplicas de 3
hilos junto al despachador; esa combinación no se mide y `medir.sh` la rechaza.
Tampoco se midió con 4 hilos, que no cabe junto al despachador.

| Réplicas × hilos | Hilos totales | Corridas (s) | Mediana | Imágenes/s | Motor por imagen |
|---|---:|---|---:|---:|---:|
| 1 × 1 | 1 | 3.690 – 4.455 | 3.736 s | 17.13 | 57.7 ms |
| 1 × 2 (control) | 2 | 2.805 – 2.990 | 2.897 s | 22.09 | 44.6 ms |
| 1 × 3 | 3 | 3.680 – 3.770 | 3.723 s | 17.19 | 57.5 ms |
| 3 × 1 | 3 | 1.634 – 2.107 | 1.768 s | 36.20 | 62.9 ms |
| 3 × 2 | 6 | 1.222 – 1.418 | 1.385 s | 46.21 | 47.8 ms |

Con $t_{R,h}$ la mediana del lote, el speedup al pasar de 1 a 3 réplicas es
$S=t_{1,h}/t_{3,h}$ y su eficiencia $E=S/3$:

$$h=1:\ \frac{3.736}{1.768}=2.11,\ E=0.70\qquad
h=2:\ \frac{2.897}{1.385}=2.09,\ E=0.70$$

```mermaid
xychart-beta
    title "Mediana del lote por configuración (s, menor es mejor)"
    x-axis ["1x1", "1x2", "1x3", "3x1", "3x2"]
    y-axis "segundos" 0 --> 4
    bar [3.736, 2.897, 3.723, 1.768, 1.385]
```

Lo que dicen las cifras:

1. **A igual cantidad de hilos, las réplicas ganan.** Con 3 hilos en total, 3
   réplicas de 1 hilo tardan 1.768 s y una réplica de 3 hilos, 3.723 s:
   **2.1 veces más rápido con réplicas**.
2. **Dentro de una réplica, el segundo hilo ayuda y el tercero no.** Pasar de 1 a
   2 hilos mejora el lote $3.736/2.897=1.29\times$ (eficiencia 0.64) y baja el
   motor de 57.7 a 44.6 ms por imagen. Con 3 hilos el lote vuelve a 3.723 s y el
   motor a 57.5 ms, igual que con 1. Los registros confirman `hilos del motor: 3`,
   así que no es un error de configuración. **No se averiguó por qué** el tercer
   hilo no aporta; una hipótesis es que los 4 vCPU son 2 núcleos físicos con SMT,
   pero no se probó.
3. **La eficiencia de las réplicas es la misma con 1 y con 2 hilos** (0.70). Un
   0.30 de pérdida por réplica es compatible con el despachador, el reparto
   aleatorio de `kube-proxy` por conexión y la cola final del lote, sin que se
   haya medido cuál pesa más.
4. **El tiempo del motor por imagen sube con 1 hilo y 3 réplicas** (57.7 a
   62.9 ms) y no con 2 hilos (44.6 a 47.8 ms). No se investigó la causa.

**Variación entre sesiones.** El control de 1 réplica con 2 hilos dio 3.157 s en
la primera sesión y 2.897 s en la segunda (8 % menos), y 3 réplicas con 2 hilos
dieron 1.311 s y 1.385 s (5 % más). Las comparaciones de esta sección son de una
sola sesión y por eso son las que se pueden comparar entre sí; las cifras de
§5.5 y §5.6 no se mezclan. Dentro de una configuración también hay dispersión:
$3\times2$ va de 1.222 a 1.418 s (≈ 15 %).

**Observación.** En estas mediciones conviene **agregar réplicas** mientras haya
nodos libres: a igual cantidad de hilos fueron 2.1 veces más rápidas. Dentro de
una réplica, **2 hilos fueron el punto útil** (el segundo hilo bajó la latencia
por imagen de 57.7 a 44.6 ms) y un tercero no aportó nada, así que conviene
reservar más hilos solo si lo que importa es la latencia de una imagen, y no
pasar de 2 en estos nodos. Con 5 corridas, nodos de 4 vCPU y sin probar 4 hilos
o más, es un resultado de esta máquina y no una regla general.
