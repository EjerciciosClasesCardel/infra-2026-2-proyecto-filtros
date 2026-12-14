import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from flask import Flask, Response, request


app = Flask(__name__)
MOTOR_LOCAL = Path(__file__).resolve().parents[1] / "motor/motor"
MOTOR = Path(os.environ.get("RUTA_MOTOR", MOTOR_LOCAL)).resolve()
FILTROS = {"gris", "gaussiano", "sobel", "otsu", "ecualizacion", "caja"}
PPM = re.compile(rb"(?:\s|#[^\n]*\n)*P6(?=\s)")


def ejecutar_motor(imagen, filtros, hilos, timeout):
    entorno = dict(os.environ, OMP_NUM_THREADS=str(hilos), OMP_DYNAMIC="FALSE")
    with TemporaryDirectory(prefix="trabajador-") as temporal:
        entrada = Path(temporal) / "entrada.pnm"
        salida = Path(temporal) / "salida.pgm"
        entrada.write_bytes(imagen)
        inicio = perf_counter()
        proceso = subprocess.run(
            [str(MOTOR), filtros, str(entrada), str(salida)],
            env=entorno,
            capture_output=True,
            timeout=timeout,
        )
        milisegundos = (perf_counter() - inicio) * 1000
        resultado = salida.read_bytes() if proceso.returncode == 0 else b""
    return proceso, resultado, milisegundos


@app.get("/healthz")
def healthz():
    return "ok\n"


@app.get("/readyz")
def readyz():
    if MOTOR.is_file() and os.access(MOTOR, os.X_OK):
        try:
            _, resultado, _ = ejecutar_motor(b"P6\n1 1\n255\n\x00\x00\x00", "gris", 1, 2)
            if resultado == b"P5\n1 1\n255\n\x00":
                return "ok\n"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "motor no disponible\n", 503


def leer_solicitud():
    filtros = request.args.get("filtros", "").split(",")
    if any(filtro not in FILTROS for filtro in filtros):
        return filtros, b"", ("filtros vacíos o desconocidos\n", 400)

    imagen = request.get_data(cache=False)
    error = None
    if not imagen:
        error = ("falta el cuerpo de la imagen\n", 400)
    elif request.mimetype != "application/octet-stream":
        error = ("se requiere application/octet-stream\n", 415)
    return filtros, imagen, error


def responder_motor(proceso, resultado, milisegundos, hilos):
    if proceso.returncode == 1:
        motivo = proceso.stderr.decode("utf-8", errors="replace").strip()
        return Response(motivo + "\n", status=400, mimetype="text/plain")
    if proceso.returncode != 0 or not resultado.startswith(b"P5\n"):
        app.logger.error("Respuesta inesperada del motor, código %s", proceso.returncode)
        return "error del motor\n", 500

    return Response(
        resultado,
        mimetype="application/octet-stream",
        headers={"X-Tiempo-Ms": f"{milisegundos:.3f}", "X-Hilos": str(hilos)},
    )


@app.post("/procesar")
def procesar():
    filtros, imagen, error = leer_solicitud()
    if error is not None:
        return error

    if "gris" not in filtros and PPM.match(imagen):
        filtros.append("gris")

    try:
        hilos = int(os.environ.get("OMP_NUM_THREADS", "1"))
        limite = int(os.environ.get("OMP_THREAD_LIMIT", str(hilos)))
        if min(hilos, limite) < 1:
            raise ValueError("se requieren cantidades de hilos positivas")
        hilos = min(hilos, limite)
        proceso, resultado, milisegundos = ejecutar_motor(
            imagen, ",".join(filtros), hilos, 60
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        app.logger.exception("Falló la ejecución del motor")
        return "motor no disponible\n", 503

    return responder_motor(proceso, resultado, milisegundos, hilos)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)