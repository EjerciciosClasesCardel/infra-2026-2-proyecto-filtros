FROM python:3.12-slim

# Carpeta de trabajo 
WORKDIR /app

# Copiar dependencias 
COPY despachador/requirements.txt .

# Instalar dependencias
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el códgio del despachador
COPY despachador/app.py .

# Iniciar el servidor
CMD ["python", "app.py"]