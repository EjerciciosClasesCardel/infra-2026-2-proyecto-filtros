# syntax=docker/dockerfile:1
# Se construye desde la RAÍZ del repositorio:
#   docker build -f despachador/Dockerfile -t ipd-despachador .

# ---------- Etapa 1: compilar el generador de imágenes (motor/bench/generar.cpp) ----------
FROM debian:bookworm-slim AS compilacion
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY motor/ ./motor/
RUN make -C motor generar \
    CXXFLAGS="-std=c++17 -O2 -Wall -Wextra -Werror -fopenmp"

# ---------- Etapa 2: despachador (Python estándar + generar) ----------
FROM python:3.12-slim-bookworm AS ejecucion
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --no-create-home --shell /usr/sbin/nologin despachador \
    && mkdir -p /datos/entrada /datos/salida /mediciones \
    && chown -R despachador /datos /mediciones

COPY --from=compilacion /src/motor/generar /usr/local/bin/generar

WORKDIR /app
COPY despachador/despachador.py ./

# El volumen (/datos) y la carpeta de mediciones se montan al ejecutar: solo aquí.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    URL_TRABAJADOR=http://trabajador:8000 \
    DIR_ENTRADA=/datos/entrada \
    DIR_SALIDA=/datos/salida \
    ARCHIVO_MEDICIONES=/mediciones/servicio.csv \
    GENERAR_BIN=/usr/local/bin/generar

USER despachador

# Trabajo por lotes: termina al acabar el lote (código 0 si todo salió bien).
CMD ["python", "despachador.py"]