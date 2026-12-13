#!/usr/bin/env python3
"""Implementación de referencia de los filtros nuevos, escrita aparte del motor.

Sirve solo para calcular las salidas esperadas de tests/datos/: el motor en
C++ tiene que producir los mismos bytes. Donde se puede, la referencia usa
aritmética entera o exacta (fractions) en vez de repetir las operaciones del
motor, para que coincidir signifique algo:

  - gaussiano: la máscara 5x5 completa con enteros (pesos k_i*k_j*256) y el
    redondeo al final, sin pasar por la forma separable;
  - sobel: gx y gy enteros, raíz con math.sqrt;
  - otsu: varianza entre clases con Fraction, el argmax es exacto;
  - ecualizar: la fórmula del enunciado en double, como pide la convención.

uso: referencia.py <filtros> <entrada> <salida>
"""
import math
import sys
from fractions import Fraction


def leer(ruta):
    with open(ruta, "rb") as f:
        datos = f.read()
    campos, pos = [], 0
    while len(campos) < 4:
        while datos[pos:pos + 1].isspace():
            pos += 1
        if datos[pos:pos + 1] == b"#":
            pos = datos.index(b"\n", pos) + 1
            continue
        fin = pos
        while not datos[fin:fin + 1].isspace():
            fin += 1
        campos.append(datos[pos:fin].decode())
        pos = fin
    pos += 1
    magico, ancho, alto, maximo = campos[0], int(campos[1]), int(campos[2]), int(campos[3])
    assert maximo == 255
    canales = 3 if magico == "P6" else 1
    return ancho, alto, canales, list(datos[pos:pos + ancho * alto * canales])


def escribir(ruta, img):
    ancho, alto, canales, px = img
    with open(ruta, "wb") as f:
        f.write(f"{'P6' if canales == 3 else 'P5'}\n{ancho} {alto}\n255\n".encode())
        f.write(bytes(px))


def redondear(v):
    r = v + 0.5
    if r <= 0:
        return 0
    if r >= 256:
        return 255
    return int(r)


def recortar(v, limite):
    return 0 if v < 0 else (limite - 1 if v >= limite else v)


def gris(img):
    ancho, alto, canales, px = img
    assert canales == 3
    s = [redondear(0.299 * px[3 * k] + 0.587 * px[3 * k + 1] + 0.114 * px[3 * k + 2])
         for k in range(ancho * alto)]
    return ancho, alto, 1, s


def gaussiano(img):
    ancho, alto, canales, px = img
    k = [1, 4, 6, 4, 1]
    s = [0] * len(px)
    for y in range(alto):
        for x in range(ancho):
            for c in range(canales):
                suma = 0  # en unidades de 1/256
                for j in range(-2, 3):
                    fila = recortar(y + j, alto)
                    for i in range(-2, 3):
                        col = recortar(x + i, ancho)
                        suma += k[j + 2] * k[i + 2] * px[(fila * ancho + col) * canales + c]
                # redondeo al más cercano con empates hacia arriba
                s[(y * ancho + x) * canales + c] = min(255, (suma + 128) // 256)
    return ancho, alto, canales, s


def sobel(img):
    ancho, alto, canales, px = img
    assert canales == 1

    def p(x, y):
        return px[recortar(y, alto) * ancho + recortar(x, ancho)]

    s = []
    for y in range(alto):
        for x in range(ancho):
            gx = (p(x + 1, y - 1) + 2 * p(x + 1, y) + p(x + 1, y + 1)
                  - p(x - 1, y - 1) - 2 * p(x - 1, y) - p(x - 1, y + 1))
            gy = (p(x - 1, y + 1) + 2 * p(x, y + 1) + p(x + 1, y + 1)
                  - p(x - 1, y - 1) - 2 * p(x, y - 1) - p(x + 1, y - 1))
            s.append(redondear(math.sqrt(gx * gx + gy * gy)))
    return ancho, alto, 1, s


def histograma(px):
    h = [0] * 256
    for v in px:
        h[v] += 1
    return h


def otsu(img):
    ancho, alto, canales, px = img
    assert canales == 1
    h, n = histograma(px), ancho * alto
    mejor, t_mejor = None, 0
    for t in range(255):
        n0 = sum(h[: t + 1])
        n1 = n - n0
        if n0 == 0 or n1 == 0:
            continue
        mu0 = Fraction(sum(v * h[v] for v in range(t + 1)), n0)
        mu1 = Fraction(sum(v * h[v] for v in range(t + 1, 256)), n1)
        var = Fraction(n0, n) * Fraction(n1, n) * (mu0 - mu1) ** 2
        if mejor is None or var > mejor:
            mejor, t_mejor = var, t
    return ancho, alto, 1, [0 if v <= t_mejor else 255 for v in px]


def ecualizar(img):
    ancho, alto, canales, px = img
    assert canales == 1
    h, n = histograma(px), ancho * alto
    acum, c = 0, []
    for v in range(256):
        acum += h[v]
        c.append(acum)
    cmin = next(x for x in c if x > 0)
    if n == cmin:
        return img
    return ancho, alto, 1, [redondear((c[v] - cmin) / (n - cmin) * 255.0) for v in px]


FILTROS = {"gris": gris, "gaussiano": gaussiano, "sobel": sobel, "otsu": otsu,
           "ecualizar": ecualizar}


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    img = leer(sys.argv[2])
    for f in sys.argv[1].split(","):
        img = FILTROS[f](img)
    escribir(sys.argv[3], img)


if __name__ == "__main__":
    main()
