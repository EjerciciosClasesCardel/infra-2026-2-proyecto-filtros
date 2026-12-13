#!/usr/bin/env python3
"""Lee mediciones/motor.csv y escribe en Markdown las tablas de T(p), S(p) y
E(p) por filtro y la gráfica de speedup en Mermaid, listas para el informe.

Por cada filtro y número de hilos descarta la primera repetición y toma la
mediana de las demás, igual que el resumen del arnés.

uso: python3 bench/resumen.py [mediciones/motor.csv] [filtro ...]
"""
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

CURVAS = ["gaussiano", "sobel", "otsu", "cadena"]


def medianas(ruta):
    tiempos = defaultdict(list)
    with open(ruta, newline="") as f:
        for fila in csv.DictReader(f):
            if int(fila["repeticion"]) == 1:
                continue
            tiempos[(fila["filtro"], int(fila["hilos"]))].append(float(fila["milisegundos"]))
    return {clave: statistics.median(v) for clave, v in tiempos.items()}


def main():
    ruta = sys.argv[1] if len(sys.argv) > 1 else str(
        Path(__file__).resolve().parent.parent.parent / "mediciones" / "motor.csv")
    m = medianas(ruta)
    filtros = sys.argv[2:] or list(dict.fromkeys(f for f, _ in m))
    hilos = sorted({h for _, h in m})

    for filtro in filtros:
        if (filtro, 1) not in m:
            continue
        t1 = m[(filtro, 1)]
        print(f"#### `{filtro}`\n")
        print("| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |")
        print("|---:|---:|---:|---:|")
        for p in hilos:
            t = m[(filtro, p)]
            s = t1 / t
            print(f"| {p} | {t:.3f} | {s:.2f} | {s / p:.2f} |")
        print()

    print("```mermaid")
    print("xychart-beta")
    print('    title "Speedup contra número de hilos"')
    print(f"    x-axis \"hilos\" [{', '.join(str(p) for p in hilos)}]")
    print(f"    y-axis \"S(p)\" 0 --> {max(hilos)}")
    print(f"    line [{', '.join(str(p) for p in hilos)}]")
    for filtro in CURVAS:
        if (filtro, 1) in m:
            t1 = m[(filtro, 1)]
            print(f"    line [{', '.join(f'{t1 / m[(filtro, p)]:.2f}' for p in hilos)}]")
    print("```")
    print(f"\nLíneas en orden: ideal, {', '.join(c for c in CURVAS if (c, 1) in m)}.")


if __name__ == "__main__":
    main()
