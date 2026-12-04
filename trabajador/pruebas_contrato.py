"""Pruebas rápidas del contrato HTTP del trabajador (5.2).

Uso: python trabajador/pruebas_contrato.py [http://localhost:8000]
"""
import http.client
import os
import sys
from urllib.parse import urlsplit

BASE = urlsplit(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000")
OCTETOS = {"Content-Type": "application/octet-stream"}
fallos = 0


def pedir(metodo, ruta, cuerpo=None, cabeceras=None):
    con = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=30)
    try:
        con.request(metodo, ruta, body=cuerpo, headers=cabeceras or {})
        respuesta = con.getresponse()
        return respuesta, respuesta.read()
    finally:
        con.close()


def verificar(nombre, condicion, detalle=""):
    global fallos
    print("OK   " if condicion else "FALLA", nombre, detalle)
    if not condicion:
        fallos += 1


def imagen(magia, ancho, alto, canales):
    return f"{magia}\n{ancho} {alto}\n255\n".encode() + os.urandom(ancho * alto * canales)


color = imagen("P6", 64, 64, 3)
gris = imagen("P5", 64, 64, 1)

r, _ = pedir("GET", "/healthz")
verificar("GET /healthz -> 200", r.status == 200, r.status)
r, _ = pedir("GET", "/readyz")
verificar("GET /readyz -> 200", r.status == 200, r.status)

r, cuerpo = pedir("POST", "/procesar?filtros=gris,gaussiano,sobel,otsu", color, OCTETOS)
verificar("POST válido -> 200", r.status == 200, r.status)
verificar("Content-Type octet-stream", r.getheader("Content-Type") == "application/octet-stream")
verificar("X-Tiempo-Ms numérico", float(r.getheader("X-Tiempo-Ms") or -1) >= 0, r.getheader("X-Tiempo-Ms"))
verificar("X-Hilos entero", (r.getheader("X-Hilos") or "").isdigit(), r.getheader("X-Hilos"))
verificar("resultado es PGM P5", cuerpo[:2] == b"P5")

r, cuerpo = pedir("POST", "/procesar?filtros=gaussiano", gris, OCTETOS)
verificar("PGM de entrada -> 200", r.status == 200, r.status)

casos_400 = [
    ("filtro desconocido", "/procesar?filtros=gris,noexiste", color, OCTETOS),
    ("filtros vacío", "/procesar?filtros=", color, OCTETOS),
    ("sin parámetro filtros", "/procesar", color, OCTETOS),
    ("forma '?filtros gris' (sin =)", "/procesar?filtros+gris,gaussiano", color, OCTETOS),
    ("filtros repetido", "/procesar?filtros=gris&filtros=caja", color, OCTETOS),
    ("parámetro desconocido", "/procesar?filtro=gris", color, OCTETOS),
    ("cadena incompatible (sobel en color)", "/procesar?filtros=sobel", color, OCTETOS),
    ("imagen inválida", "/procesar?filtros=gris", b"hola mundo", OCTETOS),
    ("cuerpo vacío", "/procesar?filtros=gris", b"", OCTETOS),
]
for nombre, ruta, datos, cab in casos_400:
    r, cuerpo = pedir("POST", ruta, datos, cab)
    verificar(f"400 {nombre}", r.status == 400 and len(cuerpo) > 0, f"{r.status} {cuerpo[:60]!r}")

r, _ = pedir("POST", "/procesar?filtros=gris", color, {"Content-Type": "text/plain"})
verificar("Content-Type incorrecto -> 415", r.status == 415, r.status)
r, _ = pedir("GET", "/procesar")
verificar("GET /procesar -> 405 con Allow", r.status == 405 and r.getheader("Allow") == "POST", r.status)
r, _ = pedir("GET", "/noexiste")
verificar("ruta inexistente -> 404", r.status == 404, r.status)

print("\n" + ("TODO OK" if fallos == 0 else f"{fallos} prueba(s) fallaron"))
sys.exit(1 if fallos else 0)