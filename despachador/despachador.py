"""Despachador: reparte un lote de imágenes entre los trabajadores.

Lee cada archivo de ENTRADA, lo manda en crudo a POST /procesar de algún
trabajador con hasta CONCURRENCIA peticiones en vuelo, escribe la respuesta
en SALIDA y al final reporta el throughput (imágenes por segundo). Si se le
da MEDICIONES, agrega una fila a ese CSV con las columnas
    entorno,trabajadores,concurrencia,imagenes,segundos

Variables de entorno:
    ENTRADA          carpeta del lote (por defecto /datos/entrada)
    SALIDA           carpeta de resultados (por defecto /datos/salida)
    TRABAJADORES     URL base de los trabajadores, separadas por comas
                     (por defecto http://trabajador:8080)
    CONCURRENCIA     peticiones en vuelo a la vez (por defecto 4)
    FILTROS          cadena de filtros (por defecto gris,gaussiano,sobel,otsu)
    REINTENTOS       intentos extra por imagen ante errores de red o 5xx (2)
    ESPERA_LISTO_S   cuánto esperar a que /readyz responda 200 (120)
    RESOLVER_IPS     1 para repartir entre todas las direcciones que
                     resuelve cada nombre (Docker Compose con --scale);
                     0 para dejar el balanceo al Service de Kubernetes (1)
    ENTORNO          etiqueta de la fila del CSV (local, nube...)
    NUM_TRABAJADORES número que se anota en el CSV; si falta, se cuentan las
                     direcciones resueltas
    MEDICIONES       ruta del CSV donde agregar la fila (opcional)

Sale con código 0 si todas las imágenes se procesaron y 1 si alguna falló.
"""

import concurrent.futures as cf
import csv
import itertools
import logging
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlparse, urlunparse

ENTRADA = os.environ.get("ENTRADA", "/datos/entrada")
SALIDA = os.environ.get("SALIDA", "/datos/salida")
TRABAJADORES = os.environ.get("TRABAJADORES", "http://trabajador:8080")
CONCURRENCIA = int(os.environ.get("CONCURRENCIA", "4"))
FILTROS = os.environ.get("FILTROS", "gris,gaussiano,sobel,otsu")
REINTENTOS = int(os.environ.get("REINTENTOS", "2"))
ESPERA_LISTO_S = float(os.environ.get("ESPERA_LISTO_S", "120"))
RESOLVER_IPS = os.environ.get("RESOLVER_IPS", "1") == "1"
ENTORNO = os.environ.get("ENTORNO", "local")
NUM_TRABAJADORES = os.environ.get("NUM_TRABAJADORES", "")
MEDICIONES = os.environ.get("MEDICIONES", "")
TIEMPO_LIMITE_S = float(os.environ.get("TIEMPO_LIMITE_S", "600"))

EXTENSIONES = (".ppm", ".pgm")

logging.basicConfig(level=logging.INFO, format="%(asctime)s despachador %(message)s",
                    stream=sys.stdout)
log = logging.getLogger()


def expandir(url):
    """Devuelve una URL por cada dirección IP que resuelve el nombre.

    Con `docker compose --scale trabajador=4`, el nombre `trabajador`
    resuelve a cuatro direcciones; repartir entre ellas desde aquí asegura
    que los cuatro reciban trabajo. En Kubernetes el Service ClusterIP tiene
    una sola dirección y kube-proxy reparte las conexiones."""
    partes = urlparse(url)
    if not RESOLVER_IPS:
        return [url]
    try:
        infos = socket.getaddrinfo(partes.hostname, partes.port or 80, socket.AF_INET,
                                   socket.SOCK_STREAM)
    except socket.gaierror:
        return [url]
    ips = sorted({info[4][0] for info in infos})
    return [urlunparse(partes._replace(netloc=f"{ip}:{partes.port or 80}")) for ip in ips]


def esta_listo(url):
    try:
        with urllib.request.urlopen(url + "/readyz", timeout=5) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def esperar_trabajadores():
    """Espera a que haya trabajadores listos y devuelve sus URL."""
    limite = time.monotonic() + ESPERA_LISTO_S
    bases = [u.strip().rstrip("/") for u in TRABAJADORES.split(",") if u.strip()]
    while True:
        urls = [u for base in bases for u in expandir(base)]
        listos = [u for u in urls if esta_listo(u)]
        if listos and len(listos) == len(urls):
            return listos
        if time.monotonic() > limite:
            if listos:
                log.warning("solo %d de %d trabajadores listos; se sigue con ellos",
                            len(listos), len(urls))
                return listos
            raise SystemExit("ningún trabajador respondió /readyz a tiempo")
        time.sleep(1)


