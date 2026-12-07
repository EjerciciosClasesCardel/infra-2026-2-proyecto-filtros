# Despliegue

## 1. Alcance
 
Este documento describe el despliegue local de la fase 2 del proyecto mediante Docker Compose. El objetivo de esta fase es levantar el servicio completo con una sola orden y medir el throughput del lote con uno y cuatro trabajadores.
 
El despliegue en Google Kubernetes Engine (GKE), los manifiestos de Kubernetes, la automatización con GitHub Actions y el análisis con SonarQube pertenecen a la fase 3 del proyecto. En la versión del repositorio revisada para esta documentación no hay manifiestos de nube, flujo de Actions ni configuración de SonarQube; por tanto, no se reportan como implementados ni se presentan evidencias que no existen.
 
## 2. Componentes Docker
 
### 2.1. Imagen del trabajador
 
El archivo `trabajador/Dockerfile` utiliza una construcción de varias etapas:
 
1. La etapa `compilacion` parte de `ubuntu:24.04`, instala `build-essential` y `make`, copia el directorio `motor/` y compila el ejecutable mediante `make motor`.
2. La etapa final parte de `python:3.12-slim`, instala `libgomp1` para la ejecución de OpenMP, instala Flask desde `trabajador/requirements.txt`, copia `trabajador/app.py` y copia el ejecutable compilado a `/usr/local/bin/motor`.
 
La construcción en dos etapas deja en la imagen final solo el binario y sus bibliotecas de ejecución, sin el compilador. Las instrucciones están ordenadas para aprovechar la caché de capas: primero se copian e instalan las dependencias (`requirements.txt`) y al final el código de la aplicación, que es lo que más cambia.
 
Las dos etapas parten de distribuciones distintas (Ubuntu 24.04 y la que trae `python:3.12-slim`, Debian 13 en el momento de las pruebas), por lo que el binario compilado depende de que la biblioteca C y la de C++ de la imagen final sean al menos tan recientes como las de la etapa de compilación. Se verificó dentro del contenedor con `ldd /usr/local/bin/motor` (sin bibliotecas faltantes) y ejecutando el motor.
 
El contenedor ejecuta `python app.py`. La aplicación Flask escucha en `0.0.0.0:8000` con el servidor de desarrollo de Flask, suficiente para las pruebas de este proyecto. El puerto 8000 se utiliza dentro de la red de Compose; el archivo Compose de esta fase no publica ese puerto en el equipo anfitrión.
 
### 2.2. Imagen del despachador
 
El archivo `despachador/Dockerfile` parte de `python:3.12-slim`, instala las dependencias definidas en `despachador/requirements.txt` y copia `despachador/app.py`. La dependencia HTTP utilizada es `requests`.
 
El contenedor ejecuta `python app.py`. El despachador es un proceso de ejecución por lote: termina cuando procesa todas las imágenes de entrada, con código `0` si todas se procesaron y `1` si alguna falló.
 
## 3. Configuración de Docker Compose
 
El archivo de despliegue es `deploy/local/docker-compose.yml`. Se invoca desde la raíz del repositorio con `-f deploy/local/docker-compose.yml`.
 
La configuración define dos servicios:
 
- `trabajador`: construye la imagen desde `trabajador/Dockerfile`, establece `OMP_NUM_THREADS=2` y tiene un *healthcheck* que consulta `/readyz`.
- `despachador`: construye la imagen desde `despachador/Dockerfile`, se comunica con `http://trabajador:8000`, utiliza concurrencia `8`, registra el entorno como `local` y monta las carpetas de datos y mediciones.
 
El despachador depende de que el trabajador esté saludable (`condition: service_healthy`). De esta manera, Compose espera a que la comprobación de disponibilidad del trabajador sea satisfactoria antes de iniciar el despachador. Con `depends_on` simple solo se esperaría a que el contenedor arranque, no a que Flask esté atendiendo.
 
### 3.1. Compose comentado
 
El siguiente fragmento corresponde a la configuración del repositorio, con comentarios explicativos:
 
