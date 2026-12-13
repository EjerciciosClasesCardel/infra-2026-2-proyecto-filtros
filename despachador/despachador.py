import os
import concurrent.futures
import time
import csv
import socket
import sys
import urllib.request
import urllib.error
from pathlib import Path

URL_TRABAJADOR = os.environ.get("URL_TRABAJADOR", "http://trabajador:8000")
CONCURRENCIA = int(os.environ.get("CONCURRENCIA", "4"))
CADENA_FILTROS = os.environ.get("FILTROS_POR_DEFECTO", "gris,gaussiano,sobel,otsu")
DIR_ENTRADA = "/datos/entrada"
DIR_SALIDA = "/datos/salida"

def contar_trabajadores():
    """Pregunta al DNS de Docker cuántas IPs resuelven para el nombre del servicio."""
    # En Kubernetes el nombre del Service resuelve a una sola IP, así que el
    # número de réplicas llega por variable de ambiente.
    declarados = os.environ.get("TRABAJADORES", "")
    if declarados.isdigit():
        return int(declarados)
    try:
        # En Docker Compose, el DNS interno resuelve el nombre 'trabajador' 
        # a la IP de cada réplica.
        _, _, ips = socket.gethostbyname_ex("trabajador")
        return len(ips)
    except Exception:
        return 1 # Por defecto asumimos 1 si falla

def procesar_imagen(ruta_entrada):
    nombre = ruta_entrada.name
    with open(ruta_entrada, 'rb') as f:
        imagen_bytes = f.read()

    url = f"{URL_TRABAJADOR}/procesar?filtros={CADENA_FILTROS}"
    
    try:
        req = urllib.request.Request(
            url, 
            data=imagen_bytes, 
            headers={'Content-Type': 'application/octet-stream'},
            method='POST'
        )
        with urllib.request.urlopen(req) as response:
            if response.status == 200:
                ruta_salida = Path(DIR_SALIDA) / nombre.replace('.ppm', '.pgm')
                with open(ruta_salida, 'wb') as f:
                    f.write(response.read())
                return True
    except urllib.error.HTTPError as e:
        # Aquí capturamos si el motor responde 400 o 500
        print(f"Error HTTP procesando {nombre}: {e.code}")
        return False
    except Exception as e:
        print(f"Error de red con {nombre}: {e}")
        return False
    return False

def main():
    Path(DIR_SALIDA).mkdir(parents=True, exist_ok=True)
    imagenes = list(Path(DIR_ENTRADA).glob("*.ppm"))
    
    if not imagenes:
        print("No hay imágenes en la carpeta de entrada.")
        return

    num_trabajadores = contar_trabajadores()
    print(f"Detectados {num_trabajadores} trabajadores en la red.")
    print(f"Procesando {len(imagenes)} imágenes con concurrencia {CONCURRENCIA}...")

    inicio = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCIA) as executor:
        resultados = list(executor.map(procesar_imagen, imagenes))
    fin = time.time()
    
    total_segundos = fin - inicio
    exitos = sum(resultados)
    
    print(f"Terminado: {exitos}/{len(imagenes)} exitosas en {total_segundos:.2f} segundos")
    print(f"Throughput: {exitos/total_segundos:.2f} imágenes/segundo")
    
    entorno = os.environ.get("ENTORNO", "local")
    
    # Escribir en el CSV
    os.makedirs("/app/mediciones", exist_ok=True)
    with open("/app/mediciones/servicio.csv", mode='a', newline='') as f:
        writer = csv.writer(f)
        if f.tell() == 0:
            writer.writerow(["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"])
        writer.writerow([entorno, num_trabajadores, CONCURRENCIA, exitos, f"{total_segundos:.2f}"])

    # Si alguna imagen falló, el Job (o el contenedor) debe quedar en error
    if exitos < len(imagenes):
        sys.exit(1)

if __name__ == "__main__":
    main()