# Security

## Threat model (what this platform protects against)

| Threat | Control |
|---|---|
| A tenant reads or changes another tenant's data | Every query is filtered by the active organisation; foreign keys resolve only inside it; `X-Organization-ID` is checked against membership on each request; the WS groups are per organisation. Covered by `tests/test_tenancy_and_rbac.py` |
| The platform used as a scanner/SSRF proxy against third parties or its own infrastructure | **Authorised networks** (owner-only, explicit attestation, audited) + platform **deny-list** (loopback, link-local/cloud metadata, multicast, reserved, and all compose subnets). Checked at registration **and** immediately before each poll/discovery; only literal IPs are polled (no DNS rebinding) |
| Leaked router credentials | Fernet encryption at rest (MultiFernet, rotatable), write-only API fields, no secrets in the admin, audit metadata scrubbed, log redaction filter on every handler, `librouteros`/`pysnmp` debug logging pinned off (librouteros logs the `/login` password at DEBUG) |
| Credentials intercepted on the wire | RouterOS API-SSL by default with certificate **pinning** checked before login; SNMPv3 authPriv supported; insecure choices allowed but flagged in `security_warnings` |
| Account takeover | Argon2id hashing, 12-character minimum + common-password checks, login throttling (DRF + nginx), TOTP MFA with replay protection, generic error messages, short-lived access tokens (15 min) with rotating, blacklisted refresh tokens |
| Webhook/SMS URLs used as SSRF | `apps.core.outbound`: https only, single DNS resolution, non-public addresses refused, connection pinned to the vetted IP, no redirects, capped responses |
| Service checks used to probe internal hosts | Targets must be inside the authorised networks or globally routable; connections pinned to the checked IP |
| SSH MITM during config backup | Host key pinned (pre-configured or trust-on-first-use per device); a mismatch aborts before authentication and raises a critical event |
| Flow spoofing / cross-tenant attribution | Only `flow_enabled` devices are accepted, matched on source/agent IP; an exporter IP claimed by two tenants is dropped, never guessed |
| Customer-portal data leakage | Restricted members are viewer-only, every device-bearing queryset is filtered to their groups, non-device endpoints and the org-wide live feed are closed to them (tests in `test_phase6_commercial.py`) |
| Over-polling a customer's router (self-inflicted DoS) | Minimum intervals, one in-flight poll per device+collector (Redis lock), sequential SNMP walks, exponential backoff on failure, per-org device quota |
| Container escape / lateral movement | Non-root UID 10001, `cap_drop: ALL`, `no-new-privileges`, read-only root filesystem, internal-only `app-net` (no egress for API/DB/Redis), only nginx publishes a port, bound to 127.0.0.1 by default |

## Roles

| Capability | viewer | operator | admin | owner |
|---|:-:|:-:|:-:|:-:|
| View devices, interfaces, events, metrics, dashboard, live feed | ✓ | ✓ | ✓ | ✓ |
| Poll now, mark interfaces monitored/uplink | | ✓ | ✓ | ✓ |
| View authorised networks | | ✓ | ✓ | ✓ |
| Acknowledge/resolve incidents, maintenance windows, run checks, trust MACs, save topology | | ✓ | ✓ | ✓ |
| Manage devices, sites, groups, profiles, credentials, discovery, alert rules, channels, schedules, SLA; read audit log and config backups | | | ✓ | ✓ |
| Manage members (non-owner roles) | | | ✓ | ✓ |
| Authorise networks, grant owner, edit organisation | | | | ✓ |

## Secrets

- `DJANGO_SECRET_KEY`, `JWT_SIGNING_KEY`, `FIELD_ENCRYPTION_KEYS`, DB and Redis passwords come only from the
  environment (`.env`, mode 600, git-ignored) or your secret manager. The app refuses to start without them
  unless `DJANGO_DEBUG=true`.
- **Key rotation:** prepend a new Fernet key to `FIELD_ENCRYPTION_KEYS`, redeploy, run
  `python manage.py rotate_encryption_keys`, then remove the old key.
- Database backups contain only *encrypted* credentials. Store `FIELD_ENCRYPTION_KEYS` separately from them.

## Network capabilities needed

| Function | Needs | Granted? |
|---|---|---|
| ICMP echo | GID inside `net.ipv4.ping_group_range` (unprivileged datagram ICMP) | Yes, via a namespaced sysctl on worker containers. **No `CAP_NET_RAW`** |
| SNMP (UDP 161), RouterOS API (TCP 8728/8729) | ordinary outbound sockets | Yes, workers only, via `monitor-net` |
| Discovery (ICMP sweep + SNMP probe) | same as above | Yes |
| ARP/L2 discovery, packet capture | `CAP_NET_RAW` + host or macvlan networking | **Not used.** If a future feature needs it, it must run as a separate, minimal sidecar, never in the app containers |
| NetFlow/sFlow/IPFIX collector (Phase 4) | an inbound UDP port | Not yet: a separate service with only that port published |

The SPA is served with a strict Content-Security-Policy (`script-src 'self'`, no inline scripts, `frame-ancestors 'none'`). The access token
lives only in memory and the refresh token in `sessionStorage`; the WebSocket uses single-use tickets, so no token appears in a URL.

## Production checklist

- Terminate TLS at nginx (or an upstream LB), then set `SECURE_COOKIES=true` and `SECURE_HSTS_SECONDS=31536000`.
- Set `ALLOW_SELF_REGISTRATION=false` if you onboard tenants yourself.
- Add every internal range the pollers can reach but tenants must not (management VLANs, the hypervisor,
  other services) to `MONITORING_DENY_CIDRS_EXTRA`.
- Restrict router API/SNMP services to the poller's source IP (`/ip service set api-ssl address=…`).
- Use SNMPv3 authPriv and API-SSL with fingerprint pinning everywhere you can.
- Ship container logs to central storage; audit logs are also queryable at `/api/audit-logs/`.

## Explicit non-goals

The security-visibility features (new devices, reboots, version/serial changes, link flaps) are **network
visibility**. They do not replace an IDS/IPS or SIEM.
