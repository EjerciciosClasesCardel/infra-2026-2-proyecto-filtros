#include "filtros.hpp"
#include "imagen.hpp"
#include <omp.h>
#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

// Esta función recibe el nombre de la versión y la ejecuta
Histograma aplicar_histograma(const std::string& version, const Imagen& entrada) {
    if (version == "atomic") return histograma_paralelo_atomic(entrada);
    if (version == "sin_relleno") return histograma_paralelo_sin_relleno(entrada);
    if (version == "con_relleno") return histograma_paralelo(entrada);
    if (version == "secuencial") return histograma_secuencial(entrada);
    throw std::runtime_error("version desconocida: " + version);
}

int main(int argc, char** argv) {
    if (argc < 3) {
        std::cerr << "uso: arnes_histograma <version> <imagen> [repeticiones]\n";
        std::cerr << "  version: atomic, sin_relleno, con_relleno, secuencial\n";
        return 2;
    }
    const std::string version = argv[1];
    const std::string ruta = argv[2];
    int repeticiones = 5;
    if (argc > 3) repeticiones = std::atoi(argv[3]);

    try {
        Imagen entrada = leer(ruta);
        // El histograma necesita 1 solo canal. Si la imagen es PPM (color), la pasamos a gris.
        if (entrada.canales == 3) {
            entrada = gris_secuencial(entrada);
        }

        const int hilos = omp_get_max_threads();
        std::cout << "version,hilos,repeticion,milisegundos\n";

        std::vector<double> medidas;
        for (int r = 1; r <= repeticiones; ++r) {
            const double inicio = omp_get_wtime();
            const Histograma h = aplicar_histograma(version, entrada);
            const double ms = (omp_get_wtime() - inicio) * 1000.0;
            
            // Evitamos que el compilador elimine la llamada
            if (h[0] == 999999) std::cerr << "algo raro\n"; 
            
            medidas.push_back(ms);
            std::cout << version << "," << hilos << "," << r << "," << ms << "\n";
        }

        // Calcular la mediana (descartando la primera corrida)
        if (medidas.size() > 1) {
            std::vector<double> utiles(medidas.begin() + 1, medidas.end());
            std::sort(utiles.begin(), utiles.end());
            const std::size_t mitad = utiles.size() / 2;
            const double mediana = utiles.size() % 2 == 1
                                       ? utiles[mitad]
                                       : (utiles[mitad - 1] + utiles[mitad]) / 2.0;
            std::cerr << version << " con " << hilos << " hilos: mediana " << mediana << " ms\n";
        }
    } catch (const std::exception& error) {
        std::cerr << "arnes_histograma: " << error.what() << "\n";
        return 1;
    }
    return 0;
}