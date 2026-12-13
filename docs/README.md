# Informe

- [01. Arquitectura del servicio](./01-arquitectura.md): componentes, diagrama, contrato HTTP y por qué las imágenes viajan en crudo.
- [02. El motor: filtros, paralelización y mediciones](./02-motor.md): gaussiano, Sobel, histograma, ecualización, Otsu, T(p), S(p), E(p), perfilado, localidad, Amdahl y SonarQube.
- [03. Despliegue](./03-despliegue.md): Docker Compose, Kubernetes en Amazon EKS, flujos de Actions, mediciones del servicio, gasto y apagado.
- [04. Conclusiones](./04-conclusiones.md)

Datos de las tablas: [`mediciones/motor.csv`](../mediciones/motor.csv) y [`mediciones/servicio.csv`](../mediciones/servicio.csv).

## Criterio de la rúbrica y archivo donde se atiende

| Criterio | Archivo | Sección |
|---|---|---|
| Corrección de los filtros nuevos | [02-motor.md](./02-motor.md) | Corrección; Evidencia de salida paralela idéntica; 3.3, 4.4, 6.3 y 7.3 (pruebas de correctitud) |
| Paralelización con OpenMP | [02-motor.md](./02-motor.md) | Gaussiano separable (reparto por filas y planificación); 3.2 y 7.2 (paralelización); 4.3 (histograma privado); 5 (false sharing) |
| Instrumentación y análisis | [02-motor.md](./02-motor.md) | Tiempos y escalado; Perfilado; Optimización de localidad; 8 (Amdahl en Otsu); 9 (resumen) |
| Separación de componentes y despliegue local | [01-arquitectura.md](./01-arquitectura.md), [03-despliegue.md](./03-despliegue.md) | 01: Diagrama, Contrato HTTP, Por qué las imágenes viajan en crudo. 03: 1. Despliegue local con Docker Compose |
| Despliegue en la nube con Kubernetes | [03-despliegue.md](./03-despliegue.md) | 2. Despliegue en la nube: Manifiestos, Clúster, Medición en la nube, Gasto del crédito, Apagado del clúster |
| Automatización y calidad de código | [02-motor.md](./02-motor.md), [03-despliegue.md](./03-despliegue.md) | 02: 11 (SonarQube y CI). 03: Flujos de GitHub Actions |
| Informe y conclusiones | [04-conclusiones.md](./04-conclusiones.md) | todo el archivo |

## Archivos de código por criterio

| Criterio | Archivos |
|---|---|
| Filtros y paralelización | `motor/src/`, `motor/tests/`, `motor/bench/` |
| Servicio y despliegue local | `trabajador/`, `despachador/`, `deploy/local/docker-compose.yml`, `deploy/local/medir.sh` |
| Kubernetes | `deploy/nube/*.yaml` (incluye `eksctl-cluster.yaml`) |
| Automatización | `.github/workflows/ci.yml`, `.github/workflows/deploy.yml`, `.github/workflows/cluster.yml`, `sonar-project.properties` |
