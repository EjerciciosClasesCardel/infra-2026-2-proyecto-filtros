# Imagen del despachador. Se construye desde la raíz del repositorio:
#   docker build -f despachador/Dockerfile -t despachador .
FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 10001 despachador
WORKDIR /app
COPY despachador/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY despachador/despachador.py .
USER 10001
ENV PYTHONUNBUFFERED=1
CMD ["python", "despachador.py"]
