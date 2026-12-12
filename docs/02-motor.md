# El motor

## Desenfoque gaussiano

El filtro trabaja por canal en imágenes PGM y PPM. Aplica el núcleo binomial
$k = [1,4,6,4,1]/16$ primero en horizontal y luego en vertical. La primera
pasada conserva el intermedio en `double`. Ambas pasadas replican el píxel
más cercano en los bordes. La salida se redondea al entero más cercano, con
empates hacia arriba y saturación al rango $[0,255]$.

La versión secuencial completa la pasada horizontal antes de comenzar la
vertical. La versión paralela reparte bandas de filas completas con
`schedule(static)`. Cada banda escribe filas contiguas de salida y fusiona
ambas pasadas con cinco filas intermedias reutilizables. El reparto estático
es adecuado porque el número de componentes y el costo por fila son uniformes.

### Comparación a un hilo

La convolución directa usa la máscara $k^\mathsf{T} k$ y hace 25
multiplicaciones por componente. La separable hace 10. El arnés mide solo la
llamada al filtro sobre el PPM de 4096 × 4096 ya cargado en memoria. La
medición se hizo en un AMD Ryzen 7 7445HS de 6 núcleos y 12 hilos, con 14 GiB
de RAM y GCC 15.2.0, compilado con `-std=c++17 -O2 -Wall -Wextra -fopenmp`.

| Variante | Corrida 1 (ms) | Corrida 2 (ms) | Corrida 3 (ms) | Corrida 4 (ms) | Corrida 5 (ms) | Mediana de las últimas 4 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Separable | 540,72 | 744,5 | 597,639 | 468,917 | 471,921 | 534,78 |
| Directa 5x5 | 1038,65 | 1048,74 | 1067,05 | 1062,95 | 1022,78 | 1055,84 |

En esta corrida, la variante separable tardó aproximadamente la mitad.

```bash
make -C motor
./motor/generar /tmp/gaussiano-medicion.ppm 4096 4096
export OMP_NUM_THREADS=1 OMP_DYNAMIC=false
./motor/arnes gaussiano /tmp/gaussiano-medicion.ppm 5 --secuencial --encabezado
./motor/arnes gaussiano-directo /tmp/gaussiano-medicion.ppm 5 --secuencial
```

`OMP_NUM_THREADS=8 OMP_DYNAMIC=false make -B -C motor pruebas` compiló sin
advertencias y pasó 24 pruebas. La suite comprueba bordes, empates, canales
RGB y ausencia de redondeo intermedio. También compara byte a byte las
variantes sobre un PPM de 512 × 512, con 1 y 8 hilos para la separable paralela.
Al repetir esas comparaciones sobre el PPM de 4096 × 4096, las cuatro salidas
coincidieron en los 50 331 665 bytes del archivo, incluida la cabecera.

## Sobel

Para cada píxel del PGM, las dos máscaras de Sobel acumulan $g_x$ y $g_y$
en `double` a partir de la misma lectura de la vecindad $3\times3$. El
recorrido único usa nueve lecturas de píxel por posición en lugar de las
dieciocho de dos recorridos completos. La salida es
$\operatorname{redondear}(\sqrt{g_x^2+g_y^2})$, saturada a $[0,255]$.
Los bordes se replican y OpenMP reparte las filas con `schedule(static)`.

## Histograma, ecualización y Otsu

El histograma privado asigna 256 contadores enteros de 64 bits a cada hilo,
con `alignas(64)` para que histogramas de hilos distintos no compartan líneas
de caché. Cada hilo recorre sus filas y actualiza sus contadores. Al terminar
la región paralela se suman secuencialmente los 256 niveles de cada histograma.
En la variante compartida, cada píxel requiere un `atomic update`. Las
actualizaciones al mismo contador se serializan y la escritura de contadores
vecinos también puede causar tráfico de coherencia en una misma línea.

Para ecualizar se prepara una tabla a partir del acumulado $c(v)$ y del primer
acumulado no nulo $c_{\min}$. A cada nivel $v$ se le asigna
$\operatorname{redondear}\left(255(c(v)-c_{\min})/(N-c_{\min})\right)$.
Si $N=c_{\min}$, se conserva el nivel original de la imagen constante.

