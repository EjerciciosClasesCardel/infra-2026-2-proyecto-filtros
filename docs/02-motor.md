## Filtros stencil: gaussiano separable y Sobel

### Máquina de las mediciones

| Dato | Valor |
|---|---|
| Procesador | Intel Core i5-12450H (12.ª generación, arquitectura híbrida) |
| Núcleos e hilos | 8 núcleos físicos y 12 hilos: 4 núcleos de rendimiento (P) con hyperthreading y 4 de eficiencia (E) sin él |
| Memoria | 7,6 GiB visibles para el entorno de las mediciones |
| Sistema | Ubuntu bajo WSL2 sobre Windows |
| Compilador | g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0 |
| Banderas | `-std=c++17 -O2 -fopenmp -Wall -Wextra`, sin avisos |

`lscpu` dentro de WSL2 reporta 6 núcleos con 2 hilos cada uno (12 CPU), que es una topología virtualizada;
la composición real (4 P con dos hilos y 4 E con uno) es la que publica el fabricante para este procesador.
Todas las tablas de esta sección salen de esta misma máquina.

### Metodología

- Imagen de 4096x4096 generada con `./generar`, convertida a grises con `./motor gris`. Gaussiano y Sobel se miden
  sobre la imagen en grises, que es la que reciben dentro de la cadena `gris → gaussiano → Sobel → Otsu`.
- Hilos $p \in \{1,2,4,8\}$ fijados con `OMP_NUM_THREADS`.
- Cinco repeticiones por configuración: se descarta la primera y se reporta la mediana de las cuatro restantes
  (el promedio de las dos centrales).
- Tiempo de pared con `omp_get_wtime` alrededor del filtro, sin lectura ni escritura de archivo (`bench/arnes.cpp`).
- Comandos: `bash bench/medir.sh gris.pgm gaussiano sobel`, y para la comparación con la forma directa,
  `./arnes gaussiano gris.pgm 5 --secuencial` y `./arnes gaussiano_directo gris.pgm 5 --secuencial`.
- Las filas quedan en `mediciones/motor.csv`. Hay dos bloques `gaussiano,1`: el primero es el de `medir.sh`
  (código paralelo con un hilo, el que se usa como $T(1)$) y el segundo el de `--secuencial`, que solo sirve para la
  comparación con la forma directa. Las medianas de ambos coinciden (335,19 ms y 335,63 ms).
- Las tablas se tomaron con `OMP_SCHEDULE` sin definir. En libgomp, con esa variable sin definir y `schedule(runtime)`,
  la política efectiva es `dynamic` con trozo de una fila. La comparación con otras políticas está más abajo.

### Cómo quedó implementado

**Gaussiano separable** (`src/gaussiano.cpp`). Se aplica el núcleo binomial
$k=\tfrac{1}{16}\,[1\;4\;6\;4\;1]$ en dos pasadas. La horizontal escribe una imagen intermedia $T$ en `double`;
la vertical la lee y redondea una sola vez al final (al entero más cercano, empates hacia arriba, saturado a $[0,255]$):

$$T(x,y)=\sum_{i=-2}^{2}k_i\,I(x+i,y)\qquad
O(x,y)=\operatorname{redondeo}\Big(\sum_{j=-2}^{2}k_j\,T(x,y+j)\Big)$$

Los bordes repiten el píxel más cercano (las coordenadas se recortan a $[0,W-1]$ y $[0,H-1]$).
La pasada vertical toma los punteros a las cinco filas de $T$ una vez por fila y recorre $x$ en el ciclo interno,
de modo que cada puntero avanza de forma contigua. Lo que la hace costosa es el volumen de memoria: $T$ pesa
$4096\cdot4096\cdot8$ bytes $=128$ MiB, que se escriben completos en la primera pasada y se vuelven a leer en la segunda.
$T$ se reserva sin inicializar (`new double[n]`) para que la primera escritura de cada página ocurra dentro del ciclo
paralelo y no en una inicialización secuencial de 128 MiB.

**Sobel** (`src/sobel.cpp`). Las ocho lecturas de la vecindad de 3x3 se hacen una sola vez y alimentan $g_x$ y $g_y$
en el mismo recorrido:

$$O(x,y)=\min\!\Big(255,\operatorname{redondeo}\big(\sqrt{g_x^2+g_y^2}\big)\Big)$$

### Cómo se paralelizó y por qué

Los dos son *stencils*: cada píxel de salida lee una vecindad de la **entrada** y nunca de la salida, así que las filas
son independientes y se reparte el ciclo de filas con `#pragma omp parallel for`.
No hay reducciones ni escrituras compartidas: cada hilo escribe filas distintas. En el gaussiano hay dos ciclos
paralelos, uno por pasada, y la barrera implícita entre ellos es necesaria porque la pasada vertical lee filas de $T$
que calcularon otros hilos.

**Por qué por filas y no por columnas.** La imagen se guarda por filas. Un hilo con un bloque de filas consecutivas
recorre memoria contigua: aprovecha las líneas de caché y el prefetcher, y comparte una línea de caché con otro hilo
solo en la frontera entre bloques. Repartir por columnas haría que cada hilo saltara `ancho` bytes entre accesos,
trajera una línea de caché nueva en cada paso y que varios hilos escribieran en la misma línea (false sharing).

**Por qué la salida es idéntica a la secuencial.** El cálculo de una fila vive en una sola función que usan las dos
versiones, con las mismas operaciones en el mismo orden, y no hay reducciones. El resultado no depende del número de
hilos. La comprobación está en la sección de evidencia.

**Política de planificación.** Se usa `schedule(runtime)` para poder cambiarla con `OMP_SCHEDULE` sin recompilar.
Todas las filas cuestan lo mismo, así que a priori `static` debería ganar: reparte el trabajo una sola vez y no paga
el costo de pedir trabajo en ejecución. Se midió con 8 hilos sobre la misma imagen (mediana de cuatro corridas, en ms):

| `OMP_SCHEDULE` | gaussiano | Sobel |
|---|---|---|
| `static` | 91,07 | 41,60 |
| `dynamic,1` (la de las tablas) | 78,64 | 37,19 |
| `dynamic,16` | 77,15 | 36,05 |
| `guided` | 81,42 | 39,33 |

**La predicción no se cumplió:** `static` fue la peor, 18 % más lenta que `dynamic,16` en el gaussiano y 15 % en Sobel.
Las tres políticas dinámicas quedan cerca entre sí. La diferencia entre `dynamic,1` y `dynamic,16` (1,9 % y 3,2 %)
es menor que la variación entre dos corridas de la misma configuración (con `dynamic,1` y 8 hilos, Sobel dio
35,66 ms en la corrida de las tablas y 37,19 ms en esta, un 4,3 % de diferencia), así que no se pueden distinguir.

Una explicación coherente con la máquina, que no se midió directamente: con `static` cada hilo recibe el mismo número
de filas, pero en este procesador los hilos no corren a la misma velocidad (los núcleos E son más lentos y algunos
hilos comparten núcleo P), de modo que los más lentos fijan el tiempo total. Con `dynamic` los hilos que terminan
antes toman más filas.

**Decisión:** se conserva `dynamic,1`, que es la política con la que se tomaron todas las tablas de rendimiento,
por lo que no hizo falta repetirlas. Además, `static` queda descartada por la diferencia medida.

### Gaussiano: separable contra directo 5x5 (un solo hilo)

| Versión | Multiplicaciones por píxel | T(1) ms |
|---|---|---|
| Directa 5x5 | 25 | 868,41 |
| Separable | 10 | 335,63 |

La forma directa es 2,59 veces más lenta. La razón de multiplicaciones es $25/10=2{,}5$, y la medida queda muy cerca,
así que la mejora viene del algoritmo y no de un efecto de caché. Con un solo hilo, pasar de la forma directa a la
separable (2,59x) rinde más que duplicar los hilos del gaussiano separable (1,94x con 2 hilos) y queda por debajo de
cuadruplicarlos (3,35x con 4 hilos). Esa es la comparación que justifica elegir la separable antes de hablar de hilos.

