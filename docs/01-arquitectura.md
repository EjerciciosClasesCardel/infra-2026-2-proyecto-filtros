# 01 · Arquitectura del servicio

## 1. Visión general

El servicio procesa por lotes imágenes sin compresión: **PPM `P6`** (3 canales) y
**PGM `P5`** (1 canal). La arquitectura separa en tres componentes la
**computación** (replicable) del **almacenamiento** (único), de modo que escalar el
cálculo no obligue a coordinar el acceso a disco.

## 2. Componentes

| Componente | Contenido | Responsabilidad | Estado | ¿Monta almacenamiento? |
|---|---|---|---|---|
| **Trabajador** | Motor C++17 + OpenMP (`motor/`) y una capa HTTP delgada en Python (`trabajador/`) | Recibe una imagen y una cadena de filtros, ejecuta el motor y devuelve el resultado | Sin estado | **No** |
| **Despachador** | Programa en Python (`despachador/`) | Lee el lote, reparte imágenes con concurrencia configurable, recoge las salidas y reporta el throughput | Mantiene el progreso del lote | **Sí** (único) |
| **Almacenamiento** | Volumen con `entrada/` y `salida/` | Conserva el lote de entrada y los resultados | Persistente | Solo el despachador lo monta |

### 2.1 Trabajador

- El procesamiento de imagen ocurre **únicamente en el binario C++** (`motor`). Python no
  procesa píxeles ni usa librerías externas de imagen.
- La capa Python lanza `motor <filtros> - -`: la imagen entra por `stdin` y el
  resultado sale por `stdout` (`leer_flujo` / `escribir_flujo`), **sin archivos temporales**.
- Ante una cadena de filtros inválida o desconocida el motor escribe `motor: <motivo>`
  en `stderr` y sale con código distinto de `0`; la capa Python lo traduce en un error de la petición.
- `motor --salud` imprime `motor ok hilos=<N>` y sale con código `0`; se usa como comprobación de vida.
- No guarda estado entre peticiones ni declara volúmenes. Cualquier réplica puede atender cualquier imagen.
- Este commit fija la estructura (`motor_cli.py`, `servidor.py`) y la ruta `GET /salud`; el contrato de
  `POST /procesar` se define en el punto 5.2.

### 2.2 Despachador

Es el único que conoce el lote. Su lógica (concurrencia configurable, recogida de
salidas y reporte de throughput) se implementa en el punto 5.3; aquí solo se fija su rol.

### 2.3 Almacenamiento

Volumen con dos carpetas: `entrada/` (lote de imágenes) y `salida/` (resultados). Se monta **solo** en el despachador.

## 3. Interacción

```mermaid
flowchart LR
    subgraph ALM["Almacenamiento (volumen)"]
        E[("entrada/")]
        S[("salida/")]
    end
    D["Despachador<br/>(Python)"]
    subgraph TR["Trabajadores replicables (sin estado)"]
        T1["Trabajador 1<br/>HTTP + motor C++"]
        T2["Trabajador 2<br/>HTTP + motor C++"]
        TN["Trabajador N<br/>HTTP + motor C++"]
    end
    E -->|"lee el lote"| D
    D -->|"escribe resultados"| S
    D -->|"imagen + filtros"| T1
    D -->|"imagen + filtros"| T2
    D -->|"imagen + filtros"| TN
    T1 -->|"imagen procesada"| D
    T2 -->|"imagen procesada"| D
    TN -->|"imagen procesada"| D
```

```mermaid
sequenceDiagram
    participant A as Almacenamiento
    participant D as Despachador
    participant T as Trabajador
    participant M as motor (C++)
    D->>A: leer entrada/img_k
    D->>T: petición HTTP (imagen, filtros)
    T->>M: stdin = imagen, args = filtros
    M-->>T: stdout = imagen procesada
    T-->>D: respuesta HTTP (imagen procesada)
    D->>A: escribir salida/img_k
```

Cada petición es independiente: el trabajador no necesita saber a qué lote pertenece la imagen ni qué se procesó antes.

