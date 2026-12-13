#!/usr/bin/env python3
"""Convierte mediciones/motor.csv en las tablas, la gráfica y los cálculos del
informe, para que ninguna cifra de docs/02-motor.md se escriba a mano.

Metodología (la del enunciado): de las cinco repeticiones de cada
configuración se descarta la primera y se reporta la mediana de las cuatro
restantes. Con T(p) esa mediana:

    S(p) = T(1) / T(p)        E(p) = S(p) / p

Uso, desde la carpeta motor/:

    python3 bench/resumen.py                       imprime todo en pantalla
    python3 bench/resumen.py --actualizar ../docs/02-motor.md --actualizar ../docs/04-conclusiones.md
        reemplaza lo que haya entre las marcas <!-- INICIO:nombre --> y
        <!-- FIN:nombre --> de cada archivo, sin tocar el resto.

Solo usa la biblioteca estándar.
"""
import argparse
import csv
import os
import re
import statistics
import sys
from collections import defaultdict

HILOS = [1, 2, 4, 8]
AQUI = os.path.dirname(os.path.abspath(__file__))
CSV_POR_DEFECTO = os.path.join(AQUI, "..", "..", "mediciones", "motor.csv")
PERFIL_POR_DEFECTO = os.path.join(AQUI, "..", "..", "mediciones", "perfil.txt")

# Filtros nuevos que entran al análisis de escalado y a la gráfica.
NUEVOS = ["gaussiano", "sobel", "otsu", "ecualizar", "cadena"]
CURVAS = ["gaussiano", "sobel", "otsu", "cadena"]


def cargar(ruta):
    crudo = defaultdict(lambda: defaultdict(dict))
    with open(ruta, newline="", encoding="utf-8") as f:
        for fila in csv.DictReader(f):
            crudo[fila["filtro"]][int(fila["hilos"])][int(fila["repeticion"])] = float(fila["milisegundos"])
    mediana = {}
    for filtro, por_hilos in crudo.items():
        for p, reps in por_hilos.items():
            utiles = [ms for r, ms in sorted(reps.items()) if r != 1]  # sin la primera
            if utiles:
                mediana[(filtro, p)] = statistics.median(utiles)
    return mediana


def T(m, filtro, p):
    return m.get((filtro, p))


def S(m, filtro, p):
    t1, tp = T(m, filtro, 1), T(m, filtro, p)
    return t1 / tp if t1 and tp else None


def E(m, filtro, p):
    s = S(m, filtro, p)
    return s / p if s is not None else None


def f(v, d=2, sufijo=""):
    return "—" if v is None else f"{v:.{d}f}{sufijo}"


def tabla(titulo, filas, cabecera):
    out = [titulo, "", "| " + " | ".join(cabecera) + " |", "|" + "|".join(["---"] * len(cabecera)) + "|"]
    out += ["| " + " | ".join(fila) + " |" for fila in filas]
    return "\n".join(out)


def seccion_ses(m):
    cab = ["Filtro"] + [f"p = {p}" for p in HILOS]
    tt = [[f"`{n}`"] + [f(T(m, n, p), 2) for p in HILOS] for n in NUEVOS]
    ss = [[f"`{n}`"] + [f(S(m, n, p), 2) for p in HILOS] for n in NUEVOS]
    ee = [[f"`{n}`"] + [f(E(m, n, p), 2) for p in HILOS] for n in NUEVOS]
    return "\n\n".join([
        tabla("**Tiempo $T(p)$ en milisegundos** (mediana de cuatro corridas):", tt, cab),
        tabla("**Speedup $S(p) = T(1)/T(p)$:**", ss, cab),
        tabla("**Eficiencia $E(p) = S(p)/p$:**", ee, cab),
    ])


def seccion_grafica(m):
    if any(S(m, n, p) is None for n in CURVAS for p in HILOS):
        return "_Faltan datos en `motor.csv` para dibujar la gráfica._"
    lineas = ["```mermaid", "xychart-beta", '    title "Speedup contra número de hilos"',
              '    x-axis "hilos" [1, 2, 4, 8]', '    y-axis "S(p)" 0 --> 8',
              "    line [" + ", ".join(str(p) for p in HILOS) + "]"]
    for n in CURVAS:
        lineas.append("    line [" + ", ".join(f"{S(m, n, p):.2f}" for p in HILOS) + "]")
    lineas.append("```")
    orden = ", ".join(["la recta ideal $S(p)=p$"] + [f"`{n}`" for n in CURVAS])
    return "\n".join(lineas) + f"\n\nLas cinco curvas, en el orden en que se declaran: {orden}."


