"""Despachador del servicio (punto 5.3 · «Cómo se reparte el lote»).

Lee el lote del almacenamiento (único componente que lo monta), reparte las
imágenes entre los trabajadores con concurrencia configurable, escribe las
salidas y reporta el throughput. Solo usa la biblioteca estándar.

El despachador NO conoce cuántos trabajadores hay ni dónde están: envía todo
a URL_TRABAJADOR y la capa de red (DNS de Docker Compose o Service de
Kubernetes) elige la réplica. TRABAJADORES es solo una etiqueta del reporte;
con TRABAJADORES=auto la etiqueta se toma de cuántas direcciones distintas
resuelve el nombre del servicio (una por réplica en Compose), para que la
fila del CSV no dependa de repetir a mano el valor de --scale.
"""
from __future__ import annotations

import csv
import http.client
import logging
import os
import random
import shutil
import socket
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import quote, urlsplit

COLUMNAS_CSV = ["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"]
EXTENSIONES = {".ppm", ".pgm"}
TIPO_BINARIO = "application/octet-stream"
ESTADOS_REINTENTABLES = {502, 503, 504}
MODOS_PREPARACION = {"auto", "no", "solo"}

log = logging.getLogger("despachador")


class ErrorConfiguracion(Exception):
    """Variable de entorno inválida o archivo de reporte incompatible (salida 2)."""


class ErrorPeticion(Exception):
    """Una petición al trabajador no pudo completarse (salida 1)."""


class ErrorPreparacion(Exception):
    """No se pudo generar el lote de entrada (salida 1)."""


# ---------------------------------------------------------------- configuración
def _entero(nombre: str, defecto: int, minimo: int = 1) -> int:
    texto = os.environ.get(nombre, str(defecto)).strip()
    try:
        valor = int(texto)
    except ValueError:
        raise ErrorConfiguracion(f"{nombre} debe ser un entero, no {texto!r}") from None
    if valor < minimo:
        raise ErrorConfiguracion(f"{nombre} debe ser >= {minimo}, no {valor}")
    return valor


def _real(nombre: str, defecto: float, minimo: float = 0.0) -> float:
    texto = os.environ.get(nombre, str(defecto)).strip()
    try:
        valor = float(texto)
    except ValueError:
        raise ErrorConfiguracion(f"{nombre} debe ser un número, no {texto!r}") from None
    if valor < minimo:
        raise ErrorConfiguracion(f"{nombre} debe ser >= {minimo:g}, no {valor:g}")
    return valor


@dataclass(frozen=True)
class Config:
    host: str
    puerto: int
    prefijo: str
    url_trabajador: str
    concurrencia: int
    filtros: str
    dir_entrada: Path
    dir_salida: Path
    archivo_csv: Path
    entorno: str
    trabajadores: int
    trabajadores_auto: bool
    preparar_lote: str
    lote_imagenes: int
    lote_ancho: int
    lote_alto: int
    generar_bin: str | None
    reintentos: int
    pausa_reintento_s: float
    tiempo_peticion_s: float
    espera_listo_s: float

    @staticmethod
    def desde_entorno() -> "Config":
        url = os.environ.get("URL_TRABAJADOR", "http://trabajador:8000").strip()
        partes = urlsplit(url)
        if partes.scheme != "http" or not partes.hostname:
            raise ErrorConfiguracion(f"URL_TRABAJADOR debe ser http://host[:puerto], no {url!r}")
        try:
            puerto = partes.port or 80
        except ValueError:
            raise ErrorConfiguracion(f"puerto inválido en URL_TRABAJADOR: {url!r}") from None
        filtros = os.environ.get("FILTROS", "gris,gaussiano,sobel,otsu").strip()
        if not filtros:
            raise ErrorConfiguracion("FILTROS no puede estar vacío")
        trabajadores_auto = os.environ.get("TRABAJADORES", "").strip().lower() == "auto"
        modo = os.environ.get("PREPARAR_LOTE", "auto").strip().lower()
        if modo not in MODOS_PREPARACION:
            raise ErrorConfiguracion(
                f"PREPARAR_LOTE debe ser uno de {sorted(MODOS_PREPARACION)}, no {modo!r}")
        return Config(
            host=partes.hostname,
            puerto=puerto,
            prefijo=partes.path.rstrip("/"),
            url_trabajador=url,
            concurrencia=_entero("CONCURRENCIA", 4),
            filtros=filtros,
            dir_entrada=Path(os.environ.get("DIR_ENTRADA", "/datos/entrada")),
            dir_salida=Path(os.environ.get("DIR_SALIDA", "/datos/salida")),
            archivo_csv=Path(os.environ.get("ARCHIVO_MEDICIONES", "mediciones/servicio.csv")),
            entorno=os.environ.get("ENTORNO", "local").strip() or "local",
            trabajadores=1 if trabajadores_auto else _entero("TRABAJADORES", 1),
            trabajadores_auto=trabajadores_auto,
            preparar_lote=modo,
            lote_imagenes=_entero("LOTE_IMAGENES", 64),
            lote_ancho=_entero("LOTE_ANCHO", 1024),
            lote_alto=_entero("LOTE_ALTO", 1024),
            generar_bin=os.environ.get("GENERAR_BIN") or shutil.which("generar"),
            reintentos=_entero("REINTENTOS", 2, minimo=0),
            pausa_reintento_s=_real("PAUSA_REINTENTO_S", 0.5),
            tiempo_peticion_s=_real("TIEMPO_PETICION_S", 120.0, minimo=1.0),
            espera_listo_s=_real("ESPERA_LISTO_S", 30.0),
        )


