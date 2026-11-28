"""Topology graph + outage root-cause analysis.

Edges come from discovered neighbours (LLDP/CDP/MNDP resolved to known devices) and operator-drawn manual
links. Root cause: inside each connected group of DOWN devices, the devices adjacent to a reachable device
are the probable cause; the rest of the group is unreachable *behind* them. A DOWN device with no reachable
neighbour at all is reported as its own root.
"""
from collections import defaultdict, deque

from apps.devices.models import Device, Interface

from .models import ManualLink, Neighbor

DOWN = "down"


def build(organization, device_ids=None):
    devices = Device.objects.filter(organization=organization)
    if device_ids is not None:
        devices = devices.filter(pk__in=device_ids)
    devices = {str(d.pk): d for d in devices.select_related("site")}

    iface_up = {
        (str(i.device_id), i.name): i.oper_up
        for i in Interface.objects.filter(organization=organization).only("device_id", "name", "oper_up")
    }
    edges = {}

    def add_edge(a, b, a_if, b_if, kind, source, label=""):
        if a not in devices or b not in devices or a == b:
            return
        key = tuple(sorted((a, b))) + (kind if source == "manual" else "auto",)
        if key in edges:
            e = edges[key]
            e["a_interface"] = e["a_interface"] or (a_if if e["source"] == a else b_if)
            return
        status = "up"
        if DOWN in (devices[a].status, devices[b].status):
            status = "down"
        elif iface_up.get((a, a_if)) is False or iface_up.get((b, b_if)) is False:
            status = "down"
        edges[key] = {"id": "-".join(key), "source": a, "target": b, "a_interface": a_if, "b_interface": b_if,
                      "kind": kind, "origin": source, "label": label, "status": status}

    for n in Neighbor.objects.filter(organization=organization, remote_device__isnull=False):
        add_edge(str(n.device_id), str(n.remote_device_id), n.local_interface, n.remote_port, "ethernet", n.protocol)
    for m in ManualLink.objects.filter(organization=organization):
        add_edge(str(m.a_device_id), str(m.b_device_id), m.a_interface, m.b_interface, m.kind, "manual", m.label)

    adj = defaultdict(set)
    for e in edges.values():
        adj[e["source"]].add(e["target"])
        adj[e["target"]].add(e["source"])

    roots, impacted_by = set(), {}
    seen = set()
    for start, d in devices.items():
        if d.status != DOWN or start in seen:
            continue
        group, q = [], deque([start])
        seen.add(start)
        while q:
            cur = q.popleft()
            group.append(cur)
            for nb in adj[cur]:
                if nb not in seen and devices[nb].status == DOWN:
                    seen.add(nb)
                    q.append(nb)
        boundary = [g for g in group if any(devices[nb].status != DOWN for nb in adj[g])]
        group_roots = boundary or group
        roots.update(group_roots)
        # BFS from the roots to attribute each impacted device to its nearest root
        q = deque((r, r) for r in group_roots)
        assigned = set(group_roots)
        while q:
            cur, root = q.popleft()
            for nb in adj[cur]:
                if nb in group and nb not in assigned:
                    assigned.add(nb)
                    impacted_by[nb] = root
                    q.append((nb, root))

    nodes = [
        {
            "id": pk, "name": d.name, "status": d.status, "device_type": d.device_type, "vendor": d.vendor,
            "management_ip": d.management_ip, "site": d.site.name if d.site else None,
            "root_cause": pk in roots, "impacted_by": impacted_by.get(pk),
        }
        for pk, d in devices.items()
    ]
    return {"nodes": nodes, "edges": list(edges.values()), "root_causes": sorted(roots)}
