# Conclusiones

> Este archivo reúne las conclusiones de las tres fases del proyecto: el motor paralelo, el servicio local y el despliegue en la nube. Se sigue el mismo esquema en cada fase: lectura de las cifras, lo que se intentó y no funcionó, límites y qué se haría distinto.

## Fase 1: motor paralelo con C++ y OpenMP

### 1. Lectura de las cifras

Los resultados de `02-motor.md` muestran que la mejora de rendimiento depende tanto de la cantidad de hilos como del algoritmo y del acceso a memoria. El gaussiano separable redujo las operaciones por píxel frente a la variante directa de 5 x 5. La optimización por bloques redujo la mediana con un hilo de 1104.05 ms a 901.431 ms y los fallos de lectura de caché L1 de 33,047,693 a 8,153,356, según Callgrind. Esto muestra que la localidad de memoria es importante incluso antes de aumentar la cantidad de hilos.

El histograma privado por hilo evita la contención sobre el acumulador compartido. Con cuatro hilos, Otsu pasó de 120.127 ms en la variante con `atomic` a 11.228 ms en la versión con histogramas privados. El incremento de hilos no produjo una mejora proporcional en todos los casos: con ocho hilos se observa pérdida de eficiencia, en una máquina de cuatro CPU lógicas.

### 2. Lo que se intentó y no funcionó

- **Histograma compartido.** La variante con `atomic` permite proteger las actualizaciones concurrentes del histograma, pero presenta contención. Se sustituyó por histogramas privados por hilo que se combinan al finalizar el cómputo.
- **Aumentar los hilos sin aumentar la capacidad de cómputo.** Las mediciones con ocho hilos no produjeron una mejora proporcional. La cantidad de CPU lógicas disponibles limita el paralelismo efectivo.

### 3. Límites encontrados

- **Medición de la cadena completa.** Los resultados de la cadena reportados en `02-motor.md` son una suma de medianas de filtros individuales y no una medición directa de toda la cadena. No permiten conocer el costo real de ejecutar el procesamiento completo en una sola corrida.
- **Ecualización del histograma.** Está implementada y se prueba contra su versión secuencial, pero no se midió su speedup.
- **Recursos de la máquina.** Las cifras dependen del número de CPU lógicas y de las características de memoria de la máquina en la que se hicieron las mediciones.

### 4. Qué se haría distinto con más tiempo

- Medir directamente la cadena completa con el mismo protocolo utilizado para los filtros individuales.
- Medir el rendimiento de la ecualización con el mismo protocolo de los demás filtros.
- Comparar las optimizaciones de localidad y los histogramas privados en máquinas con distinta cantidad de núcleos para determinar cómo cambia el escalado.

## Fase 2: servicio local con Docker Compose

### 1. Lectura de las cifras

Sobre el lote de 64 imágenes de 1024 × 1024, con `CONCURRENCIA=8` y `OMP_NUM_THREADS=2` por ejecución del motor, las medianas de cuatro corridas (se descartó la primera de cinco) son:

| Configuración | Tiempo mediano del lote | Throughput |
|---|---:|---:|
| 1 trabajador | 1.79 s | 35.84 imágenes/s |
| 4 trabajadores | 1.46 s | 43.82 imágenes/s |

El speedup del servicio al pasar de uno a cuatro trabajadores es

$$
S = \frac{T(1)}{T(4)} = \frac{1.7856}{1.4605} \approx 1.22
$$

frente a un valor ideal de 4. Esa cifra, y la variación entre corridas (de 33 a 44 imágenes/s con un trabajador y de 38 a 50 con cuatro, con rangos que se solapan), permiten afirmar que cuatro trabajadores rinden algo más que uno en las mediciones realizadas, con una mejora del throughput de aproximadamente un 22 %. La cantidad de corridas y su variación no permiten asegurar que esa mejora se mantenga en otras condiciones.