Otsu recorre los umbrales de 0 a 254 secuencialmente y maximiza
$\sigma_B^2(t)=\omega_0(t)\omega_1(t)(\mu_0(t)-\mu_1(t))^2$.
Excluye las particiones con una clase vacía y toma el primer máximo que
encuentra. En una imagen constante usa su nivel como umbral, limitado a 254.
La binarización asigna 0 a los niveles menores o iguales a $t^*$ y 255 a los
mayores. Tanto la ecualización como la binarización aplican su tabla por filas
con `schedule(static)` en la versión paralela.

### Medición de contención y Ley de Amdahl

Se usó el PGM de 4096 × 4096 que produce la etapa Sobel de la cadena sobre
la imagen del generador. Se midieron cinco corridas por modo con
`OMP_DYNAMIC=false` y se tomó la mediana de las últimas cuatro. El arnés deja
fuera del intervalo la lectura de la imagen y la comprobación del histograma.
Para estimar el costo de un barrido, cada corrida promedia 10 000 búsquedas
sobre el histograma ya preparado. Cada búsqueda incluye los totales del
histograma y la evaluación de los 255 umbrales.

| Operación | Hilos | Mediana |
|---|---:|---:|
| Histograma privado con `alignas(64)` | 8 | 1,51545 ms |
| Histograma compartido con `atomic` | 8 | 117,94 ms |
| Barrido de Otsu | 1 | 0,823 µs |
| Otsu completo secuencial | 1 | 13,853 ms |
| Otsu completo paralelo | 8 | 5,65654 ms |

El histograma privado tardó unas 78 veces menos en esta imagen. El barrido
representó $f=0{,}000823/13{,}853\approx 0{,}0000594$ del tiempo secuencial
de Otsu, alrededor del 0,00594 %. Incluso eliminar el barrido llevaría la
aceleración de Otsu secuencial solo a $1/(1-f)\approx 1{,}00006$.
La aceleración observada de Otsu completo con ocho hilos fue de 2,45×.

```bash
make -C motor
export OMP_NUM_THREADS=8 OMP_DYNAMIC=false
./motor/generar /tmp/entrada-otsu.ppm 4096 4096
./motor/motor gris,gaussiano,sobel /tmp/entrada-otsu.ppm /tmp/entrada-otsu.pgm
./motor/arnes histograma-privado /tmp/entrada-otsu.pgm 5 --encabezado
./motor/arnes histograma-compartido /tmp/entrada-otsu.pgm 5
./motor/arnes barrido-otsu /tmp/entrada-otsu.pgm 5
./motor/arnes otsu /tmp/entrada-otsu.pgm 5 --secuencial
./motor/arnes otsu /tmp/entrada-otsu.pgm 5
```

## Pruebas de la cadena completa

`OMP_NUM_THREADS=8 OMP_DYNAMIC=false make -B -C motor pruebas` recompiló los
cuatro binarios con `-Wall -Wextra`. El resumen fue **87 comprobaciones
correctas y 0 advertencias**. `comparar` verificó el Gaussiano, Sobel, la
ecualización, Otsu y la cadena completa con 1 y 8 hilos. En una comprobación
adicional sobre 4096 × 4096, las dos salidas paralelas de la cadena coincidieron
con los 16 777 233 bytes del PGM secuencial, incluida la cabecera.


## Rendimiento y localidad a 4096 × 4096

Las dos rondas se ejecutaron el 11 de diciembre de 2026 en un AMD Ryzen
7 7445HS (x86-64, un socket, 6 núcleos físicos, 12 hilos SMT, turbo
habilitado, máximo anunciado de 4,753 GHz). Tiene 32 KiB de L1 de datos,
32 KiB de L1 de instrucciones y 1 MiB de L2 por núcleo, 16 MiB de L3
compartida y líneas de 64 B. El sistema tenía 14,39 GiB de RAM visible,
Ubuntu 26.04.1 LTS, Linux `7.0.0-38-generic` y GCC `15.2.0-16ubuntu1`
con OpenMP. El gobernador registrado fue `powersave`. La compilación de
rendimiento usó `-std=c++17 -O2 -Wall -Wextra -fopenmp`.