## 4. Por qué solo el despachador monta el almacenamiento

1. **Réplicas sin coordinación.** Un trabajador no comparte estado ni archivos con otro, así que se puede añadir o quitar
   réplicas sin protocolos de bloqueo ni nombres de archivo únicos.
2. **Sin contención de disco.** Un solo proceso accede al volumen; los trabajadores solo reciben y devuelven bytes por red.
3. **Fallos y reintentos simples.** Como el trabajador es una función pura de (imagen, filtros), si una petición falla el
   despachador la reenvía a cualquier otra réplica.
4. **Menor superficie.** Los trabajadores no ven el lote completo ni pueden modificar salidas ajenas.

## 5. Modelo de cotas (referencia para las mediciones)

Una imagen sin compresión ocupa $S_{P6} = 3WH + \varepsilon$ bytes (color) o $S_{P5} = WH + \varepsilon$ (grises), con
$\varepsilon$ el tamaño de la cabecera. Sea $c$ la concurrencia del despachador, $R$ el número de réplicas, $m$ las
peticiones simultáneas que atiende cada réplica y $\bar t$ el tiempo medio de servicio de una imagen. El throughput
máximo está acotado por

$$X \le \frac{\min(c,\; R\,m)}{\bar t}$$

Como el motor ya paraleliza con OpenMP, con $h$ hilos por réplica y $P$ núcleos disponibles conviene mantener $R \cdot h \le P$
para no sobresuscribir la CPU. Estas cotas se contrastarán con las mediciones en `mediciones/`.

## 6. Contrato HTTP del trabajador

Cada trabajador escucha en el puerto `PUERTO` (por defecto `8000`) y expone tres rutas. Las imágenes viajan en crudo y
los mensajes de error son texto plano UTF-8.

| Método y ruta | Función | Respuesta correcta |
|---|---|---|
| `POST /procesar?filtros=<f1,f2,...>` | Aplica la cadena de filtros a la imagen del cuerpo | `200`, `application/octet-stream`, imagen resultante en crudo |
| `GET /healthz` | *Liveness*: el proceso está vivo (no consulta el motor) | `200` |
| `GET /readyz` | *Readiness*: el binario `motor` existe y `motor --salud` termina con código `0` | `200` si está listo, `503` si no |
| `GET /salud` | Alias **obsoleto** de `/readyz`, conservado por compatibilidad con 5.1 | igual que `/readyz` |

### 6.1 `POST /procesar`

**Petición**

- Parámetro de consulta `filtros` (obligatorio, único, no vacío): nombres separados por comas y sin espacios, por ejemplo
  `?filtros=gris,gaussiano,sobel,otsu`. Un parámetro ausente (incluida la forma errónea `?filtros gris,...`, que no contiene `=`),
  vacío, repetido o con otro nombre se rechaza con `400`.
- `Content-Type: application/octet-stream`.
- `Content-Length` obligatorio. El servidor lee **exactamente** esos bytes y no admite `Transfer-Encoding`.
- Cuerpo: imagen PPM `P6` o PGM `P5` sin compresión.

**Respuesta `200 OK`**

| Cabecera | Significado |
|---|---|
| `Content-Type: application/octet-stream` | El cuerpo es la imagen resultante en crudo |
| `X-Tiempo-Ms` | Tiempo de pared de la ejecución del motor en milisegundos (decimal con tres cifras). Incluye el arranque del proceso y la E/S por pipes, y excluye el tiempo HTTP |
| `X-Hilos` | Hilos OpenMP con los que corre el motor (valor `hilos=<N>` de `motor --salud`, que respeta `OMP_NUM_THREADS`) |

**Códigos de estado**

