# Imagen del despachador. Se construye desde la raíz del repositorio:
#   docker build -f despachador/Dockerfile -t despachador .
FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 10001 despachador
WORKDIR /app
# Sin pip install: el despachador solo usa la biblioteca estándar (ver
# requirements.txt), así que la imagen no descarga paquetes de terceros.
COPY despachador/despachador.py .
USER 10001
ENV PYTHONUNBUFFERED=1
CMD ["python", "despachador.py"]
