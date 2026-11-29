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

## Phase 4 — network detail, configs, checks, flows

| Method | Path | Notes |
|---|---|---|
| GET | `/api/ppp-sessions/?device=&service=&active=` | PPP/VPN session history |
| GET | `/api/wireless-clients/`, `/api/dhcp-leases/`, `/api/neighbors/`, `/api/router-states/` | detail tables (filter `device`) |
| GET/PATCH | `/api/known-macs/` | operators may set only `trusted` |
| CRUD | `/api/manual-links/` | operator |
| GET/PUT | `/api/topology/` | graph + `root_causes`; PUT `{positions}` saves the layout (operator) |
| GET | `/api/config-backups/?device=`, `/{id}/` (content + diff), `/{id}/download/` | admin only |
| CRUD | `/api/service-checks/`, POST `/{id}/run/`, GET `/{id}/results/` | plan feature `service_checks` |
| GET | `/api/flows/top/?kind=src\|dst\|app&minutes=60&device=&limit=20` | plan feature `flows` |
| GET | `/api/events/?kind__in=new_mac,firewall_change` | multi-kind filter |

## Phase 5 — alerting & reports

| Method | Path | Notes |
|---|---|---|
| CRUD | `/api/notification-channels/`, POST `/{id}/test/` | admin; `secret` write-only |
| CRUD | `/api/alert-rules/` | admin |
| GET | `/api/incidents/?status=&severity=&device=&parent=` | `/{id}/` includes the activity timeline |
| POST | `/api/incidents/{id}/acknowledge/`, `/resolve/`, `/note/` `{message}` | operator |
| CRUD | `/api/maintenance-windows/` | operator |
| GET | `/api/notifications/` | delivery log (admin) |
| GET/POST | `/api/inbox/`, `/api/inbox/unread-count/`, `/api/inbox/mark-read/` `{ids?}` | own notifications |
| GET/POST | `/api/reports/` `{kind, format, period_start, period_end, params:{group, site, devices, sla_policy}}` | GET `/{id}/download/` |
| CRUD | `/api/report-schedules/` `{name, kind, format, frequency, recipients, params}` | plan feature `scheduled_reports` |

## Phase 6 — commercial

| Method | Path | Notes |
|---|---|---|
| GET | `/api/plans/` | public |
| GET | `/api/organizations/usage/` | plan, limits, usage |
| GET/POST | `/api/organizations/customers/` | MSP plan, admin |
| CRUD | `/api/sla-policies/`, GET `/{id}/report/?month=YYYY-MM` | plan feature `sla` |
| GET/PATCH | `/api/platform/organizations/` | `is_staff` only: plan, subscription_status, trial_ends_at, max_devices, is_active |

Members: `POST /api/members/` accepts `device_groups: [ids]` to create a customer-portal (viewer-only, group-scoped) member.
Plan-gated requests return `403` with a message naming the missing feature; quota violations return `400`.
