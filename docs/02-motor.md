# El motor: filtros, paralelización y mediciones

## Máquina de las mediciones

Todas las tablas de este archivo salen de la misma máquina:

| | |
|---|---|
| Procesador | Intel Core i5-11400H (Tiger Lake-H), 2,70 GHz base |
| Núcleos | 6 físicos, 12 hilos (2 por núcleo) |
| Cachés | L1d 48 KiB y L2 1,25 MiB por núcleo; L3 12 MiB compartida |
| Memoria | 15 GiB |
| Sistema | Linux 6.19 (Fedora 44) |
| Compilador | g++ (GCC) 16.2.1, `-std=c++17 -O2 -Wall -Wextra -fopenmp` |

Es un portátil. Con 8 hilos ya hay núcleos físicos ocupados por dos hilos
(hyperthreading) y la frecuencia turbo baja cuando se cargan todos los
núcleos. Las dos cosas aparecen en las tablas.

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
| 1 | 73.396 | 1.00 | 6.303 | 1.00 | 1.00 |
| 2 | 47.071 | 1.56 | 3.204 | 1.97 | 0.98 |
| 4 | 51.941 | 1.41 | 1.714 | 3.68 | 0.92 |
| 8 | 65.245 | 1.12 | 1.440 | 4.38 | 0.55 |

Con un solo hilo, la versión con `atomic` ya es 11,6 veces más lenta: cada
incremento es una instrucción `lock add`, que no se puede reordenar ni
combinar con las vecinas. Con más hilos empeora, de 47 ms con 2 hilos a 65 ms
con 8. Los 256 contadores de 8 bytes ocupan 32 líneas de caché, y en una
imagen real unos pocos niveles concentran la mayoría de los píxeles. Cada
incremento obliga a llevar la línea del contador al núcleo que la escribe y a
invalidarla en los demás. Los hilos pasan el tiempo esperando la línea. En la
práctica el recorrido queda serializado. Con 8 hilos la versión privada es
**45 veces** más rápida que la compartida.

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
(`barrido_otsu`), tarda en mediana $0{,}00086$ ms. El filtro `otsu` completo
con un hilo tarda $15{,}89$ ms, así que la fracción secuencial es

$$f = \frac{0{,}00086}{15{,}89} \approx 5{,}4 \times 10^{-5}$$

y la Ley de Amdahl acota el speedup en

$$S_{\max}(8) = \frac{1}{f + \frac{1 - f}{8}} \approx 7{,}997 \qquad S_{\max}(\infty) = \frac{1}{f} \approx 18\,500$$

Paralelizar el barrido no puede mejorar nada medible. Lo que limita a `otsu`
con 8 hilos ($S = 3{,}86$) no es esa fracción sino el ancho de banda de
memoria: el filtro hace casi nada por byte leído (un incremento, y después una
búsqueda en tabla y una escritura). En la cadena completa, la única parte
secuencial es también este barrido. Todo lo demás se reparte por filas.

## Gaussiano separable contra la forma directa de 5x5

Con un hilo, antes de hablar de paralelismo:

| Forma | Multiplicaciones por píxel | $T(1)$ [ms] |
|---|---:|---:|
| Directa 5x5 (`gaussiano5x5`) | 25 | 534.1 |
| Separable, dos pasadas (`gaussiano_base`) | 10 | 186.8 |
| Separable, pasadas fusionadas (`gaussiano`) | 10 | 131.7 |

La separable de dos pasadas es **2,9 veces** más rápida que la directa con un
solo núcleo, y la fusionada **4,1 veces**. Ninguna configuración de hilos de la
directa alcanza a la separable fusionada: con 8 hilos la directa tarda
147,9 ms, más que la separable con **un** hilo. La mejora algorítmica gana a
los núcleos.

## Tablas de T(p), S(p) y E(p)

### Filtros nuevos

#### `gaussiano` (separable, pasadas fusionadas: la versión final)

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 131.655 | 1.00 | 1.00 |
| 2 | 76.320 | 1.73 | 0.86 |
| 4 | 38.791 | 3.39 | 0.85 |
| 8 | 36.438 | 3.61 | 0.45 |

#### `sobel`

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 125.185 | 1.00 | 1.00 |
| 2 | 58.182 | 2.15 | 1.08 |
| 4 | 31.353 | 3.99 | 1.00 |
| 8 | 33.922 | 3.69 | 0.46 |

#### `otsu` (histograma privado + barrido + binarización)

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 15.891 | 1.00 | 1.00 |
| 2 | 8.281 | 1.92 | 0.96 |
| 4 | 4.839 | 3.28 | 0.82 |
| 8 | 4.115 | 3.86 | 0.48 |

#### `ecualizar`

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 16.720 | 1.00 | 1.00 |
| 2 | 8.559 | 1.95 | 0.98 |
| 4 | 5.021 | 3.33 | 0.83 |
| 8 | 4.181 | 4.00 | 0.50 |

#### Cadena completa `gris,gaussiano,sobel,otsu`

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 337.413 | 1.00 | 1.00 |
| 2 | 196.049 | 1.72 | 0.86 |
| 4 | 111.422 | 3.03 | 0.76 |
| 8 | 113.251 | 2.98 | 0.37 |

### Gráfica de speedup

```mermaid
xychart-beta
    title "Speedup contra número de hilos (4096x4096)"
    x-axis "hilos" [1, 2, 4, 8]
    y-axis "S(p)" 0 --> 8
    line [1, 2, 4, 8]
    line [1.00, 1.73, 3.39, 3.61]
    line [1.00, 2.15, 3.99, 3.69]
    line [1.00, 1.92, 3.28, 3.86]
    line [1.00, 1.72, 3.03, 2.98]
```

