# Procesamiento de imágenes por lotes

Motor de filtros en C++ con OpenMP, un trabajador que lo expone por HTTP y un
despachador que reparte el lote entre varios trabajadores.

## Integrantes

| Nombre completo              | Código | Correo institucional                        |
| ---------------------------- | ------- | ------------------------------------------- |
| Karen Vanessa Gomez Corrales | 2459501 | karen.vanessa.gomez@correounivalle.edu.co   |
| Manuel Jesus Rosero          | 2176007 | rosero.manuel@correounivalle.edu.co         |
| Santiago Torres Rojas        | 2380301 | santiago.torres.rojas@correounivalle.edu.co |
| Nicolle Camila Hoyos Puin    | 2380608 | nicolle.hoyos@correounivalle.edu.co         |

El informe está en [`docs/`](docs/).

## Qué trae el repositorio

```
motor/            el motor en C++ con OpenMP
  src/            lectura y escritura de PPM y PGM, y los filtros
  tests/          pruebas de corrección y el comparador byte a byte
  bench/          arnés de medición y generador de la imagen de medición
trabajador/       capa HTTP sobre el motor
despachador/      reparto del lote
mediciones/       las tablas que alimentan el informe
deploy/local/     el servicio completo con Docker Compose
deploy/nube/      los manifiestos del clúster y scripts de GKE
.github/workflows/  pruebas y despliegue automatizado
docs/             el informe, en cuatro archivos más el índice
```

El motor incluye la escala de grises, el desenfoque de caja de 3x3, el
gaussiano separable, Sobel y el histograma con Otsu, con versiones secuenciales
y paralelas. También contiene las variantes de gaussiano directo y de
histograma compartido utilizadas en las comparaciones de rendimiento.

## Construir y correr el motor

```console
$ cd motor
$ make
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o motor src/main.cpp src/filtros.cpp src/imagen.cpp
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o comparar tests/comparar.cpp
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o generar bench/generar.cpp src/imagen.cpp
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o arnes bench/arnes.cpp src/filtros.cpp src/imagen.cpp
```

El motor recibe la cadena de filtros separados por comas, la imagen de entrada
y la de salida. Con `--secuencial` corre la versión de un hilo:

```console
$ ./motor gris tests/datos/entrada.ppm /tmp/salida.pgm
$ ./motor caja,caja tests/datos/entrada.ppm /tmp/suave.ppm --secuencial
```

La cadena del lote es `gris,gaussiano,sobel,otsu`: entra un PPM de color y
sale un PGM binario. Cada filtro necesita cierto número de canales y entrega
otro, así que el motor recorre la cadena llevando la cuenta y la rechaza antes
de aplicar nada cuando un filtro no va a recibir lo que necesita. `gris` pide
tres canales y devuelve uno; `sobel` y `otsu` piden uno; `caja` y `gaussiano`
trabajan con cualquiera de los dos.

## Las pruebas

```console
$ make pruebas
Salida esperada, calculada aparte:
  ok    gris sobre la imagen de prueba
  ok    caja sobre la imagen de prueba
Lectura y escritura:
  ok    gris rechaza una imagen de un canal
  ok    caja sobre un canal escribe P5
Paralelo contra secuencial, imagen de 512x512:
  ok    gris idéntico con uno y con varios hilos
  ok    caja idéntico con uno y con varios hilos
Filtro desconocido:
  ok    la cadena con un filtro inexistente se rechaza
Cadenas que no se pueden aplicar:
  ok    sobel se rechaza antes de aplicar nada
  ok    gris,gris se rechaza antes de aplicar nada
  ok    otsu se rechaza antes de aplicar nada

todas las pruebas pasaron
```

Las salidas esperadas de `tests/datos/` se calcularon con una implementación
aparte de las mismas definiciones, así que una prueba que pasa dice que las
dos coinciden. Un filtro nuevo se prueba igual: su salida paralela tiene que
ser idéntica byte a byte a la secuencial, y `comparar` es quien lo dice.

## Medir

La imagen de medición es de 4096x4096 y no se versiona: la escribe el
generador, que produce siempre el mismo archivo.

```console
$ ./generar /tmp/medicion.ppm 4096 4096
escrito /tmp/medicion.ppm: 4096x4096, 50331648 bytes de píxeles
```

