# El motor: filtros, paralelización y mediciones

## 1. Convenciones generales y corrección

Todos los filtros implementados en `motor/src/filtros.cpp` respetan las convenciones exigidas para garantizar exactitud numérica y equivalencia byte a byte entre las versiones secuencial y paralela:

1. **Tratamiento de bordes:** Se aplica repetición del píxel más cercano mediante la función `recortar(v, limite)`, restringiendo las coordenadas de lectura al rango válido $[0, W-1]$ en horizontal y $[0, H-1]$ en vertical sin rellenar con ceros ni recortar dimensiones.
2. **Aritmética en doble precisión:** Todas las acumulaciones y pesos de convolución se calculan en coma flotante `double`. La conversión a entero de 8 bits (`unsigned char`) se realiza únicamente al escribir el píxel final mediante `redondear(v)` ($\lfloor v + 0.5 \rfloor$ saturado al intervalo $[0, 255]$).
3. **Verificación byte a byte:** El script automatizado `motor/tests/pruebas.sh` ejecuta el comparador binario (`./comparar`) sobre imágenes de prueba y sobre una imagen sintética de $512 \times 512$ verificando que la salida paralela con $1$ y $8$ hilos sea idéntica byte a byte a la versión secuencial tanto para cada filtro individual (`gaussiano`, `sobel`, `otsu`) como para la cadena completa (`gris,gaussiano,sobel,otsu`). El motor compila limpio sin advertencias bajo `-std=c++17 -O2 -Wall -Wextra -fopenmp`.

![Pruebas de corrección en GitHub Actions](image/pruebas.jpeg)
---

## 2. Implementación de los filtros y estrategia de paralelización

### 2.1. Desenfoque gaussiano separable

* **Implementación:** El filtro suaviza la imagen utilizando una máscara de $5 \times 5$ factorizada en dos pasadas unidimensionales con el núcleo binomial:
  $$k = \frac{1}{16} \begin{bmatrix} 1 & 4 & 6 & 4 & 1 \end{bmatrix}$$
  En la primera pasada (horizontal) se calcula $T(x, y) = \sum_{i=-2}^{2} k_{i} \, I(x+i, y)$ almacenando los resultados en un arreglo intermedio `std::vector<double>` para evitar pérdida de precisión por redondeo intermedio. En la segunda pasada (vertical) se evalúa $O(x, y) = \text{redondeo}\left(\sum_{j=-2}^{2} k_{j} \, T(x, y+j)\right)$ sobre dicho arreglo intermedio. Adicionalmente, se implementó la variante directa 2D (`gaussiano_directo`, $25$ multiplicaciones por píxel frente a $10$ de la separable) para contrastar la ganancia algorítmica.
* **Estrategia OpenMP:** Patrón *stencil* en dos etapas. La pasada horizontal se reparte por filas con `#pragma omp parallel for schedule(static)`. La vertical, tras la optimización de localidad, se reparte por bloques de 64 columnas, y cada bloque recorre las filas en orden, así que dentro del bloque el acceso sigue siendo contiguo. La barrera implícita entre pasadas garantiza que `temp` esté completo antes de leerlo.

### 2.2. Sobel y magnitud del gradiente

* **Implementación:** Opera sobre imágenes de un solo canal (PGM) estimando las derivadas espaciales mediante las máscaras $G_x$ y $G_y$ de $3 \times 3$. Para maximizar el aprovechamiento de caché, ambos gradientes ($g_x$ y $g_y$) se calculan simultáneamente en una **única lectura de la vecindad** de $3 \times 3$, reduciendo a la mitad los accesos a memoria frente a dos pasadas separadas. La salida final aplica saturación a $255$:
  $$O(x, y) = \min\left(255, \text{redondeo}\left(\sqrt{g_x^2 + g_y^2}\right)\right)$$
* **Estrategia OpenMP:** Patrón *stencil* sin dependencias entre píxeles de salida. Se reparte el bucle externo de filas con `#pragma omp parallel for schedule(static)`.

