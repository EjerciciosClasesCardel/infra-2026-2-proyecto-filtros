"""Trabajador HTTP: envuelve el motor de filtros en C++.

Contrato:
    POST /procesar?filtros=gris,gaussiano,sobel,otsu
        cuerpo: la imagen en crudo (PPM P6 o PGM P5, binario)
        200 -> cuerpo: la imagen resultante (P5 o P6), con cabeceras
               X-Tiempo-Ms (tiempo del motor) y X-Hilos (hilos de OpenMP)
        400 -> filtro desconocido, cadena que no se puede aplicar, cuerpo
               vacío o imagen ilegible (el motor dice el motivo)
        413 -> cuerpo más grande que MAX_BYTES
        500 -> el motor falló por otra razón
    GET /healthz -> 200 si el proceso responde (sonda de vida)
    GET /readyz  -> 200 si el motor pasó la prueba de arranque (sonda de
                    preparación); 503 mientras no

Solo usa la biblioteca estándar: el trabajo pesado lo hace el motor, y el
trabajador no toca los píxeles. Ningún filtro se calcula en Python.
"""

import logging
import os
import subprocess
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MOTOR = os.environ.get("MOTOR", "/app/motor")
GENERAR = os.environ.get("GENERAR", "/app/generar")
PUERTO = int(os.environ.get("PUERTO", "8080"))
# Hilos de OpenMP que usa el motor en cada petición. Por defecto, los núcleos
# que el contenedor puede usar.
HILOS = int(os.environ.get("HILOS", "0")) or len(os.sched_getaffinity(0))
# Peticiones que corren el motor a la vez. Con 1, cada petición tiene todos
# los hilos para ella y las demás esperan en cola: dos motores de N hilos en
# N núcleos solo se estorban.
MAX_CONCURRENTES = int(os.environ.get("MAX_CONCURRENTES", "1"))
MAX_BYTES = int(os.environ.get("MAX_BYTES", str(256 * 1024 * 1024)))
TIEMPO_LIMITE_S = float(os.environ.get("TIEMPO_LIMITE_S", "300"))

