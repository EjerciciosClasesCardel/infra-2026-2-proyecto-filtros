import csv
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

URL = os.environ.get("URL_TRABAJADOR", "http://trabajador:8000")
CONCURRENCIA = int(os.environ.get("CONCURRENCIA", "8"))
FILTROS = os.environ.get("FILTROS", "gris,gaussiano,sobel,otsu")
ENTRADA = Path(os.environ.get("ENTRADA", "/datos/entrada"))
SALIDA = Path(os.environ.get("SALIDA", "/datos/salida"))
CSV = Path(os.environ.get("CSV", "/mediciones/servicio.csv"))
ENTORNO = os.environ.get("ENTORNO", "local")
TRABAJADORES = os.environ.get("TRABAJADORES", "1")


def procesar(ruta):
    datos = ruta.read_bytes()
    req = Request(f"{URL}/procesar?filtros={FILTROS}", data=datos,
                  headers={"Content-Type": "application/octet-stream"})
    with urlopen(req, timeout=300) as r:
        (SALIDA / (ruta.stem + ".pgm")).write_bytes(r.read())
        return float(r.headers["X-Tiempo-Ms"]), r.headers["X-Hilos"]


def main():
    SALIDA.mkdir(parents=True, exist_ok=True)
    imagenes = sorted(ENTRADA.glob("*.ppm"))
    if not imagenes:
        raise SystemExit(f"no hay imagenes en {ENTRADA}")

    inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=CONCURRENCIA) as ex:
        resultados = list(ex.map(procesar, imagenes))
    segundos = time.perf_counter() - inicio

    nuevo = not CSV.exists()
    CSV.parent.mkdir(parents=True, exist_ok=True)
    with CSV.open("a", newline="") as f:
        w = csv.writer(f)
        if nuevo:
            w.writerow(["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"])
        w.writerow([ENTORNO, TRABAJADORES, CONCURRENCIA, len(imagenes), f"{segundos:.3f}"])
    print(f"{len(imagenes)} imagenes en {segundos:.2f} s")
    motor_ms = sum(ms for ms, _ in resultados) / len(resultados)
    hilos = ",".join(sorted({h for _, h in resultados}))
    print(f"motor: {motor_ms:.0f} ms por imagen en promedio, hilos por trabajador: {hilos}")


if __name__ == "__main__":
    main()