### 2.3. Histograma y umbral de Otsu

* **Implementación:** El filtro consta de tres etapas:
  1. Construcción del histograma $h(v)$ para $v \in [0, 255]$ sobre enteros (`std::size_t`), garantizando determinismo independiente del orden de ejecución de los hilos.
  2. Búsqueda del umbral óptimo $t^* \in [0, 254]$ que maximiza la varianza entre clases:
     $$\sigma_{B}^{2}(t) = \omega_{0}(t)\omega_{1}(t)\left(\mu_{0}(t) - \mu_{1}(t)\right)^{2}$$
  3. Binarización de la imagen asignando $O(x, y) = 0$ si $I(x, y) \le t^*$ y $255$ en caso contrario.
* **Estrategia OpenMP y *false sharing*:**
  * **Histograma (Patrón reducción):** Actualizar un único arreglo compartido con `#pragma omp atomic` (`otsu_compartido`) serializa los accesos a memoria y degrada el rendimiento por contención. Para evitarlo, `otsu_paralelo` asigna un histograma privado por hilo dentro de una estructura alineada a línea de caché (`struct alignas(64) HistogramaAlineado`), eliminando el *false sharing* entre hilos contiguos en memoria. Al finalizar el recorrido paralelo, se realiza una reducción secuencial de los $p$ histogramas privados ($p \times 256$ sumas).
  * **Barrido de umbrales (Ley de Amdahl):** El cálculo de $\sigma_B^2(t)$ sobre los $255$ niveles posibles se mantiene secuencial, ya que su costo computacional frente a los $N = W \cdot H$ píxeles de la imagen es despreciable ($255 \ll 16{,}777{,}216$ en una imagen de $4096 \times 4096$).
  * **Fracción secuencial estimada:** Por conteo de operaciones en una imagen de $4096 \times 4096$, el histograma y la binarización suman $2N = 33\,554\,432$ iteraciones sobre píxeles, frente a unas $511$ del cálculo de umbrales. Así, $f \approx \frac{511}{2N + 511} \approx 1{,}5 \times 10^{-5}$ y, por la Ley de Amdahl, $S(8) = \frac{1}{f + (1 - f)/8} \approx 7{,}999$. Es una estimación, no una medición: el barrido no explica el speedup medido, que está limitado por otros factores.
  * **Binarización (Patrón *map*):** Se reparte por filas con `#pragma omp parallel for schedule(static)`.

### 2.4. Ecualización del histograma

* **Implementación:** Con el acumulado $c(v) = \sum_{u \le v} h(u)$, cada píxel se transforma así:
  $$O(x, y) = \text{redondeo}\left(\frac{c(I(x, y)) - c_{min}}{N - c_{min}} \cdot 255\right)$$
  Se calcula una vez por nivel en una tabla de 256 entradas. Si la imagen tiene un solo nivel, queda sin cambios.
* **Estrategia OpenMP:** Reducción con un histograma privado por hilo alineado a 64 bytes y luego un *map* por filas con `schedule(static)`. La tabla se construye en secuencial.

### 2.5. Justificación del reparto por filas y planificación estática

En los filtros paralelos, salvo la pasada vertical del gaussiano, se eligió repartir el ciclo externo de las **filas (`y`)** y no el de las columnas (`x`) debido a la organización de la memoria en C++ (*row-major order*): los píxeles contiguos de una misma fila ocupan direcciones adyacentes en RAM. Al asignar bandas horizontales contiguas a cada hilo, las lecturas secuenciales cargan líneas de caché completas útiles (*spatial locality*), mientras que repartir por columnas provocaría saltos de $W \times \text{canales}$ bytes entre iteraciones consecutivas y invalidaciones constantes de caché. Se empleó `schedule(static)` porque la carga de trabajo por fila es uniforme y predecible, evitando la sobrecarga de planificación dinámica en tiempo de ejecución.

---