Con este núcleo ambas formas producen los **mismos bytes**: los pesos son potencias de 2 sobre 16, exactos en `double`,
y las sumas con enteros de 8 bits también lo son. La prueba `test_estencil` lo comprueba.

### Tablas de rendimiento

$S(p)=T(1)/T(p)$ y $E(p)=S(p)/p$. Medianas de cuatro corridas, imagen en grises de 4096x4096.

**Gaussiano separable**

| Hilos | $T(p)$ ms | $S(p)$ | $E(p)$ |
|---|---|---|---|
| 1 | 335,19 | 1,00 | 1,00 |
| 2 | 172,68 | 1,94 | 0,97 |
| 4 | 100,04 | 3,35 | 0,84 |
| 8 | 78,08 | 4,29 | 0,54 |

**Sobel**

| Hilos | $T(p)$ ms | $S(p)$ | $E(p)$ |
|---|---|---|---|
| 1 | 175,77 | 1,00 | 1,00 |
| 2 | 87,92 | 2,00 | 1,00 |
| 4 | 43,84 | 4,01 | 1,00 |
| 8 | 35,66 | 4,93 | 0,62 |

```mermaid
xychart-beta
    title "Speedup contra número de hilos"
    x-axis "hilos" [1, 2, 4, 8]
    y-axis "speedup" 0 --> 8
    line [1, 1.94, 3.35, 4.29]
    line [1, 2.00, 4.01, 4.93]
    line [1, 2, 4, 8]
```

Las líneas, en orden: gaussiano, Sobel y la recta ideal. Las curvas de los demás filtros y de la cadena completa se
agregan en esta misma gráfica cuando estén sus mediciones.

### Qué fracción del tiempo queda secuencial

Para cada $p$ se calcula la fracción secuencial aparente con la métrica de Karp y Flatt, que despeja la fracción
secuencial $f$ de la ley de Amdahl a partir del speedup medido:

$$f(p)=\frac{1/S(p)-1/p}{1-1/p}$$

| Hilos | $f$ gaussiano | $f$ Sobel |
|---|---|---|
| 2 | 0,030 | 0,000 |
| 4 | 0,065 | -0,001 |
| 8 | 0,123 | 0,089 |

Si lo único que limitara el speedup fuera una parte secuencial fija, $f$ sería constante. En Sobel es prácticamente
cero hasta 4 hilos: **no queda una fracción secuencial apreciable** (el valor ligeramente negativo es ruido de la
medición). En el gaussiano $f$ **crece con $p$**, y eso indica que lo que limita no es una parte secuencial sino
algo que empeora al sumar hilos. Lo único estrictamente secuencial dentro de lo medido es la reserva y el relleno con
ceros de la imagen de salida (`resize`, unos 16 MiB), que forma parte del tiempo cronometrado en ambos filtros.

### Lectura de las cifras

- **Sobel escala de forma casi ideal hasta 4 hilos** ($E=1{,}00$). Lee un byte y escribe un byte por píxel, así que no
  presiona la memoria.
- **El gaussiano escala peor** ($E=0{,}84$ con 4 hilos y $0{,}54$ con 8). Mueve mucha más memoria: escribe y relee
  los 128 MiB de $T$. El perfilado de más abajo lo respalda.
- **De 4 a 8 hilos la ganancia es pequeña** (en Sobel, 1,23 veces; $E$ cae de 1,00 a 0,62). La máquina tiene 4 núcleos P
  con dos hilos cada uno y 4 núcleos E. Con 4 hilos, el planificador puede dar un núcleo P a cada uno; con 8, parte de
  los hilos comparte núcleo con otro (hyperthreading) o cae en un núcleo E, que es más lento. Es una explicación
  coherente con la arquitectura, pero no se midió directamente, así que se presenta como hipótesis.
- **La primera repetición es la más lenta** (en el gaussiano con un hilo, 401 ms contra 335 ms de mediana; en Sobel
  con 2 hilos, 164 ms contra 88 ms). Eso justifica descartarla.

### Perfilado con `/usr/bin/time -v`

