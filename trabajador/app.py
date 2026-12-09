import os
import subprocess
import tempfile
import time

from flask import Flask, Response, request

app = Flask(__name__)

MOTOR = os.environ.get("MOTOR", "/app/motor")
FILTROS_VALIDOS = {"gris", "caja", "gaussiano", "sobel", "otsu"}


@app.post("/procesar")
def procesar():
    cadena = request.args.get("filtros", "")
    filtros = [f for f in cadena.split(",") if f]
    if not filtros:
        return Response("falta el parametro filtros\n", status=400)
    desconocidos = [f for f in filtros if f not in FILTROS_VALIDOS]
    if desconocidos:
        return Response(f"filtro desconocido: {desconocidos[0]}\n", status=400)

    datos = request.get_data()
    if not datos:
        return Response("cuerpo vacio\n", status=400)

    with tempfile.TemporaryDirectory() as tmp:
        entrada = os.path.join(tmp, "entrada")
        salida = os.path.join(tmp, "salida")
        with open(entrada, "wb") as f:
            f.write(datos)

        inicio = time.perf_counter()
        r = subprocess.run([MOTOR, ",".join(filtros), entrada, salida],
                           capture_output=True)
        ms = (time.perf_counter() - inicio) * 1000

        if r.returncode != 0:
            return Response(r.stderr, status=400)

        with open(salida, "rb") as f:
            resultado = f.read()

    return Response(resultado, mimetype="application/octet-stream",
                    headers={"X-Tiempo-Ms": f"{ms:.0f}",
                             "X-Hilos": os.environ.get("OMP_NUM_THREADS", "1")})


@app.get("/healthz")
def healthz():
    return "ok\n", 200


@app.get("/readyz")
def readyz():
    if not os.access(MOTOR, os.X_OK):
        return "motor no encontrado\n", 503
    # Sin argumentos el motor imprime el uso y sale con 2: eso prueba que arranca.
    r = subprocess.run([MOTOR], capture_output=True)
    if r.returncode != 2:
        return "motor no responde\n", 503
    return "ok\n", 200