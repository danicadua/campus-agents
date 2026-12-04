# Build from the repo root:  docker build -f coordinator/Dockerfile .
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app WEB_INDEX=/app/web/index.html

RUN pip install --no-cache-dir fastapi==0.165.0 uvicorn==0.54.0 httpx==0.28.1 google-auth==2.63.1 requests==2.34.2

COPY common/__init__.py common/a2a.py common/gcp_auth.py /app/common/
COPY web /app/web
COPY coordinator/server.py /app/server.py

CMD ["python", "/app/server.py"]
