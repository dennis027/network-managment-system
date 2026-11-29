# DEN NMS — Architecture

This document is the "analyse before coding" deliverable: requirements analysis, architecture,
how every monitoring protocol works, how MikroTik talks to the platform, the monitoring workflow,
technical limitations, and which features need real hardware versus what can be simulated.

Companion documents: [features.md](features.md) (what each Phase 3–6 module does), [protocols.md](protocols.md) (protocol deep-dive),
[database.md](database.md), [security.md](security.md), [api.md](api.md),
[deployment.md](deployment.md), [testing.md](testing.md).

---

## 1. Requirements analysis

The spec describes six capabilities that must stay decoupled:

| Concern | What it really is | Where it lives |
|---|---|---|
| Inventory | Tenant-owned devices, credentials, sites, groups, profiles | `apps.devices` |
| Collection | Pull data from devices over ICMP / SNMP / RouterOS API (later NetFlow push) | `apps.monitoring.collectors` |
| Scheduling | Decide *what* to poll *when*, without overloading routers or workers | `apps.monitoring.scheduler` |
| Ingestion | Turn raw readings into rates, statuses, events and stored metrics | `apps.monitoring.ingest` |
| Presentation | REST API, WebSocket live feed, dashboard, reports | `apps.*.views`, `apps.monitoring.consumers` |
| Governance | Tenancy, RBAC, MFA, audit, authorised-scan scope, secret handling | `apps.accounts`, `apps.organizations`, `apps.audit`, `apps.core` |

The non-negotiable cross-cutting rules that shaped the design:

1. **Monitoring runs without a browser.** Celery Beat + workers own all polling.
2. **A tenant can only touch what it is authorised to administer.** Every device IP and every
   discovery range must sit inside one of the organisation's *Authorised Networks*, and never inside the
   platform's own deny-list (loopback, link-local/cloud-metadata, the internal Docker network). Checked at
   registration **and** again immediately before every poll.
3. **Secrets never leave the backend.** Credential profiles are encrypted at rest (Fernet, rotatable keys),
   write-only in the API, and scrubbed from logs.
4. **Read-only by default.** Phase 1–2 contain no code path that writes to a router. Configuration-changing
   features (Phase 4+) will require an explicit permission plus audit.
5. **Real integrations only.** All collectors speak the real protocols. Simulators exist only in the lab
   compose file and talk the same wire protocols, so the platform cannot tell (and does not pretend) the
   difference: the simulator is the thing being honest, not the platform.

## 2. System architecture

```
                         ┌──────────────── Browser (NOC dashboard, Phase 3) ────────────────┐
                         │      HTTPS REST (JWT)                 WSS live feed (ticket)     │
                         └───────────────┬──────────────────────────────┬───────────────────┘
                                         ▼                              ▼
                                ┌───────────────────── nginx ─────────────────────┐
                                │ TLS termination, rate limits, static, /api /ws  │
                                └───────────────────────┬─────────────────────────┘
                                                        ▼
                  ┌──────────────────── backend (Daphne ASGI) ───────────────────┐
                  │ Django + DRF: auth/MFA, tenancy, inventory, metrics query     │
                  │ Channels consumer: org-scoped live updates                    │
                  └──────┬─────────────────────┬──────────────────────┬───────────┘
                         │ SQL                 │ channel layer        │ enqueue (poll-now, discovery)
                         ▼                     ▼                      ▼
                  ┌────────────┐        ┌──────────────────────────────────────┐
                  │ PostgreSQL │◄───────│ Redis: Celery broker · channel layer │
                  │ inventory, │        │ · locks · WS tickets · heartbeats    │
                  │ metrics,   │        └───────────────┬──────────────────────┘
                  │ rollups,   │                        │
                  │ events,    │        ┌───────────────┴──────────────┐
                  │ audit      │        ▼                              ▼
                  └─────▲──────┘  ┌────────────┐   ┌──────────────────────────────────────┐
                        │         │ celery-beat│   │ worker-poller  (queues icmp,snmp,     │
                        │         │ dispatcher │   │                 routeros)             │
                        │         │ every 10 s │   │ worker-default (default, discovery,   │
                        │         └────────────┘   │                 maintenance)          │
                        └──────────────────────────┴───────────────┬──────────────────────┘
                                                                   │ ICMP echo · SNMP/UDP 161
                                                                   │ RouterOS API-SSL/TCP 8729
                                                                   ▼
                                       Managed networks: MikroTik, Cisco, Ubiquiti, Linux …
```

