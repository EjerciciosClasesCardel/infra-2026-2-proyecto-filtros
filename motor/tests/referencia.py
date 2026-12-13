#!/usr/bin/env python3
"""Referencia independiente de los filtros nuevos, escrita directamente de las
definiciones del enunciado y sin compartir código con el motor en C++.

Sirve para calcular, aparte, las salidas esperadas que viven en tests/datos/.
Solo usa la biblioteca estándar. A propósito NO es una traducción del C++:
  - el gaussiano se calcula con la máscara 5x5 completa, no en dos pasadas;
  - Sobel aplica las dos máscaras como matrices;
  - Otsu y la ecualización siguen las fórmulas con el histograma.

Uso:  python3 tests/referencia.py          regenera los archivos esperados
"""
import math
import os
import sys

DATOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "datos")


def leer(ruta):
    with open(ruta, "rb") as f:
        crudo = f.read()
    # cabecera: magia, ancho alto, máximo; las líneas con # se descartan
    pos, campos = 0, []
    while len(campos) < 4:
        while crudo[pos:pos + 1].isspace():
            pos += 1
        if crudo[pos:pos + 1] == b"#":
            while crudo[pos:pos + 1] != b"\n":
                pos += 1
            continue
        ini = pos
        while not crudo[pos:pos + 1].isspace():
            pos += 1
        campos.append(crudo[ini:pos])
    pos += 1  # el salto de línea que cierra la cabecera
    magia, ancho, alto, maximo = campos[0], int(campos[1]), int(campos[2]), int(campos[3])
    assert maximo == 255
    canales = {b"P6": 3, b"P5": 1}[magia]
    datos = list(crudo[pos:pos + ancho * alto * canales])
    assert len(datos) == ancho * alto * canales
    return ancho, alto, canales, datos


def escribir(ruta, ancho, alto, canales, datos):
    magia = b"P6" if canales == 3 else b"P5"
    with open(ruta, "wb") as f:
        f.write(magia + b"\n%d %d\n255\n" % (ancho, alto))
        f.write(bytes(datos))


def redondeo(v):
    """Al entero más cercano, empates hacia arriba, saturado a [0, 255]."""
    return max(0, min(255, math.floor(v + 0.5)))


def pix(img, x, y, c):
    ancho, alto, canales, datos = img
    x = min(max(x, 0), ancho - 1)  # bordes: se repite el píxel más cercano
    y = min(max(y, 0), alto - 1)
    return datos[(y * ancho + x) * canales + c]


def gris(img):
    ancho, alto, canales, _ = img
    assert canales == 3
    sal = [redondeo(0.299 * pix(img, x, y, 0) + 0.587 * pix(img, x, y, 1) + 0.114 * pix(img, x, y, 2))
           for y in range(alto) for x in range(ancho)]
    return (ancho, alto, 1, sal)


def gaussiano(img):
    """Máscara 5x5 completa: producto externo del núcleo binomial, entre 256."""
    ancho, alto, canales, _ = img
    k = [1, 4, 6, 4, 1]
    sal = []
    for y in range(alto):
        for x in range(ancho):
            for c in range(canales):
                s = 0.0
                for j in range(-2, 3):
                    for i in range(-2, 3):
                        s += k[j + 2] * k[i + 2] * pix(img, x + i, y + j, c)
                sal.append(redondeo(s / 256.0))
    return (ancho, alto, canales, sal)


GX = [[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]]
GY = [[-1, -2, -1], [0, 0, 0], [1, 2, 1]]


def sobel(img):
    ancho, alto, canales, _ = img
    assert canales == 1
    sal = []
    for y in range(alto):
        for x in range(ancho):
            gx = gy = 0.0
            for j in range(3):
                for i in range(3):
                    v = pix(img, x + i - 1, y + j - 1, 0)
                    gx += GX[j][i] * v
                    gy += GY[j][i] * v
            sal.append(redondeo(min(255.0, math.sqrt(gx * gx + gy * gy))))
    return (ancho, alto, 1, sal)


def histograma(img):
    h = [0] * 256
    for v in img[3]:
        h[v] += 1
    return h


def ecualizar(img):
    ancho, alto, canales, datos = img
    assert canales == 1
    h = histograma(img)
    n = ancho * alto
    c, acum = [], 0
    for v in range(256):
        acum += h[v]
        c.append(acum)
    cmin = next(x for x in c if x != 0)
    if cmin == n:  # un solo tono: no hay nada que repartir
        return img
    tabla = [redondeo((c[v] - cmin) / (n - cmin) * 255.0) if c[v] >= cmin else 0 for v in range(256)]
    return (ancho, alto, 1, [tabla[v] for v in datos])


def otsu(img):
    ancho, alto, canales, datos = img
    assert canales == 1
    h = histograma(img)
    n = ancho * alto
    mejor, umbral = -1.0, 0
    for t in range(255):
        c0 = sum(h[: t + 1])
        if c0 == 0 or c0 == n:
            continue
        s0 = sum(v * h[v] for v in range(t + 1))
        s1 = sum(v * h[v] for v in range(t + 1, 256))
        w0 = c0 / n
        w1 = 1.0 - w0
        mu0 = s0 / c0
        mu1 = s1 / (n - c0)
        d = mu0 - mu1
        var = w0 * w1 * d * d
        if var > mejor:  # en empate gana el primer umbral
            mejor, umbral = var, t
    return (ancho, alto, 1, [0 if v <= umbral else 255 for v in datos])


def main():
    medio = leer(os.path.join(DATOS, "medio.ppm"))
    g = gris(medio)
    salidas = {
        "medio_gris.pgm": g,
        "gaussiano_medio.ppm": gaussiano(medio),
        "sobel_medio.pgm": sobel(g),
        "otsu_medio.pgm": otsu(g),
        "ecualizar_medio.pgm": ecualizar(g),
        "cadena_medio.pgm": otsu(sobel(gaussiano(g))),
    }
    for nombre, img in salidas.items():
        escribir(os.path.join(DATOS, nombre), *img)
        print("escrito", nombre)


if __name__ == "__main__":
    sys.exit(main())
