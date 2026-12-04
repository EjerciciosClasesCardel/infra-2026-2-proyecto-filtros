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

## 6. Construcción local del trabajador

```bash
docker build -f trabajador/Dockerfile -t ipd-trabajador .
docker run --rm ipd-trabajador motor --salud      # motor ok hilos=N
docker run --rm -p 8000:8000 ipd-trabajador       # GET /salud
```