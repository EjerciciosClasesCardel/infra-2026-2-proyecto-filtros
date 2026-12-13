#include "filtros.hpp"

#include <algorithm>
#include <stdexcept>
#include <omp.h>
#include <vector>
#include <cmath>

Imagen gris_secuencial(const Imagen& e) {
    if (e.canales != 3) throw std::runtime_error("gris espera una imagen de tres canales");
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            const double v = 0.299 * e.en(x, y, 0) + 0.587 * e.en(x, y, 1) + 0.114 * e.en(x, y, 2);
            s.poner(x, y, 0, redondear(v));
        }
    }
    return s;
}

Imagen gris_paralelo(const Imagen& e) {
    if (e.canales != 3) throw std::runtime_error("gris espera una imagen de tres canales");
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    // Cada fila es independiente de las demás: no hay nada que compartir
    // entre hilos ni dependencias entre iteraciones.
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            const double v = 0.299 * e.en(x, y, 0) + 0.587 * e.en(x, y, 1) + 0.114 * e.en(x, y, 2);
            s.poner(x, y, 0, redondear(v));
        }
    }
    return s;
}

namespace {

// El promedio de la vecindad de 3x3 de un canal, con las coordenadas
// recortadas al rectángulo de la imagen.
double promedio_vecindad(const Imagen& e, int x, int y, int c) {
    double suma = 0.0;
    for (int j = -1; j <= 1; ++j) {
        const int fila = recortar(y + j, e.alto);
        for (int i = -1; i <= 1; ++i) {
            suma += e.en(recortar(x + i, e.ancho), fila, c);
        }
    }
    return suma / 9.0;
}

}  // namespace

Imagen caja_secuencial(const Imagen& e) {
    Imagen s = e;
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                s.poner(x, y, c, redondear(promedio_vecindad(e, x, y, c)));
            }
        }
    }
    return s;
}

Imagen caja_paralelo(const Imagen& e) {
    Imagen s = e;
    // El ciclo externo recorre filas y el interno columnas, que es el orden
    // en que la imagen está en memoria. Repartir por filas deja a cada hilo
    // con una banda contigua.
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                s.poner(x, y, c, redondear(promedio_vecindad(e, x, y, c)));
            }
        }
    }
    return s;
}

Imagen gaussiano_secuencial(const Imagen& e) {
    // Para mantener la precisión double entre pasadas, hacemos la intermedia en double
    // Para no complicar la estructura Imagen, haremos la pasada horizontal y guardaremos en un buffer double.
    
    // 1. Pasada horizontal a un buffer temporal en double
    std::vector<double> temp(static_cast<std::size_t>(e.ancho) * e.alto * e.canales, 0.0);
    const int k[5] = {1, 4, 6, 4, 1};
    
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                double suma = 0.0;
                for (int i = -2; i <= 2; ++i) {
                    suma += k[i + 2] * e.en(recortar(x + i, e.ancho), y, c);
                }
                temp[(static_cast<std::size_t>(y) * e.ancho + x) * e.canales + c] = suma / 16.0;
            }
        }
    }
    
    // 2. Pasada vertical desde el buffer double a la imagen de salida
    Imagen s = e;
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                double suma = 0.0;
                for (int j = -2; j <= 2; ++j) {
                    int py = recortar(y + j, e.alto);
                    suma += k[j + 2] * temp[(static_cast<std::size_t>(py) * e.ancho + x) * e.canales + c];
                }
                s.poner(x, y, c, redondear(suma / 16.0));
            }
        }
    }
    return s;
}

Imagen gaussiano_paralelo(const Imagen& e) {
    std::vector<double> temp(static_cast<std::size_t>(e.ancho) * e.alto * e.canales, 0.0);
    const int k[5] = {1, 4, 6, 4, 1};
    
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                double suma = 0.0;
                for (int i = -2; i <= 2; ++i) {
                    suma += k[i + 2] * e.en(recortar(x + i, e.ancho), y, c);
                }
                temp[(static_cast<std::size_t>(y) * e.ancho + x) * e.canales + c] = suma / 16.0;
            }
        }
    }
    
    Imagen s = e;
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                double suma = 0.0;
                for (int j = -2; j <= 2; ++j) {
                    int py = recortar(y + j, e.alto);
                    suma += k[j + 2] * temp[(static_cast<std::size_t>(py) * e.ancho + x) * e.canales + c];
                }
                s.poner(x, y, c, redondear(suma / 16.0));
            }
        }
    }
    return s;
}