# ---------------------------------------------------------------- lote de entrada
def listar_entrada(directorio: Path) -> list[Path]:
    """Imágenes .ppm/.pgm del directorio, ordenadas por nombre (ignora ocultos)."""
    if not directorio.is_dir():
        return []
    return sorted(
        p for p in directorio.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in EXTENSIONES
    )


def _generar_con_binario(binario: str, destino: Path, ancho: int, alto: int, semilla: int) -> None:
    subprocess.run(
        [binario, str(destino), str(ancho), str(alto), str(semilla)],
        check=True, capture_output=True, timeout=120,
    )


def _generar_con_python(destino: Path, ancho: int, alto: int, semilla: int) -> None:
    """PPM P6 válido y determinista (respaldo: no equivale al contenido de `generar`)."""
    azar = random.Random(semilla)
    with open(destino, "wb") as archivo:
        archivo.write(f"P6\n{ancho} {alto}\n255\n".encode("ascii"))
        archivo.write(azar.randbytes(ancho * alto * 3))


def preparar_lote(cfg: Config) -> None:
    """Genera img_0000.ppm … con semillas 0..N-1 sin sobrescribir lo existente.

    auto: solo si la entrada no tiene imágenes. solo: completa las que falten.
    no: no hace nada.
    """
    if cfg.preparar_lote == "no":
        return
    cfg.dir_entrada.mkdir(parents=True, exist_ok=True)
    existentes = listar_entrada(cfg.dir_entrada)
    if cfg.preparar_lote == "auto" and existentes:
        log.info("lote existente en %s: %d imágenes, no se genera nada",
                 cfg.dir_entrada, len(existentes))
        return

    origen = f"binario {cfg.generar_bin}" if cfg.generar_bin else "generador de respaldo en Python"
    log.info("preparando lote de %d imágenes %dx%d con %s",
             cfg.lote_imagenes, cfg.lote_ancho, cfg.lote_alto, origen)
    creadas = 0
    for semilla in range(cfg.lote_imagenes):
        destino = cfg.dir_entrada / f"img_{semilla:04d}.ppm"
        if destino.exists():
            continue
        temporal = cfg.dir_entrada / f".img_{semilla:04d}.tmp.ppm"  # oculto: no entra al lote
        try:
            if cfg.generar_bin:
                _generar_con_binario(cfg.generar_bin, temporal, cfg.lote_ancho, cfg.lote_alto, semilla)
            else:
                _generar_con_python(temporal, cfg.lote_ancho, cfg.lote_alto, semilla)
            os.replace(temporal, destino)
        except (OSError, subprocess.SubprocessError) as exc:
            temporal.unlink(missing_ok=True)
            detalle = getattr(exc, "stderr", b"") or b""
            raise ErrorPreparacion(
                f"no se pudo generar {destino.name}: {exc} {detalle.decode('utf-8', 'replace')[:200]}"
            ) from exc
        creadas += 1
    log.info("lote listo: %d imágenes creadas, %d ya existían", creadas, lote_previas(existentes))


def lote_previas(existentes: list[Path]) -> int:
    return len(existentes)


# ---------------------------------------------------------------- comunicación
def esperar_listo(cfg: Config) -> None:
    """Espera a que /readyz responda 200 (el trabajador puede arrancar después)."""
    limite = time.monotonic() + cfg.espera_listo_s
    ultimo = "sin respuesta"
    while True:
        conexion = http.client.HTTPConnection(cfg.host, cfg.puerto, timeout=5)
        try:
            conexion.request("GET", f"{cfg.prefijo}/readyz", headers={"Connection": "close"})
            respuesta = conexion.getresponse()
            respuesta.read()
            if respuesta.status == 200:
                return
            ultimo = f"HTTP {respuesta.status}"
        except (OSError, http.client.HTTPException) as exc:
            ultimo = str(exc)
        finally:
            conexion.close()
        if time.monotonic() >= limite:
            raise ErrorPeticion(
                f"el trabajador en {cfg.url_trabajador} no está listo tras "
                f"{cfg.espera_listo_s:g} s ({ultimo})")
        time.sleep(1.0)


