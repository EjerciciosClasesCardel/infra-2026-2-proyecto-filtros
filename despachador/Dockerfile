FROM python:3.12-slim
WORKDIR /app
COPY despachar.py ./
RUN useradd --create-home --uid 10001 --user-group --shell /usr/sbin/nologin appuser
USER appuser
CMD ["python", "/app/despachar.py"]
