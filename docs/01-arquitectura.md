# 01. Arquitectura del servicio

El sistema procesa un lote de imágenes con la cadena `gris,gaussiano,sobel,otsu`.
Tiene tres piezas, cada una en su carpeta y con su propia imagen de contenedor:

| Componente | Carpeta | Lenguaje | Qué hace |
|---|---|---|---|
| Motor | `motor/` | C++17 con OpenMP | Aplica los filtros a una imagen. Es el único lugar donde se tocan píxeles. |
| Trabajador | `trabajador/` | Python 3.12, solo biblioteca estándar | Expone el motor por HTTP. Recibe una imagen, corre el motor y devuelve el resultado. |
| Despachador | `despachador/` | Python 3.12, solo biblioteca estándar | Lee el lote, lo reparte entre los trabajadores con una concurrencia fija y mide el throughput. |

El motor no se publica como servicio aparte: se compila dentro de la imagen del
trabajador (`trabajador/Dockerfile`, etapa `compilacion`) y el trabajador lo
llama como un proceso hijo por cada petición.

## Diagrama

```mermaid
flowchart LR
    subgraph lote["Volumen del lote"]
        E[("entrada/<br/>img_000.ppm ...")]
        S[("salida/<br/>img_000.pgm ...")]
    end

    G["generador<br/>(generar_lote.sh)"] -->|escribe| E

    E -->|lee| D["despachador<br/>CONCURRENCIA peticiones en vuelo"]
    D -->|escribe| S

    D -->|"POST /procesar?filtros=...<br/>cuerpo: PPM en crudo"| N{{"trabajador:8080<br/>Service ClusterIP / DNS de Compose"}}
    N --> T1["trabajador 1"]
    N --> T2["trabajador 2"]
    N --> T3["trabajador N"]

    subgraph T1i["dentro de cada trabajador"]
        H["app.py<br/>http.server"] -->|"subprocess<br/>OMP_NUM_THREADS=HILOS"| M["motor (C++/OpenMP)"]
    end
    T1 -.-> H
```

Recorrido de una imagen:

1. El generador escribe el lote en `entrada/` (con el `generar` del motor) y termina.
2. El despachador espera a que todos los trabajadores respondan 200 en `/readyz`.
3. Por cada archivo abre una petición `POST /procesar` con la imagen en el cuerpo.
   Mantiene hasta `CONCURRENCIA` peticiones en vuelo con un `ThreadPoolExecutor`.
4. El trabajador guarda el cuerpo en un archivo temporal, corre
   `motor gris,gaussiano,sobel,otsu entrada salida` con `OMP_NUM_THREADS=HILOS`,
   cronometra el proceso y responde con el PGM resultante.
5. El despachador escribe la respuesta en `salida/` y, al terminar el lote,
   imprime una línea `RESULTADO` con el número de imágenes, los segundos de pared
   y el throughput.

## Contrato HTTP del trabajador

| Método y ruta | Cuerpo | Respuesta |
|---|---|---|
| `POST /procesar?filtros=gris,gaussiano,sobel,otsu` | La imagen en crudo, PPM `P6` o PGM `P5` binario | `200` con la imagen resultante (`P5` o `P6`) |
| `GET /healthz` | — | `200 vivo` mientras el proceso responda |
| `GET /readyz` | — | `200 listo` cuando el motor pasó la prueba de arranque; `503 no listo` antes |

Cabeceras de una respuesta `200` de `/procesar`:

| Cabecera | Valor |
|---|---|
| `Content-Type` | `image/x-portable-graymap` (P5) o `image/x-portable-pixmap` (P6) |
| `X-Tiempo-Ms` | Milisegundos de pared del proceso del motor (lectura, filtros y escritura del archivo temporal) |
| `X-Hilos` | Hilos de OpenMP con que corrió el motor |

Códigos de estado:

