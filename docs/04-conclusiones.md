# Conclusiones

## Lectura de las cifras

**La mejora algorítmica y la de localidad pesan más que los núcleos.** Con un
solo hilo, el gaussiano separable de dos pasadas (186,8 ms) es 2,9 veces más
rápido que la forma directa de 5x5 (534,1 ms), y la versión con pasadas
fusionadas (131,7 ms) 4,1 veces. Con 8 hilos, la directa tarda 147,9 ms: más
que la separable fusionada con un solo hilo. Ocho núcleos no compensan haber
escogido la forma ingenua del cálculo.

**La paralelización por filas funciona hasta los núcleos físicos.** Hasta 4
hilos, todos los filtros nuevos tienen eficiencia de 0,82 o más, y Sobel llega
a $S(4) = 3{,}99$. De 4 a 8 hilos la curva se aplana en todos ($E(8)$ entre
0,45 y 0,50). Según `perf`, en ese tramo lo que limita es la memoria, no el
cómputo. La máquina tiene 6 núcleos físicos, los filtros hacen pocas
operaciones por byte, y con 8 hilos el bus a memoria y el hyperthreading ponen
el techo. La parte secuencial de verdad, el barrido de Otsu, es
$5{,}4 \times 10^{-5}$ del tiempo del filtro, así que por Amdahl el límite
con 8 hilos sería 7,997. No es lo que frena.

**La reducción es donde la paralelización ingenua falla.** El histograma con
un arreglo compartido y `atomic` es 11,6 veces más lento que el privado con
un hilo, y en vez de mejorar empeora al agregar hilos (47 → 65 ms de 2 a 8).
Con histogramas privados en la pila de cada hilo y una suma final de 256
enteros escala hasta $S(8) = 4{,}38$, y con 8 hilos es 45 veces más rápido que
el compartido. Como la suma es entera, el resultado es idéntico para
cualquier número de hilos.

**La optimización de localidad explica la tabla de eficiencia.** Fusionar las
dos pasadas del gaussiano con un anillo de cinco filas por hilo dejó **las
mismas instrucciones** y bajó los fallos de caché de 28 a 3,2 millones. El
tiempo con 8 hilos pasó de 79,4 a 36,4 ms (2,2 veces) y la eficiencia con 4
hilos de 0,54 a 0,85. El gaussiano escalaba mal porque movía 256 MB de un
intermedio que no cabía en ninguna caché, no por falta de trabajo paralelo.

**Más réplicas o más hilos.** En local, pasar de 1 a 4 trabajadores de 2 hilos
subió el throughput de 60,3 a 117,7 imágenes/s (1,95 veces, no 4). La
máquina ya estaba casi llena y cada motor pasó de 16 a 22 ms por imagen al
compartir L3 y memoria. Las imágenes de 1024x1024 son pequeñas: la cadena
tarda unos 16 ms con 2 hilos, y en ese tamaño un motor con más hilos rinde
cada vez menos (la eficiencia de la cadena con 8 hilos es 0,37). Conviene dar
más hilos a una réplica cuando cada imagen es grande y la réplica tiene
núcleos físicos libres en su nodo. Conviene poner más réplicas cuando el lote
tiene muchas imágenes independientes y cada réplica puede tener su propia
máquina (su caché y su ancho de banda), como en GKE con una réplica por nodo.

> **Pendiente:** cerrar este párrafo con las cifras de GKE con 1 y 3 réplicas,
> que tienen cada una su nodo y 2 CPU garantizadas, al lado de las locales.

## Qué se intentó y no funcionó

- **El histograma con `atomic`.** Es correcto, pero más lento que el
  secuencial con cualquier número de hilos. Se conserva
  (`histograma_compartido`) solo para la comparación.
- **El gaussiano de dos pasadas completas.** Fue la primera versión. Escalaba
  a $S(8) = 2{,}35$ y por eso se escogió para la optimización de localidad.
  Se conserva como `gaussiano_base` para repetir la medición del antes.
- **El análisis de C++ con SonarQube.** La idea era analizar también el motor
  pasando a Sonar la base de compilación (`compile_commands.json`). La edición
  Community del contenedor no trae el analizador de C/C++, así que el motor
  quedó cubierto con `-Wall -Wextra -Werror` en el flujo de Actions.
- **Medir justo después de un rollout.** En la prueba con kind, el Job lanzado
  apenas terminó `rollout status` vio 4 réplicas en vez de 3: la réplica vieja
  seguía atendiendo mientras terminaba. El flujo ahora espera a que solo
  queden las réplicas pedidas.

## Límites encontrados

- **La máquina de medición es un portátil.** El turbo y la temperatura hacen
  variar las cifras entre corridas, y con 8 hilos ya hay núcleos con dos hilos.
  La mediana de cuatro corridas atenúa el ruido, pero no lo elimina.
- **El lote del servicio es corto.** 64 imágenes de 1024x1024 se procesan en
  0,5 a 1 s, así que el arranque de las conexiones y la generación del primer
  archivo pesan en la cifra. Un lote más grande mediría mejor el régimen
  estable.
- **Un proceso por petición.** El trabajador lanza el binario del motor en
  cada petición y le pasa la imagen por un archivo en `/tmp`. Con imágenes de
  16 ms de cómputo, ese costo fijo (crear el proceso y escribir y leer 4 MB)
  no es despreciable. Mantener el motor vivo y pasarle las imágenes por una
  tubería lo quitaría, pero el enunciado permite el diseño simple y lo
  escogimos por eso.
- **`perf` solo de usuario.** Con `perf_event_paranoid = 2` los contadores son
  de espacio de usuario. Alcanzan para la discusión de localidad, que ocurre
  toda en el código del motor.

## Qué haríamos distinto con más tiempo

- Medir en una máquina de escritorio o en un nodo de la nube con frecuencia
  fija, y con más repeticiones, para separar mejor el efecto del
  hyperthreading del de la memoria.
- Fusionar también las etapas de la cadena por bandas de filas (gris,
  gaussiano y Sobel sobre la misma banda, mientras está en caché), en vez de
  escribir una imagen completa de 16 MB entre etapa y etapa. Es la misma idea
  que funcionó dentro del gaussiano, llevada a la cadena.
- Medir el throughput variando `CONCURRENCIA` y `OMP_NUM_THREADS` con el mismo
  número total de núcleos (4 réplicas × 2 hilos contra 2 × 4 contra 1 × 8),
  para responder con datos cuándo conviene más hilos y cuándo más réplicas.
