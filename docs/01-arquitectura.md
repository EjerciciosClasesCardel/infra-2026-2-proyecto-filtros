# Arquitectura del servicio

## 1. Objetivo y alcance
 
El servicio procesa un lote de imágenes PPM y produce una imagen PGM por cada entrada. La cadena aplicada a cada imagen, en el orden definido para el proyecto, es:
 
```text
gris -> gaussiano -> sobel -> otsu
```
 
La arquitectura se divide en tres componentes independientes: **trabajador**, **despachador** y **almacenamiento**. Cada componente se ejecuta en su propio contenedor. El trabajador es el componente que se replica para atender varias imágenes simultáneamente.
 
Este documento describe la implementación local de la fase 2 con Docker Compose. El despliegue en Kubernetes corresponde a la fase 3.
 
## 2. Componentes y responsabilidades
 
### 2.1. Trabajador
 
El trabajador se encuentra en `trabajador/` y reúne dos partes dentro del mismo contenedor:
 
- **Motor en C++:** ejecuta los filtros de procesamiento de imágenes. Se compila durante la construcción de la imagen Docker a partir del código de `motor/`.
- **Capa HTTP en Python:** implementada con Flask en `trabajador/app.py`. Recibe las peticiones, valida el tipo de contenido y la cadena de filtros, guarda temporalmente la imagen recibida, ejecuta el binario C++ y devuelve el archivo resultante.
 
El cálculo de los filtros se realiza en C++; Python se limita a exponer el motor por HTTP y gestionar la entrada y salida de archivos. El binario se encuentra en `/usr/local/bin/motor` dentro del contenedor.
 
El trabajador escucha en el puerto `8000` dentro de la red de contenedores. No necesita acceder al almacenamiento compartido: utiliza un directorio temporal propio para cada petición. Por esta razón se pueden ejecutar varias réplicas sin que compartan archivos temporales.
 
La cantidad de hilos de OpenMP se configura con la variable `OMP_NUM_THREADS`. En la configuración local utilizada para las mediciones su valor es `2`.
 
Cuando el motor termina con error, el trabajador registra en su salida estándar el código de salida y el mensaje del motor (`docker compose logs trabajador`) y devuelve ese mensaje al cliente en el cuerpo de la respuesta. El motor distingue dos casos mediante su código de salida: `1` cuando la imagen o la cadena de filtros no se pueden procesar (error del cliente) y cualquier otro valor cuando falla de forma inesperada (error interno).
 
### 2.2. Despachador
 
El despachador se encuentra en `despachador/` y está implementado en Python. Es el componente que coordina el procesamiento del lote:
 
1. Lee los archivos de imagen ubicados en `/datos/entrada`.
2. Envía cada imagen al trabajador mediante una petición HTTP `POST`.
3. Mantiene varias peticiones en vuelo usando `ThreadPoolExecutor`.
4. Recoge las respuestas a medida que terminan.
5. Escribe cada resultado en `/datos/salida`, con extensión `.pgm`.
6. Calcula el tiempo total del lote y el throughput en imágenes por segundo.
7. Agrega una fila a `mediciones/servicio.csv`.
 
El despachador no contiene una lista fija de direcciones IP ni necesita conocer la ubicación individual de cada trabajador. Utiliza la dirección configurada en `URL_TRABAJADOR`, que en Compose es `http://trabajador:8000`. La resolución del nombre del servicio permite comunicarse con las instancias del trabajador.
 
La concurrencia máxima se configura mediante `CONCURRENCIA`. En las pruebas locales se utilizó el valor `8`. El número de trabajadores se registra mediante `TRABAJADORES`, que debe coincidir con la cantidad de instancias solicitada a Docker Compose.
 
**Manejo de fallos.** Si el procesamiento de una imagen falla, el despachador no interrumpe el lote: informa la imagen con error (`FALLO: <nombre>: <motivo>`), continúa con las demás y, al terminar, imprime la lista de imágenes fallidas y finaliza con código de salida `1`. Una corrida con fallos no se registra en `mediciones/servicio.csv`, porque su tiempo no corresponde al procesamiento completo del lote y contaminaría las mediciones.
 