namespace {

// Pesos de la máscara 5x5 del gaussiano directo: k[j] * k[i]. Todos son enteros
// y su suma es 256, así que dividir entre 256.0 es exacto en coma flotante.
constexpr int NUCLEO[5] = {1, 4, 6, 4, 1};

// Un píxel de salida del gaussiano directo, para un canal.
inline unsigned char gaussiano_directo_pixel(const Imagen& e, int x, int y, int c) {
    double suma = 0.0;
    for (int j = -2; j <= 2; ++j) {
        const int fila = recortar(y + j, e.alto);
        for (int i = -2; i <= 2; ++i) {
            suma += NUCLEO[j + 2] * NUCLEO[i + 2] * static_cast<double>(e.en(recortar(x + i, e.ancho), fila, c));
        }
    }
    return redondear(suma / 256.0);
}

}  // namespace

Imagen gaussiano_directo_secuencial(const Imagen& e) {
    Imagen s = e;
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                s.poner(x, y, c, gaussiano_directo_pixel(e, x, y, c));
            }
        }
    }
    return s;
}

Imagen gaussiano_directo_paralelo(const Imagen& e) {
    Imagen s = e;
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                s.poner(x, y, c, gaussiano_directo_pixel(e, x, y, c));
            }
        }
    }
    return s;
}

// Filas de salida por bloque en la versión fusionada. Con 4096 columnas y un
// canal, el buffer de un hilo ocupa (16 + 4) * 4096 * 8 = 640 KiB: cabe en la
// caché L2 de un núcleo. Cada bloque recalcula 4 filas de margen, así que un
// bloque chico repite mucho trabajo y uno grande saca el buffer de la caché.
// El valor se puede cambiar al compilar (-DBLOQUE_FILAS=8) y
// bench/barrido_bloque.sh mide varios para la máquina en la que se corra.
#ifndef BLOQUE_FILAS
#define BLOQUE_FILAS 16
#endif
constexpr int BLOQUE = BLOQUE_FILAS;

Imagen gaussiano_bloques_paralelo(const Imagen& e) {
    Imagen s = e;
    const std::size_t fila_doubles = static_cast<std::size_t>(e.ancho) * e.canales;
    const int bloques = (e.alto + BLOQUE - 1) / BLOQUE;

    #pragma omp parallel
    {
        // Un buffer por hilo: BLOQUE filas de salida más dos de margen
        // por arriba y dos por abajo.
        std::vector<double> temp(static_cast<std::size_t>(BLOQUE + 4) * fila_doubles);

        #pragma omp for schedule(static)
        for (int b = 0; b < bloques; ++b) {
            const int y0 = b * BLOQUE;
            const int y1 = std::min(y0 + BLOQUE, e.alto);

            // Pasada horizontal de las filas y0-2 .. y1+1. Las que se salen de
            // la imagen se calculan sobre la fila de borde que les corresponde
            // (misma convención de bordes que la versión de dos pasadas).
            for (int yy = y0 - 2; yy < y1 + 2; ++yy) {
                const int fy = recortar(yy, e.alto);
                double* destino = &temp[static_cast<std::size_t>(yy - (y0 - 2)) * fila_doubles];
                for (int x = 0; x < e.ancho; ++x) {
                    for (int c = 0; c < e.canales; ++c) {
                        double suma = 0.0;
                        for (int i = -2; i <= 2; ++i) {
                            suma += NUCLEO[i + 2] * e.en(recortar(x + i, e.ancho), fy, c);
                        }
                        destino[static_cast<std::size_t>(x) * e.canales + c] = suma / 16.0;
                    }
                }
            }

            // Pasada vertical, leyendo solo del buffer del bloque.
            for (int y = y0; y < y1; ++y) {
                for (int x = 0; x < e.ancho; ++x) {
                    for (int c = 0; c < e.canales; ++c) {
                        double suma = 0.0;
                        for (int j = -2; j <= 2; ++j) {
                            const double* fila = &temp[static_cast<std::size_t>(y + j - (y0 - 2)) * fila_doubles];
                            suma += NUCLEO[j + 2] * fila[static_cast<std::size_t>(x) * e.canales + c];
                        }
                        s.poner(x, y, c, redondear(suma / 16.0));
                    }
                }
            }
        }
    }
    return s;
}

