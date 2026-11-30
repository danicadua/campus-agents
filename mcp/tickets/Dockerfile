FROM python:3.13-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir "mcp[cli]" google-cloud-firestore

COPY mcp/tickets/server.py /app/server.py

CMD ["python", "/app/server.py"]