### 2.3. Almacenamiento
 
El almacenamiento está compuesto por las carpetas del proyecto:
 
- `datos/entrada/`: contiene las imágenes PPM que debe procesar el lote.
- `datos/salida/`: recibe las imágenes PGM procesadas.
- `mediciones/`: contiene el archivo `servicio.csv` con los resultados de las ejecuciones.
 
En el despliegue local estas carpetas del equipo anfitrión se montan dentro del contenedor del despachador. **El trabajador no monta `datos/` ni `mediciones/`**. Solo el despachador lee las entradas, escribe las salidas y registra las mediciones.
 
Las imágenes de `datos/` no se versionan (están en `.gitignore`); el `README.md` de la raíz indica cómo generarlas.
 
## 3. Diagrama de arquitectura
 
```mermaid
flowchart LR
    subgraph HOST["Equipo anfitrión"]
        IN["datos/entrada/*.ppm"]
        OUT["datos/salida/*.pgm"]
        CSV["mediciones/servicio.csv"]
    end
 
    subgraph COMPOSE["Red de Docker Compose"]
        D["Despachador<br/>Python"]
        S["Nombre de servicio<br/>trabajador:8000"]
        W1["Trabajador 1<br/>Flask + motor C++"]
        W2["Trabajador 2<br/>Flask + motor C++"]
        WN["Trabajador N<br/>Flask + motor C++"]
 
        D -->|"POST /procesar<br/>imagen binaria"| S
        S --> W1
        S --> W2
        S --> WN
        W1 -->|"PGM binario"| D
        W2 -->|"PGM binario"| D
        WN -->|"PGM binario"| D
    end
 
    IN -->|"montaje /datos"| D
    D -->|"montaje /datos"| OUT
    D -->|"montaje /mediciones"| CSV
```
 
El diagrama representa la posibilidad de ejecutar varias instancias del trabajador. En la prueba local se compararon configuraciones de uno y cuatro trabajadores.
 
## 4. Contrato HTTP del trabajador
 
El trabajador expone tres rutas.
 
### 4.1. `GET /healthz`
 
Comprueba que el proceso HTTP está vivo.
 
- **Método:** `GET`.
- **Respuesta correcta:** HTTP `200`.
- **Cuerpo:** JSON con el estado `activo`.
 
Esta ruta funciona como sonda de *liveness*: indica que el proceso responde, pero no comprueba por sí sola que el motor esté listo.
 
### 4.2. `GET /readyz`
 
Comprueba que el trabajador puede procesar peticiones. Verifica que el ejecutable `/usr/local/bin/motor` exista, tenga permiso de ejecución y pueda iniciarse: lo ejecuta sin argumentos y exige que termine con código `2` e imprima su mensaje de uso, que es el comportamiento esperado del motor cuando no recibe parámetros.
 
- **Método:** `GET`.
- **Respuesta:** HTTP `200` con el estado `listo` si el motor está disponible.
- **Respuesta:** HTTP `503` si el binario no existe, no es ejecutable, no responde como se espera o se produce un error durante la comprobación.
 
Esta ruta funciona como sonda de *readiness*. En Docker Compose la usa el `healthcheck` del servicio `trabajador`, y el despachador no arranca hasta que el trabajador está saludable.
 
### 4.3. `POST /procesar`
 
Recibe una imagen en el cuerpo de la petición y la cadena de filtros en el parámetro de consulta `filtros`.
 
Ejemplo de petición:
 
```http
POST /procesar?filtros=gris,gaussiano,sobel,otsu
Content-Type: application/octet-stream
 
<bytes del archivo PPM>
```
 
Respuesta correcta:
 
