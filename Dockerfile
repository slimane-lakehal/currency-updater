FROM python:3.15-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .

# Built to run as a Cloud Run Job (no HTTP server, nothing listens on $PORT).
# Arguments given to `gcloud run jobs execute --args=...` are appended to this
# entrypoint, e.g. --args=--backfill,--start,2024-01-01
ENTRYPOINT ["python", "main.py"]