| Código | Cuándo | Ejemplo de cuerpo |
|---|---|---|
| `200` | La cadena se aplicó | la imagen |
| `400` | Falta `filtros` | `falta el parámetro filtros` |
| `400` | Un filtro no existe (se revisa antes de correr el motor) | `filtro desconocido: blur` |
| `400` | La cadena no se puede aplicar a esa imagen (el motor sale con 1) | `motor: sobel necesita una imagen de un canal` |
| `400` | Cuerpo vacío o que no es PPM/PGM (el motor sale con 1) | `motor: la imagen: no es P5 ni P6` |
| `404` | Ruta desconocida | `ruta desconocida` |
| `413` | El cuerpo pasa de `MAX_BYTES` (256 MiB por defecto) | `la imagen pasa de ... bytes` |
| `500` | El motor terminó con otro código, no se pudo lanzar o pasó el tiempo límite | `el motor terminó con código ...` |

La separación entre 400 y 500 sigue al motor: cuando rechaza la cadena o no puede
leer la imagen sale con 1, y eso es un error de quien pide. El despachador no
reintenta un 4xx (repetir no lo arregla) y sí reintenta un 5xx o un error de red,
hasta `REINTENTOS` veces, en otro trabajador.

Prueba manual con un trabajador publicado en el puerto 8080:

```console
$ docker compose -f deploy/local/docker-compose.yml --profile manual up -d trabajador-manual
$ curl -s -D - -o salida.pgm --data-binary @entrada.ppm \
    "localhost:8080/procesar?filtros=gris,gaussiano,sobel,otsu"
HTTP/1.1 200 OK
Content-Type: image/x-portable-graymap
X-Tiempo-Ms: 7.960
X-Hilos: 2
$ curl -s -w ' %{http_code}\n' --data-binary @entrada.ppm "localhost:8080/procesar?filtros=gris,blur"
filtro desconocido: blur
 400
```

## Por qué las imágenes viajan en crudo

La imagen va como bytes en el cuerpo de la petición, sin base64, sin JSON y sin
comprimir, y el trabajador no comparte disco con el despachador.

- **Sin base64 ni JSON.** Base64 agrega un 33 % de bytes y obliga a codificar y
  decodificar en Python, que es justo la parte lenta del sistema. El formato
  PPM/PGM ya es el que el motor lee y escribe, así que el trabajador lo pasa tal
  cual a un archivo y lo devuelve tal cual. Los metadatos (la cadena de filtros)
  van en la URL y los resultados de la medición en cabeceras, así que el cuerpo
  no necesita sobre.
- **Sin comprimir.** Comprimir una imagen de 12 MiB cuesta tiempo de CPU en los
  dos extremos, del mismo orden que el que tarda el motor, y dentro del clúster o
  de la red de Compose el ancho de banda no es el cuello de botella: la imagen
  viaja entre máquinas del mismo centro de datos o dentro de la misma máquina.
- **Sin disco compartido.** Si el trabajador leyera de un volumen común, todos los
  trabajadores tendrían que montar el mismo disco. En AWS eso exige un volumen
  `ReadWriteMany` (EFS), que es más caro y ata los pods a ese disco. Con la
  imagen en el cuerpo, los trabajadores no tienen estado: se pueden escalar,
  reiniciar o mover de nodo sin coordinar nada, y solo el Job del despachador
  monta el PVC, que entonces puede ser `ReadWriteOnce`.

El costo es que la imagen se copia dos veces (al archivo temporal de entrada y del
de salida a la respuesta). Para 12 MiB esa copia en memoria es de pocos
milisegundos; el motor tarda bastante más.

## Decisiones de diseño

**El trabajador corre una imagen a la vez.** `MAX_CONCURRENTES=1` por defecto: el
motor ya usa todos los núcleos del contenedor con OpenMP, y dos motores de N hilos
sobre N núcleos solo se quitan tiempo entre ellos y ensucian la caché del otro.
Las peticiones que llegan mientras tanto esperan en un semáforo; el servidor sigue
atendiendo `/healthz` y `/readyz` en otros hilos, así que las sondas no fallan
cuando el trabajador está ocupado.

