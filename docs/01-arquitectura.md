# Arquitectura del servicio

## 1. Objetivo y alcance
 
El servicio procesa un lote de imágenes PPM y produce una imagen PGM por cada entrada. La cadena aplicada a cada imagen, en el orden definido para el proyecto, es:
 
```text
gris -> gaussiano -> sobel -> otsu
```
 
La arquitectura se divide en tres componentes independientes: **trabajador**, **despachador** y **almacenamiento**. El trabajador y el despachador se ejecutan en contenedores independientes; el almacenamiento se monta únicamente en el despachador. El trabajador es el componente que se replica para atender varias imágenes simultáneamente.
 
Este documento describe la implementación local de la fase 2 con Docker Compose y su despliegue en Kubernetes en la fase 3. Se conserva el contrato HTTP y la lógica de procesamiento de las imágenes.
 
## 2. Componentes y responsabilidades
 
### 2.1. Trabajador
 
El trabajador se encuentra en `trabajador/` y reúne dos partes dentro del mismo contenedor:
 
- **Motor en C++:** ejecuta los filtros de procesamiento de imágenes. Se compila durante la construcción de la imagen Docker a partir del código de `motor/`.
- **Capa HTTP en Python:** implementada con Flask en `trabajador/app.py`. Recibe las peticiones, valida el tipo de contenido y la cadena de filtros, guarda temporalmente la imagen recibida, ejecuta el binario C++ y devuelve el archivo resultante.
 
El cálculo de los filtros se realiza en C++; Python se limita a exponer el motor por HTTP y gestionar la entrada y salida de archivos. El binario se encuentra en `/usr/local/bin/motor` dentro del contenedor.
 
El trabajador escucha en el puerto `8000` dentro de la red de contenedores. No necesita acceder al almacenamiento compartido: utiliza un directorio temporal propio para cada petición. Por esta razón se pueden ejecutar varias réplicas sin que compartan archivos temporales.
 
La cantidad de hilos de OpenMP se configura con la variable `OMP_NUM_THREADS`. En la configuración local utilizada para las mediciones su valor es `2` por ejecución del motor; en Kubernetes se obtiene del ConfigMap.
 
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
 
Esta ruta funciona como sonda de *liveness*: indica que el proceso responde, pero no comprueba por sí sola que el motor esté listo. Kubernetes la utiliza para reiniciar el contenedor si la comprobación falla repetidamente.
 
### 4.2. `GET /readyz`
 
Comprueba que el trabajador puede procesar peticiones. Verifica que el ejecutable `/usr/local/bin/motor` exista, tenga permiso de ejecución y pueda iniciarse: lo ejecuta sin argumentos y exige que termine con código `2` e imprima su mensaje de uso, que es el comportamiento esperado del motor cuando no recibe parámetros.
 
- **Método:** `GET`.
- **Respuesta:** HTTP `200` con el estado `listo` si el motor está disponible.
- **Respuesta:** HTTP `503` si el binario no existe, no es ejecutable, no responde como se espera o se produce un error durante la comprobación.
 
Esta ruta funciona como sonda de *readiness*. En Docker Compose la usa el `healthcheck` del servicio `trabajador`, y el despachador no arranca hasta que el trabajador está saludable. En Kubernetes la sonda de readiness determina qué Pods están disponibles para recibir tráfico del Service.
 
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
 
En el despliegue local, el reparto entre trabajadores lo hace la resolución de nombres de Docker Compose: cada petición nueva vuelve a resolver el nombre `trabajador` y puede caer en una réplica distinta. En la medición con cuatro trabajadores se contaron las peticiones que recibió cada réplica (véase `03-despliegue.md`, sección 6.3) y las cuatro atendieron entre el 22 % y el 28 % de ellas, de modo que el reparto es efectivo pero no exactamente uniforme.
 
El despachador no se modifica al cambiar de uno a cuatro trabajadores: solo cambia la cantidad de instancias del servicio en Docker Compose. La configuración de la fase 2 utiliza `CONCURRENCIA=8`.
 
## 7. Aislamiento del almacenamiento
 
El volumen de datos se monta únicamente en el despachador porque es el único componente que necesita conocer el lote completo y conservar los resultados. Los trabajadores reciben los bytes de una imagen por HTTP y devuelven los bytes procesados por la misma vía.
 
Este aislamiento evita que los trabajadores dependan de rutas compartidas o de archivos comunes. Cada trabajador procesa la petición usando archivos temporales locales al contenedor, por lo que las réplicas pueden operar independientemente y sin coordinación.

## 8. Arquitectura en Kubernetes