class Repartidor:
    """Turno rotativo entre los trabajadores, seguro entre hilos."""

    def __init__(self, urls):
        self._ciclo = itertools.cycle(urls)
        self._candado = threading.Lock()

    def siguiente(self):
        with self._candado:
            return next(self._ciclo)


def nombre_salida(nombre, datos):
    base = os.path.splitext(nombre)[0]
    return base + (".pgm" if datos.startswith(b"P5") else ".ppm")


def procesar(nombre, repartidor):
    """Manda una imagen y escribe el resultado. Devuelve (nombre, url, ms_motor)."""
    with open(os.path.join(ENTRADA, nombre), "rb") as f:
        cuerpo = f.read()
    ultimo_error = None
    for intento in range(REINTENTOS + 1):
        url = repartidor.siguiente()
        peticion = urllib.request.Request(
            f"{url}/procesar?filtros={quote(FILTROS, safe=',')}",
            data=cuerpo,
            method="POST",
            headers={"Content-Type": "application/octet-stream"},
        )
        try:
            with urllib.request.urlopen(peticion, timeout=TIEMPO_LIMITE_S) as r:
                datos = r.read()
                ms = float(r.headers.get("X-Tiempo-Ms", "nan"))
            with open(os.path.join(SALIDA, nombre_salida(nombre, datos)), "wb") as f:
                f.write(datos)
            return nombre, url, ms
        except urllib.error.HTTPError as exc:
            detalle = exc.read().decode("utf-8", "replace").strip()
            if 400 <= exc.code < 500:
                # Un 4xx no se arregla reintentando: la petición está mal.
                raise RuntimeError(f"{nombre}: {exc.code} {detalle}") from None
            ultimo_error = f"{exc.code} {detalle}"
        except (urllib.error.URLError, OSError) as exc:
            ultimo_error = str(exc)
        log.warning("%s: intento %d falló en %s: %s", nombre, intento + 1, url, ultimo_error)
        time.sleep(0.5 * (intento + 1))
    raise RuntimeError(f"{nombre}: {ultimo_error}")


def anotar(trabajadores, imagenes, segundos):
    nueva = not os.path.exists(MEDICIONES) or os.path.getsize(MEDICIONES) == 0
    os.makedirs(os.path.dirname(MEDICIONES) or ".", exist_ok=True)
    with open(MEDICIONES, "a", newline="") as f:
        escritor = csv.writer(f)
        if nueva:
            escritor.writerow(["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"])
        escritor.writerow([ENTORNO, trabajadores, CONCURRENCIA, imagenes, f"{segundos:.3f}"])


def main():
    nombres = sorted(n for n in os.listdir(ENTRADA) if n.lower().endswith(EXTENSIONES))
    if not nombres:
        raise SystemExit(f"no hay imágenes .ppm ni .pgm en {ENTRADA}")
    os.makedirs(SALIDA, exist_ok=True)

    urls = esperar_trabajadores()
    trabajadores = int(NUM_TRABAJADORES) if NUM_TRABAJADORES else len(urls)
    log.info("lote de %d imágenes, filtros %s, concurrencia %d, trabajadores: %s",
             len(nombres), FILTROS, CONCURRENCIA, ", ".join(urls))

    repartidor = Repartidor(urls)
    por_trabajador = {}
    fallas = []
    inicio = time.perf_counter()
    with cf.ThreadPoolExecutor(max_workers=CONCURRENCIA) as pool:
        futuros = [pool.submit(procesar, n, repartidor) for n in nombres]
        for futuro in cf.as_completed(futuros):
            try:
                nombre, url, ms = futuro.result()
                por_trabajador[url] = por_trabajador.get(url, 0) + 1
                log.info("%s listo en %s (motor %.1f ms)", nombre, url, ms)
            except RuntimeError as exc:
                fallas.append(str(exc))
                log.error("%s", exc)
    segundos = time.perf_counter() - inicio

    hechas = len(nombres) - len(fallas)
    log.info("reparto: %s", ", ".join(f"{u}={c}" for u, c in sorted(por_trabajador.items())))
    log.info("RESULTADO entorno=%s trabajadores=%d concurrencia=%d imagenes=%d "
             "segundos=%.3f throughput=%.3f img/s",
             ENTORNO, trabajadores, CONCURRENCIA, hechas, segundos, hechas / segundos)
    if fallas:
        log.error("%d imágenes fallaron", len(fallas))
        return 1
    if MEDICIONES:
        anotar(trabajadores, hechas, segundos)
        log.info("fila agregada a %s", MEDICIONES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
