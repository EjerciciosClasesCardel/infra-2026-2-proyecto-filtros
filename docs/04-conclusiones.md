# 04. Conclusiones

Las cifras del motor vienen de [02-motor.md](./02-motor.md) y las del servicio de
[03-despliegue.md](./03-despliegue.md) y `mediciones/servicio.csv`.

## Sobre el motor

**El gaussiano escala mal por memoria, no por cómputo.** La versión paralela pasa
de 967 ms con un hilo a 321 ms con ocho, una eficiencia del 38 %. El perfilado
mostró que el intermedio `T` ocupa 384 MiB y que buena parte del tiempo de sistema
se va en tocar esas páginas. La versión por bloques no cambia la aritmética, solo
el recorrido de la memoria, y es 1.7 veces más rápida con cualquier número de
hilos, incluido uno. La lección es que antes de agregar hilos conviene mirar
cuántos bytes mueve cada uno.

**Acumular en privado es la diferencia entre escalar y empeorar.** El histograma
con acumulador compartido tarda 92 ms con un hilo y alrededor de 180 ms con dos o
más: los hilos pasan el tiempo peleando por las mismas líneas de caché. Con
histogramas privados por hilo y una suma al final baja a unos 4 ms.

**La parte secuencial de Otsu es pequeña.** El barrido de los 256 umbrales es una
fracción mínima del tiempo, así que Amdahl no lo pone como límite; lo que limita
el escalado en esta máquina son los costos de crear y sincronizar hilos y el
ancho de banda de memoria.

**La corrección se comprobó byte a byte.** La salida paralela es idéntica a la
secuencial con 1 y 8 hilos para todos los filtros, y la integración continua lo
vuelve a comprobar en cada push.

## Sobre el servicio

**Dos niveles de paralelismo, dos cuellos de botella distintos.** OpenMP reduce el
tiempo de una imagen hasta que se agota el ancho de banda de memoria. Repartir el
lote entre trabajadores aumenta el número de imágenes por segundo, pero solo si
los trabajadores tienen CPU propia.

**En una sola máquina, más trabajadores no son más núcleos.**
**[PENDIENTE: con los números locales. Comparar el throughput con 1 y con 4
trabajadores. Si la aceleración es menor que 4, y se espera que lo sea, explicarlo
con que los cuatro motores compiten por los mismos núcleos y la misma memoria: lo
que se gana es solapar la parte secuencial de cada imagen (lectura, escritura,
Otsu) y el tiempo de HTTP y Python con el cómputo de las demás.]**

**En el clúster, cada réplica trae sus núcleos.**
**[PENDIENTE: con los números de la nube. Comparar 1 y 3 réplicas. Con una réplica
por nodo y 2 CPU reservadas por réplica, se espera una aceleración cercana a 3.
Comentar cuánto se aleja de 3 y por qué: reparto aleatorio de kube-proxy, la
copia de 12 MiB por la red del clúster, y que el despachador es uno solo.]**

**Comparación entre entornos.**
**[PENDIENTE: comparar el tiempo por imagen de una réplica en la nube (2 hilos de
un m5.xlarge) con el de un trabajador local (8 hilos lógicos). La nube no gana
por tener núcleos más rápidos, sino porque crece horizontalmente: con más réplicas
y más nodos el throughput sigue subiendo, mientras que en una máquina el techo es
el número de núcleos.]**

**Mover la imagen en crudo fue suficiente.** **[PENDIENTE: comparar `X-Tiempo-Ms`
(el tiempo del motor) con el tiempo total por imagen que ve el despachador, que se
puede sacar de los logs. Si la diferencia es pequeña frente al motor, eso confirma
que ni la serialización ni la red son el cuello de botella.]**

## Sobre la automatización

- Cada push compila con `-Wall -Wextra`, corre las pruebas byte a byte y pasa por
  SonarQube. Un cambio que rompe la igualdad con la versión secuencial no llega a
  `main` sin que se note.
- Todo lo que está en el clúster sale de YAML versionado y de un flujo de Actions.
  Las imágenes llevan el SHA del commit, así que siempre se sabe qué código corre.
- La sonda `/readyz` con prueba de arranque evitó mandar tráfico a un trabajador
  cuyo motor no corría, y `kubectl rollout status` hace fallar el flujo en vez de
  dejar un despliegue a medias.
- El apagado también está en un flujo, con la evidencia en el resumen de la
  corrida. Borrar el PVC antes del clúster evita que quede un disco cobrando.

## Qué haríamos distinto

- Medir el servicio con un lote de imágenes distintas. El generador produce
  siempre la misma, lo que sirve para el throughput pero no ejercita casos como
  imágenes de tamaños mezclados, donde el reparto por turno deja de ser justo.
- Con más tiempo, reemplazar el reparto aleatorio de kube-proxy por un Service
  *headless* y reparto por turno en el despachador, como en Compose, o por una cola
  de la que los trabajadores tomen trabajo cuando estén libres.
- Medir la cadena completa con 1, 2, 4 y 8 hilos en el motor, para poder separar
  en el servicio cuánto de la ganancia viene de cada nivel de paralelismo.