**Por qué el escalado es tan pobre.** La hipótesis es la que anticipa el enunciado: con cuatro trabajadores de dos hilos hay ocho hilos de cómputo si cada trabajador ejecuta una sola petición al mismo tiempo, y la máquina de las mediciones tiene 8 núcleos físicos y 12 hilos, de los cuales además corren el despachador, Docker Desktop y el sistema operativo. Como Flask puede atender peticiones concurrentes, los dos hilos OpenMP corresponden a cada ejecución del motor, no a un límite de dos hilos por trabajador. Con ocho peticiones simultáneas podrían llegar a ejecutarse hasta 16 hilos OpenMP. Una vez que el cómputo ocupa la máquina, las réplicas adicionales no crean capacidad, y compiten por los mismos núcleos, la memoria y el ancho de banda. Es una hipótesis razonable, no una conclusión demostrada: no se midió, por ejemplo, el uso de CPU durante las corridas. Una forma de ponerla a prueba es mantener constante el producto trabajadores × hilos (1×8, 2×4, 4×2, 8×1), controlar las ejecuciones simultáneas por trabajador y ver si el throughput cambia; si el límite es la máquina, las cuatro configuraciones podrían dar cifras parecidas.

**El reparto sí funciona.** Las 320 peticiones de las cinco corridas con cuatro réplicas se repartieron en 91, 84, 73 y 72 entre los cuatro trabajadores (28 %, 26 %, 23 % y 23 %). El nombre de servicio de Compose reparte la carga sin que el despachador cambie, que es la propiedad que se quería comprobar; el reparto es efectivo, no exactamente uniforme.

### 2. Lo que se intentó y no funcionó

- **Primera medición de «cuatro trabajadores».** Se midió con `docker compose run despachador` tras levantar cuatro réplicas. Las corridas dieron casi lo mismo que con un trabajador. La salida mostraba que `run` volvía a aplicar la escala del archivo (una réplica) y retiraba tres trabajadores (`Removed`), así que esas corridas se hicieron con uno solo. Se corrigió con `--no-deps` y una comprobación del número de trabajadores activos durante la medición.
- **Cifras mezcladas en el CSV.** La variable `TRABAJADORES` estaba fija en `1`, de modo que una corrida con cuatro réplicas quedó registrada como de una. Además, las primeras corridas se hicieron en condiciones distintas (se pasó de 1.2 s a 2.7 s sin cambiar la configuración), y un promedio sobre todas ellas no tenía sentido. Se pasó la variable a `${TRABAJADORES:-1}`, se reinició el CSV y se adoptó la metodología del motor (cinco repeticiones, se descarta la primera, mediana).
- **Un 500 que no venía del trabajador.** Una petición de prueba a `localhost:8000` devolvía 500 aunque el motor, dentro del contenedor, salía con el código esperado, y los registros del trabajador no mostraban esa petición. No se identificó qué respondía en ese puerto. Lo que sí quedó claro fue cómo probar bien: publicar el trabajador en un puerto propio y comprobar en los registros que la petición llegó.
- **Un cambio en el bloque equivocado.** Al corregir el manejo de errores de `/procesar` se pegó el código dentro de `/readyz`. Esa ruta quedó devolviendo 500, y como el despachador depende del *healthcheck* sobre `/readyz` (`service_healthy`), habría dejado de arrancar. Se detectó en el traceback de los registros y se corrigió.

### 3. Límites encontrados

- **Servidor de desarrollo.** El trabajador usa el servidor de Flask, que su propia salida advierte que no es para producción. Es suficiente para las mediciones, pero no tiene el comportamiento ni el rendimiento de un servidor WSGI de producción.
- **Una sola máquina y pocas corridas.** Todas las cifras salen de un portátil, con cuatro corridas efectivas por configuración y una variación entre corridas comparable a la mejora medida.
- **Concurrencia fija.** Solo se midió con `CONCURRENCIA=8`; no se exploró cómo cambia el resultado con otros valores.
- **Sin reintentos.** Si una petición falla, el despachador la informa y sigue, pero no la reintenta: un fallo transitorio de un trabajador cuenta como imagen perdida y la corrida no se registra.
- **Etiqueta móvil de la imagen base.** `python:3.12-slim` puede cambiar de distribución con el tiempo y el binario del motor depende de la biblioteca C y la de C++ de la etapa de compilación. En el entorno de las mediciones funcionó (Debian 13, comprobado con `ldd`), pero no está fijado.
- **Entradas no versionadas.** Las imágenes de `datos/` se generan fuera del repositorio, de modo que reproducir la medición exige ese paso previo.

