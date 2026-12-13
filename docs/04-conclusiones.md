# Conclusiones

Este archivo lee las cifras medidas, deja constancia de lo que se intentó y no funcionó, de los límites que se encontraron y de lo que se haría distinto con más tiempo. Las cifras del motor se actualizan solas desde `mediciones/motor.csv` (ver `02-motor.md`); las del servicio están en `03-despliegue.md`.

## 1. Lectura de las cifras

### 1.1 El motor

<!-- INICIO:cifras -->
- **Cadena completa:** $S(4) = 2.52$ y $S(8) = 2.98$; eficiencias $E(4) = 0.63$ y $E(8) = 0.37$. Pasar de 4 a 8 hilos cambió el tiempo por un factor de 1.18 (un factor de 2 sería escalado perfecto, y esta máquina solo tiene 4 núcleos físicos).
- **Mejor y peor escalado con 8 hilos:** `sobel` con $E(8) = 0.49$ y `gaussiano` con $E(8) = 0.28$.
- **Separable contra directo 5x5**, con un hilo: 2.07 veces más rápido (10 multiplicaciones por píxel contra 25).
- **Optimización de localidad (gaussiano por bloques):** mejora de 1.49× con 1 hilo y de 2.55× con 8; eficiencia con 8 hilos de 0.28 a 0.48.
- **Histograma con 8 hilos:** el acumulador compartido es 58.8 veces más lento que los histogramas privados.
<!-- FIN:cifras -->

Lo que estas cifras dicen, en orden de importancia:

1. **La mejora algorítmica pesó más que los núcleos.** Pasar del gaussiano directo al separable (de 25 a 10 multiplicaciones por píxel) redujo el tiempo con *un solo hilo* en un factor que ningún aumento de hilos alcanza en este filtro. Antes de paralelizar un stencil conviene preguntarse si hay una forma que haga menos trabajo.
2. **Con 8 hilos se paga el SMT, no se compran núcleos.** La máquina tiene 4 núcleos físicos y 8 hilos lógicos: con $p = 8$ dos hilos comparten núcleo, caché y unidades de ejecución. Por eso la eficiencia cae de forma visible entre $p = 4$ y $p = 8$ en todos los filtros, y no es un defecto del código sino del hardware.
3. **Lo que no escala es memoria y trabajo secuencial, no cómputo.** Los cuatro filtros nuevos hacen muy pocas operaciones por byte que leen, así que en cuanto unos pocos hilos saturan el ancho de banda de memoria, agregar más no ayuda. Y quedan trozos secuenciales que ningún hilo comparte: la copia de la imagen de salida y, en el gaussiano de dos pasadas, la inicialización de 128 MiB de la intermedia (`02-motor.md`, sección 5.3). Con una fracción secuencial $f$, el techo es $1/f$ sin importar $p$.
4. **El barrido de Otsu se dejó secuencial y fue lo correcto.** Son 255 iteraciones contra $16{,}7 \cdot 10^6$ píxeles: su costo es del orden de un microsegundo y no limita el speedup. El tiempo secuencial de `otsu` está en otra parte: en la copia de la salida y en la suma de los histogramas.
5. **El acumulador compartido es inviable, aun con un hilo.** `atomic` es más lento que los histogramas privados incluso sin competencia, por el costo de la instrucción atómica; con varios hilos se suma el viaje de la línea de caché entre núcleos y el recorrido queda serializado. La versión con histogramas privados convierte una reducción en un map más una suma de $p \times 256$ valores.
6. **El relleno contra el false sharing es una garantía, no una promesa de velocidad.** Con 2 KiB por histograma, solo la línea de frontera entre dos histogramas vecinos puede compartirse, y solo la tocan los píxeles de nivel extremo. El relleno de 64 bytes lo elimina por construcción, pero el efecto en el tiempo es pequeño y de la misma magnitud que el ruido de la medición (la columna de 1 hilo, donde el false sharing es imposible, da la cota de ese ruido). La evidencia directa está en `cache-misses` de `perf stat`.

### 1.2 El servicio local (Compose)

Con el lote de 64 imágenes de 1024x1024 y `OMP_NUM_THREADS=2` por trabajador:

| Trabajadores | Segundos | Imágenes por segundo | $S$ | $E$ |
|---|---|---|---|---|
| 1 | 3,15 | 20,29 | 1,00 | 1,00 |
| 4 | 1,43 | 44,65 | 2,20 | 0,55 |

Pasar de 1 a 4 trabajadores multiplicó el throughput por 2,20, no por 4. Hay tres razones que se pueden sostener con lo que se sabe del sistema, y una cuarta que es hipótesis:

- **Con un trabajador, la máquina está casi ociosa.** El trabajador ejecuta **un motor a la vez**, y cada uno corre el motor con 2 hilos. Aunque el despachador mantenga 8 peticiones en vuelo, solo dos hilos de 8 trabajan: la concurrencia del despachador no se traduce en paralelismo dentro de un trabajador. Con cuatro trabajadores se ocupan los 8 hilos lógicos.
- **Esos 8 hilos son 4 núcleos físicos.** Duplicar de 4 a 8 hilos lógicos no duplica la capacidad, así que el techo de $4\times$ ya estaba por debajo en esta máquina.
- **El reparto no crea capacidad nueva.** Con cuatro trabajadores de dos hilos en una máquina de ocho hilos, el cómputo ya ocupa la máquina: lo que se observa es cómo se comporta el servicio cuando está saturada.
- *(Hipótesis, no medida.)* Parte del tiempo por petición no es cómputo del motor: es leer y escribir los temporales, lanzar el proceso del motor con `subprocess` y mover 3 MiB por HTTP. Para confirmarlo habría que descomponer el tiempo por petición y comparar `X-Tiempo-Ms` (solo el motor) con el tiempo total medido por el despachador.

