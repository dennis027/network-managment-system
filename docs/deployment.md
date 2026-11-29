# Deployment

## Quick start (single host)

```bash
cp .env.example .env
# fill every "change-me" (generation commands are in the file), then:
chmod 600 .env
docker compose up -d --build
docker compose ps                    # all services healthy within ~1 minute
docker compose exec backend python manage.py createsuperuser   # optional: Django admin at /admin/
```

The dashboard and API listen on `http://127.0.0.1:8090` (`NMS_BIND_ADDRESS` / `NMS_HTTP_PORT`). API docs are at `/api/docs/`.

First steps through the API:
1. `POST /api/auth/register/` creates you and your organisation.
2. `POST /api/authorised-networks/` with `{cidr, attestation: true}` for every range you administer.
3. Create credential profiles, then devices (or run a discovery job and adopt hosts).
4. Watch `/api/dashboard/summary/` or the WebSocket feed.

## Lab mode (no hardware)

```bash
docker compose -f docker-compose.yml -f docker-compose.lab.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.lab.yml exec backend \
  python manage.py lab_setup --email <your-owner-email>
```

This adds two **simulators** on an internal `lab-net` (172.31.250.0/24): an snmpsim agent serving a MikroTik-style
MIB, and a RouterOS API protocol simulator. `lab_setup` authorises that subnet and registers both as devices
tagged `simulated`. They speak the real protocols, so everything downstream (rates, events, dashboard, WS) is
real platform behaviour on simulated input. Never deploy the lab override in production.

## Services

| Service | Role | Networks | Scale |
|---|---|---|---|
| `nginx` | serves the Angular dashboard; reverse proxy, rate limits, static, WS upgrade (built from `frontend/`) | edge, app-net | 1 |
| `flow-collector` | NetFlow/IPFIX/sFlow UDP listener (2055/4739/6343, published on `FLOW_BIND_ADDRESS`) | app-net, monitor-net | 1 |
| `backend` | Daphne ASGI: REST + WebSocket; runs migrations | app-net | n (stateless) |
| `worker-poller` | queues `icmp, snmp, routeros, configs, checks` | app-net, monitor-net | n; `POLLER_CONCURRENCY` per container |
| `worker-default` | queues `default, discovery, maintenance, notify` (alert evaluation, notifications, reports) | app-net, monitor-net | 1–2 |
| `beat` | scheduler (dispatch every 10 s, heartbeats, rollups, retention) | app-net | **exactly 1** |
| `postgres` | PostgreSQL 16 | app-net | 1 |
| `redis` | broker, channel layer, locks (AOF persistence) | app-net | 1 |
| `db-backup` | `pg_dump` every `BACKUP_INTERVAL_SECONDS`, keeps `BACKUP_RETENTION_DAYS` | app-net | 1 |

Scale pollers horizontally: `docker compose up -d --scale worker-poller=3`.

### Sizing guide

| Devices | Pollers | Postgres |
|---|---|---|
| ≤ 300 | 1 × concurrency 16 | 2 vCPU / 4 GB |
| ≤ 1 500 | 2 × 32 | 4 vCPU / 8 GB, SSD |
| > 1 500 | 3+ × 32 | partition `metric_sample` or move to TimescaleDB (see database.md) |

## Render + Neon (hosted)

`render.yaml` is a Render Blueprint that runs the stack against an external Postgres such as Neon:

| Service | Render type | Role |
|---|---|---|
| `den-nms-web` | web (public) | nginx + SPA + Django static files; proxies `/api` `/ws` `/admin` |
| `den-nms-backend` | private service | Daphne; `migrate` runs as the pre-deploy command |
| `den-nms-worker` | background worker | Celery, all queues, with embedded beat (`-B`) |
| `den-nms-redis` | Key Value | broker, channel layer, cache |

1. Push the repository to GitHub/GitLab, then in Render: **New → Blueprint** and pick the repo.
2. Fill the prompted values in the `den-nms-shared` env group:
   - `DATABASE_URL`: the Neon connection string (`postgresql://…-pooler…/neondb?sslmode=require&channel_binding=require`).
     `-pooler` hosts are detected and server-side cursors are disabled (`POSTGRES_POOLED` overrides).
   - `FIELD_ENCRYPTION_KEYS`: a Fernet key (command in `.env.example`). Keep a copy; losing it makes
     stored device credentials unreadable.
   - `PUBLIC_BASE_URL`: the web service URL, e.g. `https://den-nms-web.onrender.com`. It is added to
     `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`. If Render gives the service a different subdomain,
     correct this value and redeploy.
3. After the first deploy, open a Shell on `den-nms-backend` and run `python manage.py createsuperuser`.