```yaml
services:
  trabajador:
    build:
      # El contexto es la raíz porque el Dockerfile necesita copiar motor/
      # y trabajador/.
      context: ../..
      dockerfile: trabajador/Dockerfile
    environment:
      # Cantidad de hilos OpenMP por trabajador.
      OMP_NUM_THREADS: "2"
    healthcheck:
      # La instancia se considera saludable cuando /readyz responde 200
      # (urlopen lanza una excepción con cualquier otro código). Se usa
      # Python porque la imagen slim no incluye curl.
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=3)"]
      interval: 10s
      timeout: 5s
      retries: 3
      start_period: 10s
 
  despachador:
    build:
      context: ../..
      dockerfile: despachador/Dockerfile
    environment:
      # Nombre DNS del servicio trabajador dentro de la red Compose.
      URL_TRABAJADOR: "http://trabajador:8000"
      # Máximo de tareas de imagen ejecutadas concurrentemente.
      CONCURRENCIA: "8"
      ENTORNO: "local"
      # Solo se registra en el CSV; debe coincidir con --scale trabajador=N.
      TRABAJADORES: "${TRABAJADORES:-1}"
      # Archivo CSV persistente en la carpeta mediciones del anfitrión.
      ARCHIVO_CSV: "/mediciones/servicio.csv"
    volumes:
      # Solo el despachador monta el almacenamiento.
      - ../../datos:/datos
      - ../../mediciones:/mediciones
    depends_on:
      trabajador:
        # Espera a que el trabajador responda /readyz, no solo a que arranque.
        condition: service_healthy
```
 
No se declara un montaje de `datos/` ni de `mediciones/` en el trabajador. El almacenamiento queda aislado en el despachador. Se usa un montaje de carpetas del anfitrión (*bind mount*) en lugar de un volumen con nombre para poder inspeccionar las entradas, las salidas y el CSV directamente desde el repositorio.
 
## 4. Ejecución local
 
### 4.1. Requisitos
 
- Docker Desktop instalado y en ejecución.
- Docker Compose disponible desde la terminal.
- El repositorio descargado.
- Las imágenes de entrada ubicadas en `datos/entrada/` (las imágenes no se versionan; el `README.md` de la raíz indica cómo generarlas).
 
Los comandos siguientes se ejecutan en PowerShell desde la carpeta raíz del repositorio. Se define una variable con la ruta del archivo Compose para abreviarlos:
 
```powershell
$c = "deploy/local/docker-compose.yml"
```
 
### 4.2. Levantar el servicio con un trabajador
 
La variable `TRABAJADORES` se usa para registrar la configuración en el CSV. `--scale` establece la cantidad real de contenedores trabajador. Ambos valores deben coincidir.
 
```powershell
$env:TRABAJADORES = "1"
docker compose -f $c up --build --scale trabajador=1
```
 
Compose construye las imágenes si es necesario, inicia el trabajador, espera a que esté saludable y después inicia el despachador. El despachador procesa el lote y termina. El trabajador permanece activo atendiendo el servicio hasta detener el despliegue.
 
### 4.3. Levantar el servicio con cuatro trabajadores
 
Para cambiar la configuración, se detiene primero el despliegue anterior:
 
```powershell
docker compose -f $c down
```
 
Después se establece el valor correspondiente y se levanta el servicio escalado:
 
```powershell
$env:TRABAJADORES = "4"
docker compose -f $c up --build --scale trabajador=4
```
 
Compose crea cuatro instancias del servicio `trabajador`. El despachador sigue utilizando el mismo nombre `http://trabajador:8000`; no necesita conocer las direcciones individuales de las réplicas.
 
### 4.4. Detener el despliegue
 
Para detener y retirar los contenedores y la red creada por Compose:
 
```powershell
docker compose -f $c down
Remove-Item Env:TRABAJADORES
```
 
Las carpetas `datos/` y `mediciones/` son carpetas del repositorio montadas desde el equipo anfitrión, por lo que sus archivos permanecen allí al retirar los contenedores.
 
## 5. Datos de entrada y salida
 
El despachador busca archivos `.ppm`, `.pgm` y `.pnm` en `/datos/entrada`. Para cada imagen procesada escribe un archivo `.pgm` en `/datos/salida`.
 
En el repositorio, las carpetas corresponden a:
 
| Ruta del anfitrión | Ruta dentro del despachador | Uso |
|---|---|---|
| `datos/entrada/` | `/datos/entrada/` | Imágenes de entrada. |
| `datos/salida/` | `/datos/salida/` | Resultados PGM. |
| `mediciones/` | `/mediciones/` | Registro CSV del servicio. |
 
Los trabajadores no tienen montados estos directorios. Reciben la imagen por HTTP y utilizan archivos temporales dentro de su propio contenedor.
 
## 6. Medición del throughput local
 
La medición solicitada para la fase 2 utiliza un lote de 64 imágenes de 1024 × 1024 píxeles. Se compara la ejecución con uno y cuatro trabajadores, manteniendo la concurrencia del despachador en 8 y dos hilos OpenMP por trabajador.
 