**Why this shape**

- *Daphne* serves both HTTP and WebSockets from one ASGI process; it is split out later only if WS
  fan-out needs to scale independently.
- *Two worker pools.* Pollers are I/O bound and latency sensitive; they must never queue behind a
  long report or discovery sweep. Queue separation gives task prioritisation without a priority broker.
- *PostgreSQL for metrics* in v1. A narrow `metric_sample` table + hourly rollups comfortably handles
  hundreds to low thousands of devices. Section 8 gives the upgrade path (native partitioning →
  TimescaleDB/VictoriaMetrics) when it stops being enough. No extra datastore until it is justified.
- *Redis* does four jobs that all tolerate restart: broker, channel layer, short-lived locks/tickets,
  worker heartbeats. It is persisted with AOF so queued tasks survive a restart.

## 3. Components

| Component | Responsibility |
|---|---|
| `apps.core` | Encryption (MultiFernet), encrypted JSON field, network-scope/SSRF guard, tenancy mixins, role permissions, log redaction |
| `apps.accounts` | Custom user (email login), Argon2 hashing, JWT, TOTP MFA (2-step login), login throttling |
| `apps.organizations` | Organisation, membership + roles (owner/admin/operator/viewer), authorised networks, device quota |
| `apps.audit` | Append-only audit log for every security-relevant action |
| `apps.devices` | Sites, groups, credential profiles, monitoring profiles, devices, interfaces, device events |
| `apps.monitoring` | Collectors, scheduler, ingestion, poll state, metrics + rollups, retention, live feed, worker health |
| `apps.discovery` | Authorised ICMP sweep + SNMP fingerprinting, adoption into inventory |

## 4. How the monitoring works (summary — details in protocols.md)

| Method | Direction | Transport | Used for |
|---|---|---|---|
| ICMP echo | platform → device | ICMP (unprivileged datagram socket) | Availability, RTT, loss, jitter. Drives *up/down*. |
| SNMP v2c / v3 | platform → device | UDP 161 | System facts, sysUpTime (reboots), IF-MIB counters, HOST-RESOURCES CPU/RAM/disk, vendor MIBs (MikroTik temperature, Cisco CPU) |
| RouterOS API | platform → MikroTik | TCP 8729 (TLS) or 8728 | MikroTik-native data SNMP lacks or exposes poorly: PPP/PPPoE sessions, DHCP leases, wireless registrations, WireGuard peers, conntrack totals, health |
| SSH | platform → device | TCP 22 | Phase 4: `/export` config backups and diffing only |
| NetFlow/sFlow/IPFIX | device → platform | UDP 2055/6343/4739 | Phase 4: who-talks-to-whom traffic analytics |
| LLDP/CDP | read via SNMP (LLDP-MIB) or RouterOS `/ip/neighbor` | — | Phase 4: automatic topology links |

**Bandwidth is computed, not read.** Devices expose monotonically increasing octet counters. The platform
stores the previous reading per interface *per source* and computes
`bps = Δoctets × 8 / Δt`, handling 32-bit wrap, counter resets (reboots), and discarding impossible
spikes above link speed. See `apps/monitoring/counters.py`.

## 5. How MikroTik communicates with the platform

The platform always **initiates** the connection; nothing is installed on the router.

