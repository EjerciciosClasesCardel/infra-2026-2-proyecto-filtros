#include "filtros.hpp"

#include <cmath>
#include <stdexcept>
#include <string>
#include <vector>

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

// ---------------------------------------------------------------------------
// Desenfoque gaussiano
// ---------------------------------------------------------------------------

namespace {

// El núcleo binomial [1 4 6 4 1]/16. Sus pesos son potencias de dos sobre 16,
// así que se representan exactos en double y las sumas sobre bytes no
// pierden nada: la forma separable y la directa de 5x5 dan el mismo byte.
constexpr double K[5] = {1.0 / 16.0, 4.0 / 16.0, 6.0 / 16.0, 4.0 / 16.0, 1.0 / 16.0};

Imagen vacia_como(const Imagen& e, int canales) {
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = canales;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto * canales);
    return s;
}

std::size_t tam_fila(const Imagen& e) {
    return static_cast<std::size_t>(e.ancho) * e.canales;
}

// Pasada horizontal de una fila de la entrada: t recibe ancho*canales
// valores en coma flotante, sin redondear.
void pasada_horizontal(const Imagen& e, int y, double* t) {
    for (int x = 0; x < e.ancho; ++x) {
        for (int c = 0; c < e.canales; ++c) {
            double suma = 0.0;
            for (int i = -2; i <= 2; ++i) {
                suma += K[i + 2] * e.en(recortar(x + i, e.ancho), y, c);
            }
            t[static_cast<std::size_t>(x) * e.canales + c] = suma;
        }
    }
}

// Pasada vertical de la fila y: las cinco filas del intermedio que la
// vecindad necesita llegan ya recortadas al borde, de arriba hacia abajo.
void pasada_vertical(const double* const filas[5], std::size_t n, unsigned char* salida) {
    for (std::size_t k = 0; k < n; ++k) {
        double suma = 0.0;
        for (int j = 0; j < 5; ++j) suma += K[j] * filas[j][k];
        salida[k] = redondear(suma);
    }
}

// Las cinco filas del intermedio completo T que usa la fila y.
void filas_vecinas(const std::vector<double>& t, const Imagen& e, int y, const double* filas[5]) {
    for (int j = -2; j <= 2; ++j) {
        filas[j + 2] = &t[static_cast<std::size_t>(recortar(y + j, e.alto)) * tam_fila(e)];
    }
}

}  // namespace

Imagen gaussiano_secuencial(const Imagen& e) {
    Imagen s = vacia_como(e, e.canales);
    const std::size_t n = tam_fila(e);
    std::vector<double> t(n * e.alto);
    for (int y = 0; y < e.alto; ++y) pasada_horizontal(e, y, &t[y * n]);
    for (int y = 0; y < e.alto; ++y) {
        const double* filas[5];
        filas_vecinas(t, e, y, filas);
        pasada_vertical(filas, n, &s.datos[y * n]);
    }
    return s;
}

Imagen gaussiano_dos_pasadas_paralelo(const Imagen& e) {
    Imagen s = vacia_como(e, e.canales);
    const std::size_t n = tam_fila(e);
    std::vector<double> t(n * e.alto);
    // Las dos pasadas se reparten por filas. Entre una y otra hay una
    // barrera implícita: la vertical de la fila y lee filas del intermedio
    // que pudo haber escrito otro hilo. El intermedio completo ocupa
    // ancho*alto*canales doubles (128 MB en 4096x4096 gris): se escribe
    // entero a memoria principal y se vuelve a leer entero.
    #pragma omp parallel
    {
        #pragma omp for schedule(static)
        for (int y = 0; y < e.alto; ++y) pasada_horizontal(e, y, &t[y * n]);
        #pragma omp for schedule(static)
        for (int y = 0; y < e.alto; ++y) {
            const double* filas[5];
            filas_vecinas(t, e, y, filas);
            pasada_vertical(filas, n, &s.datos[y * n]);
        }
    }
    return s;
}

