# 03. Despliegue

El mismo par de imágenes (trabajador y despachador) se despliega de dos formas:
en una sola máquina con Docker Compose y en un clúster de Kubernetes en AWS (EKS). En
las dos se mide el throughput del lote con la misma cadena,
`gris,gaussiano,sobel,otsu`, y el resultado va a `mediciones/servicio.csv`.

## 1. Despliegue local con Docker Compose

### Una sola orden

Desde la raíz del repositorio:

```console
$ docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=4
```

Eso construye las dos imágenes, escribe el lote, levanta cuatro trabajadores,
espera a que estén sanos y corre el despachador. El despachador termina con una
línea como esta:

```
despachador RESULTADO entorno=local trabajadores=4 concurrencia=4 imagenes=16 segundos=... throughput=... img/s
```

Los trabajadores quedan arriba hasta `Ctrl-C` o
`docker compose -f deploy/local/docker-compose.yml down`.

### Qué levanta el Compose

| Servicio | Imagen | Papel |
|---|---|---|
| `generador` | la del trabajador | Corre `generar_lote.sh`: escribe `LOTE_N` imágenes de `LOTE_ANCHO`x`LOTE_ALTO` en el volumen `lote` y termina. |
| `trabajador` | `trabajador/Dockerfile` | El servidor HTTP. Se escala con `--scale`. No publica puertos al anfitrión. Su `healthcheck` consulta `/readyz`. |
| `despachador` | `despachador/Dockerfile` | `depends_on` con `service_completed_successfully` sobre el generador y `service_healthy` sobre los trabajadores, así que no arranca antes de tiempo. |
| `trabajador-manual` | la del trabajador | Solo con `--profile manual`: un trabajador con el puerto 8080 publicado para probar con `curl`. |

La imagen del trabajador tiene dos etapas. La primera, `debian:bookworm-slim` con
`g++` y `make`, compila `motor` y `generar` con las banderas del Makefile
(`-std=c++17 -O2 -Wall -Wextra -fopenmp`). La segunda, `python:3.12-slim-bookworm`,
recibe solo los dos binarios, `libgomp1`, `app.py` y `generar_lote.sh`, y corre
como un usuario sin privilegios. Las dos etapas usan la misma Debian, así que el
motor enlaza con la misma `libstdc++` con la que se compiló. La construcción
falla si el binario no arranca dentro de la imagen final.

### Medición local

```console
$ bash deploy/local/medir.sh          # 1 y 4 trabajadores, 3 corridas de cada uno
```

El script construye las imágenes, escribe el lote una vez y, para cada número de
trabajadores, levanta las réplicas con `--wait`, corre el despachador tres veces y
agrega una fila por corrida a `mediciones/servicio.csv`. La concurrencia del
despachador es igual al número de trabajadores: cada uno tiene siempre una imagen
en proceso, sin colas.

**Máquina de medición.** **[PENDIENTE: procesador, núcleos físicos y lógicos,
memoria, sistema operativo, versión de Docker. Debe ser la misma máquina
declarada en 02-motor.md.]**

**Lote.** 16 imágenes PPM de 2048x2048 (12 MiB cada una), generadas por `generar`.

**Resultados.** **[PENDIENTE: copiar de `mediciones/servicio.csv` la mediana de
las tres corridas.]**

| Trabajadores | Concurrencia | Imágenes | Segundos (mediana) | Throughput (img/s) | Aceleración frente a 1 |
|---|---|---|---|---|---|
| 1 | 1 | 16 | | | 1.00 |
| 4 | 4 | 16 | | | |

Hay que leer esta tabla sabiendo que los cuatro trabajadores comparten los mismos
núcleos. Cada trabajador sin límite de CPU corre el motor con tantos hilos como
núcleos ve, así que con 4 trabajadores hay hasta cuatro motores compitiendo por la
misma CPU. La ganancia que sí se puede esperar viene de solapar las partes que no
usan todos los núcleos: la parte secuencial de cada imagen (lectura, escritura,
Otsu), la copia por HTTP y el tiempo de Python.

