"""Pruebas locales del despachador con un trabajador de prueba (biblioteca estándar).

Uso: python despachador/pruebas_despachador.py
"""
import csv
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DESPACHADOR = Path(__file__).with_name("despachador.py")
CABECERA = ["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"]
fallos = 0


def verificar(nombre, condicion, detalle=""):
    global fallos
    print("OK   " if condicion else "FALLA", nombre, detalle)
    if not condicion:
        fallos += 1


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _responder(self, codigo, cuerpo, tipo="text/plain", extra=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        for nombre, valor in (extra or {}).items():
            self.send_header(nombre, valor)
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        self._responder(200 if self.path == "/readyz" else 404, b"listo\n")

    def do_POST(self):
        datos = self.rfile.read(int(self.headers["Content-Length"]))
        srv = self.server
        with srv.candado:
            srv.peticiones += 1
            srv.en_vuelo += 1
            srv.max_en_vuelo = max(srv.max_en_vuelo, srv.en_vuelo)
            falla = srv.fallos_pendientes > 0
            if falla:
                srv.fallos_pendientes -= 1
        try:
            time.sleep(0.2)
            if srv.estado_error is not None:
                return self._responder(srv.estado_error, b"error simulado\n")
            if falla:
                return self._responder(503, b"no listo\n")
            ancho, alto = map(int, datos.split(b"\n", 3)[1].split())
            salida = b"P5\n%d %d\n255\n" % (ancho, alto) + bytes(ancho * alto)
            self._responder(200, salida, "application/octet-stream",
                            {"X-Tiempo-Ms": "200.000", "X-Hilos": "2"})
        finally:
            with srv.candado:
                srv.en_vuelo -= 1


class Trabajador(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, fallos_iniciales=0, estado_error=None):
        super().__init__(("127.0.0.1", 0), Manejador)
        self.candado = threading.Lock()
        self.en_vuelo = self.max_en_vuelo = self.peticiones = 0
        self.fallos_pendientes = fallos_iniciales
        self.estado_error = estado_error
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


def lanzar(url, raiz, **extra):
    entorno = dict(os.environ)
    entorno.update({
        "URL_TRABAJADOR": url,
        "DIR_ENTRADA": str(raiz / "entrada"), "DIR_SALIDA": str(raiz / "salida"),
        "ARCHIVO_MEDICIONES": str(raiz / "servicio.csv"),
        "ENTORNO": "prueba", "TRABAJADORES": "1", "CONCURRENCIA": "4",
        "LOTE_IMAGENES": "8", "LOTE_ANCHO": "32", "LOTE_ALTO": "32",
        "ESPERA_LISTO_S": "5", "PAUSA_REINTENTO_S": "0.05",
    })
    entorno.update(extra)
    return subprocess.run([sys.executable, str(DESPACHADOR)], env=entorno,
                          capture_output=True, text=True, timeout=60)


def filas_csv(raiz):
    with open(raiz / "servicio.csv", newline="") as archivo:
        return list(csv.reader(archivo))


def hashes(carpeta):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(carpeta.glob("img_*.ppm"))}


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)

    # 1. Solo preparar: genera, no sobrescribe, es determinista y no contacta al trabajador
    raiz = base / "solo"
    t = Trabajador()
    r = lanzar(t.url, raiz, PREPARAR_LOTE="solo")
    antes = hashes(raiz / "entrada")
    verificar("solo: exit 0 y 8 imágenes P6", r.returncode == 0 and len(antes) == 8
              and all((raiz / "entrada" / n).read_bytes()[:2] == b"P6" for n in antes), r.stderr[-200:])
    (raiz / "entrada" / "img_0002.ppm").unlink()
    lanzar(t.url, raiz, PREPARAR_LOTE="solo")
    verificar("solo: regenera la faltante idéntica (determinista) y no toca las demás", hashes(raiz / "entrada") == antes)
    verificar("solo: sin peticiones ni CSV", t.peticiones == 0 and not (raiz / "servicio.csv").exists())
    t.shutdown()

    # 2. Lote completo, concurrencia acotada y CSV anexado sin duplicar cabecera
    raiz = base / "normal"
    t = Trabajador()
    r = lanzar(t.url, raiz)
    verificar("normal: exit 0", r.returncode == 0, r.stdout[-300:] + r.stderr[-200:])
    salidas = sorted((raiz / "salida").glob("*.pgm"))
    verificar("normal: 8 salidas .pgm (P5)", len(salidas) == 8 and all(p.read_bytes()[:2] == b"P5" for p in salidas))
    verificar("normal: concurrencia entre 2 y 4", 2 <= t.max_en_vuelo <= 4, f"máx={t.max_en_vuelo}")
    filas = filas_csv(raiz)
    verificar("normal: CSV con cabecera exacta y una fila",
              filas[0] == CABECERA and len(filas) == 2 and filas[1][:4] == ["prueba", "1", "4", "8"]
              and float(filas[1][4]) > 0, str(filas))
    verificar("normal: el resumen informa throughput", "throughput" in r.stdout)
    # La fila también sale por el log (un pod de Job terminado solo se lee con `kubectl logs`).
    lineas = [l.split("FILA_CSV ", 1)[1] for l in r.stdout.splitlines() if "FILA_CSV " in l]
    verificar("normal: el log repite la fila del CSV con el prefijo FILA_CSV",
              len(lineas) == 1 and lineas[0] == ",".join(filas[1]), str(lineas))
    lanzar(t.url, raiz)
    filas = filas_csv(raiz)
    verificar("normal: segunda ejecución anexa sin repetir cabecera",
              len(filas) == 3 and filas.count(CABECERA) == 1)
    t.shutdown()

    # 2b. TRABAJADORES explícito (el valor que se usa detrás de un Service ClusterIP, donde
    # el DNS devuelve una sola IP virtual) y `auto` (una dirección en este caso)
    for valor, esperado in (("3", "3"), ("auto", "1")):
        raiz = base / f"etiqueta-{valor}"
        t = Trabajador()
        r = lanzar(t.url, raiz, TRABAJADORES=valor)
        filas = filas_csv(raiz)
        verificar(f"TRABAJADORES={valor}: la fila declara {esperado} trabajador(es)",
                  r.returncode == 0 and filas[1][1] == esperado, str(filas))
        t.shutdown()

    # 3. Reintento ante 503 transitorio
    raiz = base / "reintento"
    t = Trabajador(fallos_iniciales=1)
    r = lanzar(t.url, raiz)
    verificar("reintento: éxito con 9 peticiones (1 reintentada)", r.returncode == 0 and t.peticiones == 9,
              f"peticiones={t.peticiones}")
    t.shutdown()

    # 4. Error determinista (400): exit 1, sin fila en el CSV
    raiz = base / "error400"
    t = Trabajador(estado_error=400)
    r = lanzar(t.url, raiz, FILTROS="gris,noexiste")
    verificar("400: exit 1 y sin CSV", r.returncode == 1 and not (raiz / "servicio.csv").exists())
    verificar("400: sin reintentos (8 peticiones)", t.peticiones == 8, f"peticiones={t.peticiones}")
    t.shutdown()

    # 5. Lote existente: PREPARAR_LOTE=auto no genera nada
    raiz = base / "existente"
    (raiz / "entrada").mkdir(parents=True)
    for i in range(3):
        (raiz / "entrada" / f"foto_{i}.ppm").write_bytes(b"P6\n8 8\n255\n" + bytes(8 * 8 * 3))
    t = Trabajador()
    r = lanzar(t.url, raiz)
    verificar("existente: usa las 3 imágenes y no genera", r.returncode == 0
              and len(list((raiz / "entrada").glob("*.ppm"))) == 3 and filas_csv(raiz)[1][3] == "3")
    t.shutdown()

    # 6. Trabajador inalcanzable: falla con claridad
    raiz = base / "caido"
    t = Trabajador()
    url = t.url
    t.shutdown()
    t.server_close()
    r = lanzar(url, raiz, ESPERA_LISTO_S="1")
    verificar("inalcanzable: exit 1 y mensaje", r.returncode == 1 and "no está listo" in r.stdout)

    # 7. Configuración inválida
    r = lanzar("http://127.0.0.1:1", base / "cfg", CONCURRENCIA="0")
    verificar("configuración inválida: exit 2", r.returncode == 2)

print("\n" + ("TODO OK" if fallos == 0 else f"{fallos} prueba(s) fallaron"))
sys.exit(1 if fallos else 0)