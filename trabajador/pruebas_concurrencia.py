"""Pruebas del límite de procesos simultáneos por réplica (MAX_EN_VUELO).

Levanta el servidor con un motor simulado que tarda RETARDO segundos y cuenta
cuántas copias de sí mismo corren a la vez. No necesita el motor real.

Uso: python trabajador/pruebas_concurrencia.py
"""
import http.client
import os
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SERVIDOR = Path(__file__).with_name("servidor.py")
RETARDO = 0.4
IMAGEN = b"P5\n1 1\n255\n\x80"
fallos = 0

# Motor simulado: registra su entrada y salida en un directorio de marcas para
# poder medir el máximo de procesos simultáneos, espera y devuelve la entrada.
MOTOR_FALSO = f"""#!/usr/bin/env python3
import os, sys, time
if sys.argv[1:] == ["--salud"]:
    print("motor ok hilos=" + os.environ.get("OMP_NUM_THREADS", "1"))
    sys.exit(0)
marcas = os.environ["MARCAS"]
propia = os.path.join(marcas, str(os.getpid()))
open(propia, "w").close()
activos = len(os.listdir(marcas))
with open(os.path.join(os.path.dirname(marcas), "maximo"), "a") as f:
    f.write(f"{{activos}}\\n")
time.sleep({RETARDO})
datos = sys.stdin.buffer.read()
os.remove(propia)
sys.stdout.buffer.write(datos)
"""


def verificar(nombre, condicion, detalle=""):
    global fallos
    print("OK   " if condicion else "FALLA", nombre, detalle)
    if not condicion:
        fallos += 1


def puerto_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pedir(puerto):
    con = http.client.HTTPConnection("127.0.0.1", puerto, timeout=30)
    try:
        con.request("POST", "/procesar?filtros=caja", body=IMAGEN,
                    headers={"Content-Type": "application/octet-stream"})
        r = con.getresponse()
        r.read()
        return r.status, r.getheader("Retry-After")
    finally:
        con.close()


def escenario(nombre, max_en_vuelo, espera_cola, peticiones):
    """Lanza `peticiones` POST a la vez y devuelve (estados, segundos, máximo simultáneo)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        motor = tmp / "motor"
        motor.write_text(MOTOR_FALSO)
        motor.chmod(0o755)
        (tmp / "marcas").mkdir()
        puerto = puerto_libre()
        entorno = dict(os.environ, MOTOR_BIN=str(motor), PUERTO=str(puerto),
                       MARCAS=str(tmp / "marcas"), MAX_EN_VUELO=str(max_en_vuelo),
                       ESPERA_COLA_S=str(espera_cola), OMP_NUM_THREADS="2")
        servidor = subprocess.Popen([sys.executable, str(SERVIDOR)], env=entorno,
                                    stderr=subprocess.DEVNULL)
        try:
            limite = time.monotonic() + 10
            while True:
                try:
                    socket.create_connection(("127.0.0.1", puerto), timeout=1).close()
                    break
                except OSError:
                    if time.monotonic() > limite:
                        raise
                    time.sleep(0.05)
            inicio = time.perf_counter()
            with ThreadPoolExecutor(peticiones) as pool:
                respuestas = list(pool.map(lambda _: pedir(puerto), range(peticiones)))
            segundos = time.perf_counter() - inicio
        finally:
            servidor.terminate()
            servidor.wait()
        archivo = tmp / "maximo"
        maximo = max(map(int, archivo.read_text().split())) if archivo.exists() else 0
    print(f"      {nombre}: {segundos:.2f} s, máximo simultáneo {maximo}, "
          f"estados {sorted(s for s, _ in respuestas)}")
    return respuestas, segundos, maximo


# Con un cupo, cuatro peticiones se serializan: nunca hay dos motores a la vez.
resp, seg, maximo = escenario("MAX_EN_VUELO=1", 1, 30, 4)
verificar("cupo 1: todas responden 200", all(s == 200 for s, _ in resp))
verificar("cupo 1: nunca más de un motor a la vez", maximo == 1, f"máximo={maximo}")
verificar("cupo 1: el lote tarda al menos 4 x retardo", seg >= 4 * RETARDO * 0.95, f"{seg:.2f} s")

# Con cuatro cupos, las cuatro corren en paralelo.
resp, seg, maximo = escenario("MAX_EN_VUELO=4", 4, 30, 4)
verificar("cupo 4: todas responden 200", all(s == 200 for s, _ in resp))
verificar("cupo 4: hay motores simultáneos", maximo >= 2, f"máximo={maximo}")
verificar("cupo 4: el lote tarda menos que serializado", seg < 4 * RETARDO * 0.9, f"{seg:.2f} s")

# Con un cupo y una espera menor que el retardo, las que no alcanzan cupo
# reciben 503 con Retry-After (el despachador las reintenta).
resp, seg, maximo = escenario("MAX_EN_VUELO=1, ESPERA_COLA_S=0.1", 1, 0.1, 3)
estados = [s for s, _ in resp]
verificar("espera agotada: una 200 y el resto 503",
          estados.count(200) == 1 and estados.count(503) == 2, f"{sorted(estados)}")
verificar("espera agotada: 503 con Retry-After",
          all(r == "1" for s, r in resp if s == 503))

print("\nTODO OK" if fallos == 0 else f"\n{fallos} FALLA(S)")
sys.exit(1 if fallos else 0)