En la fase 3 se mantienen los mismos componentes de la fase 2, pero su ejecución queda administrada por Kubernetes. El trabajador se declara como un `Deployment` de tres réplicas, el despachador como un `Job` y el almacenamiento como un `PersistentVolumeClaim` (PVC). Los recursos se encuentran en el namespace `filtros`.

El Deployment declara el número de réplicas deseado. Kubernetes compara ese estado con el estado real y repone los Pods que falten, siempre que el nodo tenga recursos disponibles. El despachador no requiere un Deployment porque su proceso termina después de completar el lote.

```mermaid
flowchart LR
    subgraph GKE["Clúster Kubernetes - namespace filtros"]
        CM["ConfigMap<br/>configuracion-filtros"]
        subgraph JOB["Job despachador"]
            P["init: preparar-permisos"] --> L["init: preparar-lote"] --> D["Despachador Python"]
        end
        S["Service ClusterIP<br/>trabajador:8000"]
        subgraph DEP["Deployment trabajador - 3 réplicas"]
            W1["Pod 1<br/>Flask + motor C++"]
            W2["Pod 2<br/>Flask + motor C++"]
            W3["Pod 3<br/>Flask + motor C++"]
        end
        V["PVC lote - 1 GiB<br/>entrada, salida y mediciones"]
        P -->|"permisos"| V
        L -->|"genera entradas"| V
        V -->|"PPM"| D
        D -->|"PGM y CSV"| V
        D -->|"POST /procesar"| S
        L -->|"GET /readyz"| S
        S --> W1
        S --> W2
        S --> W3
        W1 -->|"PGM"| D
        W2 -->|"PGM"| D
        W3 -->|"PGM"| D
        CM -.-> L
        CM -.-> D
        CM -.-> W1
        CM -.-> W2
        CM -.-> W3
    end
```

### 8.1. Reparto y disponibilidad

Los Pods no tienen una dirección IP permanente. El Service `trabajador`, de tipo `ClusterIP`, proporciona un nombre estable dentro del clúster y selecciona los Pods con la etiqueta `app: trabajador`. El despachador conserva la dirección `http://trabajador:8000` y no necesita conocer la IP de ninguna réplica. El reparto de las conexiones se realiza mediante el Service, sin añadir un balanceador externo. El reparto no garantiza que todas las réplicas reciban exactamente la misma cantidad de peticiones.

La sonda de liveness consulta `/healthz` y la de readiness consulta `/readyz`. La primera permite detectar un contenedor que deja de responder y la segunda evita enviar tráfico a los Pods que todavía no están preparados para ejecutar el motor. El Deployment espera la disponibilidad de las réplicas antes de iniciar cada experimento.

### 8.2. Preparación del lote y almacenamiento

En Kubernetes no se montan las carpetas del equipo anfitrión. El PVC `lote` solicita 1 GiB y se monta en `/datos` en los tres contenedores del Job. La secuencia es la siguiente:

1. `preparar-permisos` crea las carpetas de entrada, salida y mediciones y ajusta sus propietarios al UID y GID 10001.
2. `preparar-lote` ejecuta el generador C++ para escribir las 64 imágenes de 1024 x 1024 y comprueba `/readyz` antes de terminar. Los archivos se generan con extensión temporal `.tmp` y se renombran al finalizar; se rechazan imágenes adicionales al lote esperado.
3. El contenedor `despachador` procesa las imágenes con concurrencia 8, guarda los PGM y escribe el CSV de la corrida. El Job termina cuando el programa finaliza correctamente.

Los trabajadores siguen sin montar el PVC. La generación de las imágenes y el ajuste de permisos no forman parte del tiempo del lote que mide `despachador/app.py`. La separación entre el procesamiento y el almacenamiento permite utilizar la misma arquitectura tanto en Minikube como en GKE.

### 8.3. Configuración y niveles de paralelismo

El ConfigMap `configuracion-filtros` declara `OMP_NUM_THREADS=2`, `FILTROS=gris,gaussiano,sobel,otsu`, `CONCURRENCIA=8` y `URL_TRABAJADOR=http://trabajador:8000`. El número de réplicas se modifica en el Deployment y se registra en `TRABAJADORES` en el Job de cada experimento.

Se distinguen dos niveles: OpenMP reparte el cálculo de una imagen entre los hilos del motor, mientras que el despachador mantiene varias imágenes en procesamiento simultáneo entre las réplicas. Cada petición puede iniciar su propio proceso C++; por tanto, dos hilos por ejecución no significan un máximo de dos hilos por contenedor. Con ocho peticiones concurrentes pueden solicitarse hasta 16 hilos de OpenMP. La capacidad real está limitada por los recursos del nodo y de cada contenedor, descritos en `03-despliegue.md`.
