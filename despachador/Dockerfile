FROM python:3.11-slim
WORKDIR /app

RUN pip install requests
COPY despachador/despachador.py /app/despachador.py

CMD ["python", "despachador.py"]
