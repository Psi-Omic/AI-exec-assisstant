FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN useradd --create-home --uid 10001 app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini start.sh ./
USER app
EXPOSE 8000
# Listens on $PORT (default 8000). Migrations run as a separate release step unless MIGRATE_ON_START=true
# (see infra/deployment/README.md).
CMD ["sh", "/srv/start.sh"]
