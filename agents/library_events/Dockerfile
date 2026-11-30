FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir fastapi uvicorn google-adk a2a-sdk "mcp[cli]"

COPY data /app/data
COPY agents/library_events/agent.py /app/agent.py

CMD ["python", "/app/agent.py"]
