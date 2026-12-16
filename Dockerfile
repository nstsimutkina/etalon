# Локальный учебный портал «Контур». Только Python 3.12, без внешних сервисов.
FROM python:3.12-slim

WORKDIR /app
COPY server.py check_access.py docker_entrypoint.py ./
COPY web ./web

# Порт портала внутри контейнера
EXPOSE 8775

# docker_entrypoint.py пробрасывает 0.0.0.0:8775 -> 127.0.0.1:8775 (server.py без изменений).
CMD ["python", "docker_entrypoint.py"]
