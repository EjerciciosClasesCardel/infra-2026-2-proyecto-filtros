# Despliegue

## Despliegue local con Docker Compose

### Imágenes de contenedor

El [Dockerfile del trabajador](../trabajador/Dockerfile) tiene dos etapas.
La etapa *builder* instala el compilador mediante el paquete g++ y usa
make motor generar para compilar el motor y el generador con
-std=c++17 -O2 -Wall -Wextra -Werror -fopenmp. La compilación registrada
ejecutó ambos comandos de g++ y finalizó correctamente con las advertencias
tratadas como errores.

La etapa *runtime* parte de python:3.12-slim. Instala libgomp1 para
ejecutar el código OpenMP y libstdc++6 para la biblioteca estándar de
C++. Instala Flask desde trabajador/requirements.txt con --no-cache-dir
y copia el motor compilado a /usr/local/bin/motor, que se indica a la
aplicación mediante RUTA_MOTOR. La imagen final lleva las dependencias
de ejecución, el binario del motor y app.py. El usuario sin privilegios
appuser ejecuta ["python", "app.py"] en formato exec.

El [Dockerfile del despachador](../despachador/Dockerfile) también usa
python:3.12-slim. El script depende de la biblioteca estándar de Python.
Se ejecuta con ["python", "/app/despachar.py"] bajo el usuario appuser
(UID 10001). La ruta absoluta permite que Compose fije /datos como
directorio de trabajo y que el CSV se escriba en ese volumen.

### Orquestación y almacenamiento

El [archivo comentado de Compose](../deploy/local/docker-compose.yml)
declara la red bridge procesamiento. El despachador usa el DNS de esa
red para enviar las solicitudes a http://trabajador:8000. Cada réplica
recibe las PPM en crudo, ejecuta el motor con archivos temporales propios
y devuelve la PGM por HTTP. Por eso las réplicas prescinden del volumen
compartido.

- *Generador.* Reutiliza la etapa builder y monta datos:/datos solo
  para preparar el lote y dar al usuario del despachador permiso de
  escritura en salida/ y mediciones/. Cuando entrada/ está vacía,
  genera 64 PPM de 1024 × 1024 en un directorio temporal y publica el
  directorio completo al terminar. En la segunda corrida conserva el lote.
- *Trabajador.* Compose declara el contenedor saludable cuando pasan
  /healthz y /readyz. La primera ruta comprueba que Flask responde y la
  segunda ejecuta una conversión de prueba con el motor.
- *Despachador.* Espera al trabajador mediante service_healthy y al
  generador mediante service_completed_successfully. Durante el lote,
  solo el despachador usa el volumen. Lee las PPM de /datos/entrada,
  guarda las PGM en /datos/salida y añade una fila al CSV en
  /datos/mediciones/servicio.csv.

### Reproducción de la medición

Desde la raíz del repositorio, se construyen las imágenes una vez y se
ejecuta el mismo lote con una y cuatro réplicas. En cada corrida,
TRABAJADORES coincide con la escala y queda registrado en el CSV.
down conserva el volumen entre corridas. Al final se exporta el CSV
antes de eliminar el volumen.

bash
dc() { docker compose -p filtros-fase4 -f deploy/local/docker-compose.yml "$@"; }

dc config --quiet
dc --progress plain build

TRABAJADORES=1 dc up -d --scale trabajador=1
dc wait despachador
dc ps -a
dc logs --no-color --tail 3 generador despachador
dc down

TRABAJADORES=4 dc up -d --scale trabajador=4
dc wait despachador
dc ps -a
dc logs --no-color --tail 3 generador despachador

mkdir -p mediciones
dc cp despachador:/datos/mediciones/servicio.csv mediciones/servicio.csv
cat mediciones/servicio.csv
dc down -v


### Throughput local

La prueba del 12 de diciembre de 2026 se ejecutó con Docker Compose v5.8.1
y Docker Engine 29.10.1 en un AMD Ryzen 7 7445HS con 6 núcleos físicos y
12 hilos lógicos. Docker informó 12 CPU disponibles y 15 449 792 512 bytes
de memoria. Ambos lotes usaron OMP_NUM_THREADS=2 y CONCURRENCIA=8 para
la cadena gris,gaussiano,sobel,otsu sobre 64 PPM de 1024 × 1024.

El tiempo del [CSV de servicio](../mediciones/servicio.csv) abarca el
procesamiento concurrente del lote, incluidas la lectura de las PPM, la
transferencia HTTP, la ejecución del motor y la escritura de las PGM.
La generación de imágenes, el arranque de los contenedores y el registro
del CSV ocurren fuera de ese intervalo. El throughput se calcula como
$Q = N/T$.

$$
\begin{array}{r|r|r|r|r|r}
\text{Trabajadores} & \text{Hilos OpenMP por petición} &
\text{Concurrencia} & \text{Imágenes} &
\text{Tiempo (s)} & \text{Throughput (imágenes/s)} \\
\hline
1 & 2 & 8 & 64 & 0{,}601886 & 106{,}33 \\
4 & 2 & 8 & 64 & 0{,}582525 & 109{,}87
\end{array}
$$

