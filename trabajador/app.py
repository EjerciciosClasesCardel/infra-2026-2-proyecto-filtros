import os
import subprocess
import tempfile
import time

from flask import Flask, jsonify, request,Response

app = Flask(__name__)

MOTOR = "/usr/local/bin/motor"

FILTROS_VALIDOS = {
    "gris",
    "caja",
    "gaussiano",
    "sobel",
    "otsu",
    "ecualizar"
}

@app.route("/healthz", methods=["GET"])
def health():
    return jsonify({"estado": "activo"}), 200

@app.route("/readyz", methods=["GET"])
def ready():
    try:
        if not os.path.isfile(MOTOR) or not os.access(MOTOR, os.X_OK):
            return jsonify({"estado": "no listo"}), 503

        # Comprueba que el motor puede iniciarse y responder
        resultado = subprocess.run(
            [MOTOR],
            capture_output=True,
            text=True,
            timeout=5
        )

        # El motor devuelve código 2 cuando muestra su uso sin argumentos
        if resultado.returncode != 2 or "uso:" not in resultado.stderr:
            return jsonify({"estado": "no listo"}), 503

        return jsonify({"estado": "listo"}), 200

    except (OSError, subprocess.TimeoutExpired):
        return jsonify({"estado": "no listo"}), 503


@app.route("/procesar", methods=["POST"])
def procesar():

    # Validar el tipo de contenido
    if request.mimetype != "application/octet-stream":
        return jsonify({
            "error": "El contenido debe ser application/octet-stream"}), 415

    # Obtener y validar los filtros
    cadena_filtros = request.args.get("filtros", "")

    filtros = [
        filtro.strip()
        for filtro in cadena_filtros.split(",")
        if filtro.strip()
    ]

    if not filtros:
        return jsonify ({"error": "Debe indicar los filtros"}), 400

    desconocidos = set(filtros) - FILTROS_VALIDOS

    if desconocidos:
        return jsonify({
            "error": "Filtros desconocidos",
            "filtros": sorted(desconocidos)
        }), 400

    # Obtener la imagen binaria
    imagen = request.get_data(cache=False)

    if not imagen:
        return jsonify({"error": "La imagen esta vacía"}), 400

    # Configurar los hilos de OpenMP
    try:
        hilos = max(1, int(os.environ.get("OMP_NUM_THREADS", "1")))
    except ValueError:
        hilos = 1

    entorno = os.environ.copy()
    entorno["OMP_NUM_THREADS"] = str(hilos)

    # Crear archivos temporales y ejecutar el motor
    try:
        with tempfile.TemporaryDirectory() as carpeta:

            entrada = os.path.join(carpeta, "entrada.pnm")
            salida = os.path.join(carpeta, "salida.pnm")

            with open(entrada, "wb") as archivo:
                archivo.write(imagen)

            inicio = time.perf_counter()

            resultado = subprocess.run(
                [MOTOR, ",".join(filtros), entrada, salida], capture_output=True, env=entorno, timeout=120)

            tiempo_ms = (time.perf_counter() - inicio) * 1000

            if resultado.returncode != 0:
                motivo = resultado.stderr.decode("utf-8", errors="replace").strip()
                app.logger.error("motor falló (código %s): %s", resultado.returncode, motivo)
                estado = 400 if resultado.returncode == 1 else 500
                return jsonify({"error": motivo or "Error al procesar la imagen"}), estado

            with open(salida, "rb") as archivo:
                imagen_procesada = archivo.read()

        # Devolver la imagen procesada
        respuesta = Response(imagen_procesada, status=200, mimetype="application/octet-stream")

        respuesta.headers["X-Tiempo-Ms"] = f"{tiempo_ms:.2f}"
        respuesta.headers["X-Hilos"] = str(hilos)

        return respuesta

    except subprocess.TimeoutExpired:
        return jsonify({"error": "Tiempo de procesamiento agotado"}), 504

    except (OSError, ValueError):
        return jsonify({"error": "Error al ejecutar el motor"}), 400


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)