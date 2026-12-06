import os
import sys
import time
import csv 
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests


# Configuración
URL_TRABAJADOR = os.environ.get(
    "URL_TRABAJADOR",
    "http://trabajador:8000"
)

CONCURRENCIA = int(os.environ.get("CONCURRENCIA", "8"))
FILTROS = os.environ.get("FILTROS", "gris, gaussiano, sobel, otsu")

DIRECTORIO_ENTRADA = Path("/datos/entrada")
DIRECTORIO_SALIDA = Path("/datos/salida")

ARCHIVO_CSV = Path(os.environ.get("ARCHIVO_CSV", "/mediciones/servicio.csv"))

ENTORNO = os.environ.get("ENTORNO", "local")
TRABAJADORES = os.environ.get("TRABAJADORES", "1")


def procesar_imagen(ruta_imagen):
    # Envia una imagen al trabajador y guarda el resultado
    with open(ruta_imagen, "rb") as archivo:
        imagen = archivo.read()

    respuesta = requests.post(
        f"{URL_TRABAJADOR}/procesar",
        params = {"filtros": FILTROS},
        data = imagen,
        headers = {"Content-Type": "application/octet-stream"}, 
        timeout = 180
        )

    respuesta.raise_for_status()

    nombre_salida = ruta_imagen.stem + ".pgm"
    ruta_salida = DIRECTORIO_SALIDA / nombre_salida

    with open(ruta_salida, "wb") as archivo:
        archivo.write(respuesta.content)

    return ruta_imagen.name


def registrar_medicion(cantidad, segundos):
    # Guarda los resultados del procesamiento en un archivo CSV

    ARCHIVO_CSV.parent.mkdir(parents=True, exist_ok=True)

    existe = ARCHIVO_CSV.exists() and ARCHIVO_CSV.stat().st_size > 0

    with open(ARCHIVO_CSV, "a", newline="", encoding="utf-8") as archivo:
        escritor = csv.writer(archivo)

        if not existe:
            escritor.writerow(["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"])

        escritor.writerow([
            ENTORNO,
            TRABAJADORES,
            CONCURRENCIA,
            cantidad,
            round(segundos, 4)
        ])


def main():
    DIRECTORIO_SALIDA.mkdir(parents=True, exist_ok=True)

    imagenes = sorted(
        ruta for ruta in DIRECTORIO_ENTRADA.iterdir()
        if ruta.is_file() and ruta.suffix.lower() in (
            ".ppm", ".pgm", ".pnm"
        )
    )

    if not imagenes:
        print("No se encontraron imagenes para procesar")
        return

    print(f"Imagenes encontradas: {len(imagenes)}")
    print(f"Concurrencia: {CONCURRENCIA}")
    print("Iniciando procesamiento...")

    inicio = time.perf_counter()

    fallidas = []

    with ThreadPoolExecutor(max_workers=CONCURRENCIA) as executor:
        tareas = {
            executor.submit(procesar_imagen, imagen): imagen
            for imagen in imagenes
        }

        for tarea in as_completed(tareas):
            imagen = tareas[tarea]
            try:
                print(f"Procesada: {tarea.result()}")
            except Exception as error:
                fallidas.append(imagen.name)
                print(f"FALLO: {imagen.name}: {error}")

    segundos = time.perf_counter() - inicio

    print(f"Imagenes procesadas: {len(imagenes) - len(fallidas)} de {len(imagenes)}")
    print(f"Tiempo total: {segundos:.4f} segundos")

    if fallidas:
        # Una corrida con fallos no es una medición válida: no se registra en el CSV.
        print(f"Imagenes con error: {', '.join(sorted(fallidas))}")
        sys.exit(1)

    registrar_medicion(len(imagenes), segundos)
    print(f"Throughput: {len(imagenes) / segundos:.2f} imagenes/segundo")

if __name__ == "__main__":
    main()