| Código | Causa |
|---|---|
| `200` | Imagen procesada |
| `400` | `filtros` ausente, vacío, repetido, desconocido o mal formado; filtro desconocido o incompatible con los canales de la imagen (p. ej. `sobel` sobre color); cuerpo vacío o incompleto; imagen que no es `P5`/`P6` o que el motor rechaza |
| `404` / `405` | Ruta inexistente / método no permitido (cabecera `Allow`) |
| `408` | El cliente no envió el cuerpo a tiempo |
| `411` | Falta `Content-Length` o se usó `Transfer-Encoding` |
| `413` | Imagen mayor que `MAX_IMAGEN_BYTES` (por defecto 64 MiB); se decide por la cabecera, sin leer el cuerpo |
| `415` | `Content-Type` distinto de `application/octet-stream` |
| `500` | Fallo interno del motor (señal, código inesperado, sin salida) |
| `503` | Motor ausente o no ejecutable |
| `504` | El motor superó `MOTOR_TIMEOUT_S` (por defecto 60 s) |

El motor señala la entrada inválida con el código de salida `1` y un mensaje en `stderr`; el trabajador lo traduce en `400`
y reenvía el motivo en el cuerpo. La validez de cada filtro y de su orden la decide únicamente el motor.

```mermaid
flowchart TD
    A["POST /procesar"] --> B{"consulta válida:<br/>filtros presente, único y no vacío"}
    B -- "no" --> E400["400"]
    B -- "sí" --> C{"Content-Type<br/>octet-stream"}
    C -- "no" --> E415["415"]
    C -- "sí" --> D{"Content-Length"}
    D -- "ausente" --> E411["411"]
    D -- "0 o mal formado" --> E400b["400"]
    D -- "excede el máximo" --> E413["413"]
    D -- "válido" --> F["leer exactamente N bytes"]
    F --> G{"cuerpo completo<br/>y número mágico P5/P6"}
    G -- "no" --> E400c["400"]
    G -- "sí" --> H["ejecutar motor con la cadena de filtros"]
    H --> I{"resultado"}
    I -- "código 0" --> OK["200 + X-Tiempo-Ms + X-Hilos"]
    I -- "código 1 con motivo" --> E400d["400"]
    I -- "tiempo agotado" --> E504["504"]
    I -- "motor ausente" --> E503["503"]
    I -- "otro fallo" --> E500["500"]
```

### 6.2 Sondas

- **`/healthz`** responde `200` mientras el proceso Python atienda peticiones. No consulta el motor, para que un fallo del
  binario no provoque reinicios innecesarios del proceso.
- **`/readyz`** ejecuta `motor --salud`: responde `200` solo si el binario existe y termina con código `0`; en otro caso `503`.
  El `HEALTHCHECK` de la imagen usa esta ruta.

### 6.3 Por qué la imagen viaja en crudo y no en JSON con base64

Una imagen sin compresión ocupa $S = 3WH + \varepsilon$ bytes (`P6`) o $S = WH + \varepsilon$ (`P5`). Base64 codifica cada
grupo de 3 bytes en 4 caracteres:

$$S_{b64} = 4\left\lceil \frac{S}{3} \right\rceil \approx \frac{4}{3}\,S$$

es decir, un **33 % más de bytes**. Para una imagen `P6` de $4000 \times 3000$ píxeles, $S = 36\,000\,000$ B y
$S_{b64} = 48\,000\,000$ B: se transmiten 12 MB adicionales por petición, y otros tantos en la respuesta. Además:

1. **Coste de CPU:** codificar y decodificar es $O(S)$ por petición y por sentido, trabajo que no aporta nada al filtrado.
2. **Memoria:** el *parser* JSON debe materializar la cadena completa y luego decodificarla, con copias extra de decenas de megabytes por petición.
3. **Límites tempranos:** con `Content-Length` el trabajador conoce el tamaño antes de leer y puede responder `413` sin consumir el cuerpo.
4. **Cadena directa:** el cuerpo HTTP se entrega tal cual al `stdin` del motor y la salida de `stdout` vuelve tal cual, sin transformaciones intermedias.
5. **Formato natural:** PPM y PGM ya son flujos binarios autodescritos, y `application/octet-stream` los transporta sin envoltorio.