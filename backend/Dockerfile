FROM python:3.11-slim

RUN apt-get update && apt-get install -y fonts-dejavu && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn httpx python-dotenv pyjwt sqlalchemy psycopg2-binary reportlab python-multipart

COPY main.py .
COPY ads_sync.py .
COPY .env .
COPY packages /packages

COPY ground.py .
COPY dossier.py .
COPY llm.py .

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