Imagen sobel_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("sobel espera una imagen de un canal");
    Imagen s = e;
    
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            double gx = 0.0, gy = 0.0;
            // Calculamos gx y gy en el mismo recorrido de la vecindad
            for (int j = -1; j <= 1; ++j) {
                for (int i = -1; i <= 1; ++i) {
                    int px = recortar(x + i, e.ancho);
                    int py = recortar(y + j, e.alto);
                    double v = e.en(px, py, 0);
                    
                    // Máscara Gx
                    if (i == -1) gx -= (j == -1 ? 1 : (j == 1 ? 1 : 2)) * v; // -1 -2 -1
                    if (i == 1)  gx += (j == -1 ? 1 : (j == 1 ? 1 : 2)) * v; //  1  2  1
                    
                    // Máscara Gy
                    if (j == -1) gy -= (i == -1 ? 1 : (i == 1 ? 1 : 2)) * v; // -1 -2 -1
                    if (j == 1)  gy += (i == -1 ? 1 : (i == 1 ? 1 : 2)) * v; //  1  2  1
                }
            }
            double magnitud = std::sqrt(gx * gx + gy * gy);
            s.poner(x, y, 0, redondear(magnitud > 255.0 ? 255.0 : magnitud));
        }
    }
    return s;
}

Imagen sobel_paralelo(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("sobel espera una imagen de un canal");
    Imagen s = e;
    
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            double gx = 0.0, gy = 0.0;
            for (int j = -1; j <= 1; ++j) {
                for (int i = -1; i <= 1; ++i) {
                    int px = recortar(x + i, e.ancho);
                    int py = recortar(y + j, e.alto);
                    double v = e.en(px, py, 0);
                    
                    if (i == -1) gx -= (j == -1 ? 1 : (j == 1 ? 1 : 2)) * v;
                    if (i == 1)  gx += (j == -1 ? 1 : (j == 1 ? 1 : 2)) * v;
                    
                    if (j == -1) gy -= (i == -1 ? 1 : (i == 1 ? 1 : 2)) * v;
                    if (j == 1)  gy += (i == -1 ? 1 : (i == 1 ? 1 : 2)) * v;
                }
            }
            double magnitud = std::sqrt(gx * gx + gy * gy);
            s.poner(x, y, 0, redondear(magnitud > 255.0 ? 255.0 : magnitud));
        }
    }
    return s;
}


// Umbral de Otsu: prueba los umbrales t = 0..254 y se queda con el que más
// separa los píxeles en dos clases (fondo y objeto), medido con la varianza
// entre clases. La salida es binaria: 0 si el píxel es <= t*, 255 si no
Imagen otsu_secuencial(const Imagen& e) {
    const Histograma h = histograma_secuencial(e);
    const std::uint64_t n = static_cast<std::uint64_t>(e.ancho) * e.alto;

    // Suma de todas las intensidades: la suma de v * h(v).
    // Sirve para obtener la media de la clase 1 sin volver a recorrer el histograma en cada umbral
    std::uint64_t suma_total = 0;
    for (int v = 0; v < 256; ++v) suma_total += static_cast<std::uint64_t>(v) * h[v];

    // Barrido de los umbrales t = 0 .. 254.
    std::uint64_t cuenta0 = 0;  // píxeles con nivel <= t (clase 0)
    std::uint64_t suma0 = 0;    // suma de sus intensidades
    double mejor_varianza = -1.0;
    int umbral = 0;
    for (int t = 0; t < 255; ++t) {
        cuenta0 += h[t];
        suma0 += static_cast<std::uint64_t>(t) * h[t];
        if (cuenta0 == 0 || cuenta0 == n) continue;  // una clase vacía no cuenta

        const double w0 = static_cast<double>(cuenta0) / static_cast<double>(n);
        const double w1 = 1.0 - w0;
        const double mu0 = static_cast<double>(suma0) / static_cast<double>(cuenta0);
        const double mu1 = static_cast<double>(suma_total - suma0) / static_cast<double>(n - cuenta0);
        const double varianza = w0 * w1 * (mu0 - mu1) * (mu0 - mu1);

        if (varianza > mejor_varianza) {  // ">" estricto: en empate gana el primer t
            mejor_varianza = varianza;
            umbral = t;
        }
    }
    
    // Binarizar: fondo (<= umbral) a 0, objeto (> umbral) a 255
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            const bool fondo = static_cast<int>(e.en(x, y, 0)) <= umbral;
            s.poner(x, y, 0, static_cast<std::uint8_t>(fondo ? 0 : 255));
        }
    }
    return s;
}

