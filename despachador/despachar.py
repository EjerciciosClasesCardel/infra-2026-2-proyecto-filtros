import csv
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from urllib.request import Request, urlopen


FILTROS = "gris,gaussiano,sobel,otsu"
MEDICIONES = Path("mediciones/servicio.csv")
COLUMNAS = ("entorno", "trabajadores", "concurrencia", "imagenes", "segundos")


def procesar(entrada, salida, url):
    peticion = Request(
        url,
        data=entrada.read_bytes(),
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    with urlopen(peticion, timeout=65) as respuesta:
        resultado = respuesta.read()
        tipo = respuesta.headers.get_content_type()
        if tipo != "application/octet-stream" or not resultado.startswith(b"P5\n"):
            raise ValueError("el trabajador no devolvió un PGM binario")

    destino = salida / entrada.with_suffix(".pgm").name
    with NamedTemporaryFile(dir=salida, delete=False) as temporal:
        auxiliar = Path(temporal.name)
        try:
            temporal.write(resultado)
            temporal.close()
            auxiliar.replace(destino)
        finally:
            auxiliar.unlink(missing_ok=True)


def registrar(entorno, trabajadores, concurrencia, imagenes, segundos):
    MEDICIONES.parent.mkdir(parents=True, exist_ok=True)
    with MEDICIONES.open("a", encoding="utf-8", newline="") as archivo:
        escritor = csv.writer(archivo)
        if archivo.tell() == 0:
            escritor.writerow(COLUMNAS)
        escritor.writerow((entorno, trabajadores, concurrencia, imagenes, f"{segundos:.6f}"))


def despachar():
    base_url = os.environ.get("URL_TRABAJADOR", "http://trabajador:8000").rstrip("/")
    url = f"{base_url}/procesar?filtros={FILTROS}"
    concurrencia = int(os.environ.get("CONCURRENCIA", "8"))
    trabajadores = int(os.environ.get("TRABAJADORES", "1"))
    entorno = os.environ.get("ENTORNO", "local")
    datos = Path(os.environ.get("DIRECTORIO_DATOS", "datos"))
    if min(concurrencia, trabajadores) < 1:
        raise ValueError("CONCURRENCIA y TRABAJADORES deben ser enteros positivos")

    entrada = datos / "entrada"
    if not entrada.is_dir():
        raise FileNotFoundError(f"no existe el directorio {entrada}")
    imagenes = sorted(ruta for ruta in entrada.glob("*.ppm") if ruta.is_file())
    salida = datos / "salida"
    salida.mkdir(parents=True, exist_ok=True)

    completadas = 0
    inicio = perf_counter()
    with ThreadPoolExecutor(max_workers=concurrencia) as pool:
        tareas = {pool.submit(procesar, ruta, salida, url): ruta for ruta in imagenes}
        for tarea in as_completed(tareas):
            try:
                tarea.result()
            except (OSError, ValueError, HTTPException) as error:
                print(f"{tareas[tarea].name}: {error}", file=sys.stderr)
            else:
                completadas += 1
    segundos = perf_counter() - inicio
    registrar(entorno, trabajadores, concurrencia, completadas, segundos)
    tasa = completadas / segundos
    print(f"{completadas}/{len(imagenes)} imágenes en {segundos:.3f} s ({tasa:.2f} imágenes/s)")
    return int(completadas != len(imagenes))


if __name__ == "__main__":
    try:
        sys.exit(despachar())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
