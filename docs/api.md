# API

Interactive OpenAPI docs: **`/api/docs/`**. Machine-readable schema: `/api/schema/`.

All endpoints except auth and `/api/health/` need `Authorization: Bearer <access token>`. Users who belong to
more than one organisation must send `X-Organization-ID: <uuid>` (list them via `/api/auth/me/`).

## Auth

| Method | Path | Notes |
|---|---|---|
| POST | `/api/auth/register/` | `{email, password, full_name?, organization_name, organization_kind}` → tokens; the caller becomes owner |
| POST | `/api/auth/login/` | `{email, password}` → `{access, refresh, user}` or `{mfa_required: true, mfa_token}` |
| POST | `/api/auth/login/mfa/` | `{mfa_token, code}` → tokens (mfa_token valid 5 min) |
| POST | `/api/auth/refresh/` | `{refresh}` → new pair (old refresh is blacklisted) |
| POST | `/api/auth/logout/` | `{refresh}` |
| GET | `/api/auth/me/` | user + organisations and roles |
| POST | `/api/auth/mfa/setup/` → `/mfa/confirm/` `{code}` → `/mfa/disable/` `{password, code}` | TOTP enrolment (QR returned as SVG data URI) |

## Organisation

| Method | Path | Role |
|---|---|---|
| GET/POST | `/api/organizations/` | any user (POST creates a new org, caller is owner) |
| GET/PATCH | `/api/organizations/current/` | member / owner |
| CRUD | `/api/members/` `{email, role}` | admin (owner role only by owners) |
| CRUD | `/api/authorised-networks/` `{cidr, description, allow_discovery, attestation: true}` | read operator, write owner |
| GET | `/api/audit-logs/` | admin |

## Inventory

| Method | Path | Notes |
|---|---|---|
| CRUD | `/api/sites/`, `/api/device-groups/` | |
| CRUD | `/api/credentials/` | admin-only, even for reads. `secret` is write-only; responses include `secret_fields_set` and `security_warnings` |
| CRUD | `/api/monitoring-profiles/` | minimum intervals enforced; changing a profile reschedules its devices |
| CRUD | `/api/devices/` | filters: `status, vendor, device_type, site, groups, monitoring_enabled`; `search=`; `ordering=` |
| POST | `/api/devices/{id}/poll-now/` | operator; throttled |
| GET | `/api/devices/{id}/interfaces/`, `/events/`, `/poll-state/` | |
| GET/PATCH | `/api/interfaces/` | operator may set `monitored`, `is_uplink` |
| GET | `/api/events/` | filters `device, kind, severity` |

Credential payloads:

```json
{"name": "Core v3", "kind": "snmp_v3",
 "options": {"port": 161, "security_level": "authPriv", "auth_protocol": "SHA256", "priv_protocol": "AES"},
 "secret":  {"username": "nms", "auth_password": "…", "priv_password": "…"}}

{"name": "CCR API-SSL", "kind": "routeros",
 "options": {"transport": "tls", "port": 8729, "tls_verify": "fingerprint",
             "tls_fingerprint": "3f:a2:…(SHA-256)"},
 "secret":  {"username": "nms", "password": "…"}}
```

On update, an omitted or empty secret field keeps its stored value, and `null` removes it.

Device payload:

```json
{"name": "core-rtr-1", "management_ip": "10.10.0.1", "device_type": "router",
 "site": 3, "groups": [1], "tags": ["core"], "snmp_credential": 4, "routeros_credential": 5,
 "monitoring_profile": 2}
```

## Monitoring

| Method | Path | Notes |
|---|---|---|
| GET | `/api/metrics/?device=<uuid>&name=cpu.load_pct,mem.used_pct[&interface=<id>][&from=…&to=…][&resolution=auto\|raw\|hour]` | `auto`: raw ≤ 2 days, otherwise hourly `[ts, avg, min, max]` |
| GET | `/api/dashboard/summary/` | device counts by status, uplink bandwidth, average latency/loss/CPU/RAM, PPP/VPN/wireless/DHCP totals, top interfaces, recent events |
| POST | `/api/realtime/ticket/` | → `{ticket, path}`; then open `ws(s)://host/ws/live/?ticket=…` |
| GET | `/api/health/` | public liveness: DB + cache |
| GET | `/api/health/workers/` | heartbeat age per Celery queue |

WebSocket messages: `{"event": "device.update", "data": {id, name, status, status_reasons, last_seen_at, latest}}`
and `{"event": "device.event", "data": {id, device, device_name, kind, severity, message, created_at}}`.
Send `{"type":"ping"}` to get `{"event":"pong"}` back.

## Discovery

| Method | Path | Notes |
|---|---|---|
| POST | `/api/discovery/jobs/` `{cidr, snmp_credential?}` | admin; must fit inside an authorised network with `allow_discovery`; at most `DISCOVERY_MAX_HOSTS` (1024) addresses; one job at a time per org |
| GET | `/api/discovery/jobs/`, `/api/discovery/jobs/{id}/hosts/` | |
| POST | `/api/discovery/hosts/{id}/adopt/` `{name?, device_type?, routeros_credential?, monitoring_profile?, site?}` | runs the same validation as manual registration |

## Errors

Standard DRF shape: `400 {"field": ["message"]}`, `401`, `403 {"detail": …}`, `404`, `409` (resource in use,
already adopted), `429` (throttled).