### 4. Qué se haría distinto con más tiempo

- Medir el producto trabajadores × hilos constante (1×8, 2×4, 4×2, 8×1), controlando también la concurrencia por trabajador, con diez corridas por configuración y registrar el uso de CPU, para separar el límite de la máquina del costo del reparto. Es además la preparación natural de la observación de la fase 3 sobre cuándo conviene dar más hilos a una réplica y cuándo poner más réplicas.
- Probar varios valores de `CONCURRENCIA` para encontrar el punto en que más peticiones en vuelo dejan de ayudar.
- Fijar la imagen base por versión (o por *digest*) y añadir un reintento acotado en el despachador.
- Escribir las pruebas de las rutas HTTP del trabajador (códigos `200`, `400`, `415` y `504`) para que corran automáticamente en el flujo de la fase 3, en lugar de comprobarlas a mano.

## Fase 3: despliegue en Kubernetes y Google Kubernetes Engine

### 1. Lectura de las cifras

En GKE se ejecutó el mismo lote de 64 imágenes de 1024 × 1024 con una y tres réplicas, manteniendo `CONCURRENCIA=8` y `OMP_NUM_THREADS=2`. Los resultados de ambas fases del servicio son:

| Entorno | Trabajadores | Tiempo del lote | Throughput |
|---|---:|---:|---:|
| Docker Compose | 1 | 1.78555 s | 35.84 imágenes/s |
| Docker Compose | 4 | 1.46045 s | 43.82 imágenes/s |
| GKE | 1 | 4.8855 s | 13.10 imágenes/s |
| GKE | 3 | 2.6739 s | 23.94 imágenes/s |

Los tiempos de Compose son medianas de cuatro corridas efectivas; los de GKE corresponden a una corrida reportada por configuración. El speedup del servicio en GKE al pasar de una a tres réplicas es

$$
S = \frac{T(1)}{T(3)} = \frac{4.8855}{2.6739} \approx 1.83
$$

El incremento del throughput fue del 82.71 % y el tiempo del lote se redujo un 45.27 %. La mejora relativa observada en GKE fue mayor que la de Compose (1.22), aunque el despliegue local obtuvo un throughput absoluto superior. Esta diferencia no puede atribuirse únicamente a Kubernetes: las características de las máquinas, los límites de recursos y el protocolo de medición son distintos.

**Cuándo dar más hilos y cuándo poner más réplicas.** Dar más hilos a una ejecución del motor conviene cuando se busca reducir la latencia de una imagen, siempre que el filtro escale favorablemente y existan recursos disponibles. Para el procesamiento de lotes de imágenes independientes, aumentar las réplicas resultó favorable en las configuraciones evaluadas. Sin embargo, el incremento no fue proporcional al número de réplicas, por lo que se deben considerar los recursos compartidos del nodo y los límites de CPU antes de aumentar los hilos o los trabajadores.

### 2. Lo que se intentó y no funcionó

