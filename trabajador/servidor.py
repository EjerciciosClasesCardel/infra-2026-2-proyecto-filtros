"""Capa HTTP delgada del trabajador (contrato del punto 5.2).

Rutas:
  POST /procesar?filtros=<f1,f2,...>   cuerpo: imagen cruda (application/octet-stream)
  GET  /healthz                        liveness: el proceso está vivo
  GET  /readyz                         readiness: el motor está presente y responde
  GET  /salud                          alias obsoleto de /readyz (compatibilidad con 5.1)

Sin estado: la imagen vive solo en memoria durante la petición.

Presupuesto de CPU por réplica: cada réplica ejecuta a lo sumo MAX_EN_VUELO
procesos del motor a la vez, cada uno con OMP_NUM_THREADS hilos. Las peticiones
que llegan con los cupos ocupados esperan hasta ESPERA_COLA_S segundos; si no
se libera un cupo en ese tiempo responden 503 con Retry-After.
"""
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import motor_cli

PUERTO = int(os.environ.get("PUERTO", "8000"))
MAX_IMAGEN_BYTES = int(os.environ.get("MAX_IMAGEN_BYTES", str(64 * 1024 * 1024)))

def _entero_positivo(nombre: str, defecto: int) -> int:
    valor = int(os.environ.get(nombre, str(defecto)))
    if valor < 1:
        raise SystemExit(f"{nombre} debe ser >= 1, no {valor}")
    return valor


# m: procesos del motor simultáneos por réplica (ver docs/01-arquitectura.md §5).
MAX_EN_VUELO = _entero_positivo("MAX_EN_VUELO", 1)
ESPERA_COLA_S = float(os.environ.get("ESPERA_COLA_S", "30"))
_CUPOS = threading.BoundedSemaphore(MAX_EN_VUELO)

TIPO_BINARIO = "application/octet-stream"
TIPO_TEXTO = "text/plain; charset=utf-8"


class SolicitudRechazada(Exception):
    """Respuesta de error con código HTTP y mensaje de texto."""

    def __init__(self, codigo: int, mensaje: str, cerrar: bool = False,
                 cabeceras: dict | None = None) -> None:
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje
        self.cerrar = cerrar  # True si el cuerpo de la petición quedó sin leer
        self.cabeceras = cabeceras or {}


