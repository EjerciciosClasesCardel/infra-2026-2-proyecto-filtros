#ifndef FILTROS_HPP
#define FILTROS_HPP

#include "imagen.hpp"

#include <array>
#include <string>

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

// La versión paralela de antes de la optimización de localidad: las dos
// pasadas completas con el intermedio entero en memoria. Se conserva para
// medir el antes y el después; el filtro "gaussiano" usa la fusionada.
Imagen gaussiano_dos_pasadas_paralelo(const Imagen& e);

// La misma campana aplicada como máscara de 5x5 en una sola pasada: 25
// multiplicaciones por píxel contra las 10 de la separable. Existe para la
// comparación del informe; la cadena usa la separable.
Imagen gaussiano_directo_secuencial(const Imagen& e);
Imagen gaussiano_directo_paralelo(const Imagen& e);

// Magnitud del gradiente de Sobel sobre una imagen de un canal.
Imagen sobel_secuencial(const Imagen& e);
Imagen sobel_paralelo(const Imagen& e);

// Histograma de una imagen de un canal: cuántos píxeles hay de cada nivel.
// Las tres versiones dan el mismo resultado porque la suma es entera; lo que
// cambia es cómo se reparten los contadores entre los hilos.
using Histograma = std::array<long long, 256>;
Histograma histograma_secuencial(const Imagen& e);
Histograma histograma_compartido(const Imagen& e);  // un arreglo con atomic
Histograma histograma_privado(const Imagen& e);     // uno por hilo y suma al final

// Barrido de los umbrales: el t en [0, 255) que maximiza la varianza entre
// clases. Es secuencial a propósito: son 255 iteraciones.
int umbral_otsu(const Histograma& h, long long total);

// Ecualización del histograma sobre una imagen de un canal.
Imagen ecualizar_secuencial(const Imagen& e);
Imagen ecualizar_paralelo(const Imagen& e);

// Umbral de Otsu: busca el umbral que maximiza la varianza entre clases del
// histograma y binariza con él.
Imagen otsu_secuencial(const Imagen& e);
Imagen otsu_paralelo(const Imagen& e);

// Aplica un filtro por su nombre. Lo usan el motor y el arnés, para que los
// dos llamen exactamente a las mismas funciones.
Imagen aplicar_filtro(const std::string& filtro, const Imagen& entrada, bool secuencial);

#endif
