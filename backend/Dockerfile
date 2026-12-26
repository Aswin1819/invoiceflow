FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# OpenCV (pulled in by the local OCR engine) needs these two system libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY scripts scripts
# data/ is mounted at runtime (see docker-compose.yml): raw CORD files are not baked into the image.
ENV INVOICEFLOW_DATA_DIR=/app/data INVOICEFLOW_UPLOAD_DIR=/app/data/uploads
EXPOSE 8101
CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8101"]
