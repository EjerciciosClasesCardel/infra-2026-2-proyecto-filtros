# Conclusiones

Este archivo resume el estado del proyecto hasta la sección 7 del enunciado:

- los filtros nuevos en C++;
- la paralelización con OpenMP;
- la instrumentación y la optimización de localidad;
- la arquitectura del servicio, con su trabajador y su despachador;
- el despliegue local con Docker Compose y el despliegue en GKE.

El flujo de GitHub Actions se ejecutó en GitHub con el clúster apagado y encendido,
y SonarQube se ejecutó en un contenedor local, con dos hallazgos corregidos.

## 1. Los filtros y su corrección

Los seis filtros del motor —escala de grises, caja, gaussiano separable, Sobel,
ecualización y Otsu— están implementados en versión secuencial y paralela. La
corrección no se apoya en comparar la versión paralela consigo misma: las
salidas esperadas de `motor/tests/datos/` se calcularon con una implementación
aparte de las mismas definiciones, y `comparar` decide byte a byte. Además, la
versión paralela se compara contra la secuencial con 1 y 8 hilos, y la cadena
completa con las dos.

Esa forma de probar encontró el punto delicado del proyecto: dos versiones
pueden producir el mismo resultado visual y no el mismo archivo. Por eso las
reglas de borde, el redondeo y la acumulación entera del histograma están
fijadas en las convenciones del README y no cambian entre versiones.

## 2. Lo que muestran las mediciones del motor

Las cifras completas están en [02-motor.md](./02-motor.md) y en
`mediciones/motor.csv`. Los resultados que más pesaron en las decisiones fueron:

| Hallazgo | Dato |
|---|---|
| El gaussiano separable vence a la forma directa 5x5 | 558.3 ms contra 1580.4 ms (2.83×) |
| La optimización de localidad mejora el gaussiano con 8 hilos | 297.7 ms contra 115.9 ms (2.57×); $E(8)$ pasa de 0.23 a 0.46 |
| Los histogramas privados vencen al acumulador compartido | 5.0 ms contra 54.2 ms con 8 hilos (10.8×) |
| La cadena del lote escala menos que sus filtros | $S(8)=2.16$, $E(8)=0.27$ |

La conclusión técnica es que el límite no es el número de núcleos sino la
memoria. El gaussiano es el filtro que peor escala porque escribe y relee un
intermedio de cientos de MiB; recorrerlo por bloques de filas reduce el tráfico
y el RSS a la cuarta parte. El acumulador compartido con `atomic` muestra el
otro extremo: agregar hilos a una misma línea de caché serializa el trabajo y
puede ser más lento que un solo hilo. En la cadena, el gaussiano domina el
tiempo y arrastra el speedup del conjunto.

## 3. El servicio: Compose y GKE

El trabajador y el despachador se probaron con el binario real del motor:

- `trabajador/pruebas_contrato.py` comprueba el contrato HTTP (códigos
  200/400/404/405/415, `X-Tiempo-Ms`, `X-Hilos`, `/healthz` y `/readyz`).
- `trabajador/pruebas_concurrencia.py` comprueba el límite de procesos del
  motor por réplica.
- `despachador/pruebas_despachador.py` comprueba el reparto, los reintentos y
  el formato de `mediciones/servicio.csv`.

`deploy/local/docker-compose.yml` levanta el servicio completo con una sola
orden y, con `datos/entrada/` vacía, genera solo el lote de 64 imágenes de
$1024\times1024$. El resultado, con `CONCURRENCIA=8` y 2 hilos por trabajador
(mediana de 5 corridas por configuración, detalle en
[03-despliegue.md](./03-despliegue.md) §4):

| Trabajadores | Mediana | Imágenes/s | Speedup | Eficiencia |
|---:|---:|---:|---:|---:|
| 1 | 2.658 s | 24.08 | 1.00 | 1.00 |
| 4 | 1.122 s | 57.04 | 2.37 | 0.59 |

Cuatro trabajadores no dan 4× por dos causas medidas o deducidas de medidas:

1. El motor por imagen pasa de 43.0 a 57.2 ms cuando corren 4 a la vez. Son 8
   hilos de OpenMP sobre 6 núcleos físicos que comparten caché y memoria. Esto
   solo limitaría el speedup a cerca de 3.0.
2. Unos 0.23 s del lote (≈ 20 %) no son motor. Se obtienen por diferencia y es
   consistente con el despachador (un único proceso de Python que mueve unos
   240 MB/s), el arranque y la cola final del lote, pero no se aislaron.

Con 1 trabajador el tiempo del lote coincide con $64\times$ el tiempo del
motor (error cercano al 2 %), así que el reparto por HTTP y el despachador no
son el cuello de botella en ese caso. Esa conclusión no vale para 4.

