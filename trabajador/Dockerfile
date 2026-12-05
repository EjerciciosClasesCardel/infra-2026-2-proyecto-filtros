# syntax=docker/dockerfile:1
# Se construye desde la RAÍZ del repositorio:
#   docker build -f trabajador/Dockerfile -t ipd-trabajador .

# ---------- Etapa 1: compilar el motor C++17 + OpenMP ----------
FROM debian:bookworm-slim AS compilacion
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY motor/ ./motor/
# -Werror hace que la construcción falle si aparece cualquier aviso.
RUN make -C motor motor \
    CXXFLAGS="-std=c++17 -O2 -Wall -Wextra -Werror -fopenmp"

# ---------- Etapa 2: imagen del trabajador (Python + binario) ----------
FROM python:3.12-slim-bookworm AS ejecucion
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --no-create-home --shell /usr/sbin/nologin trabajador

COPY --from=compilacion /src/motor/motor /usr/local/bin/motor

WORKDIR /app
COPY trabajador/motor_cli.py trabajador/servidor.py ./

# Sin estado: no se declara VOLUME y el servidor no escribe en disco.
# Presupuesto de CPU por réplica: MAX_EN_VUELO procesos del motor a la vez, cada
# uno con OMP_NUM_THREADS hilos (2 x 1 = 2 hilos). Sin fijarlo, cada réplica
# usaría todos los núcleos de la máquina y varias réplicas en el mismo host se
# sobresuscribirían. Compose o Kubernetes pueden cambiarlo por variable.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MOTOR_BIN=/usr/local/bin/motor \
    PUERTO=8000 \
    OMP_NUM_THREADS=2 \
    MAX_EN_VUELO=1 \
    ESPERA_COLA_S=30

USER trabajador
EXPOSE 8000

# Disponibilidad real: el motor debe estar presente y responder (GET /readyz).
HEALTHCHECK --interval=10s --timeout=3s --start-period=3s --retries=3 \
  CMD ["python", "-c", "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/readyz'%os.environ['PUERTO'],timeout=3)"]

# Solo CMD (sin ENTRYPOINT) para poder ejecutar `docker run … motor --salud`.
CMD ["python", "servidor.py"]