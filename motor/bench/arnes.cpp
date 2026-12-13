// Mide cuánto tarda un filtro sobre una imagen ya cargada en memoria. El
// cronómetro rodea solo la llamada al filtro: la lectura, la escritura del
// archivo y la conversión previa a grises quedan fuera.
//
// El número de hilos es el que fije OMP_NUM_THREADS en el entorno, y viaja
// en la salida para que cada fila diga con cuántos se tomó.
//
// Filtros que acepta:
//   gris, caja                      sobre la imagen de color tal como llega
//   gaussiano, gaussiano_directo,
//   gaussiano_bloques, sobel, otsu,
//   ecualizar                       sobre la imagen en grises
//   histograma_atomic,
//   histograma_sin_relleno,
//   histograma_con_relleno          sobre la imagen en grises
//   cadena                          gris,gaussiano,sobel,otsu completa, sobre
//                                   la imagen de color (es la del servicio)
//
// Los filtros que necesitan un canal reciben la imagen ya convertida a grises
// con gris_secuencial, que es lo que reciben dentro de la cadena. Esa
// conversión se hace una vez, antes de cronometrar.
#include "filtros.hpp"
#include "imagen.hpp"

#include <omp.h>

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

bool necesita_grises(const std::string& filtro) {
    return filtro != "gris" && filtro != "caja" && filtro != "cadena";
}

// Un valor que depende del resultado, para que el compilador no pueda
// eliminar la llamada al filtro.
std::uint64_t huella(const Imagen& s) {
    if (s.datos.empty()) throw std::runtime_error("el filtro devolvió una imagen vacía");
    return s.datos.size() + s.datos[s.datos.size() / 2];
}

std::uint64_t huella(const Histograma& h) {
    std::uint64_t suma = 0;
    for (std::size_t v = 0; v < h.size(); ++v) suma += h[v] * (v + 1);
    return suma;
}

std::uint64_t ejecutar(const std::string& filtro, const Imagen& entrada, bool secuencial) {
    if (filtro == "gris") return huella(secuencial ? gris_secuencial(entrada) : gris_paralelo(entrada));
    if (filtro == "caja") return huella(secuencial ? caja_secuencial(entrada) : caja_paralelo(entrada));
    if (filtro == "gaussiano") {
        return huella(secuencial ? gaussiano_secuencial(entrada) : gaussiano_paralelo(entrada));
    }
    if (filtro == "gaussiano_directo") {
        return huella(secuencial ? gaussiano_directo_secuencial(entrada)
                                 : gaussiano_directo_paralelo(entrada));
    }
    if (filtro == "gaussiano_bloques") {
        return huella(secuencial ? gaussiano_secuencial(entrada) : gaussiano_bloques_paralelo(entrada));
    }
    if (filtro == "sobel") return huella(secuencial ? sobel_secuencial(entrada) : sobel_paralelo(entrada));
    if (filtro == "otsu") return huella(secuencial ? otsu_secuencial(entrada) : otsu_paralelo(entrada));
    if (filtro == "ecualizar") {
        return huella(secuencial ? ecualizar_secuencial(entrada) : ecualizar_paralelo(entrada));
    }
    if (filtro == "histograma_atomic") {
        return huella(secuencial ? histograma_secuencial(entrada) : histograma_paralelo_atomic(entrada));
    }
    if (filtro == "histograma_sin_relleno") {
        return huella(secuencial ? histograma_secuencial(entrada)
                                 : histograma_paralelo_sin_relleno(entrada));
    }
    if (filtro == "histograma_con_relleno") {
        return huella(secuencial ? histograma_secuencial(entrada) : histograma_paralelo(entrada));
    }
    if (filtro == "cadena") {
        // gris -> gaussiano -> sobel -> otsu, como en el servicio.
        if (secuencial) {
            return huella(otsu_secuencial(sobel_secuencial(gaussiano_secuencial(gris_secuencial(entrada)))));
        }
        return huella(otsu_paralelo(sobel_paralelo(gaussiano_paralelo(gris_paralelo(entrada)))));
    }
    throw std::runtime_error("filtro desconocido: " + filtro);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) {
        std::cerr << "uso: arnes <filtro> <imagen> [repeticiones] [--secuencial]"
                     " [--encabezado]\n";
        return 2;
    }
    const std::string filtro = argv[1];
    const std::string ruta = argv[2];
    int repeticiones = 5;
    bool secuencial = false;
    bool encabezado = false;
    for (int i = 3; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "--secuencial") {
            secuencial = true;
        } else if (arg == "--encabezado") {
            encabezado = true;
        } else {
            repeticiones = std::atoi(arg.c_str());
        }
    }
    if (repeticiones < 1) {
        std::cerr << "arnes: repeticiones tiene que ser al menos 1\n";
        return 2;
    }

    try {
        Imagen entrada = leer(ruta);
        if (necesita_grises(filtro) && entrada.canales == 3) entrada = gris_secuencial(entrada);

        const int hilos = secuencial ? 1 : omp_get_max_threads();
        if (encabezado) std::cout << "filtro,hilos,repeticion,milisegundos\n";

        std::vector<double> medidas;
        std::uint64_t acumulado = 0;
        for (int r = 1; r <= repeticiones; ++r) {
            const double inicio = omp_get_wtime();
            acumulado += ejecutar(filtro, entrada, secuencial);
            const double ms = (omp_get_wtime() - inicio) * 1000.0;
            medidas.push_back(ms);
            std::cout << filtro << "," << hilos << "," << r << "," << ms << "\n";
        }
        if (acumulado == 0) std::cerr << "arnes: huella nula\n";

        // La primera corrida paga la primera lectura de la imagen desde
        // memoria principal, así que el resumen la deja fuera.
        if (medidas.size() > 1) {
            std::vector<double> utiles(medidas.begin() + 1, medidas.end());
            std::sort(utiles.begin(), utiles.end());
            const std::size_t mitad = utiles.size() / 2;
            const double mediana = utiles.size() % 2 == 1
                                       ? utiles[mitad]
                                       : (utiles[mitad - 1] + utiles[mitad]) / 2.0;
            std::cerr << filtro << " con " << hilos << (hilos == 1 ? " hilo" : " hilos")
                      << ": mediana " << mediana << " ms sobre " << utiles.size()
                      << " corridas\n";
        }
    } catch (const std::exception& error) {
        std::cerr << "arnes: " << error.what() << "\n";
        return 1;
    }
    return 0;
}
