"""Invocación del motor C++ desde Python.

Única responsabilidad: ejecutar el binario `motor` con la imagen por stdin y
leer el resultado por stdout. No toca disco (sin archivos temporales), no
guarda estado entre llamadas y no procesa píxeles: todo el cálculo ocurre en
el binario C++.
"""
import os
import re
import subprocess

RUTA_MOTOR = os.environ.get("MOTOR_BIN", "/usr/local/bin/motor")
TIEMPO_MAX_S = float(os.environ.get("MOTOR_TIMEOUT_S", "60"))

# Solo forma sintáctica (lista de nombres separados por comas). La validez de
# cada filtro y de su orden la decide el motor, que es la fuente de verdad.
_FORMA_FILTROS = re.compile(r"^[a-z_]+(,[a-z_]+)*$")


class ErrorEntrada(Exception):
    """La cadena de filtros está mal formada (candidato a HTTP 400 en 5.2)."""


class ErrorMotor(Exception):
    """El motor falló, expiró o no produjo salida (candidato a 422/500 en 5.2)."""


def ejecutar(imagen: bytes, filtros: str) -> bytes:
    """Aplica `filtros` a `imagen` (PPM P6 o PGM P5) y devuelve la imagen resultante."""
    if not _FORMA_FILTROS.match(filtros):
        raise ErrorEntrada(f"cadena de filtros mal formada: {filtros!r}")
    try:
        # Lista de argumentos, sin shell: no hay inyección de comandos.
        proceso = subprocess.run(
            [RUTA_MOTOR, filtros, "-", "-"],
            input=imagen,
            capture_output=True,
            timeout=TIEMPO_MAX_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ErrorMotor(f"el motor superó {TIEMPO_MAX_S} s") from exc
    except OSError as exc:
        raise ErrorMotor(f"no se pudo lanzar el motor: {exc}") from exc

    if proceso.returncode != 0:
        motivo = proceso.stderr.decode("utf-8", "replace").strip()
        raise ErrorMotor(motivo or f"el motor terminó con código {proceso.returncode}")
    if not proceso.stdout:
        raise ErrorMotor("el motor no produjo salida")
    return proceso.stdout


def salud() -> str:
    """Ejecuta `motor --salud` y devuelve p. ej. 'motor ok hilos=8'."""
    try:
        proceso = subprocess.run(
            [RUTA_MOTOR, "--salud"], capture_output=True, timeout=5, check=False
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise ErrorMotor(f"el motor no responde: {exc}") from exc
    if proceso.returncode != 0:
        raise ErrorMotor("motor --salud devolvió un código distinto de 0")
    return proceso.stdout.decode("utf-8", "replace").strip()