Imagen gaussiano_paralelo(const Imagen& e) {
    Imagen s = vacia_como(e, e.canales);
    const std::size_t n = tam_fila(e);
    // Optimización de localidad: las dos pasadas fusionadas. Cada hilo
    // guarda solo las cinco filas del intermedio que la pasada vertical
    // necesita, en un anillo de 5*n doubles (160 KB en 4096 gris) que cabe
    // en su L2. Al bajar una fila se calcula una sola fila horizontal nueva
    // y se pisa la más vieja. El intermedio nunca sale de la caché.
    #pragma omp parallel
    {
        std::vector<double> anillo(5 * n);
        // La fila lógica y del intermedio (sin recortar) vive en la ranura
        // y mod 5; su contenido es la pasada horizontal de recortar(y).
        auto ranura = [&](int y) { return &anillo[static_cast<std::size_t>(((y % 5) + 5) % 5) * n]; };
        auto calcular = [&](int y) { pasada_horizontal(e, recortar(y, e.alto), ranura(y)); };
        int siguiente = -1;  // la fila que este hilo espera procesar
        // Con schedule(static) cada hilo recibe una banda contigua: el
        // anillo se llena entero al comienzo de la banda (cuatro filas de
        // más por hilo) y después avanza de a una.
        #pragma omp for schedule(static)
        for (int y = 0; y < e.alto; ++y) {
            if (y != siguiente) {
                for (int j = -2; j <= 2; ++j) calcular(y + j);
            } else {
                calcular(y + 2);
            }
            siguiente = y + 1;
            const double* filas[5];
            for (int j = -2; j <= 2; ++j) filas[j + 2] = ranura(y + j);
            pasada_vertical(filas, n, &s.datos[y * n]);
        }
    }
    return s;
}

namespace {

void gaussiano_directo_fila(const Imagen& e, int y, Imagen& s) {
    for (int x = 0; x < e.ancho; ++x) {
        for (int c = 0; c < e.canales; ++c) {
            double suma = 0.0;
            for (int j = -2; j <= 2; ++j) {
                const int fila = recortar(y + j, e.alto);
                for (int i = -2; i <= 2; ++i) {
                    suma += K[j + 2] * K[i + 2] * e.en(recortar(x + i, e.ancho), fila, c);
                }
            }
            s.poner(x, y, c, redondear(suma));
        }
    }
}

}  // namespace

Imagen gaussiano_directo_secuencial(const Imagen& e) {
    Imagen s = vacia_como(e, e.canales);
    for (int y = 0; y < e.alto; ++y) gaussiano_directo_fila(e, y, s);
    return s;
}

Imagen gaussiano_directo_paralelo(const Imagen& e) {
    Imagen s = vacia_como(e, e.canales);
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) gaussiano_directo_fila(e, y, s);
    return s;
}

// ---------------------------------------------------------------------------
// Sobel
// ---------------------------------------------------------------------------

namespace {

void exigir_un_canal(const Imagen& e, const char* filtro) {
    if (e.canales != 1) {
        throw std::runtime_error(std::string(filtro) + " espera una imagen de un canal");
    }
}

// gx y gy salen del mismo recorrido de la vecindad de 3x3: cada uno de los
// nueve píxeles se lee una sola vez y aporta a las dos máscaras.
void sobel_fila(const Imagen& e, int y, Imagen& s) {
    const int arriba = recortar(y - 1, e.alto);
    const int abajo = recortar(y + 1, e.alto);
    for (int x = 0; x < e.ancho; ++x) {
        const int izq = recortar(x - 1, e.ancho);
        const int der = recortar(x + 1, e.ancho);
        const double a = e.en(izq, arriba, 0), b = e.en(x, arriba, 0), c = e.en(der, arriba, 0);
        const double d = e.en(izq, y, 0), f = e.en(der, y, 0);
        const double g = e.en(izq, abajo, 0), h = e.en(x, abajo, 0), i = e.en(der, abajo, 0);
        const double gx = (c + 2.0 * f + i) - (a + 2.0 * d + g);
        const double gy = (g + 2.0 * h + i) - (a + 2.0 * b + c);
        s.poner(x, y, 0, redondear(std::sqrt(gx * gx + gy * gy)));
    }
}

}  // namespace

