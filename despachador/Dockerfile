# Compilar el generador de imágenes que ya existe en el motor.
FROM python:3.12-slim AS compilacion

RUN apt-get update && apt-get install -y \
    build-essential \
    make \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /motor
COPY motor/ .
RUN make generar

FROM python:3.12-slim

# Bibliotecas de ejecución del generador C++
RUN apt-get update && apt-get install -y \
    libstdc++6 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Carpeta de trabajo 
WORKDIR /app

# Copiar dependencias 
COPY despachador/requirements.txt .

# Instalar dependencias
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el códgio del despachador
COPY despachador/app.py .

# Preparar el lote en el volumen de Kubernetes.
COPY despachador/preparar_lote.py .
COPY --from=compilacion /motor/generar /usr/local/bin/generar

RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g 10001 -m appuser

# Ejecutar la aplicación sin privilegios de root
USER appuser

# Iniciar el servidor
CMD ["python", "app.py"]