El arnés cronometra solo la llamada al filtro, con la imagen ya en memoria, y
escribe una fila por repetición. El número de hilos sale de
`OMP_NUM_THREADS`; el resumen de la mediana descarta la primera corrida.

```console
$ OMP_NUM_THREADS=1 ./arnes gris /tmp/medicion.ppm 3 --encabezado
filtro,hilos,repeticion,milisegundos
gris,1,1,2.51226
gris,1,2,2.46808
gris,1,3,2.09325
gris con 1 hilo: mediana 2.28067 ms sobre 2 corridas
```

`bench/medir.sh` recorre 1, 2, 4 y 8 hilos para los filtros que se le pasen y
deja la tabla completa en `mediciones/motor.csv`:

```console
$ bash bench/medir.sh /tmp/medicion.ppm gris caja
escrito ../mediciones/motor.csv con 40 filas
```

## Convenciones que no cambian

De ellas depende que la comparación byte a byte signifique algo.

1. **Bordes por repetición del píxel más cercano.** La vecindad que se sale de
   la imagen usa el píxel del borde: las coordenadas se recortan a
   `[0, ancho-1]` y `[0, alto-1]`. No se rellena con ceros ni se recorta la
   salida.
2. **Acumulación en `double` y redondeo al final**, al entero más cercano con
   los empates hacia arriba, saturando a `[0, 255]`. Están en `redondear()`.
3. **Las reducciones son sobre enteros.** El histograma acumula contadores
   enteros y Otsu trabaja sobre el histograma, así que el resultado no depende
   del orden en que los hilos acumulen.

## Levantar el servicio local (Docker Compose)

Desde la raíz del repositorio, en PowerShell:

```powershell
$c = "deploy/local/docker-compose.yml"
$env:TRABAJADORES = "1"
docker compose -f $c up --build --scale trabajador=1
```

Con cuatro trabajadores: `docker compose -f $c down`, luego `$env:TRABAJADORES = "4"` y
`docker compose -f $c up --build --scale trabajador=4`. El detalle está en
[`docs/03-despliegue.md`](docs/03-despliegue.md).

Las imágenes de `datos/entrada/` no se versionan. Para generar las 64 de 1024x1024 (en Linux o WSL):

```bash
make -C motor generar
mkdir -p datos/entrada
for i in $(seq -w 1 64); do motor/generar datos/entrada/imagen_$i.ppm 1024 1024; done
```


En Windows se puede utilizar el generador incluido en la imagen del despachador, desde PowerShell:

```powershell
New-Item -ItemType Directory -Force datos/entrada, datos/salida, mediciones
docker build -t despachador-proyecto:local -f despachador/Dockerfile .
docker run --rm --user 0:0 --mount "type=bind,source=$($PWD.Path)/datos,target=/datos" --entrypoint sh despachador-proyecto:local -c 'for i in $(seq -w 1 64); do /usr/local/bin/generar /datos/entrada/imagen_$i.ppm 1024 1024 || exit 1; done'
docker compose -f deploy/local/docker-compose.yml run --rm --build --no-deps --user 0:0 --entrypoint sh despachador -c "chown -R 10001:10001 /datos /mediciones && chmod -R u+rwX /datos /mediciones"
```

El ajuste de permisos permite que el despachador escriba como `appuser`. En Kubernetes el Job genera el lote automáticamente; no requiere estos comandos.

## Despliegue de la fase 3

Los manifiestos se encuentran en `deploy/nube/`. Para la comprobación local se utiliza Minikube y para el despliegue definitivo GKE con GitHub Actions. Las pruebas de los scripts se ejecutan desde la raíz del repositorio:

```bash
python -m unittest discover -s deploy/nube/scripts -p 'test_*.py' -v
```

La configuración de la red, las cuentas de servicio, el clúster privado con acceso DNS, el workflow, las mediciones de una y tres réplicas y el procedimiento de eliminación están en [`docs/03-despliegue.md`](docs/03-despliegue.md), secciones 9 a 14. Se requiere un proyecto de Google Cloud con crédito activo. El script `crear_cluster.sh` crea recursos facturables; `eliminar_cluster.sh` los elimina al terminar las mediciones.

El análisis estático se realiza con SonarQube y PostgreSQL mediante `deploy/local/sonarqube.yml`, según la sección 12 del mismo documento.