Imagen sobel_secuencial(const Imagen& e) {
    exigir_un_canal(e, "sobel");
    Imagen s = vacia_como(e, 1);
    for (int y = 0; y < e.alto; ++y) sobel_fila(e, y, s);
    return s;
}

Imagen sobel_paralelo(const Imagen& e) {
    exigir_un_canal(e, "sobel");
    Imagen s = vacia_como(e, 1);
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) sobel_fila(e, y, s);
    return s;
}

// ---------------------------------------------------------------------------
// Histograma, ecualización y Otsu
// ---------------------------------------------------------------------------

Histograma histograma_secuencial(const Imagen& e) {
    exigir_un_canal(e, "histograma");
    Histograma h{};
    for (unsigned char v : e.datos) ++h[v];
    return h;
}

Histograma histograma_compartido(const Imagen& e) {
    exigir_un_canal(e, "histograma");
    Histograma h{};
    const long long n = static_cast<long long>(e.datos.size());
    // La versión ingenua: todos los hilos sobre los mismos 256 contadores.
    // atomic la hace correcta, pero cada incremento pelea por la línea de
    // caché del contador con los demás hilos.
    #pragma omp parallel for schedule(static)
    for (long long k = 0; k < n; ++k) {
        #pragma omp atomic
        ++h[e.datos[k]];
    }
    return h;
}

Histograma histograma_privado(const Imagen& e) {
    exigir_un_canal(e, "histograma");
    Histograma h{};
    const long long n = static_cast<long long>(e.datos.size());
    #pragma omp parallel
    {
        // Cada hilo cuenta en su propio arreglo, que vive en su pila: ningún
        // otro hilo escribe en esas líneas de caché, así que no hay
        // contención ni false sharing durante el recorrido.
        Histograma local{};
        #pragma omp for schedule(static) nowait
        for (long long k = 0; k < n; ++k) ++local[e.datos[k]];
        // La suma final son 256 sumas por hilo: despreciable frente al
        // recorrido. Como es entera, el orden de los hilos no cambia nada.
        #pragma omp critical
        for (int v = 0; v < 256; ++v) h[v] += local[v];
    }
    return h;
}

int umbral_otsu(const Histograma& h, long long total) {
    long long suma_total = 0;
    for (int v = 0; v < 256; ++v) suma_total += static_cast<long long>(v) * h[v];

    long long n0 = 0;  // píxeles con nivel <= t
    long long s0 = 0;  // suma de sus niveles
    double mejor = -1.0;
    int t_mejor = 0;
    for (int t = 0; t < 255; ++t) {
        n0 += h[t];
        s0 += static_cast<long long>(t) * h[t];
        const long long n1 = total - n0;
        if (n0 == 0 || n1 == 0) continue;  // una clase vacía no separa nada
        const double w0 = static_cast<double>(n0) / static_cast<double>(total);
        const double w1 = 1.0 - w0;
        const double mu0 = static_cast<double>(s0) / static_cast<double>(n0);
        const double mu1 = static_cast<double>(suma_total - s0) / static_cast<double>(n1);
        const double varianza = w0 * w1 * (mu0 - mu1) * (mu0 - mu1);
        // Estrictamente mayor: ante un empate se queda el primer umbral.
        if (varianza > mejor) {
            mejor = varianza;
            t_mejor = t;
        }
    }
    return t_mejor;
}