El generador produjo un PPM de 4096 × 4096. Cada filtro aislado recibió el
PGM de la etapa que lo precede en la cadena, preparado una vez con el motor
secuencial. La cadena recibió el PPM original. Se reutilizaron los mismos
archivos en ambas rondas. El arnés cargó la entrada antes de cronometrar
con `omp_get_wtime` e incluyó el cómputo, las asignaciones y la sincronización
de OpenMP. Se ejecutaron cinco repeticiones por configuración con
`OMP_DYNAMIC=false`, `OMP_PLACES=cores` y `OMP_PROC_BIND=close`. Se conservan
las cinco corridas en los CSV y $T(p)$ es la mediana de las corridas 2 a 5.

Para medir escalabilidad dentro de cada implementación OpenMP se usó
$S(p)=T(1)/T(p)$ y $E(p)=S(p)/p$, con $T(1)$ medido en OpenMP a un hilo.
También se midió la referencia sin OpenMP en el filtro
(`--secuencial`). Sus medianas antes y después fueron 165,335 y
166,178 ms para gaussiano, 190,711 y 193,852 ms para Sobel, 14,061 y
14,867 ms para Otsu, y 405,392 y 414,496 ms para la cadena. Tomando esa
referencia, la aceleración a ocho hilos en la ronda final fue de 3,61×,
2,80×, 2,54× y 2,99×, respectivamente.

### Antes de fusionar las pasadas

Las cinco corridas de la línea base se registran en milisegundos. La primera se excluye de las medianas.

| Operación | Hilos | Corrida 1 | Corrida 2 | Corrida 3 | Corrida 4 | Corrida 5 |
|---|---:|---:|---:|---:|---:|---:|
| `gaussiano` | 1 | 164.789 | 163.569 | 158.449 | 161.083 | 156.015 |
| `gaussiano` | 2 | 198.915 | 182.467 | 163.413 | 171.399 | 177.253 |
| `gaussiano` | 4 | 125.171 | 123.146 | 109.056 | 103.668 | 98.3619 |
| `gaussiano` | 8 | 101.99 | 102.555 | 98.1995 | 97.4795 | 97.3402 |
| `sobel` | 1 | 197.343 | 195.842 | 191.583 | 191.292 | 192.562 |
| `sobel` | 2 | 154.657 | 185.363 | 142.623 | 142.041 | 142.712 |
| `sobel` | 4 | 82.2129 | 80.3351 | 77.8889 | 77.5429 | 74.8813 |
| `sobel` | 8 | 75.0889 | 73.7891 | 70.4862 | 68.9582 | 69.8356 |
| `otsu` | 1 | 18.407 | 18.4552 | 13.4405 | 14.4013 | 13.7141 |
| `otsu` | 2 | 16.2695 | 15.4998 | 10.4611 | 10.2229 | 10.5349 |
| `otsu` | 4 | 12.1037 | 11.1345 | 7.0123 | 6.37819 | 6.23204 |
| `otsu` | 8 | 12.4641 | 11.0416 | 5.54421 | 5.24594 | 5.13669 |
| `gris,gaussiano,sobel,otsu` | 1 | 415.676 | 406.385 | 403.47 | 408.724 | 405.531 |
| `gris,gaussiano,sobel,otsu` | 2 | 340.546 | 328.811 | 328.552 | 322.753 | 339.204 |
| `gris,gaussiano,sobel,otsu` | 4 | 222.185 | 206.613 | 209.049 | 204.076 | 213.288 |
| `gris,gaussiano,sobel,otsu` | 8 | 209.944 | 199.78 | 195.163 | 195.55 | 198.94 |

$$
\begin{array}{lrrrr}
\text{Operación} & p & T(p)\;(\mathrm{ms}) & S(p) & E(p) \\ \hline
\text{Gaussiano} & 1 & 159.766 & 1.000 & 1.000 \\
\text{} & 2 & 174.326 & 0.916 & 0.458 \\
\text{} & 4 & 106.362 & 1.502 & 0.376 \\
\text{} & 8 & 97.840 & 1.633 & 0.204 \\
\text{Sobel} & 1 & 192.072 & 1.000 & 1.000 \\
\text{} & 2 & 142.667 & 1.346 & 0.673 \\
\text{} & 4 & 77.716 & 2.471 & 0.618 \\
\text{} & 8 & 70.161 & 2.738 & 0.342 \\
\text{Otsu} & 1 & 14.058 & 1.000 & 1.000 \\
\text{} & 2 & 10.498 & 1.339 & 0.670 \\
\text{} & 4 & 6.695 & 2.100 & 0.525 \\
\text{} & 8 & 5.395 & 2.606 & 0.326 \\
\text{Cadena} & 1 & 405.958 & 1.000 & 1.000 \\
\text{} & 2 & 328.682 & 1.235 & 0.618 \\
\text{} & 4 & 207.831 & 1.953 & 0.488 \\
\text{} & 8 & 197.245 & 2.058 & 0.257 \\
\end{array}
$$

