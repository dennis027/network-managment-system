# Features (Phases 3–6)

How the higher-level modules behave. The collectors underneath are described in [protocols.md](protocols.md).

## Dashboard (Phase 3)

The Angular SPA lives in `frontend/` and is built into the nginx image, so a single port serves both the UI and the API.

| Page | What it shows |
|---|---|
| NOC dashboard | Fleet KPIs, uplink bandwidth (6 h), fleet status donut, live device-health grid, top interfaces, recent events. It updates live over the WebSocket feed. |
| Devices → device | Latency, jitter, loss, CPU, RAM, temperature, sessions (1 h – 30 d); interfaces with traffic charts and uplink/monitored toggles; PPP/VPN sessions; wireless clients; DHCP; neighbours; events; config backups with diffs; poller state |
| Topology | Cytoscape map built from LLDP/CDP/MNDP plus manual links. Down links are dashed red, the probable root cause is ringed, and impacted devices are dimmed. Positions can be saved. |
| Traffic analytics | Flow totals, throughput, and top sources, destinations and applications |
| Incidents | Status filters, a timeline, acknowledge/resolve/notes, and outage grouping |
| Alerting setup | Rules, channels (with a test button), maintenance windows, delivery log |
| Reports & SLA | Generate PDF/CSV, scheduled reports, SLA policies with a monthly compliance table |
| Security visibility | Security timeline, known-MAC registry with trust flags, RouterOS config fingerprints |
| Discovery, Checks, Settings, Platform | Self-explanatory; Platform is visible to `is_staff` users only |

The UI shares its design system with KodiDesk: the Outfit font, brand `#465fff`, the same gray scale and
radii, and light/dark themes that follow the OS until the user chooses one. It has a collapsible sidebar, a
Ctrl/⌘-K command palette for jumping to any page or device, and a dismissible "Step x of 6" setup guide
(authorised networks → credentials → devices → alert channels → alert rules → reports).

Customer-portal members get a reduced menu: dashboard, devices, topology, incidents and reports, all filtered to their device groups.

## Advanced monitoring (Phase 4)

- **PPP/VPN sessions** are history, not just a snapshot. Rows are kept with `started_at`/`ended_at`. L2TP/PPTP/OVPN/SSTP/WireGuard connects and disconnects raise `vpn_connected` / `vpn_disconnected` events. PPPoE customers don't raise events, because thousands would be noise.
- **Per-customer bandwidth:** RouterOS simple queues appear as `queue:<name>` interfaces, and dynamic `<pppoe-user>` interfaces are polled as normal interfaces. Both get rates, `if.in_bytes`/`if.out_bytes` volume metrics, charts and the *Per-customer data usage* report.
- **MAC registry:** every MAC seen in ARP, DHCP or wireless tables. After an organisation's first poll (the baseline), each new MAC raises a `new_mac` event (capped at 20 per poll, plus a summary event).
- **Firewall change detection** over the RouterOS API: a SHA-256 of filter and NAT rules, ignoring byte/packet counters. Large tables use `print count-only`, so a full BGP table is never pulled.
- **Config backups (SSH):** a fixed per-vendor export command (`/export` on v7, `/export hide-sensitive` on v6). Volatile header lines are stripped, unchanged snapshots are deduplicated, and changed ones keep a unified diff and raise `config_change`. The host key is pinned on first use or pre-pinned in the credential; a mismatch refuses the backup *before authenticating* and raises a critical `host_key_changed` event.
- **Service checks:** TCP connect time, HTTP(S) status/latency/certificate expiry, and DNS resolution time against a chosen resolver. Targets must be in the authorised networks or on the public internet, and connections go to the vetted IP.
- **Flows:** a UDP collector service for NetFlow v5 (header sampling honoured), v9 and IPFIX (template-cached, enterprise fields skipped) and sFlow v5 (raw-header samples × sampling rate, VLAN-aware). Datagrams are accepted only from `flow_enabled` devices whose management IP matches the UDP source, or the sFlow agent address. If two organisations claim the same exporter IP, its flows are dropped rather than misattributed.

## Alerting (Phase 5)

| Trigger | Fires when | Resolves when |
|---|---|---|
| `device_status` | the device enters a listed status (down, warning) | the device leaves it |
| `metric` | `latest[metric]` (or the interface's `if.util_pct`, `if.in_bps`, `if.out_bps`) breaches the threshold for `for_cycles` consecutive one-minute evaluations | the value is back within the threshold |
| `event` | a device event of a listed kind (reboot, link_down, new_mac, config_change, …) | the paired recovery event (link_up, check_recovered, poll_recovered), or `auto_resolve_minutes` with no recurrence |

- **Scoping:** all devices, or a selection of devices, groups and sites, optionally narrowed by tags.
- **Deduplication:** one open incident per rule, device and interface. A recurrence increments `occurrences` and does not page again.
- **Grouping:** if topology says a DOWN device is unreachable behind another DOWN device that already has an incident, the new incident becomes its child and isn't notified. You get one page per outage.
- **Maintenance windows:** incidents opened inside a window are recorded and marked `suppressed`, but not notified.
- **Escalation and repeats:** after `escalate_after_minutes` unacknowledged, the escalation channels are notified (once). `repeat_minutes` re-notifies while the incident is still open and unacknowledged.
- **Channels:** email (SMTP), Telegram bot, webhook (JSON with an `X-DEN-Signature: sha256=HMAC(secret, timestamp + "." + body)` header), SMS (Africa's Talking, Twilio, or a generic HTTPS gateway), and in-app inbox (by role). Each channel has a minimum severity. Delivery runs on the `notify` queue with retries and exponential backoff, and every attempt is logged.
- **Outbound safety:** every webhook or SMS request resolves the host once, refuses non-public addresses (unless listed in `OUTBOUND_ALLOW_CIDRS`), connects to that IP, requires HTTPS and never follows redirects.

### Verifying webhook signatures (receiver side)

```python
import hmac, hashlib
expected = hmac.new(secret.encode(), ts.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
ok = hmac.compare_digest(f"sha256={expected}", request.headers["X-DEN-Signature"]) and abs(time.time() - int(ts)) < 300
```

## Reports (Phase 5)

| Report | Content |
|---|---|
| availability | Per-device availability %, downtime, outages and reboots |
| bandwidth | Per-interface in/out volume, peak rates, and the peak uplink hour |
| customers | The bandwidth report limited to simple queues and PPPoE interfaces |
| resources | CPU and memory average/max, maximum temperature |
| interfaces | Average and peak utilisation, input errors |
| vpn | Users, sessions, connected time and peak concurrency |
| incidents | Every incident, plus MTTA and MTTR |
| sla | Availability against a policy target, with MET or BREACHED per device |
| monthly | Executive summary combining availability, bandwidth, resources, incidents and VPN |

Data comes from hourly rollups for closed hours plus raw samples for the still-open tail. Output is PDF (reportlab, landscape A4) or CSV (UTF-8 with BOM, so Excel opens it cleanly). Schedules run at 01:00 UTC for the previous day, week (Mon–Sun) or calendar month, and email the file to recipients.

## Commercial platform (Phase 6)

| Plan | Devices | Users | Fastest SNMP/API polling | Features |
|---|---|---|---|---|
| free | 25 | 3 | 60 s | core monitoring, alerting (non-SMS), manual reports |
| pro | 500 | 25 | 30 s | + flows, config backups, service checks, SMS, SLA, scheduled reports |
| enterprise | ∞ | ∞ | 30 s | + customer portal |
| msp | ∞ | ∞ | 30 s | + manage customer organisations |

- `Organization.max_devices > 0` overrides the plan limit (custom contracts). New self-registered organisations get `DEFAULT_PLAN`.
- **MSP:** admins and owners of an MSP-plan organisation create customer organisations (`POST /api/organizations/customers/`) and work inside them with their MSP role, without separate memberships. MSP viewers don't inherit access.
- **Customer portal:** a member restricted to device groups is forced to the viewer role. They see only those devices, their interfaces, events, sessions and incidents, plus the dashboard, topology, reports and SLA, all filtered. Every other endpoint (sites, credentials, audit, MAC registry, the live feed…) returns 403.
- **SLA policies:** a target % over all devices or selected devices, groups and sites, reported per calendar month.
- **Platform admin:** `is_staff` users list tenants with usage, change plan, subscription status or the device override, and cancel tenants (which deactivates them). A payment-provider webhook would call the same endpoint.

## Network designer (what-if simulation)

*Monitor → Network designer* lets you draw a network that doesn't have to exist yet, configure it, and test whether
traffic would get through, before touching real equipment.

- **Devices:** router, L3 switch, switch, firewall, access point, server, PC and an internet cloud. Drag to arrange,
  use *Connect cable* to wire ports, click a cable to cut or reconnect it (failure testing).
- **Configuration:**
  - Interface IP/prefix and enable/shutdown.
  - Switchports as access (VLAN) or trunk (allowed and native VLANs).
  - Router/firewall sub-interfaces with an 802.1Q tag (router-on-a-stick) and L3-switch SVIs.
  - Static and default routes, and host default gateways.
  - Ordered ACL/firewall rules (allow/deny, src/dst CIDR, protocol, port).
  - Server listening ports, and the addresses an internet cloud represents.
- **Simulate:** ping, TCP or UDP from a device to a device or IP. The packet walk does ARP within the VLAN broadcast
  domain (through switches and trunks), longest-prefix routing (connected, static, default), ACLs and TTL, then
  checks the reply path separately. The path animates on the canvas: green for the request, blue dashes for the
  reply, and red at the failing device. Each hop is explained, including the exact reason for a failure:
  - no or off-subnet gateway, or an ARP failure (with the VLAN or trunk that filtered it);
  - a cut cable or a shut port, or no route;
  - a routing loop or TTL exceeded, an ACL or firewall deny, or a closed port;
  - a missing return route ("one-way only").
- **Firewalls vs routers:** firewalls default-deny and are **stateful** (replies to allowed sessions pass). Router
  ACLs default-allow and are **stateless** (replies must be permitted explicitly).
- **Live traffic** (the *Live traffic* tab) runs continuously, like `ping -t` in a real lab. Each traffic flow you
  add (any mix of ping, TCP and UDP) fires every 1, 2 or 5 seconds. A coloured packet travels hop by hop to the
  destination and back, and cables light up as packets cross them. A packet that dies turns red where it was
  dropped. Every cycle re-simulates the *current, unsaved* canvas, so cutting a cable, shutting a port or editing a
  rule mid-run shows up on the next packet. A rolling log ("Reply from 8.8.8.8: … time≈24 ms" or the failure
  reason) and sent / replies / loss counters complete the picture. Round-trip times are illustrative estimates,
  not measurements.
- **Reachability matrix** pings every end host to every other (up to 40 hosts); click a red cell to trace it.
  **Check config** flags duplicate IPs, gateways outside their subnet, network/broadcast addresses, overlapping
  router subnets, inactive static routes, rule-less firewalls, uncabled ports, and access/native VLAN or mode
  mismatches.
- **Start points:** blank, a sample campus (two VLANs, L3 core, firewall, ISP, internet) or a copy of your live
  discovered topology.
- **Not modelled:** NAT, dynamic routing (OSPF/BGP), spanning tree, DHCP and QoS. Designs are separate from live
  monitoring; nothing is pushed to devices.

API: `CRUD /api/designs/` (operator to edit), `POST /api/designs/{id}/simulate/` `{src, dst, proto, port, data?}`,
`/matrix/`, `/check/`. Pass `data` to test unsaved edits; viewers may simulate but not edit.