## 2. Despliegue en la nube con Kubernetes (Amazon EKS)

### Manifiestos (`deploy/nube/`)

| Archivo | Recurso | Detalle |
|---|---|---|
| `eksctl-cluster.yaml` | `ClusterConfig` de eksctl | El clúster: 3 nodos `m5.xlarge` en subredes privadas, proveedor OIDC y el complemento `aws-ebs-csi-driver` con su propio rol de IAM. Lo usa `cluster.yml`; no es un recurso de `kubectl`. |
| `storageclass-gp3.yaml` | `StorageClass gp3` | Discos EBS gp3 cifrados, creados por el controlador de EBS en la zona del pod (`WaitForFirstConsumer`) y borrados con el PVC (`reclaimPolicy: Delete`). |
| `configmap.yaml` | `ConfigMap filtros-config` | Variables de los dos componentes y del lote. Se inyecta con `envFrom` en todos los contenedores. |
| `deployment-trabajador.yaml` | `Deployment trabajador` | 3 réplicas. Sonda de vida en `/healthz` y de preparación en `/readyz`. `requests` y `limits` de 2 CPU (QoS *Guaranteed*), 512 MiB pedidos y 1 GiB de límite. Reparto entre nodos con `topologySpreadConstraints`. Actualización de a una réplica (`maxSurge: 0`), porque una réplica extra no cabe en un nodo ocupado. Usuario 10001, sin escalamiento de privilegios. |
| `service-trabajador.yaml` | `Service trabajador` | `ClusterIP` en el puerto 8080; solo se alcanza desde dentro del clúster. |
| `pvc.yaml` | `PersistentVolumeClaim lote` | 5 GiB `ReadWriteOnce` de clase `gp3`. Solo lo monta el Job. |
| `job-despachador.yaml` | `Job despachador` | `initContainer` con la imagen del trabajador que escribe el lote en el PVC; luego el despachador. `backoffLimit: 0` para que una falla no se repita en silencio. `fsGroup: 10001` para poder escribir en el disco. |

Las imágenes en los manifiestos son marcadores (`IMAGEN_TRABAJADOR`,
`IMAGEN_DESPACHADOR`), igual que el nombre y la región en `eksctl-cluster.yaml`.
Los flujos los reemplazan en una copia; los archivos versionados no cambian y nada
se aplica a mano.

**Por qué 2 CPU y `HILOS=2`.** Dentro de un contenedor, `os.sched_getaffinity` y
OpenMP ven todos los núcleos del nodo, no el límite del pod. Si el motor abriera
4 hilos con un límite de 2 CPU, el kernel lo estrangularía por cuotas de CFS y el
tiempo sería peor que con 2 hilos. Por eso `HILOS` se fija en el ConfigMap igual
al límite. Pedir lo mismo que el límite hace al pod *Guaranteed*: el planificador
le reserva los dos núcleos y nadie se los quita a mitad de una imagen.

**Por qué el lote se genera dentro del Job.** El lote tiene que estar en el PVC
antes de que corra el despachador. Subirlo con `kubectl cp` sería un paso a mano;
generarlo con el mismo `generar` del motor, en un `initContainer`, hace que la
corrida sea reproducible y quede toda en YAML.

### Flujos de GitHub Actions

| Flujo | Disparo | Qué hace |
|---|---|---|
| `.github/workflows/ci.yml` | cada push y PR | Compila con `-Wall -Wextra`, corre las pruebas y analiza con SonarQube (ver 02-motor.md). |
| `.github/workflows/cluster.yml` | manual, `accion=crear` o `eliminar` | Crea los repositorios de ECR y el clúster con eksctl; o borra el PVC, el clúster y los repositorios, y deja la evidencia del apagado. |
| `.github/workflows/deploy.yml` | manual, `replicas=3` o `1` | Publica las imágenes, aplica los manifiestos, espera el rollout y corre el Job. |

Pasos de `deploy.yml`:

1. `aws-actions/configure-aws-credentials` cambia el token OIDC de la corrida
   por credenciales temporales del rol `AWS_ROLE_ARN`. Si ese secreto no existe,
   usa las llaves `AWS_ACCESS_KEY_ID` y `AWS_SECRET_ACCESS_KEY` (y
   `AWS_SESSION_TOKEN` si son temporales).
2. `amazon-ecr-login` inicia sesión en el registro de la cuenta y
   `aws eks update-kubeconfig` escribe el kubeconfig del clúster.
3. Se construyen las dos imágenes y se publican en
   `CUENTA.dkr.ecr.REGION.amazonaws.com/filtros/{trabajador,despachador}:${{ github.sha }}`.
   Cada despliegue queda atado a un commit exacto.
4. Se copian los manifiestos, se reemplazan las imágenes y, según la entrada
   `replicas`, las réplicas del Deployment y `NUM_TRABAJADORES` y `CONCURRENCIA`
   del ConfigMap.
5. `kubectl apply` del StorageClass, el ConfigMap, el PVC, el Service y el
   Deployment, y luego `kubectl rollout status deployment/trabajador`, que falla
   el flujo si las réplicas no quedan listas.
6. Se borra el Job anterior, se aplica el nuevo, se espera a que termine y se
   imprimen los logs del generador y del despachador.
7. El resumen de la corrida muestra la línea `RESULTADO` y la fila lista para
   copiar a `mediciones/servicio.csv`.

Todas las acciones están fijadas al SHA completo de su commit, como en `ci.yml`,
y eksctl se descarga en una versión fija y se verifica contra su suma SHA-256.

### Preparación de la cuenta (una sola vez)

Esto configura la identidad con la que GitHub entra a AWS, no el clúster. Se
corre en **AWS CloudShell** (el ícono `>_` de la barra superior de la consola),
en la región donde va a quedar el clúster:

```bash
REPO_GH=MRxLJE10/infra-2026-2-proyecto-filtros
CUENTA=$(aws sts get-caller-identity --query Account --output text)

# 1. Proveedor OIDC de GitHub (una vez por cuenta; si ya existe, este paso falla y no pasa nada)
aws iam create-open-id-connect-provider \
  --url https://token.actions.githubusercontent.com \
  --client-id-list sts.amazonaws.com

# 2. Rol que solo pueden asumir las corridas de este repositorio
cat > confianza.json <<JSON
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Federated": "arn:aws:iam::${CUENTA}:oidc-provider/token.actions.githubusercontent.com"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
      "StringLike":   {"token.actions.githubusercontent.com:sub": "repo:${REPO_GH}:*"}
    }
  }]
}
JSON
aws iam create-role --role-name github-despliegue-filtros \
  --assume-role-policy-document file://confianza.json \
  --max-session-duration 7200

# 3. Permisos. eksctl crea VPC, roles de IAM, pilas de CloudFormation y el
#    clúster, así que necesita permisos amplios.
aws iam attach-role-policy --role-name github-despliegue-filtros \
  --policy-arn arn:aws:iam::aws:policy/AdministratorAccess

aws iam get-role --role-name github-despliegue-filtros --query Role.Arn --output text
```

El último comando imprime el ARN del rol. En GitHub, *Settings > Secrets and
variables > Actions*:

| Tipo | Nombre | Valor |
|---|---|---|
| Secreto | `AWS_ROLE_ARN` | el ARN que imprimió el bloque anterior |
| Secretos (alternativa) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` | solo si no se puede crear el rol (por ejemplo, en una cuenta de laboratorio) |
| Variable | `AWS_REGION` | `us-east-1` |
| Variable | `EKS_CLUSTER` | `filtros` |

Ninguna credencial queda en el repositorio: GitHub emite un token OIDC de corta
vida por corrida, AWS lo cambia por credenciales temporales del rol, y la
condición sobre `sub` impide que otro repositorio asuma ese rol.

Sobre `AdministratorAccess`: eksctl necesita crear roles de IAM, redes y pilas de
CloudFormation, y una política mínima para eso es larga y frágil. Se aceptó ese
alcance porque el rol solo lo puede asumir este repositorio y la cuenta es del
curso. Al terminar el proyecto se borra el rol.

Si se quiere ver los pods desde la consola de EKS con el usuario propio, hay que
darle acceso al clúster a ese usuario: *EKS > filtros > Access > Create access
entry*, con la política `AmazonEKSClusterAdminPolicy`. Es solo para mirar; nada se
cambia desde ahí.

### Orden de una sesión de medición

1. Actions > **Clúster EKS** > `accion=crear`. Tarda de 15 a 20 minutos.
2. Actions > **Despliegue EKS** > `replicas=3`. Copiar la fila del resumen a
   `mediciones/servicio.csv`.
3. Actions > **Despliegue EKS** > `replicas=1`. Copiar la fila.
4. Repetir 2 y 3 dos veces más para tener tres corridas de cada una.
5. Actions > **Clúster EKS** > `accion=eliminar`. Guardar el resumen como evidencia.

### Clúster

| Campo | Valor |
|---|---|
| Servicio | Amazon EKS, región `us-east-1`, creado con eksctl |
| Nodos | Grupo administrado `trabajo`: 3 x `m5.xlarge` (4 vCPU, 16 GiB), disco gp3 de 30 GiB, subredes privadas |
| Red | VPC propia creada por eksctl, con un NAT gateway para salir a ECR |
| Versión de Kubernetes | **[PENDIENTE: la que muestra el resumen de `cluster.yml`]** |

Se eligió `m5.xlarge` y no una `t3.xlarge`, que es más barata, porque las t3
tienen CPU con créditos de ráfaga: con el motor corriendo sin parar los créditos
se gastan y la CPU baja de velocidad (o se cobra aparte en modo *unlimited*), y la
medición deja de ser comparable. Con 2 CPU pedidas por réplica, en cada nodo cabe
una sola, así que las tres réplicas quedan en tres nodos distintos.

### Medición en la nube

**[PENDIENTE: completar con las filas `nube` de `mediciones/servicio.csv`.]**

| Réplicas | Concurrencia | Imágenes | Segundos (mediana) | Throughput (img/s) | Aceleración frente a 1 |
|---|---|---|---|---|---|
| 1 | 2 | 16 | | | 1.00 |
| 3 | 6 | 16 | | | |

Evidencia del rollout (`kubectl get pods -o wide` del log de `deploy.yml`):

```
[PENDIENTE: pegar la salida, debe mostrar 3 pods Running en 3 nodos distintos]
```

### Gasto del crédito

**[PENDIENTE: en la consola, Billing and Cost Management > Cost Explorer,
agrupar por servicio para el periodo de las mediciones.]**

| Concepto | Horas | Costo |
|---|---|---|
| Plano de control de EKS | | |
| 3 nodos `m5.xlarge` (EC2) | | |
| NAT gateway | | |
| Discos EBS (nodos y PVC) | | |
| ECR | | |
| **Total** | | |

Como referencia, en `us-east-1` el plano de control de EKS cuesta 0.10 USD por
hora, cada `m5.xlarge` unos 0.19 USD por hora y el NAT unos 0.045 USD por hora:
el clúster completo ronda los 0.75 USD por hora, sin contar el tráfico.

### Apagado del clúster

El clúster se elimina con Actions > **Clúster EKS** > `accion=eliminar`. Antes de
borrar el clúster el flujo borra el Job y el PVC y espera a que el controlador de
EBS elimine el disco; un disco que queda huérfano después de borrar el clúster
sigue cobrando. Luego `eksctl delete cluster` borra los nodos, el plano de
control, el NAT y la VPC, y el flujo borra los repositorios de ECR. Al final lista
clústeres, instancias, discos, NAT gateways y pilas de CloudFormation del
clúster: todas las listas deben quedar vacías.

Evidencia:

```
[PENDIENTE: pegar el resumen de la corrida "eliminar" de cluster.yml, con la
fecha y las listas vacías]
```

Corrida: **[PENDIENTE: enlace a la corrida en la pestaña Actions]**
