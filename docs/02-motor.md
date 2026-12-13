# El motor: filtros, paralelización y mediciones

## Máquina de las mediciones

Todas las tablas de este archivo salen de la misma máquina:

| | |
|---|---|
| Procesador | Intel Core 5 210H |
| Núcleos | 6 físicos, 12 hilos (2 por núcleo) |
| Cachés | L1d 48 KiB y L1i 32 KiB por núcleo; L2 1,25 MiB por núcleo; L3 12 MiB compartida |
| Memoria | 16 GB físicos; WSL2 expuso 7,6 GiB a Ubuntu |
| Sistema | Ubuntu sobre WSL2 (hipervisor Microsoft) |
| Compilador | g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0, `-std=c++17 -O2 -Wall -Wextra -fopenmp` |

Las mediciones se hicieron en el ASUS TUF Gaming F16, con el portátil conectado
a la corriente y en modo turbo. Ubuntu corrió bajo WSL2: `lscpu` identificó
virtualización completa y el hipervisor Microsoft. Se declara esa capa porque
puede influir en la planificación y en los recursos visibles; las cifras no se
presentan como mediciones de Linux nativo.

## Metodología

- La imagen es de 4096x4096 y la escribe `./generar medicion.ppm 4096 4096`.
  La imagen no se versiona; el generador sí.
- Hilos $p \in \{1, 2, 4, 8\}$, fijados con `OMP_NUM_THREADS`.
- Cinco repeticiones por configuración. Se descarta la primera y se reporta la
  mediana de las otras cuatro.
- El tiempo de pared se toma con `omp_get_wtime()` alrededor de la llamada al
  filtro, con la imagen ya en memoria. No incluye la lectura ni la escritura
  del archivo.
- Los filtros nuevos se miden sobre la imagen ya convertida a grises, porque es
  lo que reciben dentro de la cadena. La conversión ocurre antes del cronómetro.
  `cadena` mide la cadena completa sobre la imagen en color.
- La orden que produce `mediciones/motor.csv` es
  `bash motor/bench/medir.sh medicion.ppm gris caja gaussiano gaussiano_base gaussiano5x5 sobel ecualizar otsu histograma_compartido histograma_privado barrido_otsu cadena`.
  Las tablas de abajo las escribe `python3 motor/bench/resumen.py`.

Las métricas son el tiempo $T(p)$, el speedup y la eficiencia:

$$S(p) = \frac{T(1)}{T(p)} \qquad E(p) = \frac{S(p)}{p}$$

## Cómo quedó cada filtro

Todo está en `motor/src/filtros.cpp`. La versión secuencial y la paralela de
cada filtro llaman a la misma función por fila (`sobel_fila`,
`pasada_horizontal`…). La única diferencia es la directiva que reparte las
filas. Por eso la salida es idéntica: cada píxel se calcula con las mismas
operaciones en el mismo orden, sin importar qué hilo lo calcule.

Las tres convenciones del enunciado se cumplen en un solo lugar:
`recortar()` repite el píxel del borde, `redondear()` suma 0,5, trunca y satura
a $[0, 255]$, y todas las sumas ponderadas se acumulan en `double`.

### Desenfoque gaussiano separable

Con el núcleo $k = \frac{1}{16}[1\ 4\ 6\ 4\ 1]$, una pasada horizontal escribe
el intermedio $T$ en `double` y una vertical sobre $T$ produce la salida:

$$T(x, y) = \sum_{i=-2}^{2} k_i\, I(x+i, y) \qquad O(x, y) = \operatorname{redondeo}\Big(\sum_{j=-2}^{2} k_j\, T(x, y+j)\Big)$$

Los pesos $1/16$, $4/16$ y $6/16$ son fracciones con denominador potencia de
dos, así que en `double` son exactos. Como los píxeles son enteros de 8 bits,
cada producto $k_i I$ y cada suma también son exactos. La forma separable y la
directa de 5x5 (pesos $k_i k_j$, también exactos) dan entonces **el mismo
byte**, y eso se prueba en `pruebas.sh`. El intermedio en `double` evita el
redondeo intermedio que pide el enunciado.

