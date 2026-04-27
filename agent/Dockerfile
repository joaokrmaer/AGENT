FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/credentials

# Inicia Celery Worker e Beat no mesmo container
CMD ["sh", "-c", "celery -A main worker --loglevel=info & celery -A main beat --loglevel=info"]
