#ifndef FILTROS_HPP
#define FILTROS_HPP

#include "imagen.hpp"
#include <array>
#include <cstdint>

// Escala de grises con la ponderación BT.601. Entra un PPM de color y sale
// un PGM de un canal. Cada píxel de salida depende solo del píxel de entrada
// en la misma posición.
Imagen gris_secuencial(const Imagen& e);
Imagen gris_paralelo(const Imagen& e);

// Desenfoque de caja: cada píxel pasa a ser el promedio de los nueve de su
// vecindad de 3x3. Trabaja igual sobre uno o tres canales.
Imagen caja_secuencial(const Imagen& e);
Imagen caja_paralelo(const Imagen& e);

// Desenfoque gaussiano separable con el núcleo binomial [1 4 6 4 1]/16, en
// una pasada horizontal y otra vertical sobre el resultado intermedio.
Imagen gaussiano_secuencial(const Imagen& e);
Imagen gaussiano_paralelo(const Imagen& e);

// Forma directa del gaussiano: la máscara de 5x5 completa (el producto externo
// del núcleo binomial consigo mismo, dividido por 256) en una sola pasada.
// Cuesta 25 multiplicaciones por píxel contra 10 de la separable y da la misma
// salida byte a byte. Existe solo para medir cuánto aporta la separabilidad.
Imagen gaussiano_directo_secuencial(const Imagen& e);
Imagen gaussiano_directo_paralelo(const Imagen& e);

// Optimización de localidad del gaussiano: las dos pasadas se fusionan por
// bloques de filas. La pasada horizontal de cada bloque (más dos filas de
// margen arriba y abajo) se guarda en un buffer pequeño por hilo, que cabe en
// la caché, y la vertical lee de ahí. La imagen intermedia completa en double
// (8 bytes por píxel) deja de existir. Misma aritmética, misma salida byte a
// byte que gaussiano_secuencial.
Imagen gaussiano_bloques_paralelo(const Imagen& e);

// Magnitud del gradiente de Sobel sobre una imagen de un canal.
Imagen sobel_secuencial(const Imagen& e);
Imagen sobel_paralelo(const Imagen& e);

// Umbral de Otsu: busca el umbral que maximiza la varianza entre clases del
// histograma y binariza con él
Imagen otsu_secuencial(const Imagen& e);
Imagen otsu_paralelo(const Imagen& e);

// Histograma: cuántos píxeles tiene la imagen en cada nivel de gris (0 a 255).
// Los contadores son enteros, así el resultado no depende del orden en que
// los hilos cuenten los píxeles.
using Histograma = std::array<std::uint64_t, 256>;

//  Entra una imagen de un canal
Histograma histograma_secuencial(const Imagen& e);

// Ecualización del histograma: redistribuye las intensidades para que el
// histograma acumulado quede lo más parejo posible y suba el contraste.
// Entrada y salida de un canal.
Imagen ecualizar_secuencial(const Imagen& e);

// Versiones paralelas del histograma. Las tres dan exactamente el mismo
// resultado que histograma_secuencial; solo cambia cómo se reparten el trabajo:

// - atomic: un único arreglo compartido, protegido con #pragma omp atomic.
//   Solo sirve para comparar: todos los hilos pelean por los mismos contadores.
Histograma histograma_paralelo_atomic(const Imagen& e);

// - sin_relleno: un histograma por hilo y suma al final. Los histogramas
//   quedan uno tras otro en memoria, sin separación.
Histograma histograma_paralelo_sin_relleno(const Imagen& e);

// - histograma_paralelo: igual, pero con 64 bytes de relleno entre histogramas
//   para que dos hilos no escriban en la misma línea de caché. Es la que usan
//   ecualizar_paralelo y otsu_paralelo.
Histograma histograma_paralelo(const Imagen& e);

// Ecualización paralela: histograma privado y aplicación de la tabla por filas
Imagen ecualizar_paralelo(const Imagen& e);

#endif
