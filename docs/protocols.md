# How the monitoring works

How each protocol is used, what is read, and where it lives in the code. Every collector is
**read-only**: none of the code paths below can change a device.

## ICMP — availability, latency, loss, jitter

`apps/monitoring/collectors/icmp.py`

- Sends `ICMP_PING_COUNT` (default 3) echo requests 200 ms apart, with a per-reply timeout of `ICMP_TIMEOUT`.
- Uses **unprivileged ICMP datagram sockets** (`socket(AF_INET, SOCK_DGRAM, IPPROTO_ICMP)`). The Linux kernel
  allows this for processes whose GID is inside `net.ipv4.ping_group_range`, so pollers need **no root and no
  `CAP_NET_RAW`**. Compose sets the sysctl explicitly on worker containers.
- `async_multiping` probes up to 50 devices concurrently from one Celery task (`ICMP_BATCH_SIZE`).
- Stored metrics: `icmp.available` (1/0, the basis for future SLA/uptime %), `icmp.loss_pct`, `icmp.rtt_avg_ms`,
  `icmp.rtt_max_ms`, `icmp.jitter_ms`.
- **Up/down decision:** a device is DOWN only after `down_after_failures` consecutive rounds with zero replies
  (default 3). Missed rounds below that threshold mark it WARNING ("No ICMP reply 1/3 before DOWN"), and the
  first successful round brings it straight back UP. That is the flap damping.
- If ICMP cannot be used on a worker at all (sockets refused), the poll is recorded as a *platform* error and
  **does not** mark devices down.

## SNMP v2c / v3 — standard health and interface counters

`apps/monitoring/collectors/snmp.py` (pysnmp 7, asyncio, GET + GETBULK, `lookupMib=False` for speed)

| What | OIDs | Notes |
|---|---|---|
| Identity | `sysDescr .1.3.6.1.2.1.1.1.0`, `sysObjectID .1.1.2.0`, `sysName .1.1.5.0` | Vendor from the IANA enterprise number in sysObjectID (14988 MikroTik, 9 Cisco, 41112 Ubiquiti, 2636 Juniper, 11863 TP-Link, 8072 net-snmp/Linux, …); model/version parsed from sysDescr |
| Uptime | `hrSystemUptime .1.3.6.1.2.1.25.1.1.0`, else `sysUpTime` | TimeTicks (1/100 s). A decrease means a reboot, except near the 497-day TimeTicks wrap |
| Interfaces | `ifTable .1.3.6.1.2.1.2.2.1` + `ifXTable .1.3.6.1.2.1.31.1.1.1` | Name, alias, type, MAC, admin/oper status, `ifHighSpeed`; 64-bit `ifHCIn/OutOctets` preferred, else 32-bit `ifIn/OutOctets`; errors/discards |
| CPU | `hrProcessorLoad .1.3.6.1.2.1.25.3.3.1.2` (average of cores); Cisco `cpmCPUTotal5minRev` fallback | |
| Memory / disk | `hrStorageTable .1.3.6.1.2.1.25.2.3.1` (types `hrStorageRam`, `hrStorageFixedDisk`); Cisco memory pool fallback | |
| MikroTik extras | `mtxrHlTemperature`, `mtxrHlProcessorTemperature` (deci-°C, v6), `mtxrGaugeTable` (v7), `mtxrSerialNumber`, `mtxrLicVersion` | |

- **v2c** sends the community string in clear text, and the API flags it. **v3** supports noAuthNoPriv / authNoPriv /
  authPriv with MD5/SHA/SHA-224/256/384/512 and DES/3DES/AES-128/192/256. Wrong v3 credentials are reported as
  authentication errors (wrong digest, unknown user, decryption failure). A wrong v2c community looks like a
  timeout, because agents silently drop it.
- Tables are walked **sequentially** (one outstanding request) with `max-repetitions=25`, 2 s timeout, 1 retry.
  That keeps the load on small router CPUs low.

### From counters to bandwidth

`apps/monitoring/counters.py`, `apps/monitoring/ingest.py`

```
bps = (octets_now − octets_prev) × 8 / (t_now − t_prev)
```