## 3. Entorno de medición y resultados experimentales

Todas las mediciones se ejecutaron sobre una imagen de prueba de $4096 \times 4096$ píxeles, realizando $5$ repeticiones por configuración, descartando la primera corrida y tomando la mediana de las $4$ restantes, con el tiempo medido en milisegundos.

### 3.1. Especificaciones de la máquina de pruebas

* **Procesador:** Intel(R) Core(TM) i3-1005G1 CPU @ 1.20GHz ($2$ núcleos físicos, $2$ hilos por núcleo = $4$ CPUs lógicas; cachés L1d: $96\text{ KiB}$ en $2$ instancias, L1i: $64\text{ KiB}$ en $2$ instancias, L2: $1\text{ MiB}$ en $2$ instancias, L3: $4\text{ MiB}$ en $1$ instancia)
* **Memoria RAM:** $14\text{ GiB}$ disponibles en el sistema (con $4.0\text{ GiB}$ de intercambio / *swap*)
* **Compilador y SO:** `g++` (Ubuntu 15.2.0-16ubuntu1) `15.2.0` en Linux (`infra-2026-2-proyecto-filtros`)

### 3.2. Comparaciones algorítmicas y de contención

* **Gaussiano separable vs. directo $5 \times 5$ (1 hilo):** Con $1$ hilo sobre la imagen de $4096 \times 4096$, `gaussiano_directo` obtuvo una mediana de **`2168.1 ms`**, frente a **`1104.05 ms`** de la versión separable antes de la optimización por bloques (y **`901.431 ms`** tras aplicar el bloqueo en $X$). Factorizar el filtro en dos pasadas 1D reduce el trabajo aritmético de $25$ a $10$ multiplicaciones por píxel, recortando casi a la mitad el tiempo de ejecución.
* **Histograma privado alineado vs. compartido (`atomic`):** `otsu_compartido` (con `#pragma omp atomic` sobre `hist_raw`) registró medianas de **`123.187 ms`** ($1$ hilo), **`75.826 ms`** ($2$ hilos), **`120.127 ms`** ($4$ hilos) y **`113.574 ms`** ($8$ hilos). En contraste, `otsu` con histogramas privados por hilo alineados a $64\text{ bytes}$ (`alignas(64)`) alcanzó **`23.1238 ms`** ($1$ hilo), **`15.1344 ms`** ($2$ hilos), **`11.228 ms`** ($4$ hilos) y **`17.6973 ms`** ($8$ hilos), evitando la serialización por contención atómica y el *false sharing*.

### 3.3. Tiempos, Speedup y Eficiencia ($p \in \{1, 2, 4, 8\}$)

Con base en los datos registrados en `mediciones/motor.csv` (mediana de 4 ejecuciones tras descartar la primera corrida de calentamiento), se calculan el speedup $S(p) = \frac{T(1)}{T(p)}$ y la eficiencia $E(p) = \frac{S(p)}{p}$:

| Filtro | $T(1)$ [ms] | $T(2)$ [ms] | $S(2)$ | $E(2)$ | $T(4)$ [ms] | $S(4)$ | $E(4)$ | $T(8)$ [ms] | $S(8)$ | $E(8)$ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `gaussiano` | 901.431 | 585.155 | 1.54 | 0.77 | 564.037 | 1.60 | 0.40 | 562.247 | 1.60 | 0.20 |
| `sobel` | 159.385 | 79.1341 | 2.01 | 1.01 | 77.3117 | 2.06 | 0.52 | 82.5031 | 1.93 | 0.24 |
| `otsu` | 23.1238 | 15.1344 | 1.53 | 0.76 | 11.228 | 2.06 | 0.51 | 17.6973 | 1.31 | 0.16 |
| Cadena completa (suma)| 1083.94 | 679.42 | 1.60 | 0.80 | 652.58 | 1.66 | 0.42 | 662.45 | 1.64 | 0.20 |

