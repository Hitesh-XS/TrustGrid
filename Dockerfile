FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app:/app/coordinator

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY coordinator/ /app/coordinator/
COPY worker/ /app/worker/
COPY docker/entrypoint.sh /app/entrypoint.sh

RUN chmod 755 /app/entrypoint.sh \
    && mkdir -p /app/coordinator/staticfiles \
    && useradd --create-home --shell /usr/sbin/nologin trustgrid \
    && chown -R trustgrid:trustgrid /app

USER trustgrid

WORKDIR /app/coordinator

EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; r=urllib.request.Request('http://127.0.0.1:8000/health/', headers={'X-Forwarded-Proto':'https'}); urllib.request.urlopen(r, timeout=3)" || exit 1