def contar_replicas(cfg: Config) -> int:
    """Direcciones distintas a las que resuelve el nombre del servicio (>= 1)."""
    try:
        direcciones = {info[4][0] for info in
                       socket.getaddrinfo(cfg.host, cfg.puerto, socket.AF_INET, socket.SOCK_STREAM)}
    except OSError as exc:
        log.warning("no se pudo resolver %s para contar réplicas (%s); se declara 1", cfg.host, exc)
        return 1
    return max(1, len(direcciones))


def enviar(cfg: Config, datos: bytes) -> tuple[bytes, dict[str, str]]:
    """POST /procesar con una conexión nueva por intento (el balanceo es por petición)."""
    ruta = f"{cfg.prefijo}/procesar?filtros={quote(cfg.filtros, safe=',_')}"
    ultimo = "sin intentos"
    for intento in range(cfg.reintentos + 1):
        if intento:
            time.sleep(cfg.pausa_reintento_s * 2 ** (intento - 1))
        conexion = http.client.HTTPConnection(cfg.host, cfg.puerto, timeout=cfg.tiempo_peticion_s)
        try:
            conexion.request("POST", ruta, body=datos,
                             headers={"Content-Type": TIPO_BINARIO, "Connection": "close"})
            respuesta = conexion.getresponse()
            cuerpo = respuesta.read()
        except (OSError, http.client.HTTPException) as exc:
            ultimo = f"error de red: {exc}"
            continue
        finally:
            conexion.close()
        if respuesta.status == 200:
            return cuerpo, {k.lower(): v for k, v in respuesta.getheaders()}
        ultimo = f"HTTP {respuesta.status}: {cuerpo[:200].decode('utf-8', 'replace').strip()}"
        if respuesta.status not in ESTADOS_REINTENTABLES:
            raise ErrorPeticion(ultimo)
    raise ErrorPeticion(f"{ultimo} (tras {cfg.reintentos + 1} intentos)")


# ---------------------------------------------------------------- procesamiento
@dataclass
class ResultadoImagen:
    nombre: str
    ok: bool
    latencia_s: float
    bytes_entrada: int = 0
    bytes_salida: int = 0
    tiempo_motor_ms: float | None = None
    hilos: int | None = None
    error: str = ""


def _numero(texto: str | None, tipo):
    try:
        return tipo(texto)
    except (TypeError, ValueError):
        return None


def procesar_una(cfg: Config, origen: Path) -> ResultadoImagen:
    inicio = time.perf_counter()
    entrada_bytes = 0
    try:
        datos = origen.read_bytes()
        entrada_bytes = len(datos)
        cuerpo, cabeceras = enviar(cfg, datos)
        if cuerpo[:2] not in (b"P5", b"P6"):
            raise ErrorPeticion("la respuesta no es una imagen PPM P6 ni PGM P5")
        extension = ".pgm" if cuerpo[:2] == b"P5" else ".ppm"
        destino = cfg.dir_salida / (origen.stem + extension)
        temporal = cfg.dir_salida / f".{origen.stem}.tmp{extension}"
        temporal.write_bytes(cuerpo)
        os.replace(temporal, destino)
    except (ErrorPeticion, OSError) as exc:
        return ResultadoImagen(origen.name, False, time.perf_counter() - inicio,
                               bytes_entrada=entrada_bytes, error=str(exc))
    return ResultadoImagen(
        origen.name, True, time.perf_counter() - inicio,
        bytes_entrada=entrada_bytes, bytes_salida=len(cuerpo),
        tiempo_motor_ms=_numero(cabeceras.get("x-tiempo-ms"), float),
        hilos=_numero(cabeceras.get("x-hilos"), int),
    )


def procesar_lote(cfg: Config, archivos: list[Path]) -> tuple[list[ResultadoImagen], float]:
    cfg.dir_salida.mkdir(parents=True, exist_ok=True)
    resultados: list[ResultadoImagen] = []
    inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=cfg.concurrencia, thread_name_prefix="envio") as pool:
        futuros = [pool.submit(procesar_una, cfg, a) for a in archivos]
        for i, futuro in enumerate(as_completed(futuros), start=1):
            resultado = futuro.result()
            resultados.append(resultado)
            if not resultado.ok:
                log.error("falló %s: %s", resultado.nombre, resultado.error)
            elif i % 16 == 0 or i == len(futuros):
                log.info("progreso: %d/%d", i, len(futuros))
    return resultados, time.perf_counter() - inicio


