import os
import concurrent.futures
import requests
import time
import csv
from pathlib import Path

URL_TRABAJADOR = os.environ.get("URL_TRABAJADOR", "http://trabajador:8000")
CONCURRENCIA = int(os.environ.get("CONCURRENCIA", "4"))
CADENA_FILTROS = "gris,gaussiano,sobel,otsu"
DIR_ENTRADA = "/datos/entrada"
DIR_SALIDA = "/datos/salida"

import time  # Asegúrate de tener import time arriba

def procesar_imagen(ruta_entrada):
    nombre = ruta_entrada.name
    with open(ruta_entrada, 'rb') as f:
        imagen_bytes = f.read()

    url = f"{URL_TRABAJADOR}/procesar?filtros={CADENA_FILTROS}"
    
    # Reintentos por si el trabajador aún no ha arrancado
    for intento in range(5):
        try:
            response = requests.post(url, data=imagen_bytes, headers={'Content-Type': 'application/octet-stream'})
            if response.status_code == 200:
                ruta_salida = Path(DIR_SALIDA) / nombre.replace('.ppm', '.pgm')
                with open(ruta_salida, 'wb') as f:
                    f.write(response.content)
                return True
            else:
                print(f"Error procesando {nombre}: {response.text}")
                return False
        except requests.exceptions.ConnectionError:
            if intento < 4:
                print(f"Esperando al trabajador... (intento {intento+1})")
                time.sleep(1)
            else:
                print(f"Error de red con {nombre} tras varios intentos.")
                return False
    return False

def main():
    Path(DIR_SALIDA).mkdir(parents=True, exist_ok=True)
    imagenes = list(Path(DIR_ENTRADA).glob("*.ppm"))
    
    if not imagenes:
        print("No hay imagenes en la carpeta de entrada.")
        return

    print(f"Procesando {len(imagenes)} imagenes con concurrencia {CONCURRENCIA}...")
    inicio = time.time()
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCIA) as executor:
        resultados = list(executor.map(procesar_imagen, imagenes))
    
    fin = time.time()
    total_segundos = fin - inicio
    exitos = sum(resultados)
    
    print(f"Terminado: {exitos}/{len(imagenes)} exitosas en {total_segundos:.2f} segundos")
    print(f"Throughput: {exitos/total_segundos:.2f} imagenes/segundo")
    
    # Escribir en el CSV (asumiendo que se ejecuta en local o nube)
    entorno = os.environ.get("ENTORNO", "local")
    trabajadores = os.environ.get("TRABAJADORES", "desconocido")
    
    os.makedirs("/app/mediciones", exist_ok=True)
    with open("/app/mediciones/servicio.csv", mode='a', newline='') as f:
        writer = csv.writer(f)
        # Escribir encabezado si el archivo está vacío
        if f.tell() == 0:
            writer.writerow(["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"])
        writer.writerow([entorno, trabajadores, CONCURRENCIA, exitos, f"{total_segundos:.2f}"])

if __name__ == "__main__":
    main()