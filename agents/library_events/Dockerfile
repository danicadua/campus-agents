# Build from the repo root:  docker build -f agents/library_events/Dockerfile .
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app

RUN pip install --no-cache-dir google-adk==2.15.1 mcp==2.3.0 fastapi==0.165.0 uvicorn==0.54.0 httpx==0.28.1 google-auth==2.63.1 requests==2.34.2

COPY common /app/common
COPY data /app/data
COPY agents/library_events/agent.py /app/agent.py

CMD ["python", "/app/agent.py"]
