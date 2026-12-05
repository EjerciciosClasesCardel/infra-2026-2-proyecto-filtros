# Etapa 1: Compilar el motor C++
FROM gcc:latest AS builder
WORKDIR /build
COPY motor/ ./motor/
WORKDIR /build/motor
RUN make motor

# Etapa 2: Imagen final de Python
FROM python:3.11-slim
WORKDIR /app

# Instalar la librería de OpenMP que necesita el motor
RUN apt-get update && apt-get install -y libgomp1 && rm -rf /var/lib/apt/lists/*

# Copiar el binario compilado del motor
COPY --from=builder /build/motor/motor /app/motor/motor

# Copiar el código del trabajador
COPY trabajador/app.py /app/app.py

# Exponer el puerto
EXPOSE 8000

CMD ["python", "app.py"]