Se usa `/usr/bin/time -v`, que reporta memoria residente máxima y fallos de página. La pregunta es si el gaussiano
mueve mucha más memoria que Sobel, que es lo que explicaría que su eficiencia caiga antes. Se corre cada filtro con
una sola repetición sobre la misma imagen en grises:

```text
$ /usr/bin/time -v ./arnes sobel gris.pgm 1 2>&1 >/dev/null | grep -E "Maximum resident|Minor|Elapsed"
        Maximum resident set size (kbytes): 37228
        Minor (reclaiming a frame) page faults: 8386
$ /usr/bin/time -v ./arnes gaussiano gris.pgm 1 2>&1 >/dev/null | grep -E "Maximum resident|Minor|Elapsed"
        Maximum resident set size (kbytes): 167368
        Minor (reclaiming a frame) page faults: 41164
```

| Filtro | Memoria residente máxima | Fallos de página menores |
|---|---|---|
| Sobel | 37 228 kB (36,4 MiB) | 8386 |
| Gaussiano separable | 167 368 kB (163,4 MiB) | 41 164 |
| **Diferencia** | **130 140 kB (127,1 MiB)** | **32 778** |

**Qué se concluye.** La imagen intermedia $T$ ocupa $4096\cdot4096\cdot8$ bytes $=128$ MiB, es decir, 32 768 páginas
de 4 KiB. La diferencia medida es de 127,1 MiB de memoria residente y 32 778 fallos de página, prácticamente
las cifras que predice $T$. En Sobel, los 8386 fallos equivalen a unos 32,8 MiB, que son la imagen de entrada y la de
salida (16 MiB cada una). Esto confirma que el gaussiano separable usa unas 4,5 veces más memoria residente que Sobel,
y que casi todo el exceso es la imagen intermedia, que se escribe completa en la primera pasada y se vuelve a leer en
la segunda. Es coherente con que su eficiencia caiga antes (0,84 con 4 hilos contra 1,00 de Sobel) y con que su
fracción secuencial aparente crezca con el número de hilos.

**Límite de esta evidencia.** `/usr/bin/time -v` mide cuánta memoria se usa, no cuánto ancho de banda se satura, así
que respalda la explicación pero no la demuestra por sí sola. Los contadores de fallos de caché de `perf stat` darían
la prueba directa, pero no están disponibles en este entorno (WSL2). Los tiempos de reloj de esta herramienta (0,08 s
y 0,13 s) tienen resolución de centésimas de segundo y no se usan como evidencia.

La optimización de localidad que se aplique al gaussiano debería reducir este número (por ejemplo, fusionar las dos
pasadas elimina la imagen intermedia de 128 MiB); la medición después de optimizar se reporta en la sección de esa
optimización.

### Evidencia de que paralelo es idéntico a secuencial

Cadena `gris,gaussiano,sobel` sobre la imagen de 4096x4096, secuencial contra paralelo con 1 y con 8 hilos,
comparadas byte a byte con `./comparar`:

```text
$ ./motor gris,gaussiano,sobel imagen.ppm seq.pgm --secuencial
$ OMP_NUM_THREADS=1 ./motor gris,gaussiano,sobel imagen.ppm par1.pgm
$ OMP_NUM_THREADS=8 ./motor gris,gaussiano,sobel imagen.ppm par8.pgm
$ ./comparar seq.pgm par1.pgm
iguales, 16777233 bytes
$ ./comparar seq.pgm par8.pgm
iguales, 16777233 bytes
```

Además, `tests/pruebas.sh` repite la comparación, con 1 y con 8 hilos, para `gaussiano`, `gris,gaussiano`,
`gris,sobel` y `gris,gaussiano,sobel` sobre una imagen de 512x512, y comprueba dos valores calculados a mano
(un impulso de 255 en una imagen de 5x5 para el gaussiano, y un borde vertical de 4x3 para Sobel).
`tests/test_estencil.cpp` comprueba que el gaussiano separable coincide con la forma directa 5x5, que los tamaños
degenerados (1x1, 1xN, Nx1) no fallan y que el paralelo es idéntico al secuencial con 1, 2, 4 y 8 hilos.