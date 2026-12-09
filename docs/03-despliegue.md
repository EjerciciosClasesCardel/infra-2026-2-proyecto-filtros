# Despliegue

## 1. Servicio local con Docker y Compose

### Imágenes

**Trabajador (`trabajador/Dockerfile`), multi-stage:**
1. Etapa `compilar`: parte de `python:3.12-slim`, instala `g++` y `make` y compila el motor con `-fopenmp`.
2. Etapa final: parte de `python:3.12-slim` limpia, instala solo `libgomp1` (la biblioteca de OpenMP en tiempo de ejecución), Flask y gunicorn, y copia el binario `motor` desde la etapa anterior.

Así el compilador no queda en la imagen final, que pesa menos y tiene menos superficie de ataque. Las dos etapas usan la misma base para que el binario sea compatible con la `glibc` donde se ejecuta.

**Despachador (`despachador/Dockerfile`):** usa el mismo patrón, pero solo copia el binario `generar`, que se usa para crear el lote. El despachador no necesita dependencias de `pip`.

**`.dockerignore`** excluye `.venv`, `.git` y los binarios compilados en la máquina local. Si se copiaran, `make` los daría por actualizados y la imagen terminaría con un binario compilado para otra `glibc`.

### Compose (`deploy/local/docker-compose.yml`)

| Servicio | Detalle |
|---|---|
| `trabajador` | Sin `ports` ni `container_name`, para poder escalarlo con `--scale`. `OMP_NUM_THREADS=2`. `healthcheck` contra `/readyz`. |
| `despachador` | `depends_on` con `condition: service_healthy`, para que no empiece antes de que el trabajador esté listo. Monta el volumen `lote` en `/datos` y la carpeta `mediciones/` del repositorio en `/mediciones`. |
| volumen `lote` | Volumen con nombre, montado **solo en el despachador**. Guarda `entrada/` (las 64 imágenes generadas la primera vez) y `salida/`. |

Las réplicas del trabajador se encuentran por el DNS interno de Compose. El nombre `trabajador` resuelve a todas, así que el despachador no necesita saber cuántas hay.

### Cómo correrlo

```bash
cd deploy/local
docker compose up --build --exit-code-from despachador
```

### Medición de throughput

Lote de 64 imágenes de 1024x1024, concurrencia 8 en el despachador, 3 repeticiones por caso:

```bash
cd deploy/local
for n in 1 4; do
  TRABAJADORES=$n docker compose up -d --wait --scale trabajador=$n trabajador
  for r in 1 2 3; do
    TRABAJADORES=$n docker compose run --rm --no-deps despachador
  done
done
docker compose down
```

`--no-deps` es necesario: sin esa opción, `compose run` reajusta el servicio dependiente a una sola réplica y la medición con 4 trabajadores queda falsa.

Resultados en `mediciones/servicio.csv` (cadena `gris,caja`, preliminar):

| Trabajadores | Corridas (s) | Mediana (s) | Imágenes/s |
|---|---|---|---|
| 1 | 4.08, 2.09, 2.06 | 2.09 | 30.6 |
| 4 | 1.35, 1.85, 1.84 | 1.84 | 34.8 |

La primera corrida con 1 trabajador incluye el arranque en frío. Con `gris,caja` el cómputo por imagen es mínimo y el tiempo lo domina la transferencia de 3 MB por imagen, la escritura de archivos temporales y el arranque del proceso `motor`. Por eso 4 trabajadores mejoran poco: el cuello de botella no es la CPU. Además, todos los contenedores comparten los mismos núcleos de la máquina.

## 2. Nube (GKE)

_Sección a cargo de la persona 4._