def seccion_gauss(m):
    d, s, b = T(m, "gaussiano_directo", 1), T(m, "gaussiano", 1), T(m, "gaussiano_bloques", 1)
    if d is None or s is None:
        return "_Faltan `gaussiano_directo` y `gaussiano` en `motor.csv`._"
    filas = [
        ["directo 5x5, una pasada", "25", f(d, 2), "1.00×"],
        ["separable, dos pasadas", "10", f(s, 2), f(d / s, 2, "×")],
    ]
    out = tabla("Con **un solo hilo** (sin que los núcleos intervengan):", filas,
                ["Forma", "Multiplicaciones por píxel", "$T(1)$ (ms)", "Mejora sobre la directa"])
    out += (f"\n\nCon un hilo, la forma separable tarda {f(d / s, 2)} veces menos que la directa. "
            f"Ese factor es algorítmico: no depende de cuántos hilos haya.")
    return out


def seccion_hist(m):
    versiones = [("histograma_atomic", "`atomic` (un acumulador compartido)"),
                 ("histograma_sin_relleno", "`sin_relleno` (privado, sin separar)"),
                 ("histograma_con_relleno", "`con_relleno` (privado, 64 B de relleno)")]
    cab = ["Versión"] + [f"{p} hilo" + ("s" if p > 1 else "") for p in HILOS]
    filas = [[etq] + [f(T(m, n, p), 2) for p in HILOS] for n, etq in versiones]
    out = tabla("**Tiempo del histograma en milisegundos** (mediana de cuatro corridas, imagen 4096x4096 en grises):",
                filas, cab)
    a, c = T(m, "histograma_atomic", 8), T(m, "histograma_con_relleno", 8)
    a1, c1 = T(m, "histograma_atomic", 1), T(m, "histograma_sin_relleno", 1)
    if a and c:
        out += f"\n\nCon 8 hilos, el acumulador compartido es {a / c:.1f} veces más lento que los histogramas privados."
    if a1 and c1:
        out += (f" Con 1 hilo no hay nadie con quien competir, y aun así `atomic` tarda {a1 / c1:.1f} veces más: "
                "ese es el costo de la instrucción atómica por sí sola, antes de contar la contención.")
    return out


def seccion_opt(m):
    base, opt = "gaussiano", "gaussiano_bloques"
    if T(m, base, 1) is None or T(m, opt, 1) is None:
        return "_Faltan `gaussiano` y `gaussiano_bloques` en `motor.csv`._"
    filas = []
    for p in HILOS:
        tb, to = T(m, base, p), T(m, opt, p)
        filas.append([str(p), f(tb), f(to), f(tb / to if tb and to else None, 2, "×"),
                      f(S(m, base, p)), f(S(m, opt, p)), f(E(m, base, p)), f(E(m, opt, p))])
    return tabla("**Antes (`gaussiano`) y después (`gaussiano_bloques`)**, mismo arnés, misma imagen y misma máquina:",
                 filas, ["p", "$T$ antes (ms)", "$T$ después (ms)", "Mejora", "$S$ antes", "$S$ después",
                         "$E$ antes", "$E$ después"])


def seccion_peor(m):
    cand = [(E(m, n, 8), n) for n in ("gaussiano", "sobel", "ecualizar", "otsu") if E(m, n, 8) is not None]
    if not cand:
        return "_Faltan datos para decidir cuál filtro escala peor._"
    cand.sort()
    e, n = cand[0]
    resto = ", ".join(f"`{x}` ({f(v)})" for v, x in cand[1:])
    return (f"El filtro nuevo que peor escala con 8 hilos es **`{n}`**, con $E(8) = {f(e)}$. "
            f"Los demás: {resto}." if resto else f"El filtro que peor escala es `{n}` con $E(8) = {f(e)}$.")


def seccion_amdahl(m):
    """Fracción secuencial efectiva: la que explica el speedup medido si todo lo
    demás escalara perfecto. Sale de despejar la fracción f de la Ley de Amdahl:
    S(p) = 1 / (f + (1 - f)/p)  =>  f = (1/S - 1/p) / (1 - 1/p)."""
    filas = []
    for n in NUEVOS:
        fila = [f"`{n}`"]
        for p in (4, 8):
            s = S(m, n, p)
            # con ruido de medición f puede salir fuera de [0, 100]: se trunca
            fila.append(f(min(100.0, max(0.0, (1 / s - 1 / p) / (1 - 1 / p) * 100)) if s else None, 1, " %"))
        filas.append(fila)
    return tabla("**Fracción secuencial efectiva** $f$ que explica el speedup medido, despejada de la Ley de Amdahl (truncada al rango $[0, 100]$ % cuando el ruido la saca de él):",
                 filas, ["Filtro", "con $p=4$", "con $p=8$"])


