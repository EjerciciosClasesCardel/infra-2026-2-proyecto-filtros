# Despliegue

Este archivo describe cómo se construyen y se ejecutan los componentes del
servicio. Distingue lo que ya está en el repositorio y se probó de lo que
falta. Las secciones marcadas como **pendiente** no tienen todavía archivos en
el repositorio ni mediciones.

| Parte | Estado |
|---|---|
| Imágenes del trabajador y del despachador (`Dockerfile`) | Hecho y construido |
| Ejecución local con `docker run` y alias de red | Hecho y probado |
| Presupuesto de CPU por réplica (`OMP_NUM_THREADS`, `MAX_EN_VUELO`) | Hecho y probado |
| `deploy/local/docker-compose.yml` y medición con 1 y 4 trabajadores | **Pendiente** (sección 6 del enunciado) |
| Manifiestos de `deploy/nube/` y despliegue en GKE | **Pendiente** (sección 7 del enunciado) |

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

## 3. Ejecución local con `docker run`

Mientras no exista el archivo de Compose, el servicio se levanta a mano con
una red de Docker. El alias `trabajador` hace que el nombre de la URL por
defecto del despachador (`http://trabajador:8000`) se resuelva a las réplicas:

```console
$ mkdir -p datos mediciones
$ docker network create ipd
$ docker run -d --rm --name t1 --network ipd --network-alias trabajador ipd-trabajador
$ docker run --rm --network ipd --user "$(id -u):$(id -g)" \
    -v "$PWD/datos:/datos" -v "$PWD/mediciones:/mediciones" \
    -e ENTORNO=local -e TRABAJADORES=1 -e CONCURRENCIA=4 \
    ipd-despachador
```

Para tener más réplicas se lanzan más contenedores con el mismo
`--network-alias trabajador`. El almacenamiento (`datos/entrada`,
`datos/salida`) y `mediciones/` se montan **solo** en el despachador.

Se verificó que las dos imágenes se construyen y que, en el contenedor del
trabajador, `GET /healthz` y `GET /readyz` responden `200`. El contrato
completo se prueba contra un trabajador en ejecución con
`python3 trabajador/pruebas_contrato.py http://localhost:8000`.

## 4. Docker Compose — pendiente

Falta crear `deploy/local/docker-compose.yml` con:

- el servicio `trabajador`, escalable con `--scale trabajador=N`;
- el despachador, con el volumen de `datos/` y `mediciones/` montado solo en
  él.

Con ese archivo se medirá el lote de 64 imágenes de $1024\times1024$ con 1 y 4
trabajadores:

```console
$ docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=1
$ docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=4
```

`mediciones/servicio.csv` se dejó solo con la cabecera
(`entorno,trabajadores,concurrencia,imagenes,segundos`) para que esas corridas
la llenen desde cero. Las filas anteriores no se podían reproducir con los
archivos del repositorio.

## 5. Kubernetes (GKE) — pendiente

`deploy/nube/` está vacío. Falta lo siguiente:

- manifiestos YAML con un *Deployment* de 3 réplicas del trabajador, con
  sondas en `/healthz` y `/readyz`, `requests` y `limits`;
- un *Service* `ClusterIP` llamado `trabajador`;
- un *ConfigMap* con `OMP_NUM_THREADS`, `MAX_EN_VUELO` y `FILTROS`;
- el despachador como *Job*, con un *PVC*;
- imágenes en Artifact Registry con etiqueta inmutable;
- medición con 1 y 3 réplicas, el gasto del crédito y la evidencia del
  apagado del clúster.

Los `limits` de CPU de cada réplica deben coincidir con
$h \cdot m$ (2 hilos con los valores por defecto).
