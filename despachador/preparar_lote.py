import os
import subprocess
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


def preparar_lote(raiz: Path, generador: str) -> None:
    entrada = raiz / "entrada"
    entrada.mkdir(parents=True, exist_ok=True)
    (raiz / "salida").mkdir(parents=True, exist_ok=True)
    (raiz / "mediciones").mkdir(parents=True, exist_ok=True)
    nombres = {f"imagen_{i:02d}.ppm" for i in range(1, 65)}
    adicionales = [p.name for p in entrada.iterdir()
                   if p.is_file() and p.suffix.lower() in {".ppm", ".pgm", ".pnm"}
                   and p.name not in nombres]
    if adicionales:
        raise RuntimeError(f"El lote contiene imágenes adicionales: {adicionales}")
    for nombre in sorted(nombres):
        destino = entrada / nombre
        temporal = entrada / (nombre + ".tmp")
        subprocess.run([generador, str(temporal), "1024", "1024"],
                       check=True, stdout=subprocess.DEVNULL)
        temporal.replace(destino)
    print("Lote preparado: 64 imágenes de 1024x1024", flush=True)


def esperar_trabajador(url: str) -> None:
    limite = time.monotonic() + 180
    while time.monotonic() < limite:
        try:
            with urlopen(url.rstrip("/") + "/readyz", timeout=3) as respuesta:
                if respuesta.status == 200:
                    print("Trabajador disponible", flush=True)
                    return
        except (URLError, TimeoutError, OSError):
            pass
        time.sleep(2)
    raise RuntimeError("El trabajador no estuvo listo en 180 segundos")


if __name__ == "__main__":
    preparar_lote(Path("/datos"), "/usr/local/bin/generar")
    esperar_trabajador(os.environ.get("URL_TRABAJADOR", "http://trabajador:8000"))
