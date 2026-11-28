# Database design

PostgreSQL 16. Every tenant-owned table has `organization_id`. All API querysets are filtered by the
request's organisation (`apps/core/tenancy.py`), and every foreign key a client sends is resolved only
within that organisation (`OrgScopedPrimaryKeyRelatedField`).

```mermaid
erDiagram
    ORGANIZATION ||--o{ MEMBERSHIP : has
    USER ||--o{ MEMBERSHIP : has
    ORGANIZATION ||--o{ AUTHORISED_NETWORK : "may monitor"
    ORGANIZATION ||--o{ SITE : has
    ORGANIZATION ||--o{ DEVICE_GROUP : has
    ORGANIZATION ||--o{ CREDENTIAL_PROFILE : owns
    ORGANIZATION ||--o{ MONITORING_PROFILE : owns
    ORGANIZATION ||--o{ DEVICE : owns
    SITE ||--o{ DEVICE : locates
    DEVICE_GROUP }o--o{ DEVICE : groups
    MONITORING_PROFILE ||--o{ DEVICE : configures
    CREDENTIAL_PROFILE ||--o{ DEVICE : "snmp / routeros"
    DEVICE ||--o{ INTERFACE : has
    DEVICE ||--o{ POLL_STATE : "one per collector"
    DEVICE ||--o{ DEVICE_EVENT : emits
    DEVICE ||--o{ METRIC_SAMPLE : measured
    INTERFACE ||--o{ METRIC_SAMPLE : measured
    DEVICE ||--o{ METRIC_ROLLUP : aggregated
    ORGANIZATION ||--o{ DISCOVERY_JOB : runs
    DISCOVERY_JOB ||--o{ DISCOVERED_HOST : finds
    DISCOVERED_HOST |o--o| DEVICE : "adopted as"
    ORGANIZATION ||--o{ AUDIT_LOG : records
```

## Tables

| Table | Key columns | Notes |
|---|---|---|
| `accounts_user` | `id uuid`, `email` unique, `password` (Argon2), `mfa_enabled`, `mfa_secret` **encrypted**, `mfa_last_counter` | the counter blocks TOTP replay |
| `organizations_organization` | `id uuid`, `slug`, `kind`, `plan`, `max_devices`, `is_active` | an inactive org is never polled |
| `organizations_membership` | `(organization, user)` unique, `role` owner/admin/operator/viewer | |
| `organizations_authorisednetwork` | `(organization, cidr)` unique, `attested_by`, `allow_discovery` | the scan/monitor authorisation boundary |
| `devices_site`, `devices_devicegroup` | `(organization, name)` unique | |
| `devices_credentialprofile` | `kind`, `options jsonb` (non-secret), `secret` **Fernet-encrypted text** | reused by many devices |
| `devices_monitoringprofile` | intervals per collector, `down_after_failures`, warning thresholds, `is_default` | |
| `devices_device` | `id uuid`, `(organization, management_ip)` unique, vendor/model/os/serial, `status`, `status_reasons`, `latest jsonb`, `uptime_seconds`, `last_boot_at` | `latest` holds the current headline values, so lists never scan metrics |
| `devices_interface` | `(device, name)` unique, `if_index`, speed, admin/oper, `is_uplink`, `counter_state jsonb`, `in_bps`/`out_bps`/`utilization_pct` | |
| `devices_deviceevent` | `kind`, `severity`, `message`, `data`; index `(organization, -created_at)`, `(device, -created_at)` | the feed for Phase 5 alerting |
| `monitoring_pollstate` | `(device, collector)` unique, `next_due` (indexed with `enabled`), failures, last error/duration | scheduler state |
| `monitoring_metricsample` | `device`, `interface?`, `name`, `value float8`, `ts`; indexes `(device,name,ts)`, `(interface,name,ts)`, `(ts)` | raw, kept `METRIC_RAW_RETENTION_DAYS` (7) |
| `monitoring_metricrollup` | `(device, interface, name, bucket)`, `avg/min/max/count` | hourly, kept `METRIC_ROLLUP_RETENTION_DAYS` (400) |
| `monitoring_rollupcursor` | `key`, `last_bucket` | makes rollups resumable and idempotent |
| `discovery_discoveryjob`, `discovery_discoveredhost` | cidr, counters, status; per host: ping/SNMP facts, adopted device | |
| `audit_auditlog` | actor, action, target, IP, user agent, `metadata` (secrets scrubbed) | the model refuses updates and deletes |

## Metric naming

Dotted keys: `icmp.rtt_avg_ms`, `icmp.loss_pct`, `icmp.available`, `cpu.load_pct`, `cpu.temperature_c`,
`mem.used_pct`, `mem.used_bytes`, `disk.used_pct`, `temperature.c`, `power.voltage_v`,
`if.in_bps`, `if.out_bps`, `if.util_pct`, `if.in_errors`, `ppp.active_sessions`, `ppp.pppoe_sessions`,
`dhcp.bound_leases`, `wireless.clients`, `wireless.signal_avg_dbm`, `wireguard.peers_active`,
`firewall.connections`.

## Scaling the metric store

A narrow table with composite indexes handles several hundred devices comfortably. When it doesn't:

1. **Partition `metric_sample` by day/week** (declarative partitioning). Retention becomes `DROP PARTITION`
   instead of `DELETE`.
2. **TimescaleDB:** the same schema as a hypertable with native compression and continuous aggregates replacing
   `rollup_hourly`.
3. **VictoriaMetrics / Prometheus remote-write** for very large estates.

`ingest.write_samples()` and `MetricsView` are the only code that touch metric storage. Nothing else changes.

## Migrations

Standard Django migrations (`apps/*/migrations`). The `backend` container applies them on start
(`RUN_MIGRATIONS=1`). Workers never migrate.
