# El motor

El motor (`motor/src/filtros.cpp`) implementa cada filtro en versión secuencial y paralela. Todos usan bordes por repetición del píxel más cercano, acumulan en `double` y redondean al final.

## 1. Gaussiano separable y Sobel (stencils)

### 1.1 Gaussiano

Se aplica el núcleo $k = \frac{1}{16}[1\ 4\ 6\ 4\ 1]$ en dos pasadas. La horizontal escribe en una imagen intermedia en `double`, para no redondear dos veces, y la vertical produce la salida:

$$T(x,y)=\sum_{i=-2}^{2}k_i\,I(x+i,y)\qquad O(x,y)=\mathrm{redondeo}\Big(\sum_{j=-2}^{2}k_j\,T(x,y+j)\Big)$$

Cuesta 10 multiplicaciones por píxel contra 25 de la máscara 5x5 (`gaussiano_directo`, que solo existe para comparar). La pasada vertical es la que castiga la localidad: cada píxel lee cinco filas distintas de la intermedia, separadas en memoria por una fila completa (32 KiB a 4096 columnas).

### 1.2 Sobel

$g_x$ y $g_y$ se calculan en un solo recorrido de la vecindad de 3x3, así cada vecino se lee una vez. La salida es $\min(255,\ \mathrm{redondeo}(\sqrt{g_x^2+g_y^2}))$.

### 1.3 Reparto entre hilos

Cada ciclo de filas usa `#pragma omp parallel for schedule(static)`.

- **Por filas y no por columnas:** la imagen está en memoria por filas. Cada hilo recibe una banda contigua, recorre direcciones consecutivas y aprovecha cada línea de caché de 64 bytes y el *prefetcher*. Repartir columnas haría que hilos vecinos escribieran en la misma línea en cada fila (*false sharing*) y acortaría los recorridos contiguos.
- **`static`:** todas las filas cuestan lo mismo, así que no hay desbalance que corregir y `dynamic` solo agregaría sincronización.
- **Sin carreras:** la entrada solo se lee y cada iteración escribe en posiciones propias. En el gaussiano, la barrera implícita del primer `for` garantiza que la intermedia esté completa antes de la pasada vertical.

## 2. Histograma, ecualización y Otsu (reducciones)

### 2.1 Histograma: contención y false sharing

| Versión | Idea | Problema |
|---|---|---|
| `atomic` | un arreglo de 256 contadores compartido | cada incremento es atómico y la línea de caché viaja entre núcleos |
| `sin_relleno` | un histograma privado por hilo, contiguos, y suma al final | la línea de la frontera entre dos histogramas puede compartirse |
| `con_relleno` | igual, con 64 bytes entre histogramas | ninguno de los anteriores; es la que se usa |

<!-- INICIO:hist -->
**Tiempo del histograma en milisegundos** (mediana de cuatro corridas, imagen 4096x4096 en grises):

| Versión | 1 hilo | 2 hilos | 4 hilos | 8 hilos |
|---|---|---|---|---|
| `atomic` (un acumulador compartido) | 72.01 | 46.31 | 54.23 | 63.87 |
| `sin_relleno` (privado, sin separar) | 7.18 | 3.70 | 1.81 | 1.04 |
| `con_relleno` (privado, 64 B de relleno) | 6.97 | 3.79 | 1.85 | 1.09 |

Con 8 hilos, el acumulador compartido es 58.8 veces más lento que los histogramas privados. Con 1 hilo no hay nadie con quien competir, y aun así `atomic` tarda 10.0 veces más: ese es el costo de la instrucción atómica por sí sola, antes de contar la contención.
<!-- FIN:hist -->

Cada histograma ocupa 2 KiB, así que sin relleno solo se comparte la línea de frontera. Por eso la diferencia entre `sin_relleno` y `con_relleno` es pequeña y puede quedar dentro del ruido de la medición; la diferencia grande es contra `atomic`.

### 2.2 Ecualización y Otsu

La ecualización calcula el histograma en paralelo, arma secuencialmente una tabla de 256 entradas y la aplica como un *map* por filas. Otsu calcula el histograma en paralelo, barre los umbrales en secuencial y binariza con un *map* por filas. Como las reducciones son sobre enteros, el resultado no depende del orden de los hilos.

### 2.3 Amdahl en el barrido de Otsu

El barrido son 255 iteraciones frente a $4096^2 \approx 16{,}7\cdot10^6$ píxeles: del orden de microsegundos contra milisegundos, una fracción del tiempo total inferior al 0,1 %. Repartirlo solo agregaría sincronización.

## 3. La salida paralela es idéntica a la secuencial

`make -C motor pruebas` compara byte a byte cada filtro nuevo y la cadena completa con 1 y 8 hilos, incluidos tamaños que no dividen el reparto, y contrasta las salidas con una referencia independiente (`motor/tests/referencia.py`). Corre también en cada ejecución de GitHub Actions. Sobre la imagen de medición de 4096x4096, las huellas de la cadena secuencial, con 1 hilo y con 8 hilos son:

<!-- INICIO:identidad -->
```text
950d08092539b4d4ba675681c5c82b360c24cd032c9b6ecca58ca884255ff49c  /tmp/sec.pgm
950d08092539b4d4ba675681c5c82b360c24cd032c9b6ecca58ca884255ff49c  /tmp/par1.pgm
950d08092539b4d4ba675681c5c82b360c24cd032c9b6ecca58ca884255ff49c  /tmp/par8.pgm
```
<!-- FIN:identidad -->

## 4. Mediciones

Imagen de 4096x4096, $p\in\{1,2,4,8\}$, cinco repeticiones, se descarta la primera y se reporta la mediana. Solo se cronometra el filtro. Datos crudos en `mediciones/motor.csv`.

### 4.1 Máquina

<!-- INICIO:maquina -->
```text
CPU(s):                                  12
Model name:                              12th Gen Intel(R) Core(TM) i5-12450H
Thread(s) per core:                      2
Core(s) per socket:                      6
Socket(s):                               1
L1d cache:                               288 KiB (6 instances)
L2 cache:                                7.5 MiB (6 instances)
L3 cache:                                12 MiB (1 instance)
MemTotal:        7963280 kB
g++ (GCC) 14.4.0
Linux 6.18.33.2-microsoft-standard-WSL2
```
<!-- FIN:maquina -->

Las mediciones corren dentro de un contenedor `gcc:14` sobre esa máquina.

### 4.2 Gaussiano separable contra directo 5x5

<!-- INICIO:gauss -->
Con **un solo hilo** (sin que los núcleos intervengan):

| Forma | Multiplicaciones por píxel | $T(1)$ (ms) | Mejora sobre la directa |
|---|---|---|---|
| directo 5x5, una pasada | 25 | 447.24 | 1.00× |
| separable, dos pasadas | 10 | 216.04 | 2.07× |

Con un hilo, la forma separable tarda 2.07 veces menos que la directa. Ese factor es algorítmico: no depende de cuántos hilos haya.
<!-- FIN:gauss -->

### 4.3 Tiempo, speedup y eficiencia

<!-- INICIO:ses -->
**Tiempo $T(p)$ en milisegundos** (mediana de cuatro corridas):

| Filtro | p = 1 | p = 2 | p = 4 | p = 8 |
|---|---|---|---|---|
| `gaussiano` | 216.04 | 136.67 | 111.77 | 95.31 |
| `sobel` | 254.09 | 142.13 | 87.53 | 65.36 |
| `otsu` | 24.60 | 13.03 | 7.32 | 6.77 |
| `ecualizar` | 26.14 | 13.16 | 9.93 | 7.25 |
| `cadena` | 582.64 | 329.78 | 230.84 | 195.66 |

**Speedup $S(p) = T(1)/T(p)$:**

| Filtro | p = 1 | p = 2 | p = 4 | p = 8 |
|---|---|---|---|---|
| `gaussiano` | 1.00 | 1.58 | 1.93 | 2.27 |
| `sobel` | 1.00 | 1.79 | 2.90 | 3.89 |
| `otsu` | 1.00 | 1.89 | 3.36 | 3.63 |
| `ecualizar` | 1.00 | 1.99 | 2.63 | 3.61 |
| `cadena` | 1.00 | 1.77 | 2.52 | 2.98 |

**Eficiencia $E(p) = S(p)/p$:**

| Filtro | p = 1 | p = 2 | p = 4 | p = 8 |
|---|---|---|---|---|
| `gaussiano` | 1.00 | 0.79 | 0.48 | 0.28 |
| `sobel` | 1.00 | 0.89 | 0.73 | 0.49 |
| `otsu` | 1.00 | 0.94 | 0.84 | 0.45 |
| `ecualizar` | 1.00 | 0.99 | 0.66 | 0.45 |
| `cadena` | 1.00 | 0.88 | 0.63 | 0.37 |
<!-- FIN:ses -->

### 4.4 Gráfica de speedup

<!-- INICIO:grafica -->
```mermaid
xychart-beta
    title "Speedup contra número de hilos"
    x-axis "hilos" [1, 2, 4, 8]
    y-axis "S(p)" 0 --> 8
    line [1, 2, 4, 8]
    line [1.00, 1.58, 1.93, 2.27]
    line [1.00, 1.79, 2.90, 3.89]
    line [1.00, 1.89, 3.36, 3.63]
    line [1.00, 1.77, 2.52, 2.98]
```

Las cinco curvas, en el orden en que se declaran: la recta ideal $S(p)=p$, `gaussiano`, `sobel`, `otsu`, `cadena`.
<!-- FIN:grafica -->

## 5. Escalado y fracción secuencial

### 5.1 El filtro que peor escala

<!-- INICIO:peor -->
El filtro nuevo que peor escala con 8 hilos es **`gaussiano`**, con $E(8) = 0.28$. Los demás: `ecualizar` (0.45), `otsu` (0.45), `sobel` (0.49).
<!-- FIN:peor -->

### 5.2 Amdahl

$$S(p)=\frac{1}{f+\frac{1-f}{p}}$$