1. Operator creates a read-only API user on the router:
   ```
   /user group add name=nms-read policy=read,api,!write,!policy,!sensitive,!test,!sniff,!ftp,!winbox,!web,!ssh,!reboot,!local,!telnet,!romon
   /user add name=nms group=nms-read password=<strong> address=<poller-ip>/32
   /certificate add name=api-ssl common-name=<router> key-usage=tls-server ; /certificate sign api-ssl
   /ip service set api-ssl certificate=api-ssl address=<poller-ip>/32 ; /ip service disable api
   /snmp community set [find default=yes] disabled=yes
   /snmp community add name=<community> addresses=<poller-ip>/32 read-access=yes write-access=no
   /snmp set enabled=yes
   ```
   (`address=` pins the user and services to the poller's source IP: defence in depth if credentials leak.)
2. A *Credential Profile* (kind `routeros`) stores username/password encrypted, plus TLS mode:
   `pin` (SHA-256 certificate fingerprint, recommended for self-signed router certs), `verify_ca`
   (supply a CA PEM), or `insecure` (explicit opt-in, flagged). Plain-text 8728 requires
   `allow_plaintext=true`, because since RouterOS 6.43 the login sends the password in clear text.
3. A worker connects, logs in (`/login =name= =password=`), issues read-only `print` commands
   (`/system/resource`, `/interface`, `/ppp/active`, …) and disconnects. One poll = one session, a few
   KB of traffic.
4. SNMP runs alongside it for standard MIBs; when both are enabled, interface traffic from each source is
   tracked separately so two counters never corrupt one rate.

## 6. Monitoring workflow (spec §10 mapped to code)

| # | Step | Implementation |
|---|---|---|
| 1 | Admin registers device | `POST /api/devices/` → `DeviceSerializer` |
| 2 | Validate configuration | scope guard (authorised networks + deny-list), credential/profile same-org checks, quota |
| 3 | Assign monitoring profile | explicit, or the organisation's default profile |
| 4 | Scheduler creates periodic work | `PollState` row per (device, collector); Beat runs `dispatch_due_polls` every 10 s |
| 5 | Workers collect | `poll_icmp_batch` (50 hosts/task, async multiping), `poll_snmp`, `poll_routeros` |
| 6 | Validate + store | `ingest.py`: counter → rate, sanity bounds, bulk insert into `metric_sample` |
| 7 | Evaluate | `status.py`: up/warning/down with flap damping; reboot, link and version change detection → `DeviceEvent` (Phase 5 alert rules subscribe here) |
| 8 | Notify | Phase 5 notification engine consumes `DeviceEvent` |
| 9 | Broadcast | `realtime.broadcast()` → Channels group `org.<uuid>` → dashboards |
| 10 | History | hourly rollups + retention tasks feed graphs and reports |

**Protecting devices and workers**

- Minimum intervals enforced in validation (ICMP ≥ 10 s, SNMP/API ≥ 30 s).
- Dispatch moves `next_due` forward *before* enqueueing (no duplicate dispatch), with ±10 % jitter so
  thousands of devices don't align on the same second.
- A Redis lock per (device, collector) prevents overlapping polls if a device is slow.
- Failed SNMP/API polls back off exponentially (×2, capped at 10 min) while ICMP keeps its cadence, so an
  unreachable router isn't hammered with UDP retries.
- SNMP uses GETBULK with modest `max-repetitions` and a 2 s timeout / 1 retry; hard Celery time limits
  per task.
- Worker heartbeats per queue are visible at `/api/health/`.

## 7. Database

See [database.md](database.md). Summary: every tenant-owned row carries `organization_id` and every
queryset is filtered through it; metrics are a narrow `(device, interface, name, ts, value)` table with
composite indexes, plus `metric_rollup` (hourly min/avg/max/count).

## 8. Scale model and limits

Rough budget at 1 000 devices with ICMP 30 s, SNMP 60 s, RouterOS 60 s on 500 MikroTiks:
~33 ICMP probes/s (batched into <1 task/s), ~17 SNMP polls/s, ~8 API sessions/s. A poller with
concurrency 32 sustains this. Metric volume: ~30 rows per SNMP poll ⇒ ~500 rows/s ⇒ ~43 M rows/day raw.
Raw samples are therefore kept for 7 days by default (`METRIC_RAW_RETENTION_DAYS`) and hourly rollups for
400 days.

Upgrade path when that becomes the bottleneck, in order: (1) declarative monthly partitioning of
`metric_sample` with partition drops for retention; (2) TimescaleDB (same SQL, hypertables + compression);
(3) VictoriaMetrics via remote-write for very large estates. The ingestion API (`ingest.write_samples`) is
the single seam that would change.

## 9. Technical limitations (honest list)

- **ICMP** measures the path from the *poller*, not from the customer. Multi-vantage probes come later.
- **SNMP counters** give per-interface totals, not per-flow detail. "Which customer used the bandwidth" needs
  per-customer queues (MikroTik simple queues / PPPoE dynamic interfaces) or NetFlow/IPFIX (Phase 4).
- **32-bit counters** wrap in ~34 s at 1 Gbit/s; the platform prefers 64-bit `ifHC*` counters and marks
  32-bit-only interfaces. Polling a 10 G link with only 32-bit counters is inherently unreliable.
- **RouterOS API** output differs between v6 and v7 (`/system/health`, `/interface/wifi` vs
  `/interface/wireless`); the collector handles both but new packages may need additions.
- **Discovery across routed networks** sees only hosts that answer ICMP/SNMP. MAC/ARP discovery needs L2
  adjacency or reading ARP tables from routers (Phase 4).
- **Temperature/hardware health** exists only where the vendor exposes it (CHR/x86 VMs have none).
- **Unprivileged ICMP** requires `net.ipv4.ping_group_range` to include the worker's GID (set in compose).
  Packet capture (not used) would need `CAP_NET_RAW`.

## 10. What needs real hardware vs. what can be simulated

| Feature | Simulated in lab? | Needs real hardware to *validate* |
|---|---|---|
| ICMP availability/RTT/loss | Real — pings lab containers or any host | No |
| SNMP v2c/v3 polling, IF-MIB rates, HOST-RESOURCES | `snmpsim` agent serving a recorded MikroTik-style MIB (real SNMP over UDP) | Vendor-specific MIB quirks, counter behaviour under real load |
| RouterOS API collector | `devtools/fake_routeros.py`: a protocol-level RouterOS API server (real wire protocol, plausible changing data) | v6/v7 output differences, API-SSL certificates, PPPoE/wireless at scale |
| Reboot detection | Simulator restart | — |
| Discovery sweep | Lab subnet | Real L2 segments, mixed vendors |
| NetFlow/sFlow/IPFIX (Phase 4) | `softflowd`/`nfgen` generators | Real router exporters |
| Config changes (Phase 4+) | No — only ever against an isolated CHR | Yes, CHR in an isolated lab |

`tests/integration/test_real_mikrotik.py` runs only when `MIKROTIK_TEST_HOST` (+ credentials) is set and
must point at an isolated lab router or CHR, never production.

## 11. Delivery phases and status

| Phase | Scope | Status |
|---|---|---|
| 1 Foundation | Project, auth + MFA, organisations/RBAC, authorised networks, device registration, encrypted credentials, audit, Docker Compose | **Done** |
| 2 Monitoring engine | ICMP, SNMP v2c/v3, RouterOS API, Celery scheduler, ingestion, rates, status, events, rollups/retention, live WS feed, discovery | **Done** |
| 3 Dashboard | Angular 19 + Tailwind + ECharts NOC UI, device drill-down, Cytoscape topology with root-cause highlighting, every module's UI | **Done** |
| 4 Advanced monitoring | PPP/VPN session history, wireless clients, DHCP leases, MAC registry, LLDP/CDP/MNDP topology, simple queues (per-customer usage), firewall change detection, SSH config backups, TCP/HTTP/DNS checks, NetFlow v5/v9 + IPFIX + sFlow collector | **Done** |
| 5 Alerts & reports | Rule engine (status / metric / event), dedup, topology grouping, maintenance windows, escalation & repeat; email, Telegram, signed webhooks, SMS (Africa's Talking / Twilio / generic), in-app; 9 PDF/CSV reports, schedules | **Done** |
| 6 Commercial | Plans with limits & feature gates, MSP customer organisations, customer portal (group-scoped members), SLA policies, platform admin | **Done** (payment-provider integration is out of scope: plans are changed by platform staff or a billing webhook calling the same endpoint) |

## 12. Components added in Phases 3–6

| App | Responsibility |
|---|---|
| `frontend/` | Angular SPA served by the same unprivileged nginx that proxies the API; schema-driven CRUD pages; live WS updates |
| `apps.network` | Session/wireless/lease/MAC/neighbour tables, RouterOS config visibility, topology + root-cause analysis |
| `apps.configs` | SSH configuration export with host-key pinning, normalisation, change diffs |
| `apps.checks` | TCP/HTTP/DNS probes pinned to scope-checked IPs |
| `apps.flows` | UDP flow collector service (`manage.py flow_collector`) + per-minute top-N aggregation |
| `apps.alerts` | Alert engine, incidents, channels, maintenance windows, inbox |
| `apps.reports` | Report datasets (rollups + raw tail), PDF/CSV rendering, schedules |
| `apps.billing` | Plans, limits, feature gates, SLA policies, platform administration |
| `apps.core.outbound` | SSRF-guarded outbound HTTP for webhooks/SMS/Telegram |
