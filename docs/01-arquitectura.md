# Arquitectura del Servicio

El servicio está compuesto por tres componentes principales que se comunican mediante HTTP y comparten un volumen de almacenamiento. La arquitectura permite escalar horizontalmente el componente de cómputo sin modificar el código del componente que reparte el trabajo.

## 1. Componentes

*   **Trabajador (`trabajador/`):** Contenedor que aloja el motor en C++ y una capa delgada en Python (usando `ThreadingHTTPServer`, con un solo motor en ejecución a la vez por réplica). Recibe peticiones HTTP con la imagen, invoca al binario del motor y devuelve la imagen procesada. Es el componente que se replica.
*   **Despachador (`despachador/`):** Programa en Python que lee el lote de imágenes desde el almacenamiento, envía peticiones concurrentes (usando `concurrent.futures` y la librería estándar `urllib`) a los trabajadores, recoge las salidas, las escribe en disco y calcula el *throughput*.
*   **Almacenamiento (`/datos`):** Volumen que contiene las carpetas `entrada/` y `salida/`. **Solo el despachador monta este volumen**. Los trabajadores no tocan el disco compartido, lo que permite replicarlos sin necesidad de sistemas de archivos distribuidos ni coordinación de estado.

## 2. Diagrama de componentes

```mermaid
flowchart LR
    subgraph Almacenamiento
        A[entrada/] --> B[salida/]
    end

    D[Despachador\nPython] -- Lee y escribe --> Almacenamiento
    
    D -- "HTTP POST /procesar" --> S["Red Interna (Docker Compose / Kubernetes Service)"]
    
    S --> T1["Trabajador 1 (Python + Motor C++)"]
    S -.-> T2["Trabajador 2 (Réplica)"]
    S -.-> TN["Trabajador N (Réplica)"]
```

## 3. Contrato HTTP del Trabajador

El trabajador expone tres rutas principales con los siguientes códigos de estado:

*   **`POST /procesar?filtros=<cadena>`**:
    *   **Entrada:** Recibe la imagen en el cuerpo de la petición en formato crudo (`Content-Type: application/octet-stream`).
    *   **Salida (200 OK):** Devuelve la imagen resultante en crudo. Incluye las cabeceras personalizadas `X-Tiempo-Ms` (tiempo que tardó el motor C++) y `X-Hilos` (número de hilos con los que corrió).
    *   **Error (400 Bad Request):** Se devuelve si la cadena de filtros contiene un filtro desconocido o si la secuencia de filtros es inválida para el número de canales de la imagen (ej. aplicar Sobel a una imagen de color).
    *   **Error (500 Internal Server Error):** Se devuelve si ocurre un fallo inesperado durante la ejecución del motor o la lectura/escritura de archivos temporales.

*   **`GET /healthz`**: 
    *   **Salida (200 OK):** Responde si el proceso de Python está vivo. Se usa como sonda de *liveness*.

*   **`GET /readyz`**:
    *   **Salida (200 OK):** Responde si el binario del motor está presente y responde (se ejecuta sin argumentos y se espera el código 2). Se usa como sonda de *readiness*.
    *   **Error (503 Service Unavailable):** Responde si el binario no existe o no responde.

## 4. Decisiones de diseño

*   **¿Cómo reparte el despachador?** El despachador no conoce las direcciones IP de los trabajadores ni cuántos hay. Siempre envía las peticiones a la URL `http://trabajador:8000`. La resolución de este nombre y el balanceo de carga lo hacen la red interna de Docker Compose (en local) o el Service (ClusterIP) de Kubernetes. Para las mediciones locales, el despachador utiliza la resolución DNS del socket para detectar cuántas réplicas hay activas. En Kubernetes el Service resuelve a una sola IP, así que el número llega en la variable `TRABAJADORES`.
*   **¿Por qué las imágenes viajan en crudo (raw) y no en JSON con base64?** Las imágenes son archivos binarios de varios megabytes. Codificarlas en base64 aumenta su tamaño en un 33% y consume CPU en la conversión. Enviarlas como `application/octet-stream` es mucho más eficiente en red y procesamiento.
*   **¿Por qué el almacenamiento lo monta solo el despachador?** Si los trabajadores montaran el mismo volumen, se requeriría un sistema de archivos en red o coordinación para evitar que dos trabajadores intenten escribir la misma salida. Al centralizar la lectura/escritura en el despachador, los trabajadores son "sin estado" (stateless) y se pueden escalar horizontalmente sin necesidad de compartir disco.