El despachador mide el tiempo total del lote y calcula:
 
$$
\text{Throughput} = \frac{\text{imágenes procesadas}}{\text{tiempo total en segundos}}
$$
 
Cada ejecución correcta agrega una fila en `mediciones/servicio.csv`, con las columnas:
 
```text
entorno,trabajadores,concurrencia,imagenes,segundos
```
 
### 6.1. Metodología
 
Se usa la misma que en la medición del motor: cinco repeticiones por configuración, se descarta la primera y se reporta la mediana de las cuatro restantes. El CSV se reinició antes de medir, de modo que solo contiene corridas hechas con la configuración final, y cada configuración se midió con los contenedores ya levantados y saludables.
 
Se usó la siguiente función de PowerShell. El indicador `--no-deps` es imprescindible: sin él, `docker compose run` vuelve a aplicar la escala declarada en el archivo (una réplica) y retira los trabajadores adicionales, de modo que las corridas de «cuatro trabajadores» se ejecutarían con uno solo. La función comprueba además que el número de trabajadores activos no cambie durante la medición:
 
```powershell
function Medir($n) {
    docker compose -f $c down | Out-Null
    $env:TRABAJADORES = "$n"
    docker compose -f $c up -d --build --wait --scale trabajador=$n trabajador
    "Trabajadores activos: " + (docker compose -f $c ps --status running -q trabajador | Measure-Object).Count
    1..5 | ForEach-Object {
        docker compose -f $c run --rm --no-deps despachador | Select-String "Throughput"
        $vivos = (docker compose -f $c ps --status running -q trabajador | Measure-Object).Count
        if ($vivos -ne $n) { "AVISO: hay $vivos trabajadores, se esperaban $n" }
    }
}
 
Medir 1
Medir 4
docker compose -f $c down
```
 
La mediana se calcula a partir del CSV:
 
```powershell
$f = Import-Csv mediciones/servicio.csv
foreach ($n in "1","4") {
    $t = $f | Where-Object { $_.trabajadores -eq $n } | Select-Object -Skip 1 |
         ForEach-Object { [double]$_.segundos } | Sort-Object
    $med = ($t[1] + $t[2]) / 2
    "{0} trabajador(es): mediana {1:N4} s -> {2:N2} imagenes/s" -f $n, $med, (64 / $med)
}
```
 
### 6.2. Máquina de las mediciones
 
| Elemento | Valor |
|---|---|
| Procesador | 13th Gen Intel(R) Core(TM) i5-13420H |
| Núcleos físicos / hilos | 8 / 12 |
| Memoria | 15,6 GB |
| Sistema | Windows con Docker Desktop (version 29.10.1, build c48360f) |
 
Todas las mediciones de esta fase salen de la misma máquina.
 
### 6.3. Resultados
 
Throughput impreso por el despachador en cada una de las cinco corridas (la primera se descarta):
 
| Configuración | Corridas (imágenes/s) |
|---|---|
| 1 trabajador | 43.17 (descartada), 33.15, 34.34, 37.48, 44.47 |
| 4 trabajadores | 46.23 (descartada), 38.13, 41.08, 49.65, 46.96 |
 
Medianas de las cuatro corridas restantes:
 
| Configuración | Tiempo mediano del lote | Throughput |
|---|---:|---:| 
| 1 trabajador | 1.79 s | 35.84 imágenes/s |
| 4 trabajadores | 1.46 s | 43.82 imágenes/s |
 
Con cuatro trabajadores el tiempo mediano del lote es un 18 % menor y el throughput es 1.22 veces el de un solo trabajador, muy por debajo del factor 4 que correspondería a un escalado ideal.
 
La variación entre corridas de una misma configuración es grande (de 33 a 44 imágenes/s con un trabajador y de 38 a 50 con cuatro) y los rangos se solapan, por lo que la mejora es real pero modesta y no debe leerse con más precisión de la que permiten cuatro corridas.
 
**Interpretación.** Cada trabajador usa dos hilos OpenMP, de modo que cuatro trabajadores mantienen ocho hilos de cómputo en una máquina con 12 hilos. Multiplicar las instancias no crea capacidad física adicional: una vez que el cómputo ocupa la máquina, las réplicas adicionales compiten por los mismos núcleos y la memoria, y se suman el costo de Docker y el del reparto de peticiones. Con un solo trabajador de dos hilos el equipo todavía tiene recursos libres, lo que explica que haya alguna mejora.
 
