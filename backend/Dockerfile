FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
COPY requirements-chatbot-local.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-mar \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt -r requirements-chatbot-local.txt
COPY . .
ENV PYTHONPATH=/app
CMD ["sh", "-c", "python -m app.seed && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