### Sobel

Las dos máscaras se evalúan en **un solo recorrido** de la vecindad de 3x3
(`sobel_fila`). Los nueve píxeles se leen una vez y aportan a $g_x$ y a $g_y$:

```cpp
const double gx = (c + 2.0 * f + i) - (a + 2.0 * d + g);
const double gy = (g + 2.0 * h + i) - (a + 2.0 * b + c);
s.poner(x, y, 0, redondear(std::sqrt(gx * gx + gy * gy)));
```

$$O(x,y) = \min\Big(255,\ \operatorname{redondeo}\sqrt{g_x^2 + g_y^2}\Big)$$

El mínimo con 255 lo hace la saturación de `redondear()`.

### Histograma, ecualización y Otsu

- **Histograma:** `Histograma = std::array<long long, 256>`, con tres versiones
  (secuencial, compartida y privada; ver abajo). Los contadores son enteros,
  así que el resultado no depende del orden en que sumen los hilos.
- **Ecualización** (filtro `ecualizar`): una tabla de 256 entradas con
  $O = \operatorname{redondeo}\big(\frac{c(I) - c_{\min}}{N - c_{\min}} \cdot 255\big)$
  que se aplica a cada píxel. Si la imagen tiene un solo nivel,
  $N = c_{\min}$ y la fórmula divide por cero. En ese caso la imagen se deja
  igual.
- **Otsu** (`umbral_otsu`): un barrido de $t \in [0, 255)$ con sumas
  acumuladas enteras de $n_0(t)$ y $\sum_{v \le t} v\, h(v)$. Se queda con el
  primer $t$ que maximiza $\sigma_B^2(t) = \omega_0 \omega_1 (\mu_0 - \mu_1)^2$
  (comparación estricta, así que ante un empate gana el umbral menor). Los
  umbrales que dejan una clase vacía se saltan. Después binariza con una
  tabla: 0 si $I \le t^*$ y 255 si no.

## Corrección

`make -C motor test` corre `tests/pruebas.sh`. Las salidas esperadas de los
filtros nuevos las calcula `tests/referencia.py`, una implementación aparte en
Python que **no** repite las operaciones del motor:

- El gaussiano lo calcula como máscara 5x5 con enteros (pesos
  $k_i k_j \cdot 256$) y redondea con `(suma + 128) // 256`.
- Sobel lo calcula con $g_x$ y $g_y$ enteros.
- Otsu busca el máximo de la varianza con `fractions.Fraction`, que es exacta.

Que el motor coincida byte a byte con la referencia dice que las dos
implementaciones de la misma definición dan lo mismo. Las imágenes de prueba
son `entrada.ppm` (4x3, donde todo es borde) y `detalle.ppm` (33x17, con bordes
y detalle).

La comparación paralelo contra secuencial usa una imagen de 512x509, cuyo alto
no es múltiplo de 8, para que las bandas por hilo queden desiguales. Se hace
con 1 y con 8 hilos para cada filtro y para la cadena completa. La salida de
`make -C motor test` (resumida a los filtros nuevos):

