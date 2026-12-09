FROM ubuntu:24.04 AS compilacion

# Instalar herramientas de compilación
RUN apt-get update && apt-get install -y \
    build-essential \
    make \
    && rm -rf /var/lib/apt/lists/*

# Carpeta de trabajo
WORKDIR /motor

# Copiar el código fuente del motor
COPY motor/ .

# Compilar el motor
RUN make motor

FROM python:3.12-slim

RUN apt-get update && apt-get install -y \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*
    
# Carpeta de trabajo 
WORKDIR /app

# Copiar dependencias 
COPY trabajador/requirements.txt .

# Instalar dependencias
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el códgio del trabajador
COPY trabajador/app.py .

# Incorporar el ejecutable C++ compilado
COPY --from=compilacion /motor/motor /usr/local/bin/motor

# Puerto del servidor
EXPOSE 8000

RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g 10001 -m appuser

# Ejecutar la aplicación sin privilegios de root
USER appuser

# Iniciar el servidor
CMD ["python", "app.py"]