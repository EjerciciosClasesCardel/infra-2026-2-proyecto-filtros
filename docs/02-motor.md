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
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:hist -->

Cada histograma ocupa 2 KiB, así que sin relleno solo se comparte la línea de frontera. Por eso la diferencia entre `sin_relleno` y `con_relleno` es pequeña y puede quedar dentro del ruido de la medición; la diferencia grande es contra `atomic`.

### 2.2 Ecualización y Otsu

La ecualización calcula el histograma en paralelo, arma secuencialmente una tabla de 256 entradas y la aplica como un *map* por filas. Otsu calcula el histograma en paralelo, barre los umbrales en secuencial y binariza con un *map* por filas. Como las reducciones son sobre enteros, el resultado no depende del orden de los hilos.

### 2.3 Amdahl en el barrido de Otsu

El barrido son 255 iteraciones frente a $4096^2 \approx 16{,}7\cdot10^6$ píxeles: del orden de microsegundos contra milisegundos, una fracción del tiempo total inferior al 0,1 %. Repartirlo solo agregaría sincronización.

## 3. La salida paralela es idéntica a la secuencial

`make -C motor pruebas` compara byte a byte cada filtro nuevo y la cadena completa con 1 y 8 hilos, incluidos tamaños que no dividen el reparto, y contrasta las salidas con una referencia independiente (`motor/tests/referencia.py`). Corre también en cada ejecución de GitHub Actions. Sobre la imagen de medición de 4096x4096, las huellas de la cadena secuencial, con 1 hilo y con 8 hilos son:

<!-- INICIO:identidad -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:identidad -->

## 4. Mediciones

Imagen de 4096x4096, $p\in\{1,2,4,8\}$, cinco repeticiones, se descarta la primera y se reporta la mediana. Solo se cronometra el filtro. Datos crudos en `mediciones/motor.csv`.

### 4.1 Máquina

<!-- INICIO:maquina -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:maquina -->

Las mediciones corren dentro de un contenedor `gcc:14` sobre esa máquina.

### 4.2 Gaussiano separable contra directo 5x5

<!-- INICIO:gauss -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:gauss -->

### 4.3 Tiempo, speedup y eficiencia

<!-- INICIO:ses -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:ses -->

### 4.4 Gráfica de speedup

<!-- INICIO:grafica -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:grafica -->

## 5. Escalado y fracción secuencial

### 5.1 El filtro que peor escala

<!-- INICIO:peor -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:peor -->

### 5.2 Amdahl

$$S(p)=\frac{1}{f+\frac{1-f}{p}}$$

<!-- INICIO:amdahl -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:amdahl -->

### 5.3 De dónde sale la parte secuencial

Dos trabajos no se reparten: la copia `Imagen s = e` que crea la salida y, en el gaussiano de dos pasadas, la inicialización a cero de la intermedia de 128 MiB. El valor de $f$ despejado también absorbe la saturación del ancho de banda de memoria y el uso de dos hilos lógicos por núcleo, así que no es solo código secuencial.

## 6. Optimización de localidad: gaussiano fusionado por bloques

`gaussiano_bloques` fusiona las dos pasadas por bloques de 16 filas. Cada hilo tiene un buffer de 20 filas (16 más 4 de margen, 640 KiB a 4096 columnas), lo llena con la pasada horizontal y ejecuta la vertical leyendo de él. La intermedia de 128 MiB desaparece: los datos se consumen mientras siguen en la caché privada del núcleo. El costo es recalcular 4 filas de margen por bloque. `motor/bench/barrido_bloque.sh` permite probar otros tamaños.

<!-- INICIO:opt -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:opt -->

## 7. Perfilado con Callgrind

Se usó `valgrind --tool=callgrind --cache-sim=yes` con una caché simulada de 32 KiB (L1) y 8 MiB (último nivel), 1 hilo e imagen de 2048x2048. Es una simulación: cuenta accesos y fallos, no mide tiempo. Las cifras incluyen leer la imagen y pasarla a grises, igual en las dos versiones.

<!-- INICIO:perfil -->
_Se llena con `motor/bench/entrega.sh`._
<!-- FIN:perfil -->

**Conclusión.** La versión por bloques reduce los fallos de último nivel (`LL misses`) a cerca de un tercio, tanto en lecturas como en escrituras, porque la intermedia ya no pasa por memoria principal. Los fallos de L1 casi no cambian: el patrón de acceso del stencil es el mismo, lo que cambia es el nivel donde se resuelven esos fallos. Este recorte de tráfico a memoria es lo que explica las diferencias de tiempo de la sección 6, y pesa más cuando varios hilos comparten el ancho de banda.
