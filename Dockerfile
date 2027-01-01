FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    AI_DATA_DIR=/data \
    WEB_SECURE_COOKIE=true

WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt \
    && useradd --create-home --uid 10001 app \
    && mkdir /data \
    && chown app:app /data

COPY --chown=app:app web_app.py provider_api.py ./
COPY --chown=app:app web ./web
USER app

EXPOSE 8000
CMD ["python", "web_app.py"]