Las dos corridas terminaron con código 0 y procesaron 64/64 imágenes.
Con una réplica, los 64 POST /procesar con HTTP 200 llegaron al mismo
contenedor. Con cuatro réplicas saludables, el reparto de respuestas
exitosas fue de *12, 12, 17 y 23*, respectivamente. La limpieza final
eliminó los contenedores, la red y el volumen.

La aceleración del servicio fue $T_1/T_4 = 1{,}0332$, equivalente a
*3,32 % más throughput. El lote tardó **19,361 ms menos*, una
reducción de *3,22 %*. Con una petición activa por réplica, el paso
de una a cuatro réplicas permitiría ejecutar equipos OpenMP de **2 a 8
hilos** en total. Ocho hilos caben en los 12 hilos lógicos, aunque
superan los seis núcleos físicos. Cuando dos hilos comparten núcleo,
también comparten recursos de ejecución.

El límite de ocho solicitudes en vuelo se aplica a todo el despachador.
Flask puede atender varias a la vez en una misma réplica y cada solicitud
lanza un proceso del motor con dos hilos OpenMP. Incluso con una sola
réplica pueden coincidir varios equipos OpenMP. Si las ocho solicitudes
alcanzaran a la vez una región paralela del motor, habría hasta 16 hilos
OpenMP en cualquiera de los dos escenarios. El reparto entre réplicas,
la competencia por CPU y los costos de mover las imágenes y crear
procesos son factores que pueden limitar la ganancia al escalar.
La diferencia observada corresponde a una corrida por escenario. Harían
falta repeticiones y métricas de utilización para atribuirla a saturación
de CPU o de otro recurso.

## Análisis estático con SonarQube

SonarQube Community Build 26.1 y el complemento sonar-cxx 2.3.1
se ejecutaron en Docker local. El archivo
[sonar-project.properties](../sonar-project.properties) define el
alcance del análisis. Se usaron perfiles de proyecto para CXX y Python.

| Regla | Antes | Corrección verificada |
| --- | --- | --- |
| cxx:FunctionCognitiveComplexity | motor/src/main.cpp:33. La función aplicar tenía complejidad cognitiva 19, con un límite de 15. [Captura](evidencias/sonarqube/antes-cxx.png) | La validación y la ejecución comparten una tabla de filtros. El motor compiló sin advertencias y pasó las pruebas de igualdad byte a byte a 1 y 8 hilos. SonarQube cerró el hallazgo como Fixed. |
| python:S1142 | trabajador/app.py:54. La función procesar tenía 7 retornos, con un límite de 3. [Captura](evidencias/sonarqube/antes-python.png) | Se extrajeron la validación de la solicitud y la construcción de la respuesta. procesar quedó con 3 retornos. Nueve comprobaciones HTTP conservaron el contrato del trabajador. SonarQube cerró el hallazgo como Fixed. |

La [captura del análisis posterior](evidencias/sonarqube/despues.png)
muestra los dos hallazgos en Fixed y cero en Open.

### Cobertura y Quality Gate

La primera corrida después de las correcciones registró 0 % de
cobertura del código nuevo porque faltaba importar los reportes de
pruebas. El Quality Gate quedó en Failed con un mínimo exigido de 80 %.

Se ejecutó la suite del motor con GCC instrumentado para cobertura y
se exportó el resultado a Cobertura XML con gcovr. Para el trabajador
se ejecutaron 12 comprobaciones HTTP bajo coverage.py y se exportó su
XML. Con ambos reportes junto a sonar-project.properties, se repitió el
escaneo con los perfiles del proyecto y estas opciones de importación:

text
-Dsonar.cxx.cobertura.reportPaths=motor-cobertura.xml
-Dsonar.python.coverage.reportPaths=cobertura-trabajador.xml


La corrida final del 13 de diciembre de 2026 dejó el **Quality Gate
en Passed*. SonarQube registró **93,0 % de cobertura del código nuevo*
frente al mínimo de 80 %, *0 incidencias nuevas* y **0,0 % de
duplicación** en código nuevo.

### Evidencia visual

*Antes del cambio en C++.* SonarQube informó complejidad cognitiva de
19 en aplicar, con un máximo de 15.

![Hallazgo abierto de complejidad cognitiva en motor/src/main.cpp](evidencias/sonarqube/antes-cxx.png)

*Antes del cambio en Python.* SonarQube informó siete retornos en
procesar, con un máximo de tres.

![Hallazgo abierto por exceso de retornos en trabajador/app.py](evidencias/sonarqube/antes-python.png)

*Después de ambas correcciones.* Los dos hallazgos figuran en Fixed y
el contador de Open muestra cero.

![Listado posterior de SonarQube con dos hallazgos Fixed y cero Open](evidencias/sonarqube/despues.png)

*Quality Gate antes de importar cobertura.* SonarQube registró 0 %
frente al mínimo de 80 %.

![Quality Gate con cobertura registrada de 0 % frente al mínimo de 80 %](evidencias/sonarqube/quality-gate-cobertura.png)

*Quality Gate final.* El panel muestra Passed y 93,0 % de cobertura
del código nuevo. [Abrir captura a tamaño completo](evidencias/sonarqube/quality-gate-passed.png)

![Quality Gate Passed con 93,0 % de cobertura del código nuevo](evidencias/sonarqube/quality-gate-passed.png)