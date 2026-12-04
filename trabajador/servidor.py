"""Capa HTTP delgada del trabajador (esqueleto del punto 5.1).

Este commit solo fija la arquitectura del componente. El contrato completo de
POST /procesar (formato de la petición, códigos de error, cabeceras) se
define e implementa en el punto 5.2.
"""
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import motor_cli

PUERTO = int(os.environ.get("PUERTO", "8000"))


class Manejador(BaseHTTPRequestHandler):
    server_version = "TrabajadorIPD/0.1"

    def _responder(self, codigo: int, cuerpo: bytes,
                   tipo: str = "text/plain; charset=utf-8") -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self) -> None:
        if self.path == "/salud":
            try:
                estado = motor_cli.salud()
            except motor_cli.ErrorMotor as error:
                self._responder(503, f"{error}\n".encode())
                return
            self._responder(200, f"{estado}\n".encode())
            return
        self._responder(404, b"ruta no encontrada\n")

    def do_POST(self) -> None:
        if self.path == "/procesar":
            # TODO(5.2): leer el cuerpo (imagen) y los filtros según el
            # contrato, llamar a motor_cli.ejecutar(...), devolver la imagen
            # y traducir ErrorEntrada -> 400, ErrorMotor -> 422/500.
            self.close_connection = True  # no se leyó el cuerpo de la petición
            self._responder(501, b"pendiente: contrato HTTP en el punto 5.2\n")
            return
        self._responder(404, b"ruta no encontrada\n")

    def log_message(self, formato: str, *args) -> None:
        sys.stderr.write("trabajador: " + (formato % args) + "\n")


def main() -> None:
    servidor = ThreadingHTTPServer(("0.0.0.0", PUERTO), Manejador)
    print(f"trabajador escuchando en :{PUERTO}", file=sys.stderr, flush=True)
    servidor.serve_forever()


if __name__ == "__main__":
    main()