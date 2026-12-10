FROM python:3.12-slim AS compilar
RUN apt-get update && apt-get install -y --no-install-recommends g++ make && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY motor/ motor/
RUN make -C motor

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=compilar /src/motor/generar /app/generar
COPY despachador/despachar.py despachador/entrada.sh ./
RUN chmod +x entrada.sh
CMD ["./entrada.sh"]