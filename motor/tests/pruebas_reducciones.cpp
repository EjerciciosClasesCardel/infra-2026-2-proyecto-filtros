// Pruebas de correccion de las reducciones: histograma, ecualizacion y Otsu.
// Comprueba (1) resultados calculados a mano sobre una imagen pequena y
// (2) que las versiones paralelas dan EXACTAMENTE lo mismo que la secuencial
// con 1, 2, 4 y 8 hilos. Termina con codigo 0 si todo pasa y 1 si algo falla.
#include "filtros.hpp"

#include <omp.h>

#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

int fallos = 0;

void comprobar(bool condicion, const std::string& nombre) {
    if (condicion) {
        std::cout << "  ok     " << nombre << "\n";
    } else {
        std::cout << "  FALLO  " << nombre << "\n";
        ++fallos;
    }
}

Imagen gris(int ancho, int alto, const std::vector<unsigned char>& datos) {
    Imagen e;
    e.ancho = ancho;
    e.alto = alto;
    e.canales = 1;
    e.datos = datos;
    return e;
}

bool iguales(const Imagen& a, const Imagen& b) {
    return a.ancho == b.ancho && a.alto == b.alto && a.canales == b.canales &&
           a.datos == b.datos;
}

// Imagen pseudoaleatoria y reproducible (siempre la misma), de tamano impar
// a proposito: asi las filas no se reparten parejo entre los hilos.
Imagen aleatoria(int ancho, int alto) {
    Imagen e = gris(ancho, alto, {});
    e.datos.resize(static_cast<std::size_t>(ancho) * alto);
    std::uint32_t estado = 12345u;
    for (unsigned char& p : e.datos) {
        estado = estado * 1664525u + 1013904223u;
        p = static_cast<unsigned char>(estado >> 24);
    }
    return e;
}

}  // namespace

int main() {
    // Imagen de 4x4 con cuatro niveles (100, 120, 140, 150), cuatro pixeles cada uno.
    const Imagen chica = gris(4, 4, {100, 100, 120, 120,
                                     100, 100, 120, 120,
                                     150, 150, 140, 140,
                                     150, 150, 140, 140});

    std::cout << "Valores calculados a mano (imagen de 4x4)\n";
    {
        const Histograma h = histograma_secuencial(chica);
        bool bien = true;
        for (int v = 0; v < 256; ++v) {
            const bool esperado_cuatro = (v == 100 || v == 120 || v == 140 || v == 150);
            if (h[v] != (esperado_cuatro ? 4u : 0u)) bien = false;
        }
        comprobar(bien, "histograma: cuatro pixeles en 100, 120, 140 y 150, cero en el resto");
    }
    comprobar(ecualizar_secuencial(chica).datos ==
                  std::vector<unsigned char>({0, 0, 85, 85, 0, 0, 85, 85,
                                              255, 255, 170, 170, 255, 255, 170, 170}),
              "ecualizar: los cuatro niveles pasan a 0, 85, 170 y 255");
    comprobar(otsu_secuencial(chica).datos ==
                  std::vector<unsigned char>({0, 0, 0, 0, 0, 0, 0, 0,
                                              255, 255, 255, 255, 255, 255, 255, 255}),
              "otsu: oscuros (100, 120) a 0 y claros (140, 150) a 255");

    std::cout << "Casos limite\n";
    {
        const Imagen lisa = gris(5, 3, std::vector<unsigned char>(15, 77));
        comprobar(iguales(ecualizar_secuencial(lisa), lisa),
                  "ecualizar: una imagen de un solo tono se devuelve sin cambios");
        comprobar(iguales(ecualizar_paralelo(lisa), lisa),
                  "ecualizar paralelo: una imagen de un solo tono se devuelve sin cambios");
        comprobar(iguales(otsu_secuencial(lisa), otsu_paralelo(lisa)),
                  "otsu: imagen de un solo tono, secuencial igual a paralelo");
        Imagen color;
        color.ancho = 2;
        color.alto = 2;
        color.canales = 3;
        color.datos.assign(12, 0);
        bool lanzo = false;
        try {
            histograma_secuencial(color);
        } catch (const std::runtime_error&) {
            lanzo = true;
        }
        comprobar(lanzo, "histograma: rechaza una imagen de tres canales");
    }

    std::cout << "Paralelo identico al secuencial (imagen de 257x131)\n";
    const Imagen grande = aleatoria(257, 131);
    const Histograma h_seq = histograma_secuencial(grande);
    const Imagen eq_seq = ecualizar_secuencial(grande);
    const Imagen ot_seq = otsu_secuencial(grande);
    for (int hilos : {1, 2, 4, 8}) {
        omp_set_num_threads(hilos);
        const std::string con = " con " + std::to_string(hilos) + " hilos";
        comprobar(histograma_paralelo_atomic(grande) == h_seq, "histograma compartido (atomic)" + con);
        comprobar(histograma_paralelo_sin_relleno(grande) == h_seq, "histograma privado sin relleno" + con);
        comprobar(histograma_paralelo(grande) == h_seq, "histograma privado con relleno" + con);
        comprobar(iguales(ecualizar_paralelo(grande), eq_seq), "ecualizar" + con);
        comprobar(iguales(otsu_paralelo(grande), ot_seq), "otsu" + con);
    }

    std::cout << (fallos == 0 ? "\nTodas las pruebas pasaron\n" : "\nHay pruebas que fallaron\n");
    return fallos == 0 ? 0 : 1;
}