Las líneas, en el orden en que están declaradas: ideal $S(p) = p$,
`gaussiano`, `sobel`, `otsu` y `cadena` (Mermaid no dibuja leyenda en
`xychart`).

**Lectura.** Hasta 4 hilos todos escalan bien ($E \ge 0{,}76$; Sobel llega a
$E = 1{,}0$, porque con 2 y 4 hilos suma la caché L2 de más núcleos). De 4 a 8
la curva se aplana en todos ($E \approx 0{,}45$). La causa no es la parte
secuencial: el barrido de Otsu es $5 \times 10^{-5}$ del tiempo. Las causas
son tres:

1. La máquina tiene 6 núcleos físicos. Con 8 hilos, al menos dos núcleos
   corren dos hilos cada uno y comparten sus unidades de cómputo y su L1/L2.
2. Los filtros son de poca aritmética por byte. Con 4 núcleos leyendo y
   escribiendo bandas de 16 MB, el ancho de banda a memoria principal ya está
   cerca de su techo.
3. El turbo del portátil baja la frecuencia cuando se cargan todos los núcleos.

La cadena escala peor que cada filtro ($S(8) = 2{,}98$) porque cada etapa
reserva su imagen de salida (16 MB) y la escribe entera. Entre etapas, los
datos pasan por memoria principal.

## Herramienta de perfilado: `perf stat`

Se usó `perf stat` con los contadores de ciclos, instrucciones y fallos de
caché, sobre el arnés con 20 repeticiones, antes y después de la optimización
de localidad. La salida completa está en `mediciones/perf/`. Los contadores son
de espacio de usuario (`:u`) porque el kernel tiene
`perf_event_paranoid = 2`. Toda la corrida del arnés (lectura de la imagen,
conversión a grises y 20 llamadas al filtro) entra en la cuenta, pero esa
parte es igual en las dos versiones.

| Versión | Hilos | Instrucciones | Ciclos | IPC | cache-references | cache-misses | LLC-load-misses | Mediana |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gaussiano_base` (antes) | 1 | 51,39 G | 12,98 G | 3,96 | 92,3 M | 28,0 M | 328,7 k | 179,8 ms |
| `gaussiano` (después) | 1 | 51,28 G | 10,79 G | 4,75 | 11,4 M | 3,2 M | 18,7 k | 132,6 ms |
| `gaussiano_base` (antes) | 8 | 51,79 G | 29,33 G | 1,77 | 92,1 M | 30,8 M | 419,4 k | 84,4 ms |
| `gaussiano` (después) | 8 | 51,69 G | 20,61 G | 2,51 | 11,9 M | 3,6 M | 35,0 k | 36,2 ms |

**Qué se concluye.** Las dos versiones ejecutan **las mismas instrucciones**
(51,3 a 51,8 mil millones): la optimización no quita cálculo. Lo que cambia
es la memoria: los fallos de caché bajan de 28 a 3,2 millones (8,8 veces menos)
y los fallos del último nivel bajan 17 veces con un hilo. Con 8 hilos la
versión de dos pasadas usa 29,3 mil millones de ciclos para el mismo trabajo:
los hilos pasan una tercera parte del tiempo esperando la memoria (IPC 1,77).
La fusionada sube a IPC 2,51. Esto explica la tabla de eficiencia: el
gaussiano de dos pasadas escalaba mal porque estaba limitado por el ancho de
banda de memoria, no por el cómputo.

## Optimización de localidad

**Filtro escogido: el gaussiano.** Con la primera versión (dos pasadas
completas, `gaussiano_base`) era el filtro de mayor costo que peor escalaba:

| $p$ | $T(p)$ [ms] | $S(p)$ | $E(p)$ |
|---:|---:|---:|---:|
| 1 | 186.841 | 1.00 | 1.00 |
| 2 | 117.109 | 1.60 | 0.80 |
| 4 | 87.090 | 2.15 | 0.54 |
| 8 | 79.369 | 2.35 | 0.29 |

(`otsu` tiene una eficiencia parecida con 8 hilos, pero tarda 4 ms. El
gaussiano de dos pasadas era el filtro más caro de la cadena: 187 ms de los
cerca de 390 ms que tardaba la cadena con un hilo antes de la optimización.)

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
| 1 | 186.8 | 131.7 | 1,42× | 1.00 | 1.00 |
| 2 | 117.1 | 76.3 | 1,53× | 0.80 | 0.86 |
| 4 | 87.1 | 38.8 | 2,25× | 0.54 | 0.85 |
| 8 | 79.4 | 36.4 | 2,18× | 0.29 | 0.45 |

La mejora crece con los hilos: con uno, la versión vieja ya perdía tiempo
esperando la memoria. Con 4 y 8, los hilos competían por el mismo bus y la
versión nueva casi no lo usa. La eficiencia con 4 hilos pasa de 0,54 a 0,85.
El cambio en el acceso a memoria es el que mostró `perf`: de 28 a 3,2 millones
de fallos de caché y de 328 mil a 19 mil fallos del último nivel, con las
mismas instrucciones. La salida es idéntica a la de la versión secuencial
(`gaussiano_base` y `gaussiano` pasan las dos la comparación byte a byte con
1 y 8 hilos). `gaussiano_base` se conserva en el código solo para poder
repetir esta medición.
