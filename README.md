# DEN NMS: Network Monitoring & Management Platform

A multi-tenant network operations platform for ISPs, MSPs and IT teams. It treats **MikroTik RouterOS as a
first-class integration** (native API + SNMP) and supports any SNMP v2c/v3 device (Cisco, Ubiquiti, TP-Link,
Juniper, Linux, …).

**Status:** all six phases from the spec are implemented and tested: foundation, monitoring engine, NOC dashboard,
advanced monitoring, alerting & reports, and the commercial platform (plans, MSP, customer portal, SLA).

## What it does

- **Collectors (read-only, real protocols):** unprivileged ICMP; SNMP v2c/v3 (IF-MIB 64-bit counters, HOST-RESOURCES,
  LLDP/CDP, ARP, MikroTik/Cisco MIBs); the RouterOS API over TLS with certificate pinning (resources, health, interfaces,
  simple queues, PPPoE/L2TP/OVPN/WireGuard sessions, DHCP, wireless, ARP, neighbours, firewall fingerprint); SSH config
  backups with host-key pinning; TCP/HTTP/DNS service checks; and a NetFlow v5/v9, IPFIX and sFlow collector.
- **Engine:** Celery scheduler with jitter, backoff and per-device locks; counter→bps with wrap/reset handling; flap-damped
  up/warning/down; hourly rollups and retention.
- **NOC dashboard (Angular 19 + Tailwind + ECharts + Cytoscape):** live KPIs and health grid, device drill-down charts,
  a topology map with outage root-cause highlighting, traffic analytics, incidents, reports, security timeline, discovery
  and settings, in light and dark themes.
- **Alerting:** status, metric and event rules, dedup, one page per outage (topology grouping), maintenance windows,
  escalation and repeats; email, Telegram, signed webhooks, SMS (Africa's Talking / Twilio / generic) and in-app.
- **Reports:** availability, bandwidth, per-customer usage, resources, interfaces, VPN, incidents, SLA and a monthly
  summary, as PDF or CSV, on demand or scheduled by email.
- **Security visibility:** new-MAC detection, firewall/config change diffs, VPN logins, host-key and serial changes.
- **SaaS:** organisations and roles, authorised networks (no scanning outside them, no polling of the platform itself),
  encrypted credentials, MFA, audit log, plans with limits and feature gates, MSP customer organisations, customer portal,
  SLA policies, platform admin.
- **Ops:** hardened Docker Compose (non-root, zero capabilities, read-only filesystems, internal networks),
  automated backups, health checks, and lab simulators so everything runs without hardware.

## Quick start

```bash
cp .env.example .env        # fill in secrets (generation commands inside)
docker compose -f docker-compose.yml -f docker-compose.lab.yml up -d --build
curl -s -X POST localhost:8090/api/auth/register/ -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"<12+ chars>","organization_name":"My ISP","organization_kind":"isp"}'
docker compose -f docker-compose.yml -f docker-compose.lab.yml exec backend python manage.py lab_setup --email you@example.com
open http://localhost:8090/            # dashboard; API docs at /api/docs/
```

For production, drop the lab file: `docker compose up -d --build`. See [docs/deployment.md](docs/deployment.md).

## Documentation

| | |
|---|---|
| [Architecture](docs/architecture.md) | requirements analysis, design, workflow, limitations, hardware vs simulated, phases |
| [Features](docs/features.md) | dashboard, advanced monitoring, alerting, reports, plans / MSP / portal / SLA |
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
  apps/network/      sessions, wireless, leases, MAC registry, neighbours, topology + root cause
  apps/configs/      SSH configuration backups & diffs
  apps/checks/       TCP / HTTP / DNS service checks
  apps/flows/        NetFlow / IPFIX / sFlow collector + top talkers
  apps/alerts/       alert engine, incidents, channels, maintenance, inbox
  apps/reports/      PDF / CSV reports and schedules
  apps/billing/      plans, limits, SLA policies, platform admin
  devtools/          lab simulators (RouterOS API, SSH, snmprec generator)
  tests/             205 tests + hardware integration suite
frontend/            Angular dashboard (built into the nginx image)
deploy/nginx/        reverse proxy config
lab/snmpsim/data/    simulated MikroTik MIB for snmpsim
scripts/             backup loop
```

## Not included

Payment-provider integration (plans are changed by platform staff, or by a billing webhook calling the same endpoint),
and any configuration-*changing* features. Everything here is read-only towards devices, by design.
# network-managment-system
# network-managment-system
# network-managment-system
