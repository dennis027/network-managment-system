# DEN NMS: Network Monitoring & Management Platform

A multi-tenant network operations platform for ISPs, MSPs and IT teams. It treats **MikroTik RouterOS as a
first-class integration** (native API + SNMP) and supports any SNMP v2c/v3 device (Cisco, Ubiquiti, TP-Link,
Juniper, Linux, …).

**Status:** Phase 1 (foundation) and Phase 2 (monitoring engine) are complete and tested. The NOC dashboard UI
(Phase 3) is next; until then everything is available through the REST API, the OpenAPI docs and the live
WebSocket feed.

## What works today

- **Real collectors:** unprivileged ICMP (RTT/loss/jitter), SNMP v2c/v3 (IF-MIB 64-bit counters, HOST-RESOURCES,
  MikroTik/Cisco MIBs), and the RouterOS API over TLS with certificate pinning (resources, health v6/v7,
  interfaces, PPPoE/L2TP/OVPN sessions, DHCP leases, wireless clients, WireGuard peers, conntrack).
- **Monitoring engine:** Celery Beat dispatcher with jitter and backoff, batched ICMP, per-device locks, counter→bps
  with wrap/reset handling, up/warning/down with flap damping, reboot / link / version / serial-change events,
  hourly rollups, retention, worker heartbeats.
- **Multi-tenancy & security:** organisations, owner/admin/operator/viewer roles, **authorised networks** with
  attestation (no scanning outside them, and no polling of the platform's own infrastructure), Fernet-encrypted
  credentials with key rotation, Argon2, TOTP MFA, JWT rotation/blacklist, audit log, log redaction.
- **Discovery:** authorised ICMP sweep + SNMP fingerprinting, one-click adoption.
- **Real-time:** org-scoped WebSocket feed with single-use tickets.
- **Ops:** hardened Docker Compose (non-root, zero capabilities, read-only FS, internal networks), nginx, automated
  `pg_dump` backups, health checks.
- **Lab:** SNMP (snmpsim) and RouterOS API simulators that speak the real protocols, so you can run everything
  without hardware.

## Quick start

```bash
cp .env.example .env        # fill in secrets (generation commands inside)
docker compose -f docker-compose.yml -f docker-compose.lab.yml up -d --build
curl -s -X POST localhost:8090/api/auth/register/ -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"<12+ chars>","organization_name":"My ISP","organization_kind":"isp"}'
docker compose -f docker-compose.yml -f docker-compose.lab.yml exec backend python manage.py lab_setup --email you@example.com
open http://localhost:8090/api/docs/
```

For production, drop the lab file: `docker compose up -d --build`. See [docs/deployment.md](docs/deployment.md).

## Documentation

| | |
|---|---|
| [Architecture](docs/architecture.md) | requirements analysis, design, workflow, limitations, hardware vs simulated, phases |
| [Protocols](docs/protocols.md) | how ICMP, SNMP, RouterOS API (and later NetFlow/LLDP) are used, OID by OID |
| [Database](docs/database.md) | ER diagram, tables, metric naming, scaling path |
| [API](docs/api.md) | endpoints and payloads (live docs at `/api/docs/`) |
| [Security](docs/security.md) | threat model, roles, secrets, Linux capabilities, production checklist |
| [Deployment](docs/deployment.md) | services, sizing, TLS, backups/restore, upgrades |
| [Testing](docs/testing.md) | test suites, the simulators, real-MikroTik integration tests |

## Layout

```
backend/
  config/            settings (env-driven), urls, ASGI, Celery
  apps/core/         encryption, network-scope guard, tenancy/RBAC, log redaction
  apps/accounts/     users, JWT, TOTP MFA
  apps/organizations/ orgs, memberships, authorised networks
  apps/audit/        append-only audit log
  apps/devices/      sites, groups, credentials, monitoring profiles, devices, interfaces, events
  apps/monitoring/   collectors/ (icmp, snmp, routeros), scheduler, ingest, status, tasks, live feed, metrics API
  apps/discovery/    authorised discovery + adoption
  devtools/          lab simulators (RouterOS API server, snmprec generator)
  tests/             116 tests + hardware integration suite
deploy/nginx/        reverse proxy config
lab/snmpsim/data/    simulated MikroTik MIB for snmpsim
scripts/             backup loop
```

## Roadmap

Phase 3 dashboard (Angular + Tailwind + ECharts, Cytoscape topology) → Phase 4 PPPoE/VPN/wireless detail,
LLDP topology, NetFlow/sFlow/IPFIX, SSH config backups → Phase 5 alert rules, notifications (email, Telegram,
SMS, webhooks), maintenance windows, PDF/CSV reports → Phase 6 plans/billing, customer portals, SLA reporting.
