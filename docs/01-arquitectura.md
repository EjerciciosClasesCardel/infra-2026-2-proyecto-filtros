# Arquitectura del servicio

El servicio procesa un lote de imágenes PPM y produce un PGM binario por
imagen. La cadena del lote aplica `gris,gaussiano,sobel,otsu` en ese orden.
OpenMP paraleliza el trabajo dentro de cada imagen y el despachador mantiene
varias imágenes en procesamiento mediante peticiones independientes.

## Componentes

- **Trabajador.** Flask escucha en `0.0.0.0:8000` e invoca el ejecutable
  C++17 con OpenMP. El motor lee y escribe los formatos binarios y aplica
  todos los filtros. Cada petición usa un directorio temporal privado que
  se elimina al terminar.
- **Despachador.** Un programa Python lee el lote, envía las peticiones,
  guarda los resultados y registra el tiempo transcurrido. Termina cuando
  todas las peticiones han concluido.
- **Almacenamiento.** Un volumen de datos contiene los PPM en `entrada/`
  y los PGM en `salida/`. Solo el despachador monta ese volumen, porque
  administra los archivos del lote. Cada trabajador procesa los bytes que
  recibe y devuelve el resultado por HTTP. Así, la disponibilidad de una
  réplica es independiente de la ubicación de los archivos del lote.

```mermaid
flowchart LR
    A["Almacenamiento<br/>entrada/ y salida/"]
    D["Despachador Python<br/>pool de hilos"]
    S["DNS trabajador:8000"]
    T1["Trabajador 1<br/>Flask y motor C++/OpenMP"]
    T2["Trabajador 2<br/>Flask y motor C++/OpenMP"]

    A -->|Lee PPM| D
    D -->|Guarda PGM| A
    D -->|POST con PPM| S
    S --> T1
    S --> T2
    T1 -->|Devuelve PGM| D
    T2 -->|Devuelve PGM| D
```

## Contrato HTTP del trabajador

| Método y ruta | Códigos y comportamiento |
|---|---|
| `GET /healthz` | **200** cuando el servidor HTTP responde. Es la sonda de liveness. |
| `GET /readyz` | **200** si el binario existe, tiene permiso de ejecución y convierte una imagen de 1 × 1 al PGM esperado en un máximo de 2 s de ejecución. **503** si falla la comprobación. Es la sonda de readiness. |
| `POST /procesar?filtros=gris,gaussiano,sobel,otsu` | **200** con los bytes del PGM. **400** si el cuerpo está vacío, falta la lista de filtros, hay un nombre inválido o el motor rechaza la imagen o la cadena. **415** si un cuerpo presente usa otro tipo de medio. **503** si la ejecución no puede iniciarse o supera 60 s. **500** ante una salida o un código de retorno inesperado del motor. |

El parámetro `filtros` acepta una lista separada por comas con nombres del
conjunto `gris`, `gaussiano`, `sobel`, `otsu`, `ecualizacion` y `caja`.
El motor ejecuta la lista en el orden recibido. Para una entrada PPM, si
la lista omite `gris`, el trabajador añade la conversión al final para
entregar un PGM. Los filtros que requieren una imagen de un canal, como
`sobel`, siguen requiriendo `gris` antes de ellos cuando la entrada es PPM.

El cuerpo de la petición y el de la respuesta exitosa usan
`Content-Type: application/octet-stream`. PPM y PGM ya incluyen la
cabecera de la imagen y sus píxeles. Enviar el archivo en crudo conserva
esa representación y evita las conversiones y la expansión de tamaño de
Base64.

La respuesta exitosa incluye `X-Tiempo-Ms`, el tiempo transcurrido al
invocar el ejecutable, que incluye su lectura y escritura, y `X-Hilos`,
el tamaño del equipo OpenMP solicitado por el trabajador. El valor sale
de `OMP_NUM_THREADS` (1 por defecto), acotado por `OMP_THREAD_LIMIT` si se
define. El ajuste dinámico de hilos se desactiva al invocar el motor.
`RUTA_MOTOR` permite indicar el ejecutable. En el repositorio se usa
`motor/motor` por defecto.

## Reparto y medición del lote

El despachador lee los archivos `*.ppm` de `DIRECTORIO_DATOS/entrada/` y
crea `DIRECTORIO_DATOS/salida/` para guardar cada respuesta con el mismo
nombre base y extensión `.pgm`. Cada hilo del `ThreadPoolExecutor` lee un
archivo, envía su `POST` a la URL común y guarda el resultado. El pool
limita las peticiones simultáneas a `CONCURRENCIA`. En Compose, el nombre
de servicio resuelve las réplicas del trabajador. En GKE, el Service
`ClusterIP` distribuye las conexiones entre los Pods disponibles.

| Variable del despachador | Valor por defecto | Uso |
|---|---|---|
| `URL_TRABAJADOR` | `http://trabajador:8000` | Dirección común de las peticiones. |
| `CONCURRENCIA` | `8` | Máximo de tareas simultáneas. |
| `DIRECTORIO_DATOS` | `datos` | Ruta que contiene `entrada/` y `salida/`. |
| `ENTORNO` | `local` | Etiqueta del escenario de medición. |
| `TRABAJADORES` | `1` | Número de réplicas informado para el CSV. El reparto usa la URL común con cualquier valor. |

Al terminar el lote, el despachador agrega una fila a
`mediciones/servicio.csv`, ruta relativa al directorio de ejecución. La
cabecera es `entorno,trabajadores,concurrencia,imagenes,segundos`. El
cronómetro abarca desde el envío de tareas al pool hasta que terminan
todas, incluyendo lectura, red, procesamiento y escritura. La tasa se
imprime como imágenes guardadas por segundo. Si una imagen falla, se
informa su nombre, se completan las demás y el programa termina con
código 1. La fila registra las imágenes que sí se guardaron.

## Verificación local de la Fase 3

El 12 de diciembre de 2026 se ejecutó Flask en el puerto 8000 y se
enviaron peticiones reales a `127.0.0.1`. Se generaron tres PPM de
32 × 24, 33 × 24 y 34 × 24 con `./motor/generar`. Se verificaron las
cabeceras HTTP y se compararon los PGM byte a byte con la salida del
motor invocado directamente.

| Comprobación | Resultado observado |
|---|---|
| Sondas con un motor ejecutable y operativo | `/healthz` y `/readyz` respondieron **200**. |
| Sondas con el motor ausente, sin permiso de ejecución o sin un PGM de salida | `/readyz` respondió **503** en los tres casos. `/healthz` respondió **200** con el motor sin permiso de ejecución. |
| Procesamiento de la cadena del lote y de `caja` sobre PPM | **200** en ambos casos. Los PGM coincidieron byte a byte con `gris,gaussiano,sobel,otsu` y `caja,gris` ejecutados directamente. |
| Filtros inválidos, cuerpo vacío, imagen inválida, cadena incompatible y tipo de medio incorrecto | **400** para las primeras cuatro condiciones y **415** para el tipo de medio incorrecto. |
| Despachador con concurrencia 3 y un trabajador | Dos ejecuciones guardaron los tres PGM esperados. Una tercera con un PPM inválido guardó los otros tres y terminó con código 1. El CSV tuvo una cabecera y tres filas. |

Se detuvo el trabajador y se eliminaron los datos y las mediciones de
prueba al finalizar.