Imagen otsu_paralelo(const Imagen& e) {
    // Se paralelizan dos partes: el histograma (una reducción, con histogramas
    // privados) y la binarización final (un map). El barrido de los 255 umbrales
    // se deja secuencial: es mínimo frente al recorrido de millones de píxeles,
    // así que repartirlo no aporta nada (Ley de Amdahl).
    const Histograma h = histograma_paralelo(e);
    const std::uint64_t n = static_cast<std::uint64_t>(e.ancho) * e.alto;

    std::uint64_t suma_total = 0;
    for (int v = 0; v < 256; ++v) suma_total += static_cast<std::uint64_t>(v) * h[v];

    std::uint64_t cuenta0 = 0;
    std::uint64_t suma0 = 0;
    double mejor_varianza = -1.0;
    int umbral = 0;
    for (int t = 0; t < 255; ++t) {
        cuenta0 += h[t];
        suma0 += static_cast<std::uint64_t>(t) * h[t];
        if (cuenta0 == 0 || cuenta0 == n) continue;

        const double w0 = static_cast<double>(cuenta0) / static_cast<double>(n);
        const double w1 = 1.0 - w0;
        const double mu0 = static_cast<double>(suma0) / static_cast<double>(cuenta0);
        const double mu1 = static_cast<double>(suma_total - suma0) / static_cast<double>(n - cuenta0);
        const double varianza = w0 * w1 * (mu0 - mu1) * (mu0 - mu1);

        if (varianza > mejor_varianza) {
            mejor_varianza = varianza;
            umbral = t;
        }
    }

    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    
    // Binarizar es un map: cada píxel de salida depende solo del de entrada.
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            const bool fondo = static_cast<int>(e.en(x, y, 0)) <= umbral;
            s.poner(x, y, 0, static_cast<std::uint8_t>(fondo ? 0 : 255));
        }
    }
    return s;
}


// Histograma secuencial: h[v] es cuántos píxeles de la imagen valen exactamente
// v. Es la versión de referencia: las paralelas deben dar el mismo resultado.
// Solo acepta imágenes de un canal (escala de grises).
Histograma histograma_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("histograma espera una imagen de un canal");
    Histograma h{};  // las llaves vacías ponen los 256 contadores en cero
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
             // El valor del píxel (0 a 255) es el índice de su contador
            ++h[static_cast<std::size_t>(e.en(x, y, 0))];
        }
    }
    return h;
}


// Ecualización: reparte los niveles de gris para que el histograma acumulado
// quede lo más parejo posible, lo que sube el contraste de una imagen apagada.
// Implementa O = redondeo( (c(I) - cmin) / (N - cmin) * 255 )
Imagen ecualizar_secuencial(const Imagen& e) {
    const Histograma h = histograma_secuencial(e);
    const std::uint64_t n = static_cast<std::uint64_t>(e.ancho) * e.alto;

    // Acumulado c(v) = píxeles con nivel <= v, y cmin = el primer acumulado
    // distinto de cero (el del nivel más oscuro que existe en la imagen)
    std::array<std::uint64_t, 256> c{};
    std::uint64_t acumulado = 0;
    std::uint64_t cmin = 0;
    for (int v = 0; v < 256; ++v) {
        acumulado += h[v];
        c[v] = acumulado;
        if (cmin == 0 && acumulado != 0) cmin = acumulado;
    }

    // Imagen de un solo tono: N - cmin sería cero y no hay nada que  repartir. Se devuelve igual
    if (n == cmin) return e;

    // Tabla de conversión: nivel de entrada -> nivel de salida. Se calcula una vez por nivel
    // (256 veces) y no una vez por píxel (millones de veces)
    std::array<std::uint8_t, 256> tabla{};
    for (int v = 0; v < 256; ++v) {
        if (c[v] >= cmin) {
            const double t = static_cast<double>(c[v] - cmin) / static_cast<double>(n - cmin) * 255.0;
            tabla[v] = static_cast<std::uint8_t>(redondear(t));
        }
    }
    
    // Cada píxel de salida es la tabla aplicada al de entrada
    Imagen s = e;
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            s.poner(x, y, 0, tabla[static_cast<std::size_t>(e.en(x, y, 0))]);
        }
    }
    return s;
}


// Histograma paralelo con un acumulador COMPARTIDO. Solo sirve para comparar.
// Los hilos se reparten las filas, pero todos incrementan el mismo arreglo de 256 contadores
Histograma histograma_paralelo_atomic(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("histograma espera una imagen de un canal");
    Histograma h{};
    
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            std::uint8_t valor = e.en(x, y, 0);
            // El cuello de botella: todos los hilos pelean por este ++
            #pragma omp atomic
            h[valor]++;
        }
    }
    return h;
}