```text
Filtros nuevos contra la referencia:
  ok    gaussiano paralelo sobre entrada
  ok    gaussiano secuencial sobre entrada
  ok    sobel paralelo sobre entrada
  ...
  ok    cadena completa sobre detalle
  ok    gaussiano sobre tres canales en detalle
  ok    gaussiano directo 5x5 igual al separable en detalle
Paralelo contra secuencial, imagen de 512x509, con 1 y con 8 hilos:
  ok    gaussiano idéntico al secuencial con 1 hilo(s)
  ok    gaussiano idéntico al secuencial con 8 hilo(s)
  ok    gaussiano_base idéntico al secuencial con 1 hilo(s)
  ok    gaussiano_base idéntico al secuencial con 8 hilo(s)
  ok    gaussiano5x5 idéntico al secuencial con 1 hilo(s)
  ok    gaussiano5x5 idéntico al secuencial con 8 hilo(s)
  ok    sobel idéntico al secuencial con 1 hilo(s)
  ok    sobel idéntico al secuencial con 8 hilo(s)
  ok    ecualizar idéntico al secuencial con 1 hilo(s)
  ok    ecualizar idéntico al secuencial con 8 hilo(s)
  ok    otsu idéntico al secuencial con 1 hilo(s)
  ok    otsu idéntico al secuencial con 8 hilo(s)
  ok    cadena idéntico al secuencial con 1 hilo(s)
  ok    cadena idéntico al secuencial con 8 hilo(s)

todas las pruebas pasaron
```

El job `probar` del flujo de Actions corre las mismas pruebas en cada push,
compilando con `-Werror`. Cualquier aviso del compilador rompe el flujo.

## Estrategia de paralelización

| Filtro | Patrón | Directiva | Planificación |
|---|---|---|---|
| gris, caja | map, stencil | `#pragma omp parallel for` sobre filas | `static` |
| gaussiano | stencil en dos pasadas | `parallel` + dos `omp for` sobre filas (barrera implícita entre pasadas); en la versión optimizada, un `omp for` con un anillo privado por hilo | `static` |
| sobel | stencil | `parallel for` sobre filas | `static` |
| histograma | reducción | `parallel` + `omp for nowait` sobre un histograma **privado por hilo** + `critical` para la suma final | `static` |
| ecualizar, otsu | reducción + map | histograma privado; el barrido de Otsu y la tabla de ecualización en secuencial; la aplicación de la tabla con `parallel for` | `static` |

**Por qué se reparte por filas y no por columnas.** La imagen está en memoria
por filas: el píxel $(x+1, y)$ está junto al $(x, y)$, y el $(x, y+1)$ está
$W \cdot c$ bytes más allá. Si cada hilo recibe un bloque de filas, recorre una
banda contigua de memoria. Cada línea de caché de 64 bytes que trae la usa
completa (64 píxeles en grises), y el prefetcher del hardware ve un patrón
secuencial. Si se reparten las columnas, cada hilo salta $W$ bytes en cada
paso: usa un byte de cada línea que trae, y dos hilos escriben en la misma
línea de caché de la salida (false sharing en cada fila). Con filas, los hilos
solo comparten las líneas en los bordes de su banda.

**Por qué `schedule(static)`.** En estos filtros el trabajo por fila es igual
para todas las filas (no hay ramas que dependan del dato, salvo los bordes,
que son 4 filas de 4096). `static` da a cada hilo un bloque contiguo de
$H/p$ filas sin costo de planificación en tiempo de ejecución, y mantiene la
banda contigua que se justificó arriba. `dynamic` agregaría sincronización por
cada bloque y rompería la contigüidad sin ganar balance. En el gaussiano
optimizado, además, la contigüidad es lo que permite reutilizar el anillo de
filas, ver más abajo.

### El histograma: acumulador compartido contra histogramas privados

Versión compartida (`histograma_compartido`):

```cpp
#pragma omp parallel for schedule(static)
for (long long k = 0; k < n; ++k) {
    #pragma omp atomic
    ++h[e.datos[k]];
}
```

Versión privada (`histograma_privado`), que es la que usan `otsu` y `ecualizar`:

```cpp
#pragma omp parallel
{
    Histograma local{};                       // en la pila de cada hilo
    #pragma omp for schedule(static) nowait
    for (long long k = 0; k < n; ++k) ++local[e.datos[k]];
    #pragma omp critical
    for (int v = 0; v < 256; ++v) h[v] += local[v];
}
```

