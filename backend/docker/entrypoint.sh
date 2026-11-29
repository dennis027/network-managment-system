#!/bin/sh
set -eu

# Wait for PostgreSQL (up to 60 s) when configured. DATABASE_URL (hosted Postgres) wins.
if [ -n "${DATABASE_URL:-}" ]; then
  python - <<'PY'
import os, sys, time
import psycopg
deadline = time.time() + 60
while True:
    try:
        psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5).close()
        break
    except Exception as exc:
        if time.time() > deadline:
            print(f"database not reachable: {exc.__class__.__name__}", file=sys.stderr)
            sys.exit(1)
        time.sleep(2)
PY
elif [ -n "${POSTGRES_HOST:-}" ]; then
  python - <<'PY'
import os, sys, time
import psycopg
deadline = time.time() + 60
while True:
    try:
        psycopg.connect(host=os.environ["POSTGRES_HOST"], port=os.environ.get("POSTGRES_PORT", "5432"),
                        dbname=os.environ.get("POSTGRES_DB", "den_nms"), user=os.environ.get("POSTGRES_USER", "den_nms"),
                        password=os.environ["POSTGRES_PASSWORD"], connect_timeout=3).close()
        break
    except Exception as exc:
        if time.time() > deadline:
            print(f"database not reachable: {exc.__class__.__name__}", file=sys.stderr)
            sys.exit(1)
        time.sleep(2)
PY
fi

# Only one service (backend) applies migrations; workers just wait for the DB.
if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  python manage.py migrate --noinput
  python manage.py collectstatic --noinput >/dev/null  # into the shared static volume served by nginx
fi

exec "$@"