def seccion_cifras(m):
    """Las cifras clave en una lista, para citarlas en las conclusiones."""
    def x(v, d=2):
        return f(v, d)
    pares = []
    c4, c8 = S(m, "cadena", 4), S(m, "cadena", 8)
    pares.append(f"- **Cadena completa:** $S(4) = {x(c4)}$ y $S(8) = {x(c8)}$; "
                 f"eficiencias $E(4) = {x(E(m, 'cadena', 4))}$ y $E(8) = {x(E(m, 'cadena', 8))}$. "
                 f"Pasar de 4 a 8 hilos cambió el tiempo por un factor de "
                 f"{x(T(m, 'cadena', 4) / T(m, 'cadena', 8) if T(m, 'cadena', 4) and T(m, 'cadena', 8) else None)} "
                 f"(un factor de 2 sería escalado perfecto, y esta máquina solo tiene 4 núcleos físicos).")
    cand = sorted((E(m, n, 8), n) for n in ("gaussiano", "sobel", "ecualizar", "otsu") if E(m, n, 8) is not None)
    if cand:
        pares.append(f"- **Mejor y peor escalado con 8 hilos:** `{cand[-1][1]}` con $E(8) = {x(cand[-1][0])}$ "
                     f"y `{cand[0][1]}` con $E(8) = {x(cand[0][0])}$.")
    d, s = T(m, "gaussiano_directo", 1), T(m, "gaussiano", 1)
    if d and s:
        pares.append(f"- **Separable contra directo 5x5**, con un hilo: {x(d / s)} veces más rápido (10 multiplicaciones por píxel contra 25).")
    b1, g1 = T(m, "gaussiano_bloques", 1), T(m, "gaussiano", 1)
    b8, g8 = T(m, "gaussiano_bloques", 8), T(m, "gaussiano", 8)
    if b1 and g1 and b8 and g8:
        pares.append(f"- **Optimización de localidad (gaussiano por bloques):** mejora de {x(g1 / b1)}× con 1 hilo y de "
                     f"{x(g8 / b8)}× con 8; eficiencia con 8 hilos de {x(E(m, 'gaussiano', 8))} a {x(E(m, 'gaussiano_bloques', 8))}.")
    a8, p8 = T(m, "histograma_atomic", 8), T(m, "histograma_con_relleno", 8)
    if a8 and p8:
        pares.append(f"- **Histograma con 8 hilos:** el acumulador compartido es {x(a8 / p8, 1)} veces más lento que los histogramas privados.")
    return "\n".join(pares) if pares else "_Faltan datos en `motor.csv`._"


def seccion_perfil(ruta):
    if not os.path.exists(ruta):
        return "_Todavía no existe `mediciones/perfil.txt`: se genera con `bash bench/perfilar.sh`._"
    with open(ruta, encoding="utf-8") as fh:
        return "```text\n" + fh.read().rstrip() + "\n```"


def bloque_texto(nombre):
    ruta = os.path.join(AQUI, "..", "..", "mediciones", nombre)
    if not os.path.exists(ruta):
        return f"_Todavía no existe `mediciones/{nombre}`: se genera con `bash bench/entrega.sh`._"
    with open(ruta, encoding="utf-8") as fh:
        return "```text\n" + fh.read().rstrip() + "\n```"


def construir(m, ruta_perfil):
    return {
        "maquina": bloque_texto("maquina.txt"), "identidad": bloque_texto("identidad.txt"),
        "ses": seccion_ses(m), "grafica": seccion_grafica(m), "gauss": seccion_gauss(m),
        "hist": seccion_hist(m), "opt": seccion_opt(m), "peor": seccion_peor(m),
        "amdahl": seccion_amdahl(m), "perfil": seccion_perfil(ruta_perfil), "cifras": seccion_cifras(m),
    }


def actualizar(ruta_md, secciones):
    """Reemplaza el contenido entre las marcas que el archivo tenga. Cada archivo
    usa solo algunas de las secciones, así que las marcas ausentes no son un error."""
    with open(ruta_md, encoding="utf-8") as fh:
        texto = fh.read()
    hechas = []
    for nombre, cuerpo in secciones.items():
        patron = re.compile(rf"(<!-- INICIO:{nombre} -->)\n.*?\n(<!-- FIN:{nombre} -->)", re.S)
        if patron.search(texto):
            texto = patron.sub(lambda mo: f"{mo.group(1)}\n{cuerpo}\n{mo.group(2)}", texto)
            hechas.append(nombre)
    if not hechas:
        print(f"aviso: {ruta_md} no tiene ninguna marca <!-- INICIO:nombre -->", file=sys.stderr)
        return
    with open(ruta_md, "w", encoding="utf-8") as fh:
        fh.write(texto)
    print(f"actualizado {ruta_md}: {', '.join(hechas)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=CSV_POR_DEFECTO)
    ap.add_argument("--perfil", default=PERFIL_POR_DEFECTO)
    ap.add_argument("--actualizar", metavar="ARCHIVO.md", action="append",
                    help="se puede repetir para actualizar varios archivos")
    args = ap.parse_args()
    if not os.path.exists(args.csv):
        sys.exit(f"no existe {args.csv}: corre primero bench/medir.sh")
    secciones = construir(cargar(args.csv), args.perfil)
    if args.actualizar:
        for ruta_md in args.actualizar:
            actualizar(ruta_md, secciones)
    else:
        for nombre, cuerpo in secciones.items():
            print(f"\n=== {nombre} ===\n{cuerpo}")


if __name__ == "__main__":
    main()