| $p$ | compartido $T(p)$ [ms] | $S(p)$ | privado $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|---:|---:|
| 1 | 102.837 | 1.00 | 6.438 | 1.00 | 1.00 |
| 2 | 62.410 | 1.65 | 3.588 | 1.79 | 0.90 |
| 4 | 60.585 | 1.70 | 2.277 | 2.83 | 0.71 |
| 8 | 90.387 | 1.14 | 2.197 | 2.93 | 0.37 |

Con un solo hilo, la versión con `atomic` tarda unas 16 veces más que la
privada. La compartida mejora hasta 4 hilos, pero a 8 sube de 60,6 a 90,4 ms.
Los 256 contadores de 8 bytes ocupan 32 líneas de caché, y en una imagen real
unos pocos niveles concentran la mayoría de los píxeles. Cada incremento obliga
a llevar la línea del contador al núcleo que la escribe e invalidarla en los
demás. Con 8 hilos, la versión privada es unas **41 veces** más rápida.

**False sharing en los histogramas privados.** Si los histogramas privados
fueran filas contiguas de un arreglo compartido `h[p][256]`, el final del de un
hilo y el comienzo del siguiente podrían caer en la misma línea de 64 bytes, y
los incrementos a esos niveles se invalidarían entre núcleos aunque cada hilo
escriba sus propios contadores. Aquí cada hilo declara su `Histograma local`
**en su propia pila**, dentro de la región paralela. Las pilas de los hilos
están en zonas de memoria separadas por megabytes, así que no comparten líneas
de caché y el recorrido no tiene contención. La única sincronización es la
suma final: 256 sumas por hilo dentro de `critical`, despreciables frente a
los 16,7 millones de píxeles. Por eso no fue necesario el relleno
(`alignas(64)` por hilo) que propone el enunciado. La privatización en pila ya
lo evita.

### Fracción secuencial: el barrido de Otsu

El barrido de los 255 umbrales se deja secuencial. Medido aparte con el arnés
(`barrido_otsu`), tarda en mediana $0{,}00152$ ms. El filtro `otsu` completo
con un hilo tarda $20{,}620$ ms, así que la fracción secuencial es

$$f = \frac{0{,}00152}{20{,}620} \approx 7{,}4 \times 10^{-5}$$

y la Ley de Amdahl acota el speedup en

$$S_{\max}(8) = \frac{1}{f + \frac{1 - f}{8}} \approx 7{,}996 \qquad S_{\max}(\infty) = \frac{1}{f} \approx 13\,570$$

Paralelizar el barrido no puede mejorar nada medible. Lo que limita a `otsu`
con 8 hilos ($S = 3{,}12$) no es esa fracción. El filtro hace poco trabajo por
byte leído (un incremento, y después una búsqueda en tabla y una escritura).
En la cadena completa, la única parte secuencial es también este barrido. Todo
lo demás se reparte por filas.

## Gaussiano separable contra la forma directa de 5x5

Con un hilo, antes de hablar de paralelismo:

| Forma | Multiplicaciones por píxel | $T(1)$ [ms] |
|---|---:|---:|
| Directa 5x5 (`gaussiano5x5`) | 25 | 554.667 |
| Separable, dos pasadas (`gaussiano_base`) | 10 | 223.401 |
| Separable, pasadas fusionadas (`gaussiano`) | 10 | 182.149 |

Con un hilo, la separable fusionada es **3,0 veces** más rápida que la directa.
Con 8 hilos, la directa tarda 129,282 ms y la separable fusionada 39,794 ms:
la separable sigue siendo unas 3,2 veces más rápida con el mismo número de
hilos. En estos resultados, la directa con 8 hilos sí supera a la separable
fusionada con un hilo (129 frente a 182 ms), por lo que esa comparación no se
generaliza entre distintos números de hilos.

## Tablas de T(p), S(p) y E(p)

### Filtros nuevos

#### `gaussiano` (separable, pasadas fusionadas: la versión final)

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 182.149 | 1.00 | 1.00 |
| 2 | 74.033 | 2.46 | 1.23 |
| 4 | 48.505 | 3.76 | 0.94 |
| 8 | 39.794 | 4.58 | 0.57 |

