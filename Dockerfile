# Hauseigenes Basisbild (docker/basis-image, ZIELBILD 46 B3): python:3.13-slim mit der
# Upgrade-Schicht, jede Nacht frisch gebaut. Ein Bau mit --pull holt den Stand der Nacht.
FROM 127.0.0.1:5000/homelab/python:3.13

WORKDIR /app

COPY pyproject.toml .
COPY app/ app/
COPY migrations/ migrations/
COPY alembic.ini .
COPY scripts/ scripts/

RUN pip install --no-cache-dir . && \
    mkdir -p /app/data

RUN adduser --disabled-password --gecos "" --uid 1000 appuser && \
    chown -R appuser:appuser /app

USER appuser

ENV DATABASE_URL=sqlite:////app/data/app.db

# Run migrations, seed, then start
# `exec`: uvicorn ersetzt die Shell als PID 1. Ohne es ignoriert die Shell TERM
# (kein Handler), jedes `docker stop` wartet 10 s auf SIGKILL und uvicorn schliesst
# nie sauber (Chaos-Drill 08.11., ZIELBILD 87).
CMD alembic upgrade head && \
    python scripts/seed_demo_data.py && \
    exec uvicorn app.main:app --host 0.0.0.0 --port 8000
