// Mide cuánto tarda un filtro sobre una imagen ya cargada en memoria. El
// cronómetro rodea solo la llamada al filtro: la lectura y la escritura del
// archivo quedan fuera.
//
// El número de hilos es el que fije OMP_NUM_THREADS en el entorno, y viaja
// en la salida para que cada fila diga con cuántos se tomó.
#include "filtros.hpp"
#include "imagen.hpp"

#include <omp.h>

#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

// Los filtros nuevos se miden sobre la imagen en grises, que es lo que
// reciben dentro de la cadena del lote. La conversión ocurre antes de
// cronometrar.
bool mide_sobre_grises(const std::string& filtro) {
    return filtro != "gris" && filtro != "caja" && filtro != "cadena";
}

const char* const CADENA[] = {"gris", "gaussiano", "sobel", "otsu"};

// Corre una vez lo que se mide y devuelve un número que depende del
// resultado, para que el compilador no pueda eliminar la llamada.
long long correr(const std::string& filtro, const Imagen& entrada, bool secuencial) {
    if (filtro == "cadena") {
        Imagen img = entrada;
        for (const char* f : CADENA) img = aplicar_filtro(f, img, secuencial);
        return static_cast<long long>(img.datos.size());
    }
    if (filtro == "histograma" || filtro == "histograma_privado" ||
        filtro == "histograma_compartido") {
        Histograma h;
        if (filtro == "histograma_compartido") {
            h = histograma_compartido(entrada);
        } else if (filtro == "histograma_privado") {
            h = histograma_privado(entrada);
        } else {
            h = secuencial ? histograma_secuencial(entrada) : histograma_privado(entrada);
        }
        long long total = 0;
        for (long long c : h) total += c;
        return total;
    }
    if (filtro == "barrido_otsu") {
        static const Histograma h = histograma_secuencial(entrada);
        return umbral_otsu(h, static_cast<long long>(entrada.datos.size())) + 1;
    }
    return static_cast<long long>(aplicar_filtro(filtro, entrada, secuencial).datos.size());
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
        if (mide_sobre_grises(filtro) && entrada.canales == 3) entrada = gris_secuencial(entrada);
        const int hilos = secuencial ? 1 : omp_get_max_threads();
        if (encabezado) std::cout << "filtro,hilos,repeticion,milisegundos\n";

        std::vector<double> medidas;
        for (int r = 1; r <= repeticiones; ++r) {
            const double inicio = omp_get_wtime();
            const long long resultado = correr(filtro, entrada, secuencial);
            const double ms = (omp_get_wtime() - inicio) * 1000.0;
            if (resultado == 0) throw std::runtime_error("el filtro devolvió un resultado vacío");
            medidas.push_back(ms);
            std::cout << filtro << "," << hilos << "," << r << "," << ms << "\n";
        }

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