<!-- INICIO:amdahl -->
**Fracción secuencial efectiva** $f$ que explica el speedup medido, despejada de la Ley de Amdahl (truncada al rango $[0, 100]$ % cuando el ruido la saca de él):

| Filtro | con $p=4$ | con $p=8$ |
|---|---|---|
| `gaussiano` | 35.6 % | 36.1 % |
| `sobel` | 12.6 % | 15.1 % |
| `otsu` | 6.3 % | 17.2 % |
| `ecualizar` | 17.3 % | 17.4 % |
| `cadena` | 19.5 % | 24.1 % |
<!-- FIN:amdahl -->

### 5.3 De dónde sale la parte secuencial

Dos trabajos no se reparten: la copia `Imagen s = e` que crea la salida y, en el gaussiano de dos pasadas, la inicialización a cero de la intermedia de 128 MiB. El valor de $f$ despejado también absorbe la saturación del ancho de banda de memoria y el uso de dos hilos lógicos por núcleo, así que no es solo código secuencial.

## 6. Optimización de localidad: gaussiano fusionado por bloques

`gaussiano_bloques` fusiona las dos pasadas por bloques de 16 filas. Cada hilo tiene un buffer de 20 filas (16 más 4 de margen, 640 KiB a 4096 columnas), lo llena con la pasada horizontal y ejecuta la vertical leyendo de él. La intermedia de 128 MiB desaparece: los datos se consumen mientras siguen en la caché privada del núcleo. El costo es recalcular 4 filas de margen por bloque. `motor/bench/barrido_bloque.sh` permite probar otros tamaños.

<!-- INICIO:opt -->
**Antes (`gaussiano`) y después (`gaussiano_bloques`)**, mismo arnés, misma imagen y misma máquina:

| p | $T$ antes (ms) | $T$ después (ms) | Mejora | $S$ antes | $S$ después | $E$ antes | $E$ después |
|---|---|---|---|---|---|---|---|
| 1 | 216.04 | 144.73 | 1.49× | 1.00 | 1.00 | 1.00 | 1.00 |
| 2 | 136.67 | 75.82 | 1.80× | 1.58 | 1.91 | 0.79 | 0.95 |
| 4 | 111.77 | 53.54 | 2.09× | 1.93 | 2.70 | 0.48 | 0.68 |
| 8 | 95.31 | 37.41 | 2.55× | 2.27 | 3.87 | 0.28 | 0.48 |
<!-- FIN:opt -->

## 7. Perfilado con Callgrind

Se usó `valgrind --tool=callgrind --cache-sim=yes` con una caché simulada de 32 KiB (L1) y 8 MiB (último nivel), 1 hilo e imagen de 2048x2048. Es una simulación: cuenta accesos y fallos, no mide tiempo. Las cifras incluyen leer la imagen y pasarla a grises, igual en las dos versiones.

<!-- INICIO:perfil -->
```text
=== gaussiano (2048x2048, 1 hilo) ===
I   refs:      1,192,225,295
I1  misses:            2,879
LLi misses:            2,744
I1  miss rate:          0.00%
LLi miss rate:          0.00%
D   refs:        224,875,915  (193,608,360 rd + 31,267,555 wr)
D1  misses:        4,475,255  (  2,964,841 rd +  1,510,414 wr)
LLd misses:        2,345,373  (    860,729 rd +  1,484,644 wr)
D1  miss rate:           2.0% (        1.5%   +        4.8%  )
LLd miss rate:           1.0% (        0.4%   +        4.7%  )
LL refs:           4,478,134  (  2,967,720 rd +  1,510,414 wr)
LL misses:         2,348,117  (    863,473 rd +  1,484,644 wr)
LL miss rate:            0.2% (        0.1%   +        4.7%  )

=== gaussiano_bloques (2048x2048, 1 hilo) ===
I   refs:      1,050,319,373
I1  misses:            2,904
LLi misses:            2,768
I1  miss rate:          0.00%
LLi miss rate:          0.00%
D   refs:        205,316,431  (174,757,444 rd + 30,558,987 wr)
D1  misses:        4,108,392  (  2,985,682 rd +  1,122,710 wr)
LLd misses:          731,950  (    313,351 rd +    418,599 wr)
D1  miss rate:           2.0% (        1.7%   +        3.7%  )
LLd miss rate:           0.4% (        0.2%   +        1.4%  )
LL refs:           4,111,296  (  2,988,586 rd +  1,122,710 wr)
LL misses:           734,718  (    316,119 rd +    418,599 wr)
LL miss rate:            0.1% (        0.0%   +        1.4%  )
```
<!-- FIN:perfil -->

**Conclusión.** La versión por bloques reduce los fallos de último nivel (`LL misses`) a cerca de un tercio, tanto en lecturas como en escrituras, porque la intermedia ya no pasa por memoria principal. Los fallos de L1 casi no cambian: el patrón de acceso del stencil es el mismo, lo que cambia es el nivel donde se resuelven esos fallos. Este recorte de tráfico a memoria es lo que explica las diferencias de tiempo de la sección 6, y pesa más cuando varios hilos comparten el ancho de banda.
