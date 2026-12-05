# Despachador

Único componente que monta el almacenamiento (`entrada/` y `salida/`). Lee el lote,
reparte las imágenes a los trabajadores con concurrencia configurable, escribe las
salidas y reporta el *throughput* (ver `docs/01-arquitectura.md`, sección 7).

No conoce el número de trabajadores: envía todo a `URL_TRABAJADOR` y la red decide la réplica.
Solo usa la biblioteca estándar de Python (≥ 3.9).

## Variables de entorno

| Variable | Defecto | Significado |
|---|---|---|
| `URL_TRABAJADOR` | `http://trabajador:8000` | Nombre de servicio del trabajador (DNS de Compose o `Service` de Kubernetes) |
| `CONCURRENCIA` | `4` | Peticiones en vuelo simultáneas ($c$) |
| `FILTROS` | `gris,gaussiano,sobel,otsu` | Cadena de filtros aplicada a cada imagen |
| `DIR_ENTRADA` / `DIR_SALIDA` | `/datos/entrada` / `/datos/salida` | Carpetas del volumen |
| `ARCHIVO_MEDICIONES` | `mediciones/servicio.csv` (en la imagen: `/mediciones/servicio.csv`) | CSV de rendimiento |
| `ENTORNO` | `local` | Etiqueta de la columna `entorno` (p. ej. `local`, `compose`, `gke`) |
| `TRABAJADORES` | `1` | Etiqueta de la columna `trabajadores`. **Solo informativa**: no se usa para enrutar. Con `auto` se cuenta cuántas direcciones distintas resuelve el nombre de `URL_TRABAJADOR` (una por réplica en Compose) |
| `PREPARAR_LOTE` | `auto` | `auto`: genera solo si la entrada no tiene imágenes · `solo`: completa las que falten y termina · `no`: nunca genera |
| `LOTE_IMAGENES` / `LOTE_ANCHO` / `LOTE_ALTO` | `64` / `1024` / `1024` | Lote generado: `img_0000.ppm … img_0063.ppm` con semillas `0..N-1` |
| `GENERAR_BIN` | `generar` del `PATH` | Binario `generar`; sin él se usa un generador de respaldo en Python (contenido distinto) |
| `REINTENTOS` / `PAUSA_REINTENTO_S` | `2` / `0.5` | Reintentos ante error de red y `502/503/504`, con espera exponencial |
| `TIEMPO_PETICION_S` | `120` | Tiempo máximo por petición |
| `ESPERA_LISTO_S` | `30` | Espera máxima a que `GET /readyz` responda 200 antes de empezar |

La generación nunca sobrescribe imágenes existentes. Las salidas reciben el nombre de la entrada con extensión
`.pgm` (resultado `P5`) o `.ppm` (resultado `P6`).

## Ejecución

```bash
# Red y carpetas (los bind mounts los crea el usuario para que sean escribibles)
mkdir -p datos mediciones
docker network create ipd

docker build -f trabajador/Dockerfile  -t ipd-trabajador .
docker build -f despachador/Dockerfile -t ipd-despachador .

# Una réplica; el nombre `trabajador` se resuelve por el DNS de la red
docker run -d --rm --name t1 --network ipd --network-alias trabajador ipd-trabajador

docker run --rm --network ipd --user "$(id -u):$(id -g)" \
  -v "$PWD/datos:/datos" -v "$PWD/mediciones:/mediciones" \
  -e ENTORNO=local -e TRABAJADORES=1 -e CONCURRENCIA=4 \
  ipd-despachador
```

Para varias réplicas, lanza más contenedores con el mismo `--network-alias trabajador` y ajusta `TRABAJADORES`.

Sin Docker (trabajador ya escuchando en `localhost:8000`):

```bash
URL_TRABAJADOR=http://localhost:8000 DIR_ENTRADA=datos/entrada DIR_SALIDA=datos/salida \
GENERAR_BIN=motor/generar python despachador/despachador.py
```

## `mediciones/servicio.csv`

Una fila por lote completado sin fallos; se crea con cabecera si no existe y se anexa si existe.

| Columna | Significado |
|---|---|
| `entorno` | Etiqueta de `ENTORNO` |
| `trabajadores` | Número de réplicas declarado en `TRABAJADORES` |
| `concurrencia` | Valor de `CONCURRENCIA` |
| `imagenes` | Imágenes procesadas con éxito |
| `segundos` | Tiempo de pared del lote, con tres decimales: desde el envío de la primera imagen hasta la escritura de la última salida (excluye la preparación del lote y la espera de `/readyz`) |

*Throughput* $= \texttt{imagenes} / \texttt{segundos}$.

Código de salida: `0` correcto · `1` alguna imagen falló o no hay lote · `2` configuración inválida.
Si algún archivo falla, el programa no anexa la fila.