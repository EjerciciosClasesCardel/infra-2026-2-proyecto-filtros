# Informe

- [Arquitectura del servicio](./01-arquitectura.md)
- [El motor: filtros, paralelización y mediciones](./02-motor.md)
- [Despliegue](./03-despliegue.md)
- [Conclusiones](./04-conclusiones.md)

## Criterio de la rúbrica y archivo donde se atiende

| Criterio | Archivo | Estado |
|---|---|---|
| 1. Corrección de los filtros | [02-motor.md](./02-motor.md) §1 y §3 | A y B hechos; C (pruebas en GitHub Actions) pendiente |
| 2. Paralelización con OpenMP | [02-motor.md](./02-motor.md) §2, §7 y §9 | Hecho |
| 3. Instrumentación y análisis | [02-motor.md](./02-motor.md) §4, §5, §6 y §8 | Hecho |
| 4. Separación de componentes y despliegue local | [01-arquitectura.md](./01-arquitectura.md) y [03-despliegue.md](./03-despliegue.md) §1–§4 | Hecho: Compose con una orden y 24.08 / 57.04 imágenes/s con 1 / 4 trabajadores |
| 5. Despliegue en la nube con Kubernetes | [03-despliegue.md](./03-despliegue.md) §5 | Hecho: manifiestos con `requests`, `limits` y sondas desplegados en GKE; 20.27 / 48.82 imágenes/s con 1 / 3 réplicas; clúster eliminado y verificado; comparación de 1 a 3 hilos por réplica (§5.6); gasto del tablero: USD 0.25 la primera sesión, **la segunda pendiente** |
| 6. Automatización y calidad de código | — | Pendiente (GitHub Actions y SonarQube) |
| 7. Informe y conclusiones | [04-conclusiones.md](./04-conclusiones.md) | Parcial: faltan las secciones de GitHub Actions y SonarQube |