### Después de fusionar las pasadas

[Corridas de la versión final](../mediciones/motor.csv).

$$
\begin{array}{lrrrr}
\text{Operación} & p & T(p)\;(\mathrm{ms}) & S(p) & E(p) \\ \hline
\text{Gaussiano} & 1 & 133.849 & 1.000 & 1.000 \\
\text{} & 2 & 100.579 & 1.331 & 0.665 \\
\text{} & 4 & 51.482 & 2.600 & 0.650 \\
\text{} & 8 & 45.996 & 2.910 & 0.364 \\
\text{Sobel} & 1 & 193.150 & 1.000 & 1.000 \\
\text{} & 2 & 143.238 & 1.348 & 0.674 \\
\text{} & 4 & 75.314 & 2.565 & 0.641 \\
\text{} & 8 & 69.211 & 2.791 & 0.349 \\
\text{Otsu} & 1 & 13.280 & 1.000 & 1.000 \\
\text{} & 2 & 10.701 & 1.241 & 0.620 \\
\text{} & 4 & 6.266 & 2.119 & 0.530 \\
\text{} & 8 & 5.850 & 2.270 & 0.284 \\
\text{Cadena} & 1 & 352.581 & 1.000 & 1.000 \\
\text{} & 2 & 288.682 & 1.221 & 0.611 \\
\text{} & 4 & 156.501 & 2.253 & 0.563 \\
\text{} & 8 & 138.570 & 2.544 & 0.318 \\
\end{array}
$$

### Aceleración después de la optimización

El gaussiano se muestra en azul, Sobel en naranja, Otsu en verde, la
cadena completa en morado y la recta ideal en gris. Los puntos
intermedios de las curvas se interpolaron para mantener una escala
horizontal uniforme. Las mediciones corresponden a 1, 2, 4 y 8 hilos.

```mermaid
%%{init: {"themeVariables": {"xyChart": {"plotColorPalette": "#2563eb,#c2410c,#047857,#7e22ce,#6b7280"}}}}%%
xychart-beta
    x-axis "Hilos" [1, 2, 3, 4, 5, 6, 7, 8]
    y-axis "Aceleración" 0 --> 8
    line [1.000, 1.331, 1.965, 2.600, 2.677, 2.755, 2.832, 2.910]
    line [1.000, 1.348, 1.957, 2.565, 2.621, 2.678, 2.734, 2.791]
    line [1.000, 1.241, 1.680, 2.119, 2.157, 2.195, 2.232, 2.270]
    line [1.000, 1.221, 1.737, 2.253, 2.326, 2.399, 2.472, 2.544]
    line [1, 2, 3, 4, 5, 6, 7, 8]
```

El gaussiano tuvo la menor aceleración inicial a ocho hilos, 1,63×,
frente a 2,74× de Sobel y 2,61× de Otsu. Tras fusionar las pasadas, su
mediana a ocho hilos bajó de 97,84 a 46,00 ms (53,0 %) y la aceleración
subió a 2,91×. La cadena pasó de 197,25 a 138,57 ms (29,7 %). El uso de
ocho hilos sobre seis núcleos físicos implica compartir recursos entre
hilos SMT. Las diferencias entre rondas de los otros filtros indican
variabilidad de medición.

### Callgrind antes y después

`perf stat -e cycles,instructions -- true` falló con
`kernel.perf_event_paranoid=4`. Se usó Callgrind 3.26.0 en ambas rondas,
con un hilo, una llamada a `gaussiano_paralelo` y simulación de L1
(32 KiB, 8 vías) y último nivel (16 MiB, 16 vías). La recolección se
activó al entrar en la función, incluidos sus llamados y asignaciones.
El modelo estima fallos de caché y no mide el tráfico de coherencia entre
núcleos.