class Manejador(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive: el despachador reutiliza conexiones
    server_version = "TrabajadorIPD/0.2"
    timeout = 30  # segundos sin actividad antes de abandonar el socket

    # ---------- utilidades ----------
    def _responder(self, codigo: int, cuerpo: bytes, tipo: str = TIPO_TEXTO,
                   cabeceras: dict | None = None) -> None:
        try:
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            for nombre, valor in (cabeceras or {}).items():
                self.send_header(nombre, valor)
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(cuerpo)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _despachar(self, metodo: str) -> None:
        ruta = urlsplit(self.path)
        rutas = {
            "/procesar": ("POST", self._procesar),
            "/healthz": ("GET", self._healthz),
            "/readyz": ("GET", self._readyz),
            "/salud": ("GET", self._readyz),  # alias obsoleto de 5.1
        }
        try:
            entrada = rutas.get(ruta.path)
            sin_leer = metodo == "POST"
            if entrada is None:
                raise SolicitudRechazada(404, "ruta no encontrada", cerrar=sin_leer)
            permitido, funcion = entrada
            if metodo != permitido:
                raise SolicitudRechazada(
                    405, f"método no permitido: use {permitido}",
                    cerrar=sin_leer, cabeceras={"Allow": permitido})
            funcion(ruta.query)
        except SolicitudRechazada as error:
            if error.cerrar:
                self.close_connection = True
            self._responder(error.codigo, f"{error.mensaje}\n".encode(),
                            cabeceras=error.cabeceras)

    # ---------- sondas ----------
    def _healthz(self, _consulta: str) -> None:
        self._responder(200, b"vivo\n")

    def _readyz(self, _consulta: str) -> None:
        try:
            estado = motor_cli.salud()
        except motor_cli.ErrorMotor as error:
            raise SolicitudRechazada(503, f"no listo: {error}") from error
        self._responder(200, f"listo: {estado}\n".encode())

    # ---------- POST /procesar ----------
    @staticmethod
    def _leer_filtros(consulta: str) -> str:
        try:
            params = parse_qs(consulta, keep_blank_values=True, max_num_fields=10)
        except ValueError:
            raise SolicitudRechazada(400, "consulta mal formada", cerrar=True)
        if "filtros" not in params:
            raise SolicitudRechazada(
                400, "falta el parámetro 'filtros' (ejemplo: /procesar?filtros=gris,gaussiano)",
                cerrar=True)
        desconocidos = sorted(set(params) - {"filtros"})
        if desconocidos:
            raise SolicitudRechazada(
                400, f"parámetro desconocido: {desconocidos[0][:40]!r}", cerrar=True)
        valores = params["filtros"]
        if len(valores) != 1:
            raise SolicitudRechazada(
                400, "el parámetro 'filtros' debe aparecer una sola vez", cerrar=True)
        if not valores[0]:
            raise SolicitudRechazada(400, "el parámetro 'filtros' está vacío", cerrar=True)
        return valores[0]

    def _leer_cuerpo(self) -> bytes:
        tipo = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if tipo != TIPO_BINARIO:
            raise SolicitudRechazada(415, f"Content-Type debe ser {TIPO_BINARIO}", cerrar=True)
        if self.headers.get("Transfer-Encoding") is not None:
            raise SolicitudRechazada(
                411, "se requiere Content-Length; no se admite Transfer-Encoding", cerrar=True)
        valores = self.headers.get_all("Content-Length") or []
        if not valores:
            raise SolicitudRechazada(411, "se requiere Content-Length", cerrar=True)
        if len(valores) > 1:
            raise SolicitudRechazada(400, "Content-Length repetido", cerrar=True)
        texto = valores[0].strip()
        if not (texto.isascii() and texto.isdigit()):
            raise SolicitudRechazada(400, "Content-Length inválido", cerrar=True)
        if len(texto) > 18 or int(texto) > MAX_IMAGEN_BYTES:
            raise SolicitudRechazada(
                413, f"la imagen supera el máximo de {MAX_IMAGEN_BYTES} bytes", cerrar=True)
        n = int(texto)
        if n == 0:
            raise SolicitudRechazada(
                400, "cuerpo vacío: se esperaba una imagen PPM P6 o PGM P5", cerrar=True)
        try:
            datos = self.rfile.read(n)  # exactamente Content-Length bytes
        except OSError:
            raise SolicitudRechazada(408, "tiempo agotado leyendo el cuerpo", cerrar=True)
        if len(datos) != n:
            raise SolicitudRechazada(
                400, f"cuerpo incompleto: {len(datos)} de {n} bytes", cerrar=True)
        return datos

    def _procesar(self, consulta: str) -> None:
        filtros = self._leer_filtros(consulta)
        imagen = self._leer_cuerpo()
        # El cuerpo ya se leyó completo, así que un 503 aquí deja la conexión
        # en un estado limpio y el despachador puede reintentar.
        if not _CUPOS.acquire(timeout=ESPERA_COLA_S):
            raise SolicitudRechazada(
                503, f"réplica ocupada: {MAX_EN_VUELO} imagen(es) en proceso tras "
                     f"{ESPERA_COLA_S:g} s de espera",
                cabeceras={"Retry-After": "1"})
        try:
            resultado = motor_cli.ejecutar(imagen, filtros)
        except motor_cli.ErrorEntrada as error:
            raise SolicitudRechazada(400, str(error)) from error
        except motor_cli.MotorNoDisponible as error:
            raise SolicitudRechazada(503, f"motor no disponible: {error}") from error
        except motor_cli.ErrorTiempoAgotado as error:
            raise SolicitudRechazada(504, str(error)) from error
        except motor_cli.ErrorMotor as error:
            raise SolicitudRechazada(500, f"fallo interno del motor: {error}") from error
        finally:
            _CUPOS.release()
        self._responder(
            200, resultado.imagen, TIPO_BINARIO,
            {"X-Tiempo-Ms": f"{resultado.tiempo_ms:.3f}", "X-Hilos": str(resultado.hilos)},
        )

    # ---------- verbos ----------
    def do_GET(self) -> None:
        self._despachar("GET")

    def do_POST(self) -> None:
        self._despachar("POST")

    def log_message(self, formato: str, *args) -> None:
        sys.stderr.write("trabajador: " + (formato % args) + "\n")


def main() -> None:
    try:
        hilos = motor_cli.hilos_motor()
        print(f"motor listo, hilos={hilos}", file=sys.stderr, flush=True)
    except motor_cli.ErrorMotor as error:
        print(f"aviso: motor no disponible al arrancar: {error}", file=sys.stderr, flush=True)
    servidor = ThreadingHTTPServer(("0.0.0.0", PUERTO), Manejador)
    print(f"trabajador escuchando en :{PUERTO} (MAX_EN_VUELO={MAX_EN_VUELO}, "
          f"ESPERA_COLA_S={ESPERA_COLA_S:g}, "
          f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS', 'sin fijar')})",
          file=sys.stderr, flush=True)
    servidor.serve_forever()


if __name__ == "__main__":
    main()