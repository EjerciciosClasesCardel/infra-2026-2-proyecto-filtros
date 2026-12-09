"""Valida el CSV impreso por cada Job; no inventa filas ni modifica el CSV local."""
import argparse
import csv
import io
import math
from pathlib import Path

CAMPOS = ['entorno', 'trabajadores', 'concurrencia', 'imagenes', 'segundos']


def extraer(log, replicas):
    filas = [line.strip() for line in log.splitlines() if line.startswith('gke,')]
    if len(filas) != 1:
        raise ValueError(f'Se esperaba exactamente una fila GKE; hay {len(filas)}')
    fila = next(csv.reader(io.StringIO(filas[0])))
    if len(fila) != 5 or fila[:4] != ['gke', str(replicas), '8', '64']:
        raise ValueError(f'Medición inesperada: {fila}')
    segundos = float(fila[4])
    if not math.isfinite(segundos) or segundos <= 0:
        raise ValueError('Tiempo no válido')
    return fila


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--logs', type=Path, required=True)
    p.add_argument('--replicas', type=int, choices=(1, 3), required=True)
    p.add_argument('--csv', type=Path, required=True)
    a = p.parse_args()
    fila = extraer(a.logs.read_text(encoding='utf-8'), a.replicas)
    nuevo = not a.csv.exists()
    with a.csv.open('a', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        if nuevo:
            w.writerow(CAMPOS)
        w.writerow(fila)
    print(f'GKE: {a.replicas} réplicas, {64 / float(fila[4]):.2f} imágenes/s')
