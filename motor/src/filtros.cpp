#include "filtros.hpp"

#include <omp.h>

#include <algorithm>
#include <cmath>
#include <stdexcept>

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

namespace {

constexpr int radio_gaussiano = 2;
constexpr int lado_gaussiano = 2 * radio_gaussiano + 1;
constexpr std::array<double, lado_gaussiano> nucleo_gaussiano = {
    1.0 / 16, 4.0 / 16, 6.0 / 16, 4.0 / 16, 1.0 / 16
};

constexpr auto nucleo_gaussiano_2d = [] {
    std::array<std::array<double, lado_gaussiano>, lado_gaussiano> pesos{};
    for (int j = 0; j < lado_gaussiano; ++j) {
        for (int i = 0; i < lado_gaussiano; ++i) {
            pesos[j][i] = nucleo_gaussiano[j] * nucleo_gaussiano[i];
        }
    }
    return pesos;
}();

void gaussiano_horizontal(const Imagen& e, int y, double* fila) {
    for (int x = 0; x < e.ancho; ++x) {
        for (int c = 0; c < e.canales; ++c) {
            double suma = 0.0;
            for (int i = 0; i < lado_gaussiano; ++i) {
                const int columna = recortar(x + (i - radio_gaussiano), e.ancho);
                suma += nucleo_gaussiano[i] * e.en(columna, y, c);
            }
            *fila++ = suma;
        }
    }
}

using FilasGaussianas = std::array<const double*, lado_gaussiano>;

void gaussiano_vertical(const FilasGaussianas& filas, Imagen& s, int y) {
    const std::size_t paso = static_cast<std::size_t>(s.ancho) * s.canales;
    const std::size_t inicio = static_cast<std::size_t>(y) * paso;
    for (std::size_t i = 0; i < paso; ++i) {
        double suma = 0.0;
        for (int j = 0; j < lado_gaussiano; ++j) {
            suma += nucleo_gaussiano[j] * filas[j][i];
        }
        s.datos[inicio + i] = redondear(suma);
    }
}

}  // namespace

Imagen gaussiano_secuencial(const Imagen& e) {
    std::vector<double> temporal(e.datos.size());
    Imagen s{e.ancho, e.alto, e.canales, std::vector<unsigned char>(e.datos.size())};
    const std::size_t paso = static_cast<std::size_t>(e.ancho) * e.canales;
    for (int y = 0; y < e.alto; ++y) {
        gaussiano_horizontal(e, y, temporal.data() + y * paso);
    }
    for (int y = 0; y < e.alto; ++y) {
        FilasGaussianas filas;
        for (int j = 0; j < lado_gaussiano; ++j) {
            filas[j] = temporal.data() + recortar(y + (j - radio_gaussiano), e.alto) * paso;
        }
        gaussiano_vertical(filas, s, y);
    }
    return s;
}

Imagen gaussiano_paralelo(const Imagen& e) {
    Imagen s{e.ancho, e.alto, e.canales, std::vector<unsigned char>(e.datos.size())};
    if (s.datos.empty()) return s;

    const int bandas = std::min(e.alto, omp_get_max_threads());
    const std::size_t paso = static_cast<std::size_t>(e.ancho) * e.canales;
    const std::size_t por_banda = lado_gaussiano * paso;
    std::vector<double> temporal(bandas * por_banda);
    #pragma omp parallel for schedule(static) num_threads(bandas)
    for (int banda = 0; banda < bandas; ++banda) {
        const int inicio = static_cast<long long>(banda) * e.alto / bandas;
        const int fin = static_cast<long long>(banda + 1) * e.alto / bandas;
        double* const anillo = temporal.data() + banda * por_banda;
        int siguiente = recortar(inicio - radio_gaussiano, e.alto);

        for (int y = inicio; y < fin; ++y) {
            // Completar el halo horizontal antes de consumir la vecindad vertical.
            const int ultima = recortar(y + radio_gaussiano, e.alto);
            for (; siguiente <= ultima; ++siguiente) {
                gaussiano_horizontal(e, siguiente, anillo + (siguiente % lado_gaussiano) * paso);
            }
            FilasGaussianas filas;
            for (int j = 0; j < lado_gaussiano; ++j) {
                const int fila = recortar(y + (j - radio_gaussiano), e.alto);
                filas[j] = anillo + (fila % lado_gaussiano) * paso;
            }
            gaussiano_vertical(filas, s, y);
        }
    }
    return s;
}