namespace {

// La tabla que lleva cada nivel a su nivel ecualizado. Si la imagen tiene un
// solo nivel, N - cmin es cero y la ecualización no está definida: se deja
// la imagen como está.
std::array<unsigned char, 256> tabla_ecualizacion(const Histograma& h, long long total) {
    std::array<unsigned char, 256> tabla{};
    long long acumulado = 0;
    long long cmin = 0;
    for (int v = 0; v < 256; ++v) {
        acumulado += h[v];
        if (cmin == 0 && acumulado > 0) cmin = acumulado;
        if (total == cmin) {
            tabla[v] = static_cast<unsigned char>(v);
        } else {
            const double r = static_cast<double>(acumulado - cmin) /
                             static_cast<double>(total - cmin) * 255.0;
            tabla[v] = redondear(r);
        }
    }
    return tabla;
}

std::array<unsigned char, 256> tabla_otsu(int umbral) {
    std::array<unsigned char, 256> tabla{};
    for (int v = 0; v < 256; ++v) tabla[v] = v <= umbral ? 0 : 255;
    return tabla;
}

Imagen con_tabla_secuencial(const Imagen& e, const std::array<unsigned char, 256>& tabla) {
    Imagen s = vacia_como(e, 1);
    for (std::size_t k = 0; k < e.datos.size(); ++k) s.datos[k] = tabla[e.datos[k]];
    return s;
}

Imagen con_tabla_paralelo(const Imagen& e, const std::array<unsigned char, 256>& tabla) {
    Imagen s = vacia_como(e, 1);
    const long long n = static_cast<long long>(e.datos.size());
    #pragma omp parallel for schedule(static)
    for (long long k = 0; k < n; ++k) s.datos[k] = tabla[e.datos[k]];
    return s;
}

long long total_pixeles(const Imagen& e) {
    return static_cast<long long>(e.ancho) * e.alto;
}

}  // namespace

Imagen ecualizar_secuencial(const Imagen& e) {
    const Histograma h = histograma_secuencial(e);
    return con_tabla_secuencial(e, tabla_ecualizacion(h, total_pixeles(e)));
}

Imagen ecualizar_paralelo(const Imagen& e) {
    const Histograma h = histograma_privado(e);
    return con_tabla_paralelo(e, tabla_ecualizacion(h, total_pixeles(e)));
}

Imagen otsu_secuencial(const Imagen& e) {
    const Histograma h = histograma_secuencial(e);
    return con_tabla_secuencial(e, tabla_otsu(umbral_otsu(h, total_pixeles(e))));
}

Imagen otsu_paralelo(const Imagen& e) {
    const Histograma h = histograma_privado(e);
    // El barrido de los umbrales queda secuencial: cuesta 255 iteraciones
    // frente a los W*H píxeles del histograma y de la binarización.
    return con_tabla_paralelo(e, tabla_otsu(umbral_otsu(h, total_pixeles(e))));
}

// ---------------------------------------------------------------------------

Imagen aplicar_filtro(const std::string& filtro, const Imagen& entrada, bool secuencial) {
    if (filtro == "gris") return secuencial ? gris_secuencial(entrada) : gris_paralelo(entrada);
    if (filtro == "caja") return secuencial ? caja_secuencial(entrada) : caja_paralelo(entrada);
    if (filtro == "gaussiano") {
        return secuencial ? gaussiano_secuencial(entrada) : gaussiano_paralelo(entrada);
    }
    if (filtro == "gaussiano_base") {
        return secuencial ? gaussiano_secuencial(entrada) : gaussiano_dos_pasadas_paralelo(entrada);
    }
    if (filtro == "gaussiano5x5") {
        return secuencial ? gaussiano_directo_secuencial(entrada) : gaussiano_directo_paralelo(entrada);
    }
    if (filtro == "sobel") return secuencial ? sobel_secuencial(entrada) : sobel_paralelo(entrada);
    if (filtro == "ecualizar") {
        return secuencial ? ecualizar_secuencial(entrada) : ecualizar_paralelo(entrada);
    }
    if (filtro == "otsu") return secuencial ? otsu_secuencial(entrada) : otsu_paralelo(entrada);
    throw std::runtime_error("filtro desconocido: " + filtro);
}