// Histograma paralelo con un histograma PRIVADO por hilo, sin relleno. Cada hilo
// cuenta solo en el suyo (no hay contención ni atomic) y al final se suman.
// Los histogramas quedan uno tras otro en memoria: solo la línea de caché de la
// frontera entre dos histogramas vecinos puede ser compartida por dos hilos.
Histograma histograma_paralelo_sin_relleno(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("histograma espera una imagen de un canal");
    
    const int num_hilos = omp_get_max_threads();
    
    // Sin relleno: solo el arreglo de 256 contadores por hilo.
    std::vector<Histograma> privados(num_hilos);
    
    #pragma omp parallel
    {
        int id = omp_get_thread_num();  // 0, 1, 2... un número distinto por hilo
        #pragma omp for schedule(static)
        for (int y = 0; y < e.alto; ++y) {
            for (int x = 0; x < e.ancho; ++x) {
                std::uint8_t valor = e.en(x, y, 0);
                privados[id][valor]++;  
            }
        }
    }
    
    // Suma final, secuencial: num_hilos * 256 sumas, un costo despreciable
    Histograma resultado{};
    for (int id = 0; id < num_hilos; ++id) {
        for (int v = 0; v < 256; ++v) {
            resultado[v] += privados[id][v];
        }
    }
    return resultado;
}


// Histograma paralelo PRIVADO CON RELLENO. Igual que el anterior, pero cada
// histograma lleva 64 bytes de relleno (una línea de caché completa), así que el
// final de uno y el comienzo del siguiente nunca caen en la misma línea de
// caché: dos hilos no pueden provocar false sharing.
Histograma histograma_paralelo(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("histograma espera una imagen de un canal");
    
    const int num_hilos = omp_get_max_threads();
    
    // Estructura con relleno. El arreglo 'pad' fuerza que cada histograma
    // ocupe una línea de caché completa (o más).
    struct HistPrivado {
        Histograma hist;
        char pad[64]; 
    };
    
    // Vector con un histograma por hilo
    std::vector<HistPrivado> privados(num_hilos);
    
    #pragma omp parallel
    {
        int id = omp_get_thread_num();
        
        // Cada hilo llena SOLO su histograma privado. Cero contención.
        #pragma omp for schedule(static)
        for (int y = 0; y < e.alto; ++y) {
            for (int x = 0; x < e.ancho; ++x) {
                std::uint8_t valor = e.en(x, y, 0);
                privados[id].hist[valor]++;
            }
        }
    }
    
    // Suma final (región secuencial). Es rápida porque son solo 256*n_hilos operaciones.
    Histograma resultado{};
    for (int id = 0; id < num_hilos; ++id) {
        for (int v = 0; v < 256; ++v) {
            resultado[v] += privados[id].hist[v];
        }
    }
    return resultado;
}

// Ecualización paralela. Tres partes: (1) el histograma es una reducción y se
// hace con histogramas privados; (2) la tabla son solo 256 entradas y se
// calcula secuencial; (3) aplicar la tabla es un map: cada píxel de salida
// depende solo del de entrada, así que se reparte por filas.
Imagen ecualizar_paralelo(const Imagen& e) {
    const Histograma h = histograma_paralelo(e);
    const std::uint64_t n = static_cast<std::uint64_t>(e.ancho) * e.alto;

    std::array<std::uint64_t, 256> c{};
    std::uint64_t acumulado = 0;
    std::uint64_t cmin = 0;
    for (int v = 0; v < 256; ++v) {
        acumulado += h[v];
        c[v] = acumulado;
        if (cmin == 0 && acumulado != 0) cmin = acumulado;
    }

    if (n == cmin) return e;

    std::array<std::uint8_t, 256> tabla{};
    for (int v = 0; v < 256; ++v) {
        if (c[v] >= cmin) {
            const double t = static_cast<double>(c[v] - cmin) / static_cast<double>(n - cmin) * 255.0;
            tabla[v] = static_cast<std::uint8_t>(redondear(t));
        }
    }

    Imagen s = e;
    // Reparto por filas: cada hilo aplica la tabla a su banda de filas.
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            s.poner(x, y, 0, tabla[static_cast<std::size_t>(e.en(x, y, 0))]);
        }
    }
    return s;
}