Imagen gaussiano_directo(const Imagen& e) {
    Imagen s{e.ancho, e.alto, e.canales, std::vector<unsigned char>(e.datos.size())};
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                double suma = 0.0;
                for (int j = 0; j < lado_gaussiano; ++j) {
                    const int fila = recortar(y + (j - radio_gaussiano), e.alto);
                    for (int i = 0; i < lado_gaussiano; ++i) {
                        const int columna = recortar(x + (i - radio_gaussiano), e.ancho);
                        suma += nucleo_gaussiano_2d[j][i] * e.en(columna, fila, c);
                    }
                }
                s.poner(x, y, c, redondear(suma));
            }
        }
    }
    return s;
}

namespace {

void sobel_fila(const Imagen& e, Imagen& s, int y) {
    constexpr int mascara_x[3][3] = {{-1, 0, 1}, {-2, 0, 2}, {-1, 0, 1}};
    constexpr int mascara_y[3][3] = {{-1, -2, -1}, {0, 0, 0}, {1, 2, 1}};
    for (int x = 0; x < e.ancho; ++x) {
        double gx = 0.0;
        double gy = 0.0;
        for (int j = 0; j < 3; ++j) {
            const int fila = recortar(y + (j - 1), e.alto);
            for (int i = 0; i < 3; ++i) {
                const int columna = recortar(x + (i - 1), e.ancho);
                const double pixel = e.en(columna, fila, 0);
                gx += mascara_x[j][i] * pixel;
                gy += mascara_y[j][i] * pixel;
            }
        }
        s.poner(x, y, 0, redondear(std::sqrt(gx * gx + gy * gy)));
    }
}

}  // namespace

Imagen sobel_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("sobel necesita una imagen de un canal");
    Imagen s{e.ancho, e.alto, 1, std::vector<unsigned char>(e.datos.size())};
    for (int y = 0; y < e.alto; ++y) {
        sobel_fila(e, s, y);
    }
    return s;
}

Imagen sobel_paralelo(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("sobel necesita una imagen de un canal");
    Imagen s{e.ancho, e.alto, 1, std::vector<unsigned char>(e.datos.size())};
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        sobel_fila(e, s, y);
    }
    return s;
}

namespace {

struct alignas(64) HistogramaLocal {
    Histograma cuentas{};
};

using Tabla = std::array<unsigned char, 256>;

void transformar_fila(const Imagen& e, Imagen& s, const Tabla& tabla, int y) {
    const std::size_t inicio = static_cast<std::size_t>(y) * e.ancho;
    for (int x = 0; x < e.ancho; ++x) {
        s.datos[inicio + x] = tabla[e.datos[inicio + x]];
    }
}

Imagen aplicar_tabla(const Imagen& e, const Tabla& tabla, bool paralelo) {
    Imagen s{e.ancho, e.alto, 1, std::vector<unsigned char>(e.datos.size())};
    if (paralelo) {
        #pragma omp parallel for schedule(static)
        for (int y = 0; y < e.alto; ++y) {
            transformar_fila(e, s, tabla, y);
        }
    } else {
        for (int y = 0; y < e.alto; ++y) {
            transformar_fila(e, s, tabla, y);
        }
    }
    return s;
}

Imagen ecualizar(const Imagen& e, const Histograma& histograma, bool paralelo) {
    const auto primero = std::find_if(histograma.begin(), histograma.end(),
                                     [](std::uint64_t cuenta) { return cuenta != 0; });
    if (primero == histograma.end() || *primero == e.datos.size()) return e;

    const std::uint64_t minimo = *primero;
    const double rango = static_cast<double>(e.datos.size() - minimo);
    const std::size_t nivel_minimo = primero - histograma.begin();
    Tabla tabla{};
    std::uint64_t acumulado = 0;
    for (std::size_t nivel = nivel_minimo; nivel < tabla.size(); ++nivel) {
        acumulado += histograma[nivel];
        tabla[nivel] = redondear((acumulado - minimo) * 255.0 / rango);
    }
    return aplicar_tabla(e, tabla, paralelo);
}

}  // namespace

