FROM python:3.12-slim AS dependencies
ARG INSTALL_ML_DEPS=false
WORKDIR /app
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_ML_DEPS" = "true" ]; then \
        /opt/venv/bin/pip install --no-cache-dir "pandas>=2.2.3" "numpy>=2.0.0" "scikit-learn>=1.6.0" "xgboost>=2.1.0" "joblib>=1.3.0"; \
    fi

FROM python:3.12-slim
ARG INSTALL_ML_DEPS=false
WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH"
COPY --from=dependencies /opt/venv /opt/venv
# Optional local Qwen chatbot weights: copy and install requirements-chatbot-local.txt separately if needed.
# Set --build-arg INSTALL_ML_DEPS=true (Starter+ RAM recommended) to include optional XGBoost forecasting packages
# matching ml/requirements.txt without changing dockerContext from backend/.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-mar \
    && rm -rf /var/lib/apt/lists/* \
    && if [ "$INSTALL_ML_DEPS" = "true" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends libgomp1 \
        && rm -rf /var/lib/apt/lists/*; \
    fi \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/model-artifacts \
    && chown -R appuser:appuser /app/model-artifacts
COPY --chown=appuser:appuser . .
USER appuser
ENV PYTHONPATH=/app
ENV STOCKWISE_MODEL_DIR=/app/model-artifacts
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --timeout-keep-alive 65"]