#### `sobel`

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 131.758 | 1.00 | 1.00 |
| 2 | 61.187 | 2.15 | 1.08 |
| 4 | 30.811 | 4.28 | 1.07 |
| 8 | 33.340 | 3.95 | 0.49 |

#### `otsu` (histograma privado + barrido + binarización)

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 20.620 | 1.00 | 1.00 |
| 2 | 9.176 | 2.25 | 1.12 |
| 4 | 8.307 | 2.48 | 0.62 |
| 8 | 6.610 | 3.12 | 0.39 |

#### `ecualizar`

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 18.831 | 1.00 | 1.00 |
| 2 | 9.367 | 2.01 | 1.01 |
| 4 | 5.673 | 3.32 | 0.83 |
| 8 | 5.735 | 3.28 | 0.41 |

#### Cadena completa `gris,gaussiano,sobel,otsu`

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 389.912 | 1.00 | 1.00 |
| 2 | 201.456 | 1.94 | 0.97 |
| 4 | 125.847 | 3.10 | 0.77 |
| 8 | 123.734 | 3.15 | 0.39 |

### Gráfica de speedup

```mermaid
xychart-beta
    title "Speedup contra número de hilos (4096x4096)"
    x-axis "hilos" [1, 2, 4, 8]
    y-axis "S(p)" 0 --> 8
    line [1, 2, 4, 8]
    line [1.00, 2.46, 3.76, 4.58]
    line [1.00, 2.15, 4.28, 3.95]
    line [1.00, 2.25, 2.48, 3.12]
    line [1.00, 1.94, 3.10, 3.15]
```

Las líneas, en el orden en que están declaradas: ideal $S(p) = p$,
`gaussiano`, `sobel`, `otsu` y `cadena` (Mermaid no dibuja leyenda en
`xychart`).

**Lectura.** A 4 hilos, `gaussiano`, Sobel y `ecualizar` alcanzan eficiencias
de 0,83 o más; `otsu` y la cadena quedan en 0,62 y 0,77. A 8 hilos el
speedup de Sobel baja de 4,28 a 3,95 y su tiempo sube de 30,811 a 33,340 ms;
`gris` y `ecualizar` también tardan más a 8 que a 4 hilos. El barrido de Otsu
solo representa $7{,}4 \times 10^{-5}$ del tiempo total, así que no explica
ese aplanamiento. La máquina presenta 6 núcleos físicos y 12 hilos, y WSL2
añade una capa de planificación; estas cifras por sí solas no permiten
atribuir el límite a un único recurso. Los valores $E>1$ a 2 y 4 hilos son
resultados observados y no una afirmación de utilización superior al 100 %;
el perfilado no permite atribuirles una causa específica. La cadena obtiene
$S(8)=3{,}15$ y apenas mejora frente a 4 hilos ($S(4)=3{,}10$).

## Herramienta de perfilado: `/usr/bin/time -v`

El enunciado permite `/usr/bin/time -v` como herramienta de perfilado. Se
ejecutó sobre `arnes` con `gaussiano_base` y `gaussiano`, a un hilo y 20
iteraciones; el arnés reportó la mediana de 19 corridas tras descartar la
primera. La salida registrada está en `mediciones/perf/time-v-gaussiano.txt`.

| Versión | Hilos | Mediana del arnés [ms] | Tiempo de pared del arnés [s] | Máximo RSS [KiB] | Fallos menores | Fallos mayores |
|---|---:|---:|---:|---:|---:|---:|
| `gaussiano_base` (antes) | 1 | 243.884 | 5.28 | 168524 | 680127 | 2 |
| `gaussiano` (después) | 1 | 176.390 | 3.68 | 69588 | 24826 | 0 |