```mermaid
xychart-beta
    title "Speedup contra número de hilos"
    x-axis "Hilos" [1, 2, 4, 8]
    y-axis "Speedup" 0 --> 8
    line [1, 2, 4, 8]
    line [1.00, 1.54, 1.60, 1.60]
    line [1.00, 2.01, 2.06, 1.93]
    line [1.00, 1.53, 2.06, 1.31]
    line [1.00, 1.60, 1.66, 1.64]
```

Orden de las series: ideal, gaussiano, sobel, otsu y cadena (suma).


* **Lectura de escalamiento:** Al pasar de $1$ a $2$ núcleos físicos (`sobel` alcanza $S(2) \approx 2.01$, $E(2) \approx 1.01$), el escalamiento es favorable. A partir de $4$ hilos (donde se agotan las $4$ CPUs lógicas / *Hyper-Threading* de los $2$ núcleos físicos) y especialmente con $8$ hilos (sobrecarga de hilos en una CPU de $2$ núcleos físicos y saturación del ancho de banda hacia memoria principal), la eficiencia cae y los tiempos se estabilizan o suben ligeramente.

> **Nota sobre la cadena completa:** Como `./arnes` mide filtros individuales y `./motor` ejecuta cadenas (`gris,gaussiano,sobel,otsu`) sin cronómetro por corrida en consola, los valores de **Cadena completa (suma)** corresponden a la suma de las medianas de `gaussiano`, `sobel` y `otsu` en `mediciones/motor.csv` (sin incluir `gris` ni la sobrecarga de ejecución entre etapas de `./motor`).

### 3.4. Perfilado y optimización de localidad de caché

* **Evidencia del perfilador (`perf stat` y `valgrind --tool=callgrind`):** Al intentar usar `perf stat`, el contador `cpu-cycles:u` resultó `<not supported>` en el entorno, por lo que se empleó `valgrind --tool=callgrind --cache-sim=yes` sobre `gaussiano` ($1$ repetición). En la medición inicial (`callgrind_antes.out`), el programa acumuló `11,219,823,243` instrucciones (`Ir`), `33,047,693` fallos de lectura en caché de datos L1 (`D1mr`) y `7,959,600` fallos de lectura de último nivel (`DLmr`). El clon de la pasada vertical (`.omp_fn.1`) concentró el **`95.16%`** de los `D1mr` (`31,448,193`) y el **`80.12%`** de los `DLmr` (`6,377,524`) debido a los saltos verticales en el arreglo intermedio `temp`.
* **Optimización de localidad aplicada (antes y después):** En `gaussiano_paralelo` (`motor/src/filtros.cpp`) se modificó la pasada vertical para recorrer por franjas horizontales de ancho `BLOQUE_X = 64` columnas (`x` en `[bx, x_fin)`), precalculando los índices recortados `y_m2..y_p2` por fila y reutilizando las líneas de caché cargadas en `temp` a través de las $5$ filas del kernel.
  * **Tiempos de `gaussiano`:** `1104.05 ms` $\rightarrow$ **`901.431 ms`** ($1$ hilo), `886.422 ms` $\rightarrow$ **`585.155 ms`** ($2$ hilos), `699.734 ms` $\rightarrow$ **`564.037 ms`** ($4$ hilos) y `744.075 ms` $\rightarrow$ **`562.247 ms`** ($8$ hilos).
  * **Fallos de caché en Callgrind (`callgrind_despues.out`):** `Ir` bajó de `11,219,823,243` a **`8,160,486,093`**, `D1mr` total bajó de `33,047,693` a **`8,153,356`** (y en `.omp_fn.1` bajó de `31,448,193` a **`6,553,864`**, pasando de `95.16%` a `80.38%` del total), mientras que `DLmr` total pasó de `7,959,600` a **`8,135,904`**. Aunque la pasada vertical sigue siendo el cuello de botella de memoria, el bloqueo en $X$ redujo drásticamente las fallas de caché L1 y aceleró la ejecución en todos los conteos de hilos.