### 3.1 El mismo servicio en GKE

Los mismos manifiestos se desplegaron en un clúster de GKE (3 nodos
`e2-standard-4`, un pod de trabajador por nodo) y se midió el mismo lote con 1 y
con 3 réplicas detrás de un `Service` `ClusterIP`. Mediana de 5 corridas, detalle
en [03-despliegue.md](./03-despliegue.md) §5.5:

| Entorno | Réplicas | Mediana | Imágenes/s | Speedup | Eficiencia | Motor por imagen |
|---|---:|---:|---:|---:|---:|---:|
| Local | 1 | 2.658 s | 24.08 | 1.00 | 1.00 | 43.0 ms |
| Local | 4 | 1.122 s | 57.04 | 2.37 | 0.59 | 57.2 ms |
| GKE | 1 | 3.157 s | 20.27 | 1.00 | 1.00 | 48.6 ms |
| GKE | 3 | 1.311 s | 48.82 | 2.41 | 0.80 | 47.5 ms |

El servicio pasó de Compose a Kubernetes **sin reescribir la aplicación**: lo
único que cambió fue cómo se declara el despliegue y cómo el despachador conoce
el número de réplicas (explícito, porque detrás de un `ClusterIP` el DNS devuelve
una sola IP). Lo que cambió en el rendimiento:

- **El motor no se degrada al agregar réplicas en nodos distintos** (48.6 a
  47.5 ms por imagen), mientras que con 4 trabajadores en una sola máquina
  subió de 43.0 a 57.2 ms. Por eso la eficiencia de 3 réplicas en GKE (0.80) es
  mayor que la de 4 trabajadores en local (0.59), aunque las dos máquinas y los
  números de réplicas son distintos y la comparación tiene esa reserva.
- **Con 1 réplica GKE es 18.8 % más lento que la máquina local.** Es consistente
  con que un vCPU de GCP es un hilo de hardware, pero esa causa no se aisló.
- **Con 3 réplicas unos 0.30 s (23 %) del lote no son motor**, por diferencia.
  Compatible con el despachador, el reparto aleatorio de `kube-proxy` y la cola
  final del lote, sin que se haya medido cuál pesa más.

### 3.2 Hilos frente a réplicas

Una segunda sesión en GKE varió los hilos por réplica (`OMP_NUM_THREADS` de 1 a
3), con el mismo lote y la mediana de 5 corridas ([03-despliegue.md](./03-despliegue.md)
§5.6). Cada réplica en su propio nodo de 4 vCPU:

| Réplicas × hilos | Hilos totales | Mediana | Imágenes/s | Motor por imagen |
|---|---:|---:|---:|---:|
| 1 × 1 | 1 | 3.736 s | 17.13 | 57.7 ms |
| 1 × 2 | 2 | 2.897 s | 22.09 | 44.6 ms |
| 1 × 3 | 3 | 3.723 s | 17.19 | 57.5 ms |
| 3 × 1 | 3 | 1.768 s | 36.20 | 62.9 ms |
| 3 × 2 | 6 | 1.385 s | 46.21 | 47.8 ms |

- **A igual cantidad de hilos, las réplicas ganan:** con 3 hilos en total, 3
  réplicas de 1 hilo son 2.1 veces más rápidas que una réplica de 3 hilos.
- **Dentro de una réplica, el segundo hilo ayuda y el tercero no:** 1 a 2 hilos
  mejora el lote 1.29 veces; con 3 hilos vuelve al tiempo de 1. No se averiguó
  la causa (los 4 vCPU son 2 núcleos físicos, pero esa hipótesis no se probó).
- **Escalar réplicas rinde igual con 1 y 2 hilos:** speedup 2.11 y 2.09 con 3
  réplicas (eficiencia 0.70 en ambos casos).

**Conclusión.** Conviene agregar réplicas mientras haya nodos libres, y reservar
más hilos por réplica solo si importa la latencia de una imagen, sin pasar de 2
en estos nodos. Es un resultado de esta máquina, con 5 corridas y sin probar 4
hilos o más (no caben junto al despachador); no se generaliza.

**Decisión de diseño que se confirmó:** fijar `OMP_NUM_THREADS=2` y
`MAX_EN_VUELO=1` por réplica. Con 4 réplicas, el servicio usa 8 de los 12
hilos de la máquina y no hay sobresuscripción; sin ese límite, cada réplica
habría tomado los 12 hilos. Esa comparación (con y sin límite) no se midió.