**Qué se concluye.** En esta corrida, el máximo RSS bajó 98 936 KiB (58,7 %)
y los fallos menores de página bajaron 96,3 %. El tiempo de pared de la corrida
completa también bajó de 5.28 a 3.68 s, mientras el arnés reportó medianas de
243.884 y 176.390 ms. `time -v` no cuenta ciclos ni fallos de caché, por lo que
no se afirma una reducción medida de esos eventos; la reducción de RSS es
consistente con evitar el intermedio completo de 128 MB.

## Optimización de localidad

**Filtro escogido: el gaussiano.** Con la primera versión (dos pasadas
completas, `gaussiano_base`) era el filtro de mayor costo que peor escalaba:

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 223.401 | 1.00 | 1.00 |
| 2 | 143.655 | 1.55 | 0.78 |
| 4 | 108.220 | 2.06 | 0.52 |
| 8 | 115.724 | 1.93 | 0.24 |

(`otsu` tiene una eficiencia parecida con 8 hilos, pero tarda 4 ms. El
gaussiano de dos pasadas era el filtro más caro de la cadena: 223 ms de los
cerca de 390 ms que tarda la cadena con un hilo en estas mediciones.)

**Qué se cambió: las dos pasadas fusionadas con un anillo de cinco filas por
hilo** (la segunda opción del enunciado). En la versión de dos pasadas, la
pasada horizontal escribe el intermedio completo: $4096 \times 4096$ `double`,
128 MB. Eso es 10 veces la L3. Todo se escribe a memoria principal y la pasada
vertical lo vuelve a leer entero: 256 MB de tráfico que no hace ningún
cálculo útil.

En la versión fusionada, cada hilo guarda solo las cinco filas del intermedio
que necesita la pasada vertical de la fila $y$ ($y-2 \ldots y+2$), en un
anillo de $5 \times 4096$ `double` = 160 KB, que cabe en su L2 de 1,25 MB. Al
bajar una fila calcula **una** fila horizontal nueva ($y+3$) y pisa la más
vieja ($y-2$). El intermedio nunca sale de la caché:

```cpp
#pragma omp parallel
{
    std::vector<double> anillo(5 * n);                 // privado del hilo
    auto ranura = [&](int y) { return &anillo[((y % 5 + 5) % 5) * n]; };
    int siguiente = -1;
    #pragma omp for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        if (y != siguiente) {                          // comienzo de la banda
            for (int j = -2; j <= 2; ++j) calcular(y + j);
        } else {
            calcular(y + 2);                           // una fila nueva
        }
        siguiente = y + 1;
        /* pasada vertical con ranura(y-2) ... ranura(y+2) */
    }
}
```

Con `schedule(static)` cada hilo recibe una banda contigua, así que el anillo
se llena una vez al comienzo de la banda y después avanza de a una fila. El
costo es recalcular 4 filas horizontales por hilo, 32 de 4096 con 8 hilos. La
fusión elimina también la barrera entre las dos pasadas.

**Antes y después, con el mismo arnés:**

| $p$ | Antes $T(p)$ [ms] | Después $T(p)$ [ms] | Mejora | $E(p)$ antes | $E(p)$ después |
|---:|---:|---:|---:|---:|---:|
| 1 | 223.401 | 182.149 | 1,23× | 1.00 | 1.00 |
| 2 | 143.655 | 74.033 | 1,94× | 0.78 | 1.23 |
| 4 | 108.220 | 48.505 | 2,23× | 0.52 | 0.94 |
| 8 | 115.724 | 39.794 | 2,91× | 0.24 | 0.57 |

La mejora de tiempo crece con el número de hilos: de 1,23× con uno a 2,91×
con ocho. La tabla de `time -v` también muestra una reducción de máximo RSS
de 168524 a 69588 KiB. La eficiencia con 4 hilos pasa de 0,52 a 0,94. La
salida es idéntica a la de la versión secuencial (`gaussiano_base` y
`gaussiano` pasan las dos la comparación byte a byte con 1 y 8 hilos).
`gaussiano_base` se conserva en el código para repetir esta medición.
