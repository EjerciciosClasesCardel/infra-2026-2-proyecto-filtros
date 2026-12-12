// Mide un filtro o la cadena del servicio sobre una imagen ya cargada. El
// cronómetro rodea solo el procesamiento: la lectura y la escritura del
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

Imagen aplicar(const std::string& filtro, const Imagen& entrada, bool secuencial) {
    if (filtro == "gris,gaussiano,sobel,otsu") {
        Imagen salida = secuencial ? gris_secuencial(entrada) : gris_paralelo(entrada);
        salida = secuencial ? gaussiano_secuencial(salida) : gaussiano_paralelo(salida);
        salida = secuencial ? sobel_secuencial(salida) : sobel_paralelo(salida);
        return secuencial ? otsu_secuencial(salida) : otsu_paralelo(salida);
    }
    if (filtro == "gris") return secuencial ? gris_secuencial(entrada) : gris_paralelo(entrada);
    if (filtro == "caja") return secuencial ? caja_secuencial(entrada) : caja_paralelo(entrada);
    if (filtro == "gaussiano") {
        return secuencial ? gaussiano_secuencial(entrada) : gaussiano_paralelo(entrada);
    }
    if (filtro == "gaussiano-directo") return gaussiano_directo(entrada);
    if (filtro == "sobel") return secuencial ? sobel_secuencial(entrada) : sobel_paralelo(entrada);
    if (filtro == "ecualizacion") {
        return secuencial ? ecualizacion_secuencial(entrada) : ecualizacion_paralelo(entrada);
    }
    if (filtro == "otsu") return secuencial ? otsu_secuencial(entrada) : otsu_paralelo(entrada);
    throw std::runtime_error("filtro desconocido: " + filtro);
}

double medir_ms(const std::string& filtro, const Imagen& entrada, bool secuencial,
                const Histograma& referencia) {
    if (filtro == "histograma-privado" || filtro == "histograma-compartido") {
        const double inicio = omp_get_wtime();
        const Histograma histograma = filtro == "histograma-privado"
                                          ? histograma_privado(entrada)
                                          : histograma_compartido(entrada);
        const double ms = (omp_get_wtime() - inicio) * 1000.0;
        if (histograma != referencia) throw std::runtime_error("el histograma difiere del secuencial");
        return ms;
    }
    if (filtro == "barrido-otsu") {
        // Promediar un lote de barridos reduce el peso de la lectura del reloj.
        constexpr int barridos = 10000;
        int suma = 0;
        const double inicio = omp_get_wtime();
        for (int i = 0; i < barridos; ++i) {
            suma += umbral_otsu(referencia);
        }
        const double ms = (omp_get_wtime() - inicio) * 1000.0 / barridos;
        if (suma != barridos * umbral_otsu(referencia)) throw std::runtime_error("umbral inestable");
        return ms;
    }

    const double inicio = omp_get_wtime();
    const Imagen salida = aplicar(filtro, entrada, secuencial);
    const double ms = (omp_get_wtime() - inicio) * 1000.0;
    if (salida.datos.empty()) throw std::runtime_error("el filtro devolvió una imagen vacía");
    return ms;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) {
        std::cerr << "uso: arnes <filtro> <imagen> [repeticiones] [--secuencial]"
                     " [--encabezado]\n"
                     "  cadena del servicio: gris,gaussiano,sobel,otsu\n"
                     "  mediciones sobre PGM: histograma-privado, histograma-compartido, barrido-otsu\n";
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
        const Imagen entrada = leer(ruta);
        if (secuencial) omp_set_num_threads(1);
        const bool barrido = filtro == "barrido-otsu";
        const bool medir_histograma = filtro == "histograma-privado" || filtro == "histograma-compartido";
        const Histograma referencia = barrido || medir_histograma ? histograma_secuencial(entrada) : Histograma{};
        const int hilos = (barrido || filtro == "gaussiano-directo") ? 1 : omp_get_max_threads();
        if (encabezado) std::cout << "filtro,hilos,repeticion,milisegundos\n";

        std::vector<double> medidas;
        for (int r = 1; r <= repeticiones; ++r) {
            const double ms = medir_ms(filtro, entrada, secuencial, referencia);
            medidas.push_back(ms);
            if (filtro.find(',') != std::string::npos) {
                std::cout << '"' << filtro << '"';
            } else {
                std::cout << filtro;
            }
            std::cout << "," << hilos << "," << r << "," << ms << "\n";
        }

        // Se excluye la corrida inicial de calentamiento del resumen.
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