Histograma histograma_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("el histograma necesita una imagen de un canal");
    Histograma cuentas{};
    for (unsigned char pixel : e.datos) {
        ++cuentas[pixel];
    }
    return cuentas;
}

Histograma histograma_privado(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("el histograma necesita una imagen de un canal");
    std::vector<HistogramaLocal> por_hilo(omp_get_max_threads());
    #pragma omp parallel
    {
        Histograma& local = por_hilo[omp_get_thread_num()].cuentas;
        #pragma omp for schedule(static)
        for (int y = 0; y < e.alto; ++y) {
            const std::size_t inicio = static_cast<std::size_t>(y) * e.ancho;
            for (int x = 0; x < e.ancho; ++x) {
                ++local[e.datos[inicio + x]];
            }
        }
    }

    Histograma cuentas{};
    for (const HistogramaLocal& local : por_hilo) {
        for (std::size_t nivel = 0; nivel < cuentas.size(); ++nivel) {
            cuentas[nivel] += local.cuentas[nivel];
        }
    }
    return cuentas;
}

Histograma histograma_compartido(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("el histograma necesita una imagen de un canal");
    Histograma cuentas{};
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        const std::size_t inicio = static_cast<std::size_t>(y) * e.ancho;
        for (int x = 0; x < e.ancho; ++x) {
            const unsigned char pixel = e.datos[inicio + x];
            #pragma omp atomic update
            ++cuentas[pixel];
        }
    }
    return cuentas;
}

Imagen ecualizacion_secuencial(const Imagen& e) {
    return ecualizar(e, histograma_secuencial(e), false);
}

Imagen ecualizacion_paralelo(const Imagen& e) {
    return ecualizar(e, histograma_privado(e), true);
}

int umbral_otsu(const Histograma& histograma) {
    std::uint64_t total = 0;
    double suma_total = 0.0;
    int nivel_minimo = 255;
    for (int nivel = 0; nivel < 256; ++nivel) {
        const std::uint64_t cuenta = histograma[nivel];
        total += cuenta;
        suma_total += nivel * static_cast<double>(cuenta);
        if (cuenta != 0 && nivel_minimo == 255) nivel_minimo = nivel;
    }
    if (total == 0) return 0;

    // Para una imagen constante se usa su nivel, limitado al dominio [0, 254].
    int umbral = std::min(nivel_minimo, 254);
    double mejor = -1.0;
    std::uint64_t fondo = 0;
    double suma_fondo = 0.0;
    for (int t = 0; t < 255; ++t) {
        fondo += histograma[t];
        suma_fondo += t * static_cast<double>(histograma[t]);
        const std::uint64_t objeto = total - fondo;
        if (fondo == 0 || objeto == 0) continue;

        // Varianza entre clases multiplicada por N², que es común a cada t.
        const double diferencia = suma_fondo * total - suma_total * fondo;
        const double criterio = diferencia * diferencia / (static_cast<double>(fondo) * objeto);
        if (criterio > mejor) {
            mejor = criterio;
            umbral = t;
        }
    }
    return umbral;
}

namespace {

Imagen binarizar(const Imagen& e, int umbral, bool paralelo) {
    Tabla tabla{};
    std::fill(tabla.begin() + umbral + 1, tabla.end(), 255);
    return aplicar_tabla(e, tabla, paralelo);
}

}  // namespace

Imagen otsu_secuencial(const Imagen& e) {
    return binarizar(e, umbral_otsu(histograma_secuencial(e)), false);
}

Imagen otsu_paralelo(const Imagen& e) {
    return binarizar(e, umbral_otsu(histograma_privado(e)), true);
}
