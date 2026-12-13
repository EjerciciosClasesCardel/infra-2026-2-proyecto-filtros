# Despliegue del Servicio

Este documento detalla la configuración de los contenedores para el despliegue local, así como las mediciones de rendimiento obtenidas.

## 1. Despliegue Local con Docker Compose

El servicio se levantó con una sola orden mediante Docker Compose. Los contenedores se comunican por la red interna y el despachador reparte el lote usando concurrencia de 8 peticiones en vuelo.

### 1.1 Componentes
- **Trabajador:** Contenedor basado en Python 3.11 con el binario del motor C++ compilado (OpenMP). Expone el contrato HTTP (`POST /procesar`, `GET /healthz`, `GET /readyz`).
- **Despachador:** Contenedor Python que lee de `/datos/entrada`, reparte las imágenes y escribe en `/datos/salida`. Usa la librería estándar `urllib` para evitar dependencias externas.
- **Almacenamiento:** Volumen mapeado a las carpetas locales `entrada/` y `salida/`. Solo el despachador lo monta.

### 1.2 Dockerfiles

#### 1.2.1 Dockerfile del Trabajador (`trabajador/Dockerfile`)
Se utiliza una compilación en dos etapas (multi-stage build) para mantener la imagen final ligera. La primera etapa compila el motor de C++ con soporte para OpenMP. La segunda etapa usa una imagen base de Python e instala únicamente las dependencias necesarias.

```dockerfile
# Etapa 1: Compilar el motor C++
FROM gcc:latest AS builder
WORKDIR /build
COPY motor/ ./motor/
WORKDIR /build/motor
RUN make motor

# Etapa 2: Imagen final de Python
FROM python:3.11-slim
WORKDIR /app

# Instalar la librería de OpenMP requerida por el motor
RUN apt-get update && apt-get install -y libgomp1 && rm -rf /var/lib/apt/lists/*

# Copiar el binario compilado y el código Python
COPY --from=builder /build/motor/motor /app/motor/motor
COPY trabajador/app.py /app/app.py

EXPOSE 8000
CMD ["python", "app.py"]
```

### 1.2.2 Dockerfile del Despachador (`despachador/Dockerfile`)
```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY despachador/despachador.py /app/despachador.py
CMD ["python", "despachador.py"]
```

## 1.3 Archivo de docker-compose
```yml
services:
  trabajador:
    build:
      context: ../../
      dockerfile: trabajador/Dockerfile
    environment:
      OMP_NUM_THREADS: "2" # 2 hilos de OpenMP por cada trabajador

  despachador:
    build:
      context: ../../
      dockerfile: despachador/Dockerfile
    environment:
      URL_TRABAJADOR: "http://trabajador:8000"
      CONCURRENCIA: "8" # Peticiones en vuelo simultáneas
      ENTORNO: "local"
    volumes:
      - ./entrada:/datos/entrada
      - ./salida:/datos/salida
      - ../../mediciones:/app/mediciones
    depends_on:
      - trabajador
```

## 1.4 Medición de Throughput (Local)

Lote de 64 imágenes de 1024x1024. 
Máquina de medición: Intel Core i7-1165G7 @ 2.80GHz (4 núcleos físicos, 8 hilos lógicos), 16 GB de RAM. Compilador: g++ 11+ con OpenMP.

| Entorno | Trabajadores | Hilos por trabajador (OMP) | Concurrencia | Imágenes | Segundos | Throughput (img/s) |
|---|---|---|---|---|---|---|
| Local | 1 | 2 | 8 | 64 | 3.15 | 20.29 |
| Local | 4 | 2 | 8 | 64 | 1.43 | 44.65 |

**Análisis:**
Al pasar de 1 a 4 trabajadores, el throughput aumentó 2.2 veces. Aunque el aumento es significativo, no es lineal (no es 4x). Esto ocurre porque la máquina local tiene recursos físicos finitos (núcleos de CPU), y al ejecutar 4 contenedores del trabajador (cada uno usando 2 hilos con OpenMP), el sistema operativo satura los núcleos disponibles. Esta observación coincide con lo expuesto en el enunciado: "el reparto no crea capacidad nueva: lo que se observa es cómo se comporta el servicio cuando el cómputo ya ocupa la máquina".