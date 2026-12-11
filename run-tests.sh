#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${IMAGE:-mealprep-mealprep}"

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Image '$IMAGE' fehlt. Erst bauen:  python3 interne Notiz bau"
  exit 1
fi

# tests MUSS unter /app/tests liegen: die Suite importiert `tests.conftest`.
# --user 0:0 nur fuer den Lauf, die Rechte im Quellbaum bleiben unberuehrt.
exec docker run --rm --user 0:0 \
  -v "$PWD/tests:/app/tests:ro" \
  -v "$PWD/app:/app/app:ro" \
  -v "$PWD/../wissen-rezepte/bestand:/app/rezepte:ro" \
  -w /app \
  -e PYTHONPATH=/tmp/p:/app \
  "$IMAGE" \
  sh -c 'pip install -q --target /tmp/p pytest httpx || exit 1
         python -m pytest tests -q -p no:cacheprovider'