**Reparto entre réplicas.** Para comprobar que el nombre de servicio reparte las peticiones, se contaron las líneas `POST /procesar` de los registros de cada trabajador tras las cinco corridas con cuatro réplicas (320 peticiones en total):
 
| Réplica | Peticiones | Proporción |
|---|---:|---:|
| `trabajador-1` | 91 | 28 % |
| `trabajador-2` | 84 | 26 % |
| `trabajador-3` | 72 | 23 % |
| `trabajador-4` | 73 | 23 % |
 
Las cuatro réplicas atendieron peticiones, de modo que el reparto lo hace la resolución de nombres de Compose sin que el despachador cambie, aunque no lo hace de forma exactamente uniforme.
 
### 6.4. Alcance de las cifras
 
Los resultados anteriores corresponden al despliegue local de la fase 2. No se presentan cifras de una ni tres réplicas en GKE porque esa medición corresponde a la fase 3 y no hay evidencia de una ejecución en nube en el repositorio revisado.
 
## 7. Evidencia de funcionamiento
 
Las sondas del trabajador se comprobaron con el servicio levantado:
 
```powershell
docker compose -f $c ps
docker compose -f $c exec trabajador python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/healthz').read()); print(u.urlopen('http://127.0.0.1:8000/readyz').read())"
```
 
```text
NAME                 IMAGE              COMMAND           SERVICE      CREATED          STATUS                    PORTS
local-trabajador-1   local-trabajador   "python app.py"   trabajador   12 seconds ago   Up 11 seconds (healthy)   8000/tcp

b'{"estado":"activo"}\n'
b'{"estado":"listo"}\n'
```

El trabajador figura como `(healthy)`, de modo que el *healthcheck* sobre `/readyz` se cumple, y las dos sondas responden: `/healthz` con `activo` y `/readyz` con `listo`.
 
La respuesta ante una cadena que no se puede aplicar se comprobó con un trabajador de prueba con el puerto publicado:
 
```powershell
docker compose -f $c run -d --build --name w-prueba -p 8001:8000 trabajador
curl.exe -s -w "`nHTTP %{http_code}`n" -X POST -H "Content-Type: application/octet-stream" --data-binary "@datos/referencia/prueba.ppm" "http://localhost:8001/procesar?filtros=sobel"
docker rm -f w-prueba
```
 
Resultado: `HTTP 400` con el cuerpo `{"error":"motor: sobel necesita una imagen de un canal"}`, y en los registros del trabajador la línea `motor falló (código 1): ...`.
 
El manejo de fallos del despachador se comprobó añadiendo una imagen dañada (`mala.ppm`) a `datos/entrada/`: las 64 imágenes válidas se procesaron, se informó `FALLO: mala.ppm: 400 Client Error`, el despachador terminó con código `1` y no se agregó ninguna fila al CSV.
 
## 8. Archivos principales de esta fase
 
| Archivo o carpeta | Propósito |
|---|---|
| `trabajador/Dockerfile` | Construcción de la imagen del trabajador y compilación del motor C++. |
| `trabajador/app.py` | API HTTP del trabajador. |
| `despachador/Dockerfile` | Construcción de la imagen del despachador. |
| `despachador/app.py` | Lectura del lote, envío concurrente, guardado y medición. |
| `deploy/local/docker-compose.yml` | Orquestación del servicio local. |
| `datos/entrada/` | Imágenes que se procesan (no versionadas). |
| `datos/salida/` | Imágenes resultantes (no versionadas). |
| `mediciones/servicio.csv` | Tiempos y cantidades procesadas por ejecución. |
 
## 9. Componentes de fases posteriores
 
Según la división de entregas del proyecto, los siguientes elementos corresponden a la fase 3 y no forman parte del despliegue local descrito aquí:
 
- Deployment del trabajador con tres réplicas y sondas de liveness y readiness.
- Service de Kubernetes de tipo `ClusterIP`.
- ConfigMap con variables de configuración.
- Requests y limits de CPU y memoria.
- Job del despachador y PersistentVolumeClaim.
- Publicación de imágenes con etiquetas inmutables en Artifact Registry.
- Flujo de GitHub Actions para construir, publicar y desplegar.
- Integración de SonarQube y registro de hallazgos corregidos.
- Medición en GKE con una y tres réplicas, gasto del crédito y evidencia de eliminación del clúster.
 
Estos puntos deben documentarse con sus manifiestos y evidencias reales cuando se trabaje la fase 3. No se consideran completados por el hecho de tener el despliegue local funcionando.
 