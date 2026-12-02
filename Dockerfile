FROM harbor.htp-ai-ai-application.awanheitech.local/library/python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 APP_AUTH_MODE=proxy
COPY requirements.lock.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock.txt
COPY app/ app/
COPY ikawal/ ikawal/
COPY uc4/ uc4/
COPY data/ data/
COPY certs/ certs/
COPY docker-entrypoint.py ./
USER 10001:10001
EXPOSE 8000
CMD ["python", "docker-entrypoint.py"]
