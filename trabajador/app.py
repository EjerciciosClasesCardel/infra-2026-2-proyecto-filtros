import os
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

MOTOR_PATH = "/app/motor/motor" # Ruta donde estará el binario en el contenedor

# Un solo motor a la vez por réplica. El servidor atiende cada conexión en su
# propio hilo para que las sondas respondan mientras se procesa una imagen.
CANDADO_MOTOR = threading.Lock()


def motor_responde():
    """Ejecuta el binario sin argumentos: debe imprimir el uso y salir con 2."""
    try:
        r = subprocess.run([MOTOR_PATH], capture_output=True, timeout=3)
        return r.returncode == 2
    except (OSError, subprocess.TimeoutExpired):
        return False


class TrabajadorHandler(BaseHTTPRequestHandler):
    
    def do_GET(self):
        if self.path == '/healthz':
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
        elif self.path == '/readyz':
            # Verifica que el binario del motor esté presente y responda
            if motor_responde():
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"READY")
            else:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"NOT READY")
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        parsed_path = urlparse(self.path)
        if parsed_path.path != '/procesar':
            self.send_response(404)
            self.end_headers()
            return

        query = parse_qs(parsed_path.query)
        filtros = query.get('filtros', [''])[0]
        
        if not filtros:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"Faltan los filtros en la URL")
            return

        # Leer el cuerpo de la petición (la imagen)
        content_length = int(self.headers.get('Content-Length', 0))
        imagen_bytes = self.rfile.read(content_length)

        # Guardar en archivos temporales
        with tempfile.NamedTemporaryFile(delete=False, suffix=".ppm") as f_in, \
             tempfile.NamedTemporaryFile(delete=False, suffix=".pgm") as f_out:
            f_in.write(imagen_bytes)
            ruta_in = f_in.name
            ruta_out = f_out.name

        try:
            # Ejecutar el motor C++
            hilos = os.environ.get("OMP_NUM_THREADS", "1")
            env = os.environ.copy()
            env["OMP_NUM_THREADS"] = hilos
            
            with CANDADO_MOTOR:
                inicio = time.perf_counter()
                resultado = subprocess.run(
                    [MOTOR_PATH, filtros, ruta_in, ruta_out],
                    capture_output=True, text=True, env=env
                )
                fin = time.perf_counter()
            tiempo_ms = int((fin - inicio) * 1000)

            if resultado.returncode != 0:
                # Error del motor (ej. filtro mal escrito o cadena inválida)
                self.send_response(400)
                self.end_headers()
                self.wfile.write(resultado.stderr.encode('utf-8'))
                return

            # Leer el resultado y devolverlo
            with open(ruta_out, 'rb') as f:
                imagen_out_bytes = f.read()

            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('X-Tiempo-Ms', str(tiempo_ms))
            self.send_header('X-Hilos', hilos)
            self.send_header('Content-Length', str(len(imagen_out_bytes)))
            self.end_headers()
            self.wfile.write(imagen_out_bytes)

        except Exception as e:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(str(e).encode('utf-8'))
        finally:
            os.remove(ruta_in)
            os.remove(ruta_out)

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 8000))
    server = ThreadingHTTPServer(('0.0.0.0', port), TrabajadorHandler)
    print(f"Trabajador escuchando en el puerto {port}")
    server.serve_forever()