```http
HTTP/1.1 200 OK
Content-Type: application/octet-stream
X-Tiempo-Ms: <tiempo medido por el trabajador>
X-Hilos: 2
 
<bytes del archivo PGM>
```
 
La aplicación devuelve el resultado como bytes, no como JSON. Además de la imagen, incorpora las cabeceras `X-Tiempo-Ms`, con el tiempo en milisegundos que tardó la ejecución del motor, y `X-Hilos`, con el número de hilos OpenMP configurado.
 
Los estados que puede devolver esta ruta son:
 
| Código | Significado |
|---|---|
| `200` | La imagen se procesó correctamente. |
| `400` | Petición no procesable por un problema del cliente: faltan filtros, la imagen está vacía, hay filtros desconocidos, o la cadena no se puede aplicar a la imagen (por ejemplo, `sobel` sobre una imagen de color) o la imagen no es válida. El cuerpo es un JSON con el campo `error` que explica el motivo. |
| `415` | El tipo de contenido no es `application/octet-stream`. |
| `500` | Fallo interno inesperado del motor (código de salida distinto de `1`). |
| `504` | Se agotó el tiempo límite de ejecución del motor. |
 
Una cadena con un filtro desconocido se rechaza con HTTP `400` antes de ejecutar el motor. Una cadena válida en cuanto a nombres pero inaplicable a la imagen recibida también produce `400`: el motor la rechaza antes de aplicar ningún filtro y el trabajador traslada su mensaje en el campo `error`.
 
## 5. Intercambio de imágenes en formato binario
 
Las imágenes se envían directamente en el cuerpo de la petición HTTP con el tipo `application/octet-stream`. No se codifican en Base64 ni se incluyen como cadenas dentro de un objeto JSON.
 
Esta decisión es adecuada para archivos binarios de varios megabytes: la codificación Base64 aumenta el tamaño de la transferencia en un tercio y exige una conversión por petición, y ambos costos se evitan enviando los bytes en crudo. El trabajador recibe los bytes, los escribe en un archivo temporal, ejecuta el motor C++ y lee los bytes de la salida para responder.
 
## 6. Reparto del lote
 
El despachador crea un conjunto de tareas, una por cada imagen de entrada, usando `ThreadPoolExecutor(max_workers=CONCURRENCIA)`. Cada tarea envía una petición independiente al nombre de servicio `http://trabajador:8000`. Los hilos son adecuados aquí porque cada tarea pasa la mayor parte del tiempo esperando la respuesta de la red, y durante esa espera Python libera el GIL.
 
La función `as_completed` permite recoger las tareas a medida que terminan, sin esperar a que finalicen en el mismo orden en que fueron enviadas. Cuando una respuesta es correcta, el despachador guarda el resultado con el mismo nombre base de la imagen y extensión `.pgm`.
 
El reparto entre trabajadores lo hace la resolución de nombres de Docker Compose: cada petición nueva vuelve a resolver el nombre `trabajador` y puede caer en una réplica distinta. En la medición con cuatro trabajadores se contaron las peticiones que recibió cada réplica (véase `03-despliegue.md`, sección 6.3) y las cuatro atendieron entre el 22 % y el 28 % de ellas, de modo que el reparto es efectivo pero no exactamente uniforme.
 
El despachador no se modifica al cambiar de uno a cuatro trabajadores: solo cambia la cantidad de instancias del servicio en Docker Compose. La configuración de la fase 2 utiliza `CONCURRENCIA=8`.
 
## 7. Aislamiento del almacenamiento
 
El volumen de datos se monta únicamente en el despachador porque es el único componente que necesita conocer el lote completo y conservar los resultados. Los trabajadores reciben los bytes de una imagen por HTTP y devuelven los bytes procesados por la misma vía.
 
Este aislamiento evita que los trabajadores dependan de rutas compartidas o de archivos comunes. Cada trabajador procesa la petición usando archivos temporales locales al contenedor, por lo que las réplicas pueden operar independientemente y sin coordinación.