- The previous reading is stored per interface **per source** (`Interface.counter_state["snmp" | "routeros"]`).
- 32-bit counter decreased → one wrap is assumed and corrected (`+ 2³²`).
- 64-bit counter decreased → counter reset (reboot or cleared counters): no rate this interval, no fake spike.
- Rate above link speed + 10 % → discarded.
- When a device is polled by both SNMP and the RouterOS API, the API owns interface traffic and SNMP only refreshes
  metadata, so each interface has exactly one traffic series.
- Stored: `if.in_bps`, `if.out_bps`, `if.util_pct`, `if.in_errors`/`out_errors`/`in_discards`/`out_discards` (per-interval deltas).

## MikroTik RouterOS API

`apps/monitoring/collectors/routeros.py` (librouteros)

**Protocol.** The API uses TCP, port **8729 with TLS (API-SSL)** or 8728 plain. Messages are *sentences* made of
length-prefixed *words*: a command word (`/system/resource/print`), attribute words (`=name=value`), and query
words (`?status=bound`). The router answers with `!re` (one per row), then `!done`, or with `!trap` for an error.
Since RouterOS 6.43, login is `/login =name=… =password=…`, so the password is sent as-is. **That is why TLS is
the default** and plain 8728 needs an explicit `transport: plain`.

**TLS verification options** (credential `options.tls_verify`):
- `fingerprint` *(recommended)*: pins the SHA-256 of the router's certificate. Works with self-signed router
  certificates. The comparison happens right after the TLS handshake and **before** credentials are sent.
- `ca`: verify against a supplied CA PEM (hostname check off, because routers are addressed by IP).
- `none`: explicit opt-in, flagged in the API as a security warning.

**What a poll reads** (11 `print` commands, a few KB):

| Menu | Used for |
|---|---|
| `/system/resource` | CPU load, memory, HDD, uptime, version, board, architecture |
| `/system/identity`, `/system/routerboard` | name, model, serial (changes raise *identity change* events) |
| `/system/health` | temperature, CPU temperature, voltage: v6 single row **and** v7 per-sensor rows |
| `/interface` | name, type, MAC, running/disabled, `rx-byte`/`tx-byte` (64-bit), errors, drops |
| `/ppp/active` | active PPPoE/L2TP/PPTP/OVPN sessions (count per service + session list) |
| `/ip/dhcp-server/lease` (`.proplist=status`) | bound leases |
| `/interface/wifi/registration-table` → fallback `/interface/wireless/registration-table` | wireless clients, average signal |
| `/interface/wireguard/peers` | total peers, peers with a handshake in the last 3 minutes |
| `/ip/firewall/connection/tracking` | connection-tracking table size |

Missing menus (package not installed, v6 vs v7) return `!trap` and are skipped. They never fail the poll.

**Why both SNMP and the API for MikroTik?** SNMP is cheap, standard and covers interfaces and health well. The
API adds what SNMP does poorly or not at all: PPP/PPPoE sessions, DHCP leases, wireless registrations, WireGuard,
and (in Phase 4) queues and firewall/config visibility. Either one alone also works.

## SSH (Phase 4)

Only for things neither SNMP nor the API does well: `/export` configuration backups and diffs, using a
dedicated read-only user and host-key pinning.

## NetFlow v5/v9, IPFIX, sFlow (Phase 4)

This is the opposite direction: routers **push** flow records over UDP to a collector (2055 / 4739 / 6343).
That answers "which customer or host used the bandwidth". It needs a separate high-throughput collector process
(not Celery) that aggregates flows into per-minute top-talker tables. It is planned for Phase 4. The interface
rates above don't depend on it.

## LLDP / CDP (Phase 4)

Topology links come from `LLDP-MIB` (`lldpRemTable`) over SNMP, `CISCO-CDP-MIB`, and RouterOS `/ip/neighbor`.
Each neighbour record names the local port, the remote chassis/port, and the remote management address. Those
become edges in the topology graph.

## Real-time feed

`apps/monitoring/consumers.py`, `realtime.py`

1. The browser calls `POST /api/realtime/ticket/` with its JWT and `X-Organization-ID`. It gets back a random ticket, valid for 30 s and usable once.
2. It connects to `wss://host/ws/live/?ticket=…`. The consumer redeems the ticket, checks membership again, and joins the group `org.<uuid>`.
3. Ingestion broadcasts `device.update` (status, reasons, latest metrics) and `device.event` (reboots, link changes, status changes…).

Tickets keep JWTs out of URLs and access logs. Group membership is per organisation, so a tenant's socket
never receives another tenant's events.