### 1.3 La nube (GKE)

<!-- COMPLETAR cuando estén las cifras de GKE (03-despliegue.md, sección 2.8): throughput con 1 y con 3 réplicas, S y E, y una comparación con las dos filas locales. Con una frase sobre el hardware distinto (e2-standard-4 contra el i7), de modo que la comparación sea del *comportamiento* al subir réplicas y no del valor absoluto. Con una réplica por nodo (2 CPU por réplica en nodos de 4 vCPU), las tres réplicas no compiten entre sí por núcleos, a diferencia del caso local: si el $E$ en la nube sale mejor que el local, esa es la primera explicación. -->

## 2. Qué se intentó y no funcionó

- **Un acumulador compartido para el histograma.** Fue la primera idea natural (`#pragma omp atomic`) y se mantiene en el código solo como punto de comparación: no mejora con más hilos.
- **Paralelizar el barrido de Otsu.** No se intentó, por decisión de diseño y por la estimación de Amdahl de `02-motor.md`: repartir 255 iteraciones solo agrega el costo de sincronizar.
- **La publicación de las imágenes en Actions falló al principio.** El paso `docker build -t ... ./trabajador` tomaba la carpeta `trabajador/` como contexto de construcción, pero los Dockerfiles copian `motor/` y `trabajador/app.py` desde la raíz del repositorio, y el paso terminó con `failed to read dockerfile: open Dockerfile: no such file or directory` (`docs/evidencias/05-fallo-dockerfile.png`). Se corrigió construyendo con `-f <componente>/Dockerfile` y la raíz como contexto.
- **Los avisos de SonarQube no se corrigieron todos.** Se corrigieron dos hallazgos de los scripts (`[ ]` por `[[ ]]`, `03-despliegue.md`, sección 2.7). Quedan abiertos, a propósito: una inyección en el registro de eventos de `motor/src/main.cpp` (gravedad baja) y los avisos del Dockerfile del despachador (dependencias sin versión fija y usuario root).
- **El gaussiano de dos pasadas con `parallel for` simple no escala bien.** Es el punto de partida correcto (cada pasada es un stencil por filas), pero deja 128 MiB de intermedia que se escriben y se leen de memoria principal y una inicialización secuencial. La optimización de localidad (gaussiano fusionado por bloques de filas) existe por eso.

## 3. Límites que se encontraron

- **Una sola máquina, portátil y con SMT.** Las mediciones del motor salen de un portátil de 4 núcleos físicos, sin fijar la frecuencia del procesador ni aislar el sistema: el calentamiento y los procesos de fondo meten ruido, y la mediana de cuatro corridas atenúa ese ruido pero no lo elimina. No hay intervalos de confianza.
- **Un solo tamaño y un solo contenido de imagen.** 4096x4096 sintética. El comportamiento de la caché depende del tamaño (a 1024x1024 la intermedia de 8 MiB sí cabría en un L3 grande, y el gaussiano de dos pasadas se vería mejor), y la fracción de píxeles de nivel extremo condiciona cuánto false sharing puede aparecer en el histograma.
- **El servicio local y el de la nube corren en hardware distinto.** Se comparan por cómo cambia el throughput al subir trabajadores o réplicas, no por el valor absoluto.
- **El trabajador ejecuta un motor a la vez.** Es una decisión de simplicidad (un candado sobre el motor) y fija el modelo de capacidad: un trabajador corre un motor a la vez, y el throughput solo crece al agregar trabajadores.
- **Crédito finito.** Cada medición en la nube gasta del crédito de los cupones; por eso hay una sola ronda de medición con 1 y con 3 réplicas, sin repeticiones adicionales, y el clúster se elimina al terminar.

## 4. Qué se haría distinto con más tiempo

- **Fijar el entorno de medición del motor**: `OMP_PROC_BIND=close` y `OMP_PLACES=cores` para que los dos hilos lógicos de un núcleo no se asignen al azar, frecuencia fija o al menos el equipo conectado y sin carga, y más repeticiones con un intervalo de confianza en vez de solo la mediana.
- **Quitar el trabajo secuencial que quedó**: crear la imagen de salida sin copiar la de entrada (`Imagen s = e`) y reservar la memoria dentro de la región paralela, para atacar la fracción $f$ que la tabla de Amdahl señala.
- **Barrer el tamaño de imagen** (1024, 2048, 4096, 8192) para ver dónde cruza el gaussiano de dos pasadas el tamaño de la caché y cuándo empieza a valer la pena el de bloques.
- **Ejecutar varios motores por trabajador** (quitando el candado) y comparar *más hilos por réplica* contra *más réplicas* con el motor ya medido: es la pregunta del final de `03-despliegue.md`.
- **Medir el tiempo por petición descompuesto** (lectura del cuerpo, escritura de temporales, `subprocess`, motor, respuesta) para saber qué parte del tiempo del servicio no es cómputo.
- **Fijar las versiones de las dependencias del despachador** y correr los contenedores sin privilegios de administrador, para cerrar los avisos de SonarQube que quedaron abiertos.
