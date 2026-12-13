# Imagen del trabajador. Se construye desde la raíz del repositorio:
#   docker build -f trabajador/Dockerfile -t trabajador .
#
# Etapa 1: compila el motor en C++ con las mismas banderas del Makefile.
# Se compila sobre la misma Debian de la imagen final para que el motor
# enlace con la libstdc++ y la libgomp que esa imagen trae.
FROM debian:bookworm-slim AS compilacion
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ make libgomp1 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY motor/ motor/
RUN make -C motor clean && make -C motor motor generar

# Etapa 2: solo Python, la biblioteca de OpenMP y los dos binarios.
# El compilador se queda en la etapa anterior.
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 trabajador
WORKDIR /app
# Sin pip install: el trabajador solo usa la biblioteca estándar (ver
# requirements.txt), así que la imagen no descarga paquetes de terceros.
COPY --from=compilacion /src/motor/motor /src/motor/generar /app/
# Falla la construcción si al motor le falta una biblioteca.
RUN /app/motor 2>&1 | grep -q uso
COPY trabajador/app.py trabajador/generar_lote.sh ./
USER 10001
ENV PUERTO=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/readyz').status==200 else 1)"
CMD ["python", "app.py"]