**El paralelismo tiene dos niveles.** Dentro de una imagen, OpenMP reparte filas
entre hilos (ver [02-motor.md](./02-motor.md)). Entre imágenes, el despachador
reparte el lote entre trabajadores. El primero mejora la latencia de una imagen;
el segundo, el throughput del lote.

**Prueba de arranque.** Al iniciar, el trabajador corre la cadena completa sobre
una imagen de 64x64. Hasta que sale bien, `/readyz` responde 503. Si el binario
falta o no enlaza con `libgomp`, el contenedor sigue vivo pero ni Compose ni
Kubernetes le mandan tráfico, y el problema se ve en el log en vez de como 500 en
el lote.

**Reparto.** En Compose, el nombre `trabajador` resuelve a una dirección por
réplica, y el despachador reparte por turno entre ellas (`RESOLVER_IPS=1`). En
Kubernetes el Service tiene una sola dirección virtual y kube-proxy elige un pod
por cada conexión nueva (`RESOLVER_IPS=0`). Ese reparto es aleatorio, no por turno,
así que en la nube la concurrencia del despachador es el doble de las réplicas:
con eso es poco probable que un trabajador se quede sin trabajo mientras otro
tiene cola.

**Solo biblioteca estándar en Python.** `http.server` y `urllib` alcanzan para un
servicio que solo mueve bytes y lanza un proceso, y la imagen no depende de
paquetes de terceros. Ningún filtro está en Python ni usa bibliotecas de imágenes.

## Configuración

Todo se configura con variables de entorno. En Compose están en
`deploy/local/docker-compose.yml`; en Kubernetes, en `deploy/nube/configmap.yaml`.

| Variable | Componente | Por defecto | Significado |
|---|---|---|---|
| `PUERTO` | trabajador | `8080` | Puerto HTTP |
| `HILOS` | trabajador | núcleos visibles | `OMP_NUM_THREADS` del motor. En Kubernetes se fija a 2, el límite de CPU del pod. |
| `MAX_CONCURRENTES` | trabajador | `1` | Motores corriendo a la vez en un trabajador |
| `MAX_BYTES` | trabajador | 256 MiB | Tamaño máximo del cuerpo |
| `TRABAJADORES` | despachador | `http://trabajador:8080` | URL de los trabajadores, separadas por comas |
| `CONCURRENCIA` | despachador | `4` | Peticiones en vuelo |
| `FILTROS` | despachador | `gris,gaussiano,sobel,otsu` | Cadena que se pide |
| `RESOLVER_IPS` | despachador | `1` | Repartir entre las direcciones del nombre |
| `REINTENTOS` | despachador | `2` | Reintentos ante 5xx o error de red |
| `ENTORNO`, `NUM_TRABAJADORES`, `MEDICIONES` | despachador | | Etiquetas y ruta de la fila de `mediciones/servicio.csv` |
| `LOTE_N`, `LOTE_ANCHO`, `LOTE_ALTO` | generador | `16`, `2048`, `2048` | Tamaño del lote |

## Estructura del repositorio

```
motor/                     motor en C++ (ver 02-motor.md)
trabajador/
  app.py                   servidor HTTP sobre el motor
  generar_lote.sh          escribe el lote con el generador del motor
  Dockerfile               compila el motor y arma la imagen del trabajador
despachador/
  despachador.py           reparto del lote y medición del throughput
  Dockerfile
deploy/local/
  docker-compose.yml       generador, N trabajadores y despachador
  medir.sh                 mide con 1 y 4 trabajadores y escribe servicio.csv
deploy/nube/               clúster de eksctl y manifiestos de Kubernetes (ver 03-despliegue.md)
.github/workflows/
  ci.yml                   compilación, pruebas y SonarQube
  deploy.yml               publicación de imágenes en ECR y despliegue en EKS
  cluster.yml              creación y eliminación del clúster
mediciones/
  motor.csv                tiempos del motor por filtro e hilos
  servicio.csv             throughput del servicio, local y en la nube
```