| Evento de Callgrind | Antes | Después |
|---|---:|---:|
| Instrucciones (`Ir`) | 2 844 206 426 | 2 652 762 360 |
| Lecturas de datos (`Dr`) | 520 189 374 | 469 873 830 |
| Escrituras de datos (`Dw`) | 55 129 037 | 34 312 924 |
| Fallos de lectura L1 (`D1mr`) | 10 769 631 | 10 807 264 |
| Fallos de escritura L1 (`D1mw`) | 4 718 673 | 2 637 162 |
| Fallos de lectura de último nivel (`DLmr`) | 2 359 515 | 262 316 |
| Fallos de escritura de último nivel (`DLmw`) | 4 718 673 | 526 906 |

Antes, la primera pasada escribía un intermedio de 128 MiB para el PGM.
La pasada vertical lo leía después de la barrera global. El intermedio
superaba los 16 MiB de L3. La pasada vertical acumuló 2 097 155 fallos
simulados de lectura de último nivel, el 88,9 % del total.

Después, cada banda conserva en un búfer circular de `double` las cinco
filas horizontales que necesita la pasada vertical. Se vuelve a calcular
un halo de hasta dos filas por lado donde se tocan las bandas. La salida
de cada banda se escribe en filas disjuntas. Para un PGM de 4096 píxeles
de ancho el intermedio ocupa 160 KiB por banda, que caben en la L2 de
1 MiB. Los fallos de lectura de L1 se mantuvieron en torno a 10,8
millones y los fallos de datos de último nivel cayeron de 7 078 188 a
789 222 (88,8 %). Callgrind atribuyó un solo fallo de lectura de último
nivel a la pasada vertical en la simulación final. El patrón es
consistente con reutilizar el intermedio en caché antes de que se
desplace hacia memoria principal.

### Reproducción y verificación

Los comandos se ejecutan desde la raíz del repositorio. Para la línea base,
se usa la versión de dos pasadas completas y se fija
`MEDICION_SALIDA="$trabajo/motor-antes.csv"` al invocar `medir.sh`.
La corrida final usa la fusión de pasadas y la ruta predeterminada del CSV.

```bash
make -B -C motor
export OMP_DYNAMIC=false OMP_PROC_BIND=close OMP_PLACES=cores
trabajo=$(mktemp -d)
./motor/generar "$trabajo/entrada.ppm" 4096 4096
./motor/motor gris "$trabajo/entrada.ppm" "$trabajo/gris.pgm" --secuencial
./motor/motor gaussiano "$trabajo/gris.pgm" "$trabajo/gauss.pgm" --secuencial
./motor/motor sobel "$trabajo/gauss.pgm" "$trabajo/sobel.pgm" --secuencial
bash motor/bench/medir.sh "$trabajo/entrada.ppm" "gaussiano=$trabajo/gris.pgm" \
    "sobel=$trabajo/gauss.pgm" "otsu=$trabajo/sobel.pgm" gris,gaussiano,sobel,otsu

g++ -std=c++17 -O2 -g -Wall -Wextra -Werror -fopenmp -Imotor/src \
    -o "$trabajo/arnes-callgrind" motor/bench/arnes.cpp motor/src/filtros.cpp motor/src/imagen.cpp
OMP_NUM_THREADS=1 valgrind --tool=callgrind --simulate-cache=yes \
    --I1=32768,8,64 --D1=32768,8,64 --LL=16777216,16,64 \
    --collect-atstart=no '--toggle-collect=gaussiano_paralelo(Imagen const&)' \
    --callgrind-out-file="$trabajo/callgrind.out" "$trabajo/arnes-callgrind" \
    gaussiano "$trabajo/gris.pgm" 1
callgrind_annotate --show=Ir,D1mr,D1mw,DLmr,DLmw --sort=Ir \
    --threshold=100 --auto=no "$trabajo/callgrind.out"

OMP_NUM_THREADS=8 make -B -C motor pruebas
```

La recompilación final pasó las 87 comprobaciones con cero advertencias.
En las comparaciones adicionales de 4096 × 4096, los archivos secuenciales
y OpenMP a 1 y 8 hilos coincidieron en los 16 777 233 bytes del PGM para
cada filtro medido y para la cadena. El gaussiano sobre PPM también
coincidió a 1 y 8 hilos en los 50 331 665 bytes de la salida RGB.