Otra decisión que simplifica el despliegue es dejar el cómputo en C++ y que el
trabajador solo transporte bytes por `stdin`/`stdout`: no monta volúmenes, no
escribe archivos temporales y no guarda estado, y solo el despachador ve
`datos/` y `mediciones/`. Escalar trabajadores no multiplica los accesos al
disco.

## 4. Limitaciones y trabajo pendiente

- **Gasto en GKE.** La primera sesión costó USD 0.25 según el tablero de
  facturación (Compute Engine 0.16, Kubernetes Engine 0.05, Networking 0.03),
  consultado el mismo día. **El gasto de la segunda sesión todavía no aparece** en
  el tablero y está pendiente. El tablero actualiza con horas de retraso, así que
  las cifras podrían ajustarse. El clúster se eliminó tras cada sesión (evidencia
  en `mediciones/evidencias/eliminacion-cluster.txt` y `eliminacion-cluster-2.txt`).
- **Las mediciones de GKE y las locales salen de entornos distintos** (nodos
  `e2-standard-4` contra un Ryzen 5 5500U), y el número de réplicas también
  difiere (3 contra 4); solo se comparan las tendencias.
- **No se probó con 4 hilos o más por réplica** (no caben junto al despachador en
  nodos de 4 vCPU), y no se averiguó por qué el tercer hilo no mejora el lote.
- **Variación entre sesiones de ≈ 5–8 %** en la misma configuración (1 réplica y
  2 hilos: 3.157 s y 2.897 s), así que solo se comparan cifras de una misma sesión.
- **GitHub Actions (sección 8): verificado en GitHub.** El flujo compila
  con `-Wall -Wextra -Werror`, ejecuta las pruebas de corrección (paralelo contra
  secuencial, byte a byte) y las del servicio, publica las imágenes con
  `${{ github.sha }}` y despliega con `kubectl rollout status`
  ([03-despliegue.md](./03-despliegue.md) §6). Se verificaron en GitHub la
  autenticación con Workload Identity Federation, la publicación, el acceso al
  clúster por el punto DNS y el `rollout` 3/3 (corrida `47551688422`), y con el
  clúster apagado el flujo publica pero declara que no desplegó (corrida
  `47547942806`). Queda pendiente solo el gasto de la sesión del tablero.
- **SonarQube (sección 9): análisis local, sin C++.** Se analizó con la imagen oficial
  `sonarqube:community` y el escáner oficial ([03-despliegue.md](./03-despliegue.md) §7): 6
  hallazgos antes, 1 después de corregir dos reglas de Kubernetes (token de la API montado sin
  uso y falta de límite de disco efímero). La edición Community **no analiza C++**, así que el
  motor queda sin análisis de Sonar y se controla solo con `-Wall -Wextra -Werror` y las
  pruebas byte a byte. Queda abierto `python:S5332` (HTTP sin TLS entre pods, aceptado por ser
  tráfico interno `ClusterIP`). El flujo `calidad.yml`, que repite el análisis con el contenedor dentro del ejecutor de GitHub, se ejecutó en GitHub (corrida `47557697725`, [03-despliegue.md](./03-despliegue.md) §7.6), sin secretos y con la evidencia como artefacto.
- **Dos máquinas distintas.** Las mediciones del motor (Ryzen 5 4600G, WSL2) y
  las del servicio (Ryzen 5 5500U, Ubuntu nativo) salen de equipos diferentes;
  sus cifras absolutas no se comparan.
- **El despachador no se aisló.** No hay una medición que separe cuánto del
  tiempo con 4 trabajadores es despachador, red o cola final.
- **Solo 5 corridas por configuración**, con una dispersión de 2.634–2.818 s
  (1 trabajador) y 1.047–1.177 s (4 trabajadores).
- **La cadena del servicio usa el gaussiano separable sin bloques.**
  `gaussiano_bloques` produce los mismos bytes y escala mejor. Falta decidir
  si se adopta en la cadena del lote.

## 5. Cierre

El motor cumple lo que pide el enunciado: filtros correctos, salida paralela
idéntica byte a byte, mediciones con metodología común y una optimización de
localidad medida antes y después. El servicio local levanta con una sola orden
de Compose y alcanza 57 imágenes/s con 4 trabajadores frente a 24 con uno. En
GKE, los mismos componentes con 3 réplicas detrás de un `Service` dan 48.8
imágenes/s frente a 20.3 con una réplica (speedup 2.41), sin reescribir la
aplicación: la separación entre cómputo, transporte y almacenamiento se
trasladó tal cual. Con la misma cantidad de hilos, repartirlos en réplicas fue
2.1 veces más rápido que concentrarlos en una (§3.2). La primera sesión de GKE
costó USD 0.25 según el tablero de facturación; el gasto de la segunda está
pendiente.
