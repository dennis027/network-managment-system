#!/bin/bash
# Render free/single-service mode: API (Daphne) + Celery worker with embedded beat in one container.
# Run through docker/entrypoint.sh, which waits for the database and (RUN_MIGRATIONS=1) migrates.
# A thread pool keeps memory low (one process); if either process exits, the container exits and
# Render restarts it.
set -euo pipefail

# Migrate here as well as in entrypoint.sh, in case the platform's start command bypasses the
# entrypoint. A second run is a no-op.
if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
  python manage.py migrate --noinput
fi

celery -A config worker -B -s /tmp/celerybeat-schedule \
  -Q icmp,snmp,routeros,configs,checks,default,discovery,maintenance,notify \
  -n worker@%h -P threads -c "${WORKER_CONCURRENCY:-8}" -l "${LOG_LEVEL:-INFO}" &

# No --proxy-headers: the client address comes from TrustedProxyMiddleware (TRUSTED_PROXY_HOPS).
daphne --bind 0.0.0.0 --port "${PORT:-8000}" config.asgi:application &

wait -n
echo "a process exited; stopping so Render restarts the service" >&2
exit 1
