FROM python:3.12-slim AS builder
WORKDIR /build/motor
RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ make \
    && rm -rf /var/lib/apt/lists/*
COPY motor/Makefile ./
COPY motor/src/ ./src/
COPY motor/bench/generar.cpp ./bench/
RUN make motor generar CXXFLAGS="-std=c++17 -O2 -Wall -Wextra -Werror -fopenmp"

FROM python:3.12-slim AS runtime
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY trabajador/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=builder /build/motor/motor /usr/local/bin/motor
COPY trabajador/app.py ./
RUN useradd --create-home --shell /usr/sbin/nologin appuser
ENV RUTA_MOTOR=/usr/local/bin/motor
USER appuser
EXPOSE 8000
CMD ["python", "app.py"]
