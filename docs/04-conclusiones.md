# Conclusiones

Este archivo resume el estado del proyecto hasta la sección 5 del enunciado:

- los filtros nuevos en C++;
- la paralelización con OpenMP;
- la instrumentación y la optimización de localidad;
- la arquitectura del servicio, con su trabajador y su despachador.

El despliegue con Docker Compose, GKE, GitHub Actions y SonarQube todavía no
está implementado. Las conclusiones sobre el servicio se completarán cuando
existan esas mediciones.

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

## 3. El servicio: lo que está probado y lo que falta medir

El trabajador y el despachador se probaron con el binario real del motor:

- `trabajador/pruebas_contrato.py` comprueba el contrato HTTP: códigos
  200/400/404/405/415, cabeceras `X-Tiempo-Ms` y `X-Hilos`, y las sondas
  `/healthz` y `/readyz`.
- `trabajador/pruebas_concurrencia.py` comprueba el límite de procesos
  simultáneos por réplica.
- `despachador/pruebas_despachador.py` comprueba el reparto concurrente, los
  reintentos ante `503`, la ausencia de reintentos ante `400` y el formato de
  `mediciones/servicio.csv`.

Las dos imágenes se construyen y el trabajador responde a sus sondas dentro
del contenedor.

**Todavía no hay mediciones de throughput del servicio.** Se medirá con el
`docker-compose.yml` del siguiente punto, con 1 y 4 trabajadores. Por eso
`mediciones/servicio.csv` solo tiene la cabecera. Las filas que tenía antes se
quitaron porque no se sabía con qué configuración se tomaron y no se podían
reproducir con los archivos del repositorio.

Una decisión ya tomada condiciona esa medición: cada réplica tiene un
presupuesto fijo de CPU, `OMP_NUM_THREADS=2` y `MAX_EN_VUELO=1`. Sin ese
límite, cada réplica usaría todos los núcleos de la máquina. La comparación de
1 contra 4 trabajadores en un solo host mediría entonces la sobresuscripción y
no el reparto (ver [03-despliegue.md](./03-despliegue.md) §2).

La decisión de arquitectura que más simplifica el despliegue es dejar el
cómputo en C++ y hacer que el trabajador solo transporte bytes por
`stdin`/`stdout`:

- el trabajador no monta volúmenes, no escribe archivos temporales y no guarda
  estado, así que cualquier réplica puede atender cualquier imagen;
- el despachador es el único que ve `entrada/`, `salida/` y el CSV, así que
  escalar trabajadores no multiplica los accesos al disco ni crea carreras
  sobre el lote.

## 4. Limitaciones y trabajo pendiente

- **Docker Compose (sección 6).** Falta `deploy/local/docker-compose.yml` y
  la medición de 64 imágenes de $1024\times1024$ con 1 y 4 trabajadores.
- **GKE (sección 7).** `deploy/nube/` está vacío: no hay manifiestos ni
  despliegue, y no hay medición con 1 y 3 réplicas.
- **GitHub Actions y SonarQube (secciones 8 y 9).** No hay flujo de
  integración continua ni análisis estático.
- **Medición del motor en una sola máquina.** Las cifras del motor son de una
  máquina con 6 núcleos físicos y 12 hilos. Con $p=8$ ya hay núcleos con dos
  hilos (SMT), lo que también explica parte de la caída de $E(8)$.
- **La cadena del servicio usa el gaussiano separable sin bloques.**
  `gaussiano_bloques` produce los mismos bytes y escala mejor. Falta decidir
  si se adopta en la cadena del lote.

## 5. Cierre

El motor cumple lo que pide el enunciado:

- filtros correctos;
- salida paralela idéntica byte a byte a la secuencial;
- mediciones con metodología común;
- una optimización de localidad medida antes y después.

El servicio ya separa el cómputo, el transporte y el almacenamiento, y tiene
un presupuesto de CPU por réplica. Esa separación es la que debe permitir
pasar de un contenedor a varias réplicas en Compose y en Kubernetes sin
reescribir la aplicación. Esta afirmación se confirmará con las mediciones
pendientes.
