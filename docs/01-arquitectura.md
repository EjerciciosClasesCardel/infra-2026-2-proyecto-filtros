# Arquitectura del servicio

## Visión general

El sistema procesa un lote de imágenes PPM aplicando una cadena de filtros. Tiene tres piezas:

| Componente | Lenguaje | Responsabilidad |
|---|---|---|
| Motor | C++17 + OpenMP | Aplica los filtros a una imagen. Paralelismo de memoria compartida dentro de un nodo. |
| Trabajador | Python (Flask + gunicorn) | Expone el motor por HTTP. Es sin estado, así que se puede replicar. |
| Despachador | Python (biblioteca estándar) | Lee el lote, reparte las imágenes entre los trabajadores con varias peticiones a la vez y mide el tiempo total. |

Hay dos niveles de paralelismo: **dentro de cada imagen** (hilos OpenMP en el motor) y **entre imágenes** (varias peticiones simultáneas a varias réplicas del trabajador).

```mermaid
flowchart LR
    V[(volumen lote<br>/datos/entrada)] --> D[Despachador<br>ThreadPoolExecutor]
    D -- POST /procesar --> T1[Trabajador 1]
    D -- POST /procesar --> T2[Trabajador 2]
    D -- POST /procesar --> Tn[Trabajador N]
    T1 --> M1[motor C++/OpenMP]
    T2 --> M2[motor C++/OpenMP]
    Tn --> Mn[motor C++/OpenMP]
    D --> S[(/datos/salida)]
    D --> C[mediciones/servicio.csv]
```

## Flujo de una imagen

1. El despachador lee `imgXX.ppm` desde `/datos/entrada`.
2. Envía `POST http://trabajador:8000/procesar?filtros=<cadena>` con los bytes de la imagen en el cuerpo.
3. El trabajador valida la cadena, escribe el cuerpo en un directorio temporal y ejecuta `motor <filtros> entrada salida`.
4. El trabajador responde con los bytes del resultado y las cabeceras `X-Tiempo-Ms` (tiempo del motor) y `X-Hilos` (valor de `OMP_NUM_THREADS`).
5. El despachador guarda el resultado en `/datos/salida`. Cuando termina el lote, agrega una fila a `mediciones/servicio.csv`.

## Contrato HTTP del trabajador

| Ruta | Método | Respuesta |
|---|---|---|
| `/procesar?filtros=a,b,c` | POST | 200 con la imagen procesada (`application/octet-stream`). 400 si falta `filtros`, si un filtro es desconocido, si el cuerpo está vacío o si el motor rechaza la cadena. |
| `/healthz` | GET | Siempre 200. Indica que el proceso está vivo (liveness). |
| `/readyz` | GET | 200 solo si el binario del motor existe y se puede ejecutar. Si no, 503 (readiness). |

Filtros válidos: `gris`, `caja`, `gaussiano`, `sobel`, `otsu`.

`/healthz` y `/readyz` están separados a propósito. Si el motor falta, el contenedor está vivo pero no debe recibir tráfico. Reiniciarlo no arregla nada, pero sacarlo del balanceo sí evita errores. Compose usa `/readyz` en su `healthcheck`, y Kubernetes lo usa en la `readinessProbe`.

## Decisiones de diseño

- **El motor se llama como proceso aparte** (`subprocess`) y no como extensión de Python. Así el cómputo pesado no pasa por el GIL, el motor se prueba solo desde la línea de comandos y el trabajador queda muy delgado.
- **El trabajador no tiene estado.** No guarda nada entre peticiones (usa un `TemporaryDirectory` que se borra al responder). Por eso escalar es tan simple como levantar más réplicas detrás del mismo nombre.
- **gunicorn con 2 procesos** atiende peticiones simultáneas dentro de cada contenedor. El servidor de desarrollo de Flask no sirve para producción.
- **El despachador usa hilos** (`ThreadPoolExecutor`). Cada petición pasa casi todo el tiempo esperando la red, y mientras espera se libera el GIL, así que los hilos bastan y no hacen falta procesos.
- **El balanceo es por DNS.** En Compose, el nombre `trabajador` resuelve a todas las réplicas. En GKE, el `Service` hace lo mismo. El despachador no conoce cuántos trabajadores hay.
- **La configuración va en variables de ambiente** (`TRABAJADOR_URL`, `CONCURRENCIA`, `FILTROS`, `OMP_NUM_THREADS`). La misma imagen sirve para local y para la nube.
- **El lote se genera dentro del volumen.** Si `/datos/entrada` está vacío, el despachador genera las 64 imágenes de 1024x1024 con `generar`. Así todo se levanta con una sola orden y no se suben imágenes grandes al repositorio.

## Manejo de fallos

| Fallo | Comportamiento |
|---|---|
| Cadena de filtros inválida | 400 inmediato, sin ejecutar el motor. |
| El motor falla con la imagen | 400 con el `stderr` del motor. |
| El trabajador todavía no está listo | El despachador espera a que el `healthcheck` pase (`depends_on: service_healthy`). |
| Una réplica cae | Compose y Kubernetes pueden reiniciarla. Las otras siguen atendiendo porque no hay estado compartido. |