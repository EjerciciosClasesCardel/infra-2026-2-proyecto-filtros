"""Invocación del motor C++ desde Python.

Única responsabilidad: ejecutar el binario `motor` con la imagen por stdin y
leer el resultado por stdout. No toca disco (sin archivos temporales), no
guarda estado entre llamadas y no procesa píxeles: todo el cálculo ocurre en
el binario C++.
"""
import functools
import os
import re
import subprocess
import time
from dataclasses import dataclass

RUTA_MOTOR = os.environ.get("MOTOR_BIN", "/usr/local/bin/motor")
TIEMPO_MAX_S = float(os.environ.get("MOTOR_TIMEOUT_S", "60"))
MAX_LONG_FILTROS = 256

# Solo forma sintáctica (lista de nombres separados por comas). La validez de
# cada filtro y de su orden la decide el motor, que es la fuente de verdad.
_FORMA_FILTROS = re.compile(r"^[a-z_]+(,[a-z_]+)*$")
_MAGIA_PNM = (b"P5", b"P6")
_HILOS = re.compile(r"\bhilos=(\d+)\b")


class ErrorEntrada(Exception):
    """Entrada inválida: filtros mal formados, imagen inválida o rechazada por el motor (HTTP 400)."""


class ErrorMotor(Exception):
    """Fallo interno del motor: señal, código inesperado o sin salida (HTTP 500)."""


class ErrorTiempoAgotado(ErrorMotor):
    """El motor superó MOTOR_TIMEOUT_S (HTTP 504)."""


class MotorNoDisponible(ErrorMotor):
    """El binario no existe, no es ejecutable o `--salud` falla (HTTP 503)."""


@dataclass(frozen=True)
class Resultado:
    imagen: bytes
    tiempo_ms: float  # alrededor de la ejecución del motor (incluye arranque y pipes)
    hilos: int        # hilos OpenMP con los que corre el motor


def salud() -> str:
    """Ejecuta `motor --salud` y devuelve p. ej. 'motor ok hilos=8'."""
    if not os.access(RUTA_MOTOR, os.X_OK):
        raise MotorNoDisponible(f"el motor no existe o no es ejecutable: {RUTA_MOTOR}")
    try:
        proceso = subprocess.run(
            [RUTA_MOTOR, "--salud"], capture_output=True, timeout=5, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise MotorNoDisponible("motor --salud no respondió en 5 s") from exc
    except OSError as exc:
        raise MotorNoDisponible(f"no se pudo lanzar el motor: {exc}") from exc
    if proceso.returncode != 0:
        raise MotorNoDisponible("motor --salud devolvió un código distinto de 0")
    return proceso.stdout.decode("utf-8", "replace").strip()


@functools.lru_cache(maxsize=1)
def hilos_motor() -> int:
    """Hilos del motor según `--salud`. Es constante del proceso (depende del entorno), no estado de petición."""
    coincidencia = _HILOS.search(salud())
    if coincidencia is None:
        raise ErrorMotor("no se pudo leer 'hilos=<N>' de la salida de --salud")
    return int(coincidencia.group(1))


def _validar_filtros(filtros: str) -> None:
    if len(filtros) > MAX_LONG_FILTROS or not _FORMA_FILTROS.match(filtros):
        raise ErrorEntrada(
            "cadena de filtros mal formada: use nombres separados por comas, "
            "sin espacios (ejemplo: gris,gaussiano,sobel,otsu)"
        )


def ejecutar(imagen: bytes, filtros: str) -> Resultado:
    """Aplica `filtros` a `imagen` (PPM P6 o PGM P5) y devuelve la imagen resultante."""
    _validar_filtros(filtros)
    if imagen[:2] not in _MAGIA_PNM:
        raise ErrorEntrada("la imagen no es PPM P6 ni PGM P5 (número mágico inválido)")
    hilos = hilos_motor()  # fuera de la medición: la primera llamada lanza --salud

    inicio = time.perf_counter()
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
        raise ErrorTiempoAgotado(f"el motor superó {TIEMPO_MAX_S:g} s") from exc
    except OSError as exc:
        raise MotorNoDisponible(f"no se pudo lanzar el motor: {exc}") from exc
    tiempo_ms = (time.perf_counter() - inicio) * 1000.0

    if proceso.returncode != 0:
        motivo = proceso.stderr.decode("utf-8", "replace").strip()
        # El motor devuelve 1 cuando rechaza la entrada y explica el motivo en stderr.
        if proceso.returncode == 1 and motivo:
            raise ErrorEntrada(motivo[:500])
        raise ErrorMotor(motivo[:500] or f"el motor terminó con código {proceso.returncode}")
    if not proceso.stdout:
        raise ErrorMotor("el motor no produjo salida")
    return Resultado(imagen=proceso.stdout, tiempo_ms=tiempo_ms, hilos=hilos)