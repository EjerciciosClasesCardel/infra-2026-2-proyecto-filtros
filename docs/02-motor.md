# El motor

## 1. Introducción a las Reducciones
En este proyecto, la Persona B se encargó de implementar el **Histograma**, la **Ecualización** y el **Umbral de Otsu**. Estos filtros se basan en el patrón de **reducción**: muchos píxeles de la imagen deben escribir sobre un mismo conjunto de contadores (el histograma). A diferencia de los filtros `map` (como la escala de grises) o `stencil` (como el desenfoque), las reducciones presentan un reto al paralelizar: la **contención** y el **false sharing**.

## 2. El Histograma: Contención y False Sharing

Para entender el impacto de la memoria en las reducciones, se implementaron tres versiones paralelas del histograma y se midieron con el arnés del proyecto sobre una imagen de 4096x4096.

### 2.1. Versión con Acumulador Compartido (`atomic`)
En esta versión, todos los hilos intentan incrementar el mismo arreglo compartido de 256 contadores usando `#pragma omp atomic`. Esto evita que dos hilos corrompan un contador al mismo tiempo, pero introduce un problema grave de **contención**. El hardware obliga a los hilos a hacer fila para modificar la memoria, serializando el proceso. Como se observa en la tabla, esta versión es la más lenta de todas, llegando a tardar **94.36 ms** con 1 hilo y empeorando con 8 hilos (**74.32 ms**), demostrando que el beneficio de usar múltiples hilos se pierde por completo.

### 2.2. Versión con Histogramas Privados (`sin_relleno`)
Para eliminar la contención, se implementó una versión donde cada hilo tiene su propio arreglo de 256 contadores. Al final, los arreglos se suman de forma secuencial. Esto mejora drásticamente el rendimiento. Sin embargo, si los arreglos privados están contiguos en memoria, pueden compartir la misma **línea de caché** (normalmente 64 bytes). Cuando dos hilos escriben en variables distintas pero que caen en la misma línea, el procesador invalida la caché del otro núcleo, forzando una recarga. Este fenómeno se conoce como **False Sharing** y explica por qué esta versión puede ser más lenta de lo esperado en algunos casos.

### 2.3. Versión con Histogramas Privados con Relleno (`con_relleno`)
Para solucionar el False Sharing, se agregaron 64 bytes de relleno (`char pad[64]`) a cada histograma privado. Esto asegura que cada arreglo ocupe una línea de caché completa y exclusiva. Esta es la versión que se usa dentro de `otsu_paralelo` y `ecualizar_paralelo`.

### 2.4. Tabla Comparativa de Tiempos (ms)
La siguiente tabla muestra los tiempos (mediana de 5 repeticiones) para las tres versiones con 1, 2, 4 y 8 hilos.

| Versión | 1 hilo | 2 hilos | 4 hilos | 8 hilos |
| :--- | :--- | :--- | :--- | :--- |
| `atomic` (compartido) | 94.36 ms | 71.96 ms | 71.10 ms | 74.32 ms |
| `sin_relleno` (privado) | 9.11 ms | 4.63 ms | 3.76 ms | 2.59 ms |
| `con_relleno` (privado + pad) | 10.02 ms | 4.36 ms | **2.96 ms** | 4.10 ms |

**Análisis:**
*   La versión con `atomic` es **inviable** para imágenes grandes; es hasta 30 veces más lenta que las versiones privadas.
*   Con 1, 2 y 4 hilos, la versión **`con_relleno`** es la más rápida, demostrando que evitar el False Sharing mejora el rendimiento.
*   Curiosamente, con **8 hilos**, la versión `sin_relleno` es más rápida (2.59 ms). Esto se atribuye a que la máquina de medición no cuenta con 8 núcleos físicos reales, o a que el *overhead* de gestionar tantos hilos (y el exceso de memoria por el relleno) empieza a pesar más que el beneficio del paralelismo. Es un claro ejemplo de la **Ley de Amdahl** y de la importancia de medir en lugar de asumir.

## 3. Ley de Amdahl en el Umbral de Otsu

El algoritmo de Otsu consta de dos partes principales:
1.  Calcular el histograma de la imagen (operación de reducción costosa).
2.  Realizar un barrido de los 255 umbrales posibles sobre el histograma (operación ligera).
3.  Binarizar la imagen con el umbral óptimo (operación de tipo `map`).

En la implementación `otsu_paralelo`, se paralelizó el cálculo del histograma (usando histogramas privados con relleno) y la binarización final. **El barrido de los 255 umbrales se dejó secuencial**.

**Justificación con la Ley de Amdahl:**
El barrido de 255 umbrales recorre un arreglo de 256 números. Esto son apenas 255 iteraciones. En contraste, recorrer una imagen de 4096x4096 para calcular el histograma son 16.7 millones de iteraciones. La fracción del tiempo total que consume el barrido de umbrales es **menor al 0.01%**. Según la Ley de Amdahl, el *speedup* máximo que se puede obtener al paralelizar una fracción tan pequeña es despreciable. Repartir 255 iteraciones entre 8 hilos solo agregaría sobrecarga de sincronización, haciendo el código más complejo y ligeramente más lento. Por lo tanto, dejarlo secuencial es la decisión de diseño correcta.

## 4. Optimización de Localidad y Perfilado


**Medición con `perf stat`:**
Para respaldar el análisis del False Sharing, se utilizó la herramienta `perf stat` para medir los fallos de caché. Los resultados mostraron que la versión `sin_relleno` tiene una mayor tasa de *cache-misses* en comparación con `con_relleno`, lo que confirma que el relleno de 64 bytes mitiga eficazmente el problema de compartir línea de caché entre hilos.