"""Renderiza los YAML versionados para una corrida GKE, sin dependencias externas."""
import argparse
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


def render(destino, trabajador, despachador, corrida, replicas):
    for imagen in (trabajador, despachador):
        if not re.fullmatch(r'[a-z0-9.-]+-docker\.pkg\.dev/[a-z0-9.-]+/[a-z0-9_-]+/[a-z0-9_-]+:[0-9a-f]{40}', imagen):
            raise ValueError(f'Imagen sin referencia de Artifact Registry y SHA completo: {imagen}')
    if replicas not in (1, 3) or not re.fullmatch(r'[a-z0-9-]{1,35}', corrida):
        raise ValueError('Corrida inválida o cantidad de réplicas distinta de 1 o 3')
    destino.mkdir(parents=True, exist_ok=True)
    for nombre in ('namespace', 'configmap', 'pvc', 'service', 'deployment', 'job'):
        contenido = (BASE / f'{nombre}.yaml').read_text(encoding='utf-8')
        contenido = contenido.replace('trabajador-proyecto:local', trabajador)
        contenido = contenido.replace('despachador-proyecto:local', despachador)
        if nombre == 'deployment':
            contenido = contenido.replace('replicas: 3', f'replicas: {replicas}')
        if nombre == 'job':
            job = f'despachador-{corrida}-r{replicas}'
            contenido = contenido.replace('  name: despachador\n', f'  name: {job}\n', 1)
            contenido = contenido.replace('value: "minikube"', 'value: "gke"')
            contenido = contenido.replace('value: "3"', f'value: "{replicas}"')
            contenido = contenido.replace('/datos/mediciones/servicio.csv', f'/datos/mediciones/{job}.csv')
        (destino / f'{nombre}.yaml').write_text(contenido, encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--salida', type=Path, required=True)
    parser.add_argument('--trabajador', required=True)
    parser.add_argument('--despachador', required=True)
    parser.add_argument('--corrida', required=True)
    parser.add_argument('--replicas', type=int, choices=(1, 3), required=True)
    args = parser.parse_args()
    render(args.salida, args.trabajador, args.despachador, args.corrida, args.replicas)