Limitations on Render:
- Devices must be reachable from the public internet (SNMP/RouterOS API/SSH to public IPs, ideally
  firewalled to Render's outbound IPs). RFC1918/CGNAT ranges are in `MONITORING_DENY_CIDRS`.
- ICMP depends on the platform allowing unprivileged ping sockets; if ICMP checks fail, use SNMP/TCP checks.
- No flow collector: Render cannot receive inbound UDP.
- Beat polls every 10 s, so the Neon compute never suspends. Budget compute hours accordingly.

## Dashboard on GitHub Pages

The SPA can also be served from GitHub Pages while the API stays on Render
(`.github/workflows/pages.yml`, runs on pushes to `main` that touch `frontend/`):

1. Repository **Settings → Pages → Source: GitHub Actions**.
2. **Settings → Secrets and variables → Actions → Variables**: add `NMS_API_BASE` = the Render web
   service URL (e.g. `https://den-nms-web.onrender.com`). The workflow writes it into
   `<meta name="nms-api-base">`; an empty value (Docker/Render builds) means same-origin.
3. On Render, `CORS_ALLOWED_ORIGINS` (in `render.yaml`) must contain the Pages origin
   (`https://<user>.github.io`, no path). CORS applies to `/api/` only, without credentials (auth is a
   Bearer token); the same origins may open the `/ws/` live socket.

The build uses `--base-href /<repo>/` and ships `404.html` (a copy of `index.html`) so deep links work.

## Network reachability

Pollers reach devices through `monitor-net` via the Docker host's routing/NAT. So devices see the **Docker host's
IP** as the source. Allow that IP in router ACLs (`/ip service set api-ssl address=`, `/snmp community … addresses=`).
To poll devices that are reachable only over a VPN, run the VPN on the host (or in a dedicated sidecar) and route
the managed prefixes through it. No container needs host networking.

## TLS

Put your certificate on nginx (add a `listen 8443 ssl` server, or terminate at an upstream LB that forwards
`X-Forwarded-Proto: https`), then set `SECURE_COOKIES=true`, `SECURE_HSTS_SECONDS=31536000` and `PUBLIC_BASE_URL=https://…`.

## Backups and restore

Backups appear in `./backups/*.dump` (mode 600). Restore:

```bash
docker compose stop backend worker-poller worker-default beat
docker compose exec -T postgres pg_restore --clean --if-exists --no-owner \
  -U "$POSTGRES_USER" -d "$POSTGRES_DB" < backups/den_nms_<timestamp>.dump
docker compose start backend worker-poller worker-default beat
```

The restored credentials are decryptable only with the same `FIELD_ENCRYPTION_KEYS`. Redis holds no durable
state worth backing up: in-flight polls are simply rescheduled.

## Upgrades

```bash
git pull && docker compose up -d --build     # backend applies migrations on start
```

## Logs and health

- `docker compose logs -f worker-poller`: JSON-file logs, rotated at 5 × 20 MB per container.
- `GET /api/health/` (public) for load balancers; `GET /api/health/workers/` (authenticated) for queue heartbeats.
- Every container has a Docker health check, except `beat` and the lab simulators, whose liveness shows up in the
  worker heartbeats.

## Email, notifications, plans

- Set `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` plus `EMAIL_HOST`/`EMAIL_PORT`/`EMAIL_HOST_USER`/`EMAIL_HOST_PASSWORD`
  for alert and scheduled-report email. The default console backend only logs messages.
- Telegram, Twilio and Africa's Talking need outbound HTTPS from `worker-default` through `monitor-net`.
- Webhook receivers on private addresses must be listed in `OUTBOUND_ALLOW_CIDRS`. `OUTBOUND_ALLOW_HTTP=true` permits plain http (lab only).
- `DEFAULT_PLAN` is the plan for self-registered organisations. Platform staff (`createsuperuser`, or `is_staff`) change plans under *Tenants & plans*.

## Flow export from routers

MikroTik example (v7), assuming the NMS host is `198.51.100.20`:

```
/ip traffic-flow set enabled=yes interfaces=ether1 cache-entries=128k active-flow-timeout=1m
/ip traffic-flow target add dst-address=198.51.100.20 port=4739 version=ipfix
```

Then enable *Accept NetFlow / IPFIX / sFlow* on the device. Docker's port publishing keeps the router's source address, so it must equal
the device's management IP. For sFlow, the agent address in the datagram is used instead.

## Frontend development

```bash
cd frontend
docker run --rm -it -u "$(id -u):$(id -g)" -e npm_config_cache=/tmp/.npm -v "$PWD:/src" -w /src -p 4200:4200 --network host \
  node:22.14-alpine npx ng serve --host 0.0.0.0     # proxies /api and /ws to localhost:8090 (proxy.conf.json)
```
