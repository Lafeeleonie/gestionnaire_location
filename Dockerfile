FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

COPY requirements.txt ./
RUN apt-get update \
    && apt-get install --no-install-recommends -y mariadb-client gzip \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt

COPY app.py ./
COPY asgi_app.py ./
COPY metier ./metier
COPY scripts/backup_database.sh /app/scripts/backup_database.sh

RUN mkdir -p /app/data /app/scripts \
    && chmod 755 /app/scripts/backup_database.sh

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"]

CMD ["streamlit", "run", "asgi_app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