# ---------------------------------------------------------------- reporte
def imprimir_resumen(cfg: Config, resultados: list[ResultadoImagen], segundos: float) -> None:
    ok = [r for r in resultados if r.ok]
    fallidas = len(resultados) - len(ok)
    throughput = len(ok) / segundos if segundos > 0 else float("inf")
    lineas = [
        "=== Resumen del lote ===",
        f"destino              : {cfg.url_trabajador}",
        f"filtros              : {cfg.filtros}",
        f"concurrencia         : {cfg.concurrencia}",
        f"trabajadores (decl.) : {cfg.trabajadores}  (etiqueta del reporte; no se usa para enrutar)" +
        (" [auto: contadas por DNS]" if cfg.trabajadores_auto else ""),
        f"imágenes ok/fallidas : {len(ok)}/{fallidas}",
        f"segundos             : {segundos:.3f}",
        f"throughput           : {throughput:.2f} imágenes/s",
    ]
    if ok:
        latencias = [r.latencia_s for r in ok]
        lineas.append(f"latencia por imagen  : media {statistics.mean(latencias) * 1000:.1f} ms, "
                      f"máx {max(latencias) * 1000:.1f} ms")
        motor = [r.tiempo_motor_ms for r in ok if r.tiempo_motor_ms is not None]
        if motor:
            lineas.append(f"tiempo del motor     : media {statistics.mean(motor):.1f} ms (X-Tiempo-Ms)")
        hilos = sorted({r.hilos for r in ok if r.hilos is not None})
        if hilos:
            lineas.append(f"hilos del motor      : {', '.join(map(str, hilos))} (X-Hilos)")
        lineas.append(f"datos                : {sum(r.bytes_entrada for r in ok) / 1e6:.1f} MB enviados, "
                      f"{sum(r.bytes_salida for r in ok) / 1e6:.1f} MB recibidos")
    print("\n".join(lineas), flush=True)


def registrar_csv(cfg: Config, imagenes: int, segundos: float) -> None:
    ruta = cfg.archivo_csv
    ruta.parent.mkdir(parents=True, exist_ok=True)
    existe = ruta.exists() and ruta.stat().st_size > 0
    falta_salto = False
    if existe:
        with ruta.open(newline="", encoding="utf-8") as archivo:
            primera = next(csv.reader(archivo), [])
        if primera != COLUMNAS_CSV:
            raise ErrorConfiguracion(
                f"{ruta} tiene una cabecera distinta de {','.join(COLUMNAS_CSV)}; no se modifica")
        with ruta.open("rb") as binario:
            binario.seek(-1, os.SEEK_END)
            falta_salto = binario.read(1) != b"\n"
    fila = [cfg.entorno, cfg.trabajadores, cfg.concurrencia, imagenes, f"{segundos:.3f}"]
    with ruta.open("a", newline="", encoding="utf-8") as archivo:
        if falta_salto:
            archivo.write("\n")
        escritor = csv.writer(archivo, lineterminator="\n")
        if not existe:
            escritor.writerow(COLUMNAS_CSV)
        escritor.writerow(fila)
    log.info("fila anexada a %s", ruta)
    # Un pod de Job terminado no admite `kubectl cp`, pero sus registros sí se
    # leen: la misma fila, con un prefijo fácil de filtrar, sale por el log.
    log.info("FILA_CSV %s", ",".join(str(c) for c in fila))


# ---------------------------------------------------------------- programa
def ejecutar(cfg: Config) -> int:
    preparar_lote(cfg)
    if cfg.preparar_lote == "solo":
        return 0
    archivos = listar_entrada(cfg.dir_entrada)
    if not archivos:
        log.error("no hay imágenes .ppm/.pgm en %s (use PREPARAR_LOTE=auto para generarlas)",
                  cfg.dir_entrada)
        return 1
    log.info("lote: %d imágenes, filtros=%s, concurrencia=%d, destino=%s",
             len(archivos), cfg.filtros, cfg.concurrencia, cfg.url_trabajador)
    esperar_listo(cfg)
    if cfg.trabajadores_auto:
        cfg = replace(cfg, trabajadores=contar_replicas(cfg))
        log.info("réplicas del trabajador detectadas por DNS: %d", cfg.trabajadores)
    resultados, segundos = procesar_lote(cfg, archivos)
    imprimir_resumen(cfg, resultados, segundos)
    fallidas = sum(1 for r in resultados if not r.ok)
    if fallidas:
        log.error("%d imagen(es) fallaron: no se registra la fila en %s", fallidas, cfg.archivo_csv)
        return 1
    registrar_csv(cfg, len(resultados), segundos)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    try:
        return ejecutar(Config.desde_entorno())
    except ErrorConfiguracion as error:
        log.error("configuración: %s", error)
        return 2
    except (ErrorPeticion, ErrorPreparacion) as error:
        log.error("%s", error)
        return 1


if __name__ == "__main__":
    sys.exit(main())