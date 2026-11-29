"""Network design simulator: packet walk over a user-drawn L2/L3 design.

Design JSON
-----------
nodes: [{
    id, type, name,
    interfaces: [{name, ip?: "10.0.0.1/24", enabled?: true,
                  mode?: "access"|"trunk" (switchports), vlan?: 1, allowed_vlans?: [..] | "all", native_vlan?: 1,
                  parent?: "Gi0/0" + vlan (router/firewall sub-interface: 802.1Q tag)}],
    svis?: [{vlan, ip, enabled?}]                      # l3switch only
    gateway?: "10.0.0.1"                               # pc / server / cloud
    routes?: [{prefix: "0.0.0.0/0", next_hop: "10.0.0.2"}]   # router / l3switch / firewall
    rules?: [{action: "allow"|"deny", src: "any"|CIDR, dst: "any"|CIDR, proto: "any"|"icmp"|"tcp"|"udp", port?: int}]
    services?: [80, 443]                               # server: listening TCP/UDP ports
    networks?: ["8.8.8.8/32"]                          # cloud: addresses it represents
}]
links: [{id, a: {node, iface}, b: {node, iface}, up?: true}]

Device roles
------------
switch, ap      L2 bridges (VLAN-aware; an AP is a bridge with wireless ports)
l3switch        bridge + routing between its SVIs
router          routes between interfaces / sub-interfaces; ACL rules, default allow, stateless
firewall        routes like a router; rules default DENY and are stateful (replies to allowed flows pass)
pc, server      hosts: send/receive only, use their default gateway off-subnet
cloud           host that also owns `networks` (e.g. the internet)

The simulation is deterministic and explains every hop. NAT, dynamic routing protocols, STP and DHCP are
not modelled; they are listed as limitations in the UI.
"""
import ipaddress
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

BRIDGES = {"switch", "ap", "l3switch"}
FORWARDERS = {"router", "l3switch", "firewall"}
HOSTS = {"pc", "server", "cloud"}
ENDPOINT_TYPES = HOSTS
MAX_HOPS = 32
ALL = "all"


class DesignError(ValueError):
    pass


def _iface_ip(s):
    if not s:
        return None
    try:
        return ipaddress.ip_interface(str(s).strip())
    except ValueError:
        return None


def _ip(s):
    try:
        return ipaddress.ip_address(str(s).strip())
    except ValueError:
        return None


def _net(s):
    if s in (None, "", "any"):
        return None
    try:
        return ipaddress.ip_network(str(s).strip(), strict=False)
    except ValueError:
        return None


@dataclass
class L3If:
    node: str
    name: str
    ip: ipaddress.IPv4Interface
    phys: Optional[str]  # physical port the frames leave on (None for SVIs)
    tag: Optional[int]  # 802.1Q tag for sub-interfaces
    svi_vlan: Optional[int] = None


@dataclass
class Leg:
    ok: bool
    steps: list = field(default_factory=list)
    nodes: list = field(default_factory=list)
    links: list = field(default_factory=list)
    reason: str = ""
    hop_count: int = 0

    def as_dict(self):
        return {"ok": self.ok, "steps": self.steps, "nodes": self.nodes, "links": self.links, "reason": self.reason, "hops": self.hop_count}


class Network:
    def __init__(self, design: dict):
        self.nodes = {}
        for n in design.get("nodes", []):
            if not isinstance(n, dict) or "id" not in n:
                raise DesignError("Every node needs an id")
            self.nodes[str(n["id"])] = n
        self.ifaces = {nid: {i["name"]: i for i in n.get("interfaces", []) if isinstance(i, dict) and i.get("name")} for nid, n in self.nodes.items()}
        self.wire = {}  # (node, iface) -> (peer_node, peer_iface, link)
        for l in design.get("links", []):
            try:
                a, b = (str(l["a"]["node"]), l["a"]["iface"]), (str(l["b"]["node"]), l["b"]["iface"])
            except (KeyError, TypeError):
                continue
            self.wire[a] = (*b, l)
            self.wire[b] = (*a, l)
        self.l3 = {nid: self._l3_interfaces(nid) for nid in self.nodes}

    # ------------------------------------------------------------------ model helpers
    def name(self, nid):
        return self.nodes[nid].get("name") or nid

    def kind(self, nid):
        return self.nodes[nid].get("type", "pc")

    def _enabled(self, nid, iname):
        i = self.ifaces[nid].get(iname)
        return i is not None and i.get("enabled", True)

    def _l3_interfaces(self, nid):
        node, out = self.nodes[nid], []
        kind = node.get("type")
        if kind in ("switch", "ap"):
            return out
        if kind == "l3switch":
            for s in node.get("svis", []) or []:
                ip = _iface_ip(s.get("ip"))
                if ip and s.get("enabled", True) and s.get("vlan") is not None:
                    out.append(L3If(nid, f"Vlan{s['vlan']}", ip, None, None, int(s["vlan"])))
            return out
        for i in node.get("interfaces", []) or []:
            ip = _iface_ip(i.get("ip"))
            if not ip or not i.get("enabled", True):
                continue
            if i.get("parent"):
                if not self._enabled(nid, i["parent"]):
                    continue
                out.append(L3If(nid, i["name"], ip, i["parent"], int(i.get("vlan") or 1)))
            else:
                out.append(L3If(nid, i["name"], ip, i["name"], None))
        return out

    def link_up(self, nid, iname):
        """Physical port has a working cable to an enabled peer port."""
        w = self.wire.get((nid, iname))
        return bool(w) and w[2].get("up", True) and self._enabled(nid, iname) and self._enabled(w[0], w[1])

    def l3_up(self, l3: L3If):
        return True if l3.svi_vlan is not None else self.link_up(l3.node, l3.phys)

    def owns(self, nid, ip):
        if any(l.ip.ip == ip for l in self.l3[nid]):
            return True
        if self.kind(nid) == "cloud":
            return any(ip in n for n in (_net(x) for x in self.nodes[nid].get("networks", [])) if n)
        return False

    def primary_ip(self, nid):
        if self.l3[nid]:
            return self.l3[nid][0].ip.ip
        if self.kind(nid) == "cloud":
            nets = [n for n in (_net(x) for x in self.nodes[nid].get("networks", [])) if n]
            if nets:
                return next(iter(nets[0].hosts()), nets[0].network_address)
        return None

    # ------------------------------------------------------------------ layer 2
    def _port_vlan_in(self, nid, iname, tag):
        """VLAN a frame belongs to after ingress on a switchport (None = dropped) and why."""
        p = self.ifaces[nid].get(iname, {})
        if p.get("mode", "access") == "trunk":
            native = int(p.get("native_vlan", 1))
            vlan = native if tag is None else tag
            allowed = p.get("allowed_vlans", ALL)
            if allowed != ALL and vlan not in [int(v) for v in allowed or []]:
                return None, f"VLAN {vlan} not allowed on trunk {iname}"
            return vlan, ""
        access = int(p.get("vlan", 1))
        if tag is not None and tag != access:
            return None, f"tagged frame (VLAN {tag}) arrived on access port {iname} (VLAN {access})"
        return access, ""

    def _port_egress(self, nid, iname, vlan):
        """Tag used when VLAN `vlan` leaves switchport iname; False if the port doesn't carry it."""
        p = self.ifaces[nid].get(iname, {})
        if p.get("mode", "access") == "trunk":
            allowed = p.get("allowed_vlans", ALL)
            if allowed != ALL and vlan not in [int(v) for v in allowed or []]:
                return False
            return None if vlan == int(p.get("native_vlan", 1)) else vlan
        return None if int(p.get("vlan", 1)) == vlan else False

    def broadcast_domain(self, start: L3If):
        """BFS of every L3 interface reachable at layer 2 from `start`.
        Returns ({(node, l3name): (L3If, path_nodes, path_links)}, drop_notes)."""
        found, notes = {}, []
        q, seen = deque(), set()

        def emit_from_bridge(nid, vlan, path_n, path_l, skip=None):
            for iname in self.ifaces[nid]:
                if iname == skip or not self.link_up(nid, iname):
                    continue
                tag = self._port_egress(nid, iname, vlan)
                if tag is False:
                    if self.ifaces[nid].get(iname, {}).get("mode") == "trunk":
                        notes.append(f"{self.name(nid)}: VLAN {vlan} not allowed on trunk {iname}")
                    continue
                q.append((nid, iname, tag, path_n, path_l))
            if self.kind(nid) == "l3switch":
                for l in self.l3[nid]:
                    if l.svi_vlan == vlan:
                        found.setdefault((nid, l.name), (l, path_n, path_l))

        if start.svi_vlan is not None:
            emit_from_bridge(start.node, start.svi_vlan, [start.node], [])
        elif self.link_up(start.node, start.phys):
            q.append((start.node, start.phys, start.tag, [start.node], []))
        while q:
            nid, iname, tag, path_n, path_l = q.popleft()
            peer, piface, link = self.wire[(nid, iname)]
            key = (peer, piface, tag)
            if key in seen:
                continue
            seen.add(key)
            pn, pl = path_n + [peer], path_l + [link.get("id")]
            if self.kind(peer) in BRIDGES:
                vlan, why = self._port_vlan_in(peer, piface, tag)
                if vlan is None:
                    notes.append(f"{self.name(peer)}: {why}")
                    continue
                if (peer, "bridge", vlan) in seen:
                    continue
                seen.add((peer, "bridge", vlan))
                emit_from_bridge(peer, vlan, pn, pl, skip=piface)
            else:
                matched = False
                for l in self.l3[peer]:
                    if l.phys == piface and l.tag == tag:
                        found.setdefault((peer, l.name), (l, pn, pl))
                        matched = True
                if not matched:
                    if tag is not None:
                        notes.append(f"{self.name(peer)} {piface}: no sub-interface for VLAN {tag}")
                    elif any(l.phys == piface for l in self.l3[peer]):
                        notes.append(f"{self.name(peer)} {piface}: received untagged frame but only has tagged sub-interfaces")
        found.pop((start.node, start.name), None)
        return found, notes

    def arp(self, egress: L3If, target_ip):
        domain, notes = self.broadcast_domain(egress)
        for (nid, _), (l3, pn, pl) in domain.items():
            if l3.ip.ip == target_ip:
                return l3, pn, pl, notes
        # cloud nodes answer for addresses on their attached subnet only via their interface IPs
        return None, [], [], notes

    # ------------------------------------------------------------------ layer 3
    def route(self, nid, dst):
        """Returns (egress L3If, next_hop_ip, description) or (None, None, reason)."""
        kind = self.kind(nid)
        connected = [l for l in self.l3[nid] if self.l3_up(l)]
        if kind in HOSTS:
            for l in connected:
                if dst in l.ip.network:
                    return l, dst, f"{dst} is on the local subnet {l.ip.network}"
            gw = _ip(self.nodes[nid].get("gateway"))
            if not gw:
                return None, None, f"{dst} is not on a local subnet and no default gateway is configured"
            for l in connected:
                if gw in l.ip.network:
                    return l, gw, f"off-subnet: sent to default gateway {gw}"
            return None, None, f"default gateway {gw} is not on any connected subnet"
        best = None  # (prefixlen, kind, egress, next_hop, desc)
        for l in connected:
            if dst in l.ip.network and (best is None or l.ip.network.prefixlen > best[0]):
                best = (l.ip.network.prefixlen, l, dst, f"connected {l.ip.network} via {l.name}")
        for r in self.nodes[nid].get("routes", []) or []:
            net, nh = _net(r.get("prefix") if r.get("prefix") not in (None, "", "default") else "0.0.0.0/0"), _ip(r.get("next_hop"))
            if net is None or nh is None or dst not in net:
                continue
            if best is not None and best[0] >= net.prefixlen:
                continue
            egress = next((l for l in connected if nh in l.ip.network), None)
            if egress is None:
                continue  # unresolvable next hop: route inactive
            best = (net.prefixlen, egress, nh, f"static route {net} via {nh} ({egress.name})")
        if best is None:
            return None, None, f"no route to {dst}"
        return best[1], best[2], best[3]

    def acl(self, nid, src, dst, proto, port, reply=False, permitted=None):
        """(allowed, reason). Firewalls default-deny and are stateful; routers default-allow, stateless."""
        kind = self.kind(nid)
        if kind == "firewall" and reply and permitted is not None and nid in permitted:
            return True, "reply to an allowed connection (stateful)"
        rules = self.nodes[nid].get("rules", []) or []
        for idx, r in enumerate(rules, 1):
            s, d = _net(r.get("src")), _net(r.get("dst"))
            if s is not None and src not in s:
                continue
            if d is not None and dst not in d:
                continue
            rp = (r.get("proto") or "any").lower()
            if rp != "any" and rp != proto:
                continue
            if r.get("port") not in (None, "", 0) and proto in ("tcp", "udp") and int(r["port"]) != int(port or 0):
                continue
            ok = r.get("action", "allow") == "allow"
            return ok, f"rule {idx} ({r.get('action', 'allow')} {r.get('proto', 'any')} {r.get('src', 'any')} → {r.get('dst', 'any')}{' :' + str(r['port']) if r.get('port') else ''})"
        if kind == "firewall":
            return False, "no rule matched (firewall default deny)"
        return True, ""

    # ------------------------------------------------------------------ packet walk
    def walk(self, src_node, src_ip, dst_ip, proto="icmp", port=None, reply=False, permitted=None) -> Leg:
        leg = Leg(ok=False, nodes=[src_node])
        cur, visited, hops = src_node, set(), 0
        pname = proto.upper() + (f" :{port}" if port and proto in ("tcp", "udp") else "")
        leg.steps.append({"node": src_node, "action": "send", "detail": f"{self.name(src_node)} sends {'reply' if reply else pname} {src_ip} → {dst_ip}"})
        if self.owns(src_node, dst_ip):  # talking to itself
            leg.ok = True
            leg.steps.append({"node": src_node, "action": "deliver", "detail": f"{dst_ip} is local to {self.name(src_node)}"})
            return leg
        while True:
            if hops >= MAX_HOPS:
                leg.reason = f"TTL exceeded after {MAX_HOPS} hops (routing loop?)"
                leg.steps.append({"node": cur, "action": "drop", "detail": leg.reason})
                return leg
            if (cur, str(dst_ip)) in visited and self.kind(cur) in FORWARDERS:
                leg.reason = f"routing loop detected at {self.name(cur)}"
                leg.steps.append({"node": cur, "action": "drop", "detail": leg.reason})
                return leg
            visited.add((cur, str(dst_ip)))
            if hops > 0 and self.kind(cur) not in FORWARDERS:
                leg.reason = f"{self.name(cur)} is a host and does not forward packets for {dst_ip}"
                leg.steps.append({"node": cur, "action": "drop", "detail": leg.reason})
                return leg
            if hops > 0:
                ok, why = self.acl(cur, src_ip, dst_ip, proto, port, reply, permitted)
                if not ok:
                    leg.reason = f"blocked by {self.name(cur)}: {why}"
                    leg.steps.append({"node": cur, "action": "filter", "detail": leg.reason})
                    return leg
                if why:
                    leg.steps.append({"node": cur, "action": "filter", "detail": f"permitted by {why}"})
                    if self.kind(cur) == "firewall" and permitted is not None and not reply:
                        permitted.add(cur)
            egress, nh, desc = self.route(cur, dst_ip)
            if egress is None:
                leg.reason = f"{self.name(cur)}: {desc}"
                leg.steps.append({"node": cur, "action": "drop", "detail": leg.reason})
                return leg
            leg.steps.append({"node": cur, "action": "route", "detail": f"{self.name(cur)}: {desc}; out {egress.name}"})
            target, pn, pl, notes = self.arp(egress, nh)
            if target is None:
                extra = f" ({'; '.join(dict.fromkeys(notes))})" if notes else ""
                leg.reason = f"{self.name(cur)}: ARP for {nh} on {egress.name} got no answer{extra}"
                leg.steps.append({"node": cur, "action": "drop", "detail": leg.reason})
                return leg
            for n in pn[1:-1]:
                if self.kind(n) in BRIDGES:
                    leg.steps.append({"node": n, "action": "switch", "detail": f"{self.name(n)} switches the frame"})
            leg.nodes += pn[1:]
            leg.links += [x for x in pl if x]
            hops += 1
            leg.hop_count = hops
            cur = target.node
            leg.steps.append({"node": cur, "action": "receive", "detail": f"{self.name(cur)} receives on {target.name} ({target.ip})"})
            if self.owns(cur, dst_ip):
                break
        # delivered at layer 3: check the service
        if not reply and proto in ("tcp", "udp"):
            listening = [int(p) for p in self.nodes[cur].get("services", []) or []]
            if self.kind(cur) == "cloud" and not listening:
                listening = None  # the internet: assume the service exists
            if listening is not None and int(port or 0) not in listening:
                leg.reason = f"{self.name(cur)} is reachable but nothing listens on {proto.upper()} {port}"
                leg.steps.append({"node": cur, "action": "drop", "detail": leg.reason})
                return leg
        leg.ok = True
        leg.steps.append({"node": cur, "action": "deliver", "detail": f"delivered to {self.name(cur)}"})
        return leg


def resolve_endpoint(net: Network, ref):
    """ref: node id or IP address → (node_id or None, ip)."""
    ref = str(ref or "").strip()
    if ref in net.nodes:
        ip = net.primary_ip(ref)
        if ip is None:
            raise DesignError(f"{net.name(ref)} has no IP address")
        return ref, ip
    ip = _ip(ref)
    if ip is None:
        raise DesignError(f"'{ref}' is neither a device nor an IP address")
    owner = next((nid for nid in net.nodes if net.owns(nid, ip)), None)
    return owner, ip


def simulate(design: dict, src, dst, proto="icmp", port=None) -> dict:
    proto = (proto or "icmp").lower()
    if proto not in ("icmp", "tcp", "udp"):
        raise DesignError("proto must be icmp, tcp or udp")
    if proto in ("tcp", "udp") and not port:
        raise DesignError("TCP/UDP tests need a port")
    net = Network(design)
    src_node, src_ip = resolve_endpoint(net, src)
    if src_node is None:
        raise DesignError("The source must be a device in the design")
    if net.kind(src_node) not in HOSTS and not net.l3[src_node]:
        raise DesignError(f"{net.name(src_node)} has no IP address to send from")
    dst_node, dst_ip = resolve_endpoint(net, dst)
    permitted = set()
    fwd = net.walk(src_node, src_ip, dst_ip, proto, port, reply=False, permitted=permitted)
    out = {"src": {"node": src_node, "ip": str(src_ip)}, "dst": {"node": dst_node, "ip": str(dst_ip)}, "proto": proto, "port": port,
           "forward": fwd.as_dict(), "reply": None}
    if not fwd.ok:
        out["ok"], out["summary"] = False, f"Failed: {fwd.reason}"
        return out
    replier = fwd.nodes[-1]
    rep = net.walk(replier, dst_ip, src_ip, proto, port, reply=True, permitted=permitted)
    out["reply"] = rep.as_dict()
    out["ok"] = rep.ok
    out["summary"] = (f"Success: {fwd.hop_count} hop(s) out, {rep.hop_count} back" if rep.ok
                      else f"One-way only: the request arrives but the reply fails — {rep.reason}")
    return out


def matrix(design: dict) -> dict:
    net = Network(design)
    eps = [nid for nid in net.nodes if net.kind(nid) in ENDPOINT_TYPES and net.primary_ip(nid) is not None]
    rows = []
    for a in eps:
        row = []
        for b in eps:
            if a == b:
                row.append(None)
                continue
            r = simulate(design, a, b)
            row.append({"ok": r["ok"], "summary": r["summary"]})
        rows.append(row)
    return {"endpoints": [{"id": e, "name": net.name(e), "ip": str(net.primary_ip(e))} for e in eps], "rows": rows,
            "reachable": sum(1 for r in rows for c in r if c and c["ok"]), "pairs": len(eps) * max(0, len(eps) - 1)}


def validate(design: dict) -> list:
    """Configuration problems a network engineer would flag before testing."""
    net = Network(design)
    issues = []

    def add(level, nid, msg):
        issues.append({"level": level, "node": nid, "message": f"{net.name(nid) if nid else 'Design'}: {msg}"})

    seen_ips = {}
    for nid, node in net.nodes.items():
        kind = net.kind(nid)
        for i in node.get("interfaces", []) or []:
            if i.get("ip") and _iface_ip(i["ip"]) is None:
                add("error", nid, f"{i['name']} has an invalid address '{i['ip']}' (use 10.0.0.1/24)")
            ip = _iface_ip(i.get("ip"))
            if ip and ip.ip in (ip.network.network_address, ip.network.broadcast_address) and ip.network.prefixlen < 31:
                add("error", nid, f"{i['name']} uses the {'network' if ip.ip == ip.network.network_address else 'broadcast'} address {ip}")
            if ip and not i.get("parent") and kind not in BRIDGES and (nid, i["name"]) not in net.wire:
                add("warning", nid, f"{i['name']} ({ip}) is not cabled")
            if i.get("parent") and i["parent"] not in net.ifaces[nid]:
                add("error", nid, f"sub-interface {i['name']} refers to missing parent {i['parent']}")
        for l in net.l3[nid]:
            key = str(l.ip.ip)
            if key in seen_ips and seen_ips[key] != nid:
                add("error", nid, f"duplicate IP {l.ip.ip} (also on {net.name(seen_ips[key])})")
            seen_ips.setdefault(key, nid)
        nets = [l.ip.network for l in net.l3[nid]]
        if kind in FORWARDERS:
            for i, a in enumerate(nets):
                for b in nets[i + 1:]:
                    if a.overlaps(b):
                        add("error", nid, f"overlapping subnets {a} and {b} on different interfaces")
            for r in node.get("routes", []) or []:
                nh = _ip(r.get("next_hop"))
                if nh is None or _net(r.get("prefix") or "0.0.0.0/0") is None:
                    add("error", nid, f"invalid static route {r.get('prefix')} via {r.get('next_hop')}")
                elif not any(nh in n for n in nets):
                    add("warning", nid, f"route {r.get('prefix')} via {nh}: next hop is not on a connected subnet (route inactive)")
        if kind in HOSTS:
            if not net.l3[nid] and kind != "cloud":
                add("warning", nid, "no IP address configured")
            gw = _ip(node.get("gateway"))
            if node.get("gateway") and gw is None:
                add("error", nid, f"invalid gateway '{node['gateway']}'")
            elif gw and not any(gw in n for n in nets):
                add("error", nid, f"gateway {gw} is outside its subnet(s) {', '.join(map(str, nets)) or '—'}")
            elif not gw and kind != "cloud" and net.l3[nid]:
                add("info", nid, "no default gateway: it can only reach its own subnet")
        if kind == "firewall" and not node.get("rules"):
            add("warning", nid, "firewall has no rules: it blocks everything (default deny)")
        if not any(k[0] == nid for k in net.wire):
            add("warning", nid, "not connected to anything")
    for (nid, iname), (peer, piface, link) in net.wire.items():
        if nid < peer and net.kind(nid) in BRIDGES and net.kind(peer) in BRIDGES:
            a, b = net.ifaces[nid].get(iname, {}), net.ifaces[peer].get(piface, {})
            am, bm = a.get("mode", "access"), b.get("mode", "access")
            if am != bm:
                add("warning", nid, f"{iname} ({am}) ↔ {net.name(peer)} {piface} ({bm}): mode mismatch")
            elif am == "access" and int(a.get("vlan", 1)) != int(b.get("vlan", 1)):
                add("warning", nid, f"{iname} VLAN {a.get('vlan', 1)} ↔ {net.name(peer)} {piface} VLAN {b.get('vlan', 1)}: access VLAN mismatch (VLANs leak)")
            elif am == "trunk" and int(a.get("native_vlan", 1)) != int(b.get("native_vlan", 1)):
                add("warning", nid, f"{iname} ↔ {net.name(peer)} {piface}: native VLAN mismatch")
    seen_link_ports = {}
    for l in design.get("links", []):
        for end in ("a", "b"):
            try:
                key = (str(l[end]["node"]), l[end]["iface"])
            except (KeyError, TypeError):
                continue
            if key in seen_link_ports:
                add("error", key[0], f"{key[1]} has more than one cable")
            seen_link_ports[key] = True
            if key[0] in net.nodes and key[1] not in net.ifaces[key[0]]:
                add("error", key[0], f"cable attached to missing interface {key[1]}")
    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(issues, key=lambda x: order[x["level"]])