FILTROS_CONOCIDOS = {"gris", "caja", "gaussiano", "sobel", "otsu"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s trabajador %(message)s")
log = logging.getLogger()

_turnos = threading.BoundedSemaphore(MAX_CONCURRENTES)
_listo = threading.Event()


def correr_motor(filtros, cuerpo):
    """Corre el motor sobre el cuerpo y devuelve (codigo, salida, stderr, ms)."""
    with tempfile.TemporaryDirectory(prefix="trabajo-") as carpeta:
        entrada = os.path.join(carpeta, "entrada")
        salida = os.path.join(carpeta, "salida")
        with open(entrada, "wb") as f:
            f.write(cuerpo)
        entorno = dict(os.environ, OMP_NUM_THREADS=str(HILOS))
        with _turnos:
            inicio = time.perf_counter()
            proc = subprocess.run(
                [MOTOR, filtros, entrada, salida],
                env=entorno,
                capture_output=True,
                timeout=TIEMPO_LIMITE_S,
            )
            ms = (time.perf_counter() - inicio) * 1000.0
        # El motor nombra la ruta temporal en sus errores; al cliente no le dice nada.
        error = proc.stderr.decode("utf-8", "replace").strip().replace(entrada, "la imagen")
        datos = b""
        if proc.returncode == 0:
            with open(salida, "rb") as f:
                datos = f.read()
        return proc.returncode, datos, error, ms


def prueba_de_arranque():
    """Corre la cadena completa sobre una imagen pequeña antes de declararse
    listo. Si el binario falta o no corre, /readyz nunca responde 200 y
    Kubernetes no le manda tráfico."""
    try:
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = os.path.join(carpeta, "prueba.ppm")
            subprocess.run([GENERAR, ruta, "64", "64"], check=True, capture_output=True)
            with open(ruta, "rb") as f:
                cuerpo = f.read()
        codigo, datos, error, ms = correr_motor("gris,gaussiano,sobel,otsu", cuerpo)
        if codigo != 0 or not datos.startswith(b"P5"):
            log.error("prueba de arranque falló: código %s, %s", codigo, error)
            return
        log.info("prueba de arranque correcta en %.1f ms; hilos=%d, concurrentes=%d",
                 ms, HILOS, MAX_CONCURRENTES)
        _listo.set()
    except Exception as exc:  # el motor no está o no corre
        log.error("prueba de arranque falló: %s", exc)


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "trabajador/1.0"

    def log_message(self, formato, *args):
        log.info("%s %s", self.address_string(), formato % args)

    def responder(self, estado, cuerpo=b"", tipo="text/plain; charset=utf-8", cabeceras=None):
        self.send_response(estado)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        for nombre, valor in (cabeceras or {}).items():
            self.send_header(nombre, valor)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(cuerpo)

    def texto(self, estado, mensaje):
        self.responder(estado, (mensaje + "\n").encode("utf-8"))

    def do_GET(self):
        ruta = urlparse(self.path).path
        if ruta == "/healthz":
            self.texto(HTTPStatus.OK, "vivo")
        elif ruta == "/readyz":
            if _listo.is_set():
                self.texto(HTTPStatus.OK, "listo")
            else:
                self.texto(HTTPStatus.SERVICE_UNAVAILABLE, "no listo")
        else:
            self.texto(HTTPStatus.NOT_FOUND, "ruta desconocida")

    do_HEAD = do_GET

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/procesar":
            self.descartar_cuerpo()
            self.texto(HTTPStatus.NOT_FOUND, "ruta desconocida")
            return

        largo = int(self.headers.get("Content-Length") or 0)
        if largo > MAX_BYTES:
            self.close_connection = True
            self.texto(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                       f"la imagen pasa de {MAX_BYTES} bytes")
            return
        cuerpo = self.rfile.read(largo) if largo > 0 else b""

        filtros = parse_qs(url.query).get("filtros", [""])[0].strip()
        lista = [f for f in filtros.split(",") if f]
        if not lista:
            self.texto(HTTPStatus.BAD_REQUEST, "falta el parámetro filtros")
            return
        desconocidos = [f for f in lista if f not in FILTROS_CONOCIDOS]
        if desconocidos:
            self.texto(HTTPStatus.BAD_REQUEST, "filtro desconocido: " + desconocidos[0])
            return
        if not cuerpo:
            self.texto(HTTPStatus.BAD_REQUEST, "el cuerpo está vacío: se espera un PPM o PGM")
            return

        try:
            codigo, datos, error, ms = correr_motor(",".join(lista), cuerpo)
        except subprocess.TimeoutExpired:
            self.texto(HTTPStatus.INTERNAL_SERVER_ERROR, "el motor pasó el tiempo límite")
            return
        except OSError as exc:
            self.texto(HTTPStatus.INTERNAL_SERVER_ERROR, f"no se pudo correr el motor: {exc}")
            return

        if codigo == 0:
            tipo = "image/x-portable-graymap" if datos.startswith(b"P5") else "image/x-portable-pixmap"
            self.responder(HTTPStatus.OK, datos, tipo,
                           {"X-Tiempo-Ms": f"{ms:.3f}", "X-Hilos": str(HILOS)})
        elif codigo == 1:
            # El motor sale con 1 cuando rechaza la cadena o no puede leer la
            # imagen: es un error de quien pide, no del servicio.
            self.texto(HTTPStatus.BAD_REQUEST, error or "el motor rechazó la petición")
        else:
            self.texto(HTTPStatus.INTERNAL_SERVER_ERROR,
                       f"el motor terminó con código {codigo}: {error}")

    def descartar_cuerpo(self):
        largo = int(self.headers.get("Content-Length") or 0)
        if 0 < largo <= MAX_BYTES:
            self.rfile.read(largo)
        elif largo:
            self.close_connection = True


def main():
    threading.Thread(target=prueba_de_arranque, daemon=True).start()
    servidor = ThreadingHTTPServer(("0.0.0.0", PUERTO), Manejador)
    servidor.daemon_threads = True
    log.info("escuchando en el puerto %d", PUERTO)
    try:
        # HTTP sin TLS a propósito: el trabajador solo se alcanza dentro de la
        # red de Compose o del clúster (Service ClusterIP, sin puertos
        # publicados) y lo único que viaja son imágenes de prueba generadas.
        servidor.serve_forever()  # NOSONAR
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