- **Ejecución como root y permisos de los volúmenes.** El análisis de SonarQube señaló que ambos Dockerfiles ejecutaban sus aplicaciones como root. Se creó `appuser` en las dos imágenes, pero el nuevo usuario no podía escribir sobre los archivos generados previamente en Compose. Se ajustaron sus propietarios y permisos. En Kubernetes se añadió `securityContext`; inicialmente el API server rechazó el manifiesto por una indentación incorrecta. Una vez corregida, el generador todavía no podía escribir en `/datos/entrada` sobre el PVC. Se añadió el init container `preparar-permisos` antes de `preparar-lote`, restringiendo el uso de root a la preparación del volumen.
- **Prueba del manifiesto desactualizada.** `test_render` esperaba dos referencias a la imagen del despachador, pero al añadir el init container de permisos el Job pasó a tener tres. La integración continua detectó la inconsistencia y se actualizó la prueba.
- **Ausencia de la red predeterminada.** La creación del clúster falló porque el proyecto no tenía una red `default`. Se creó `filtros-vpc` con una subred personalizada y se declaró en `cluster-flags.yaml`.
- **Restricción de IP externas.** La política de la organización impedía crear nodos con direcciones IP públicas. Se configuraron nodos privados y acceso privado a servicios de Google.
- **Acceso al plano de control.** `kubectl` no conseguía conectarse mediante el endpoint IP. Se habilitó el endpoint DNS y se actualizó la obtención de credenciales en los scripts de creación y eliminación y en GitHub Actions.
- **Autenticación de GitHub Actions.** La autenticación federada devolvía un error de audiencia inválida. Se corrigió la referencia completa de `WIF_PROVIDER`, utilizando el número del proyecto y los identificadores del pool y del proveedor.
- **Conexión de SonarQube con PostgreSQL.** SonarQube se detenía por un error de autenticación contra la base de datos persistente. Se restableció la contraseña del usuario de PostgreSQL y se recrearon los contenedores conservando los volúmenes.

La corrección de los Dockerfiles obligó a revisar el almacenamiento, y el cambio de los manifiestos obligó a actualizar su prueba automatizada. Esto muestra la relación entre los componentes de la infraestructura: un cambio de seguridad puede afectar al despliegue aunque no cambie el algoritmo de procesamiento.

Los problemas de Google Cloud se resolvieron sin cambiar el motor ni la API HTTP. Las opciones de red, nodos privados y DNS quedaron en los archivos versionados. Se comprobó nuevamente la ejecución de las fases y el despliegue en la nube después de las correcciones.

### 3. Límites encontrados

- **Un solo nodo.** El clúster de GKE puede reponer un Pod que falla mientras haya capacidad disponible, pero no proporciona tolerancia a la pérdida de todo el nodo. Las réplicas comparten las cuatro vCPU del nodo, de modo que aumentar el número de Pods no equivale a añadir máquinas.
- **Pocas mediciones.** Se reporta una sola corrida por configuración de GKE. No se conoce la dispersión entre corridas ni es posible comparar estadísticamente estas cifras con las medianas de Compose.
- **Recursos y tiempos.** No se registró el uso efectivo de CPU y memoria ni el reparto de peticiones por Pod. El CSV mide el tiempo total del lote, sin separar los costos de cómputo, red y almacenamiento.
- **Seguridad del almacenamiento.** Aunque el trabajador, el generador y el despachador se ejecutan sin privilegios de root, el init container de permisos constituye una excepción administrativa temporal.
- **Costo de la infraestructura.** Una vez obtenidas las mediciones, el clúster deja de ser necesario. Mantenerlo activo después del experimento genera un gasto innecesario del crédito. El procedimiento de apagado y el costo se documentan en `03-despliegue.md`.

### 4. Qué se haría distinto con más tiempo

- Realizar varias corridas por configuración en GKE, variando de manera independiente la concurrencia, las réplicas y `OMP_NUM_THREADS`, y registrar la mediana y la variación de los resultados.
- Utilizar las cabeceras `X-Tiempo-Ms` y `X-Hilos` para registrar el tiempo y los hilos de cada petición, y medir el uso efectivo de CPU y memoria y la distribución de peticiones por Pod. Esto permitiría determinar cuándo se alcanza el límite de recursos.
- Evaluar una configuración con más de un nodo para estudiar el rendimiento al añadir capacidad de cómputo real y comprobar la recuperación ante fallos de un nodo.
- Evaluar alternativas de almacenamiento que permitan preparar los permisos sin utilizar un init container como root, cuando el proveedor del volumen lo permita.
