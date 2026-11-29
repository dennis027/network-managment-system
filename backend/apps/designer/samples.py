"""Starter design: two VLANs on an L3 switch, a router to the internet through a firewall."""


def sample_design():
    def ports(prefix, n, **kw):
        return [{"name": f"{prefix}{i}", "mode": "access", "vlan": 1, **kw} for i in range(1, n + 1)]

    sw_ports = ports("Fa0/", 8)
    for p in sw_ports[:3]:
        p["vlan"] = 10
    for p in sw_ports[3:6]:
        p["vlan"] = 20
    sw_ports[7] = {"name": "Gi0/1", "mode": "trunk", "allowed_vlans": [10, 20], "native_vlan": 1}
    core_ports = ports("Gi1/0/", 4)
    core_ports[0] = {"name": "Gi1/0/1", "mode": "trunk", "allowed_vlans": [10, 20], "native_vlan": 1}
    core_ports[1] = {"name": "Gi1/0/2", "mode": "access", "vlan": 99}
    nodes = [
        {"id": "pc1", "type": "pc", "name": "Finance-PC", "x": 80, "y": 380, "interfaces": [{"name": "eth0", "ip": "10.10.10.11/24"}], "gateway": "10.10.10.1"},
        {"id": "pc2", "type": "pc", "name": "Sales-PC", "x": 260, "y": 420, "interfaces": [{"name": "eth0", "ip": "10.10.20.11/24"}], "gateway": "10.10.20.1"},
        {"id": "srv1", "type": "server", "name": "File-Server", "x": 440, "y": 400, "interfaces": [{"name": "eth0", "ip": "10.10.20.50/24"}],
         "gateway": "10.10.20.1", "services": [445, 22]},
        {"id": "sw1", "type": "switch", "name": "Access-SW", "x": 260, "y": 280, "interfaces": sw_ports},
        {"id": "core", "type": "l3switch", "name": "Core-L3", "x": 260, "y": 160, "interfaces": core_ports,
         "svis": [{"vlan": 10, "ip": "10.10.10.1/24"}, {"vlan": 20, "ip": "10.10.20.1/24"}, {"vlan": 99, "ip": "10.99.0.2/30"}],
         "routes": [{"prefix": "0.0.0.0/0", "next_hop": "10.99.0.1"}]},
        {"id": "fw", "type": "firewall", "name": "Edge-FW", "x": 480, "y": 160,
         "interfaces": [{"name": "inside", "ip": "10.99.0.1/30"}, {"name": "outside", "ip": "198.51.100.2/30"}],
         "routes": [{"prefix": "10.10.0.0/16", "next_hop": "10.99.0.2"}, {"prefix": "0.0.0.0/0", "next_hop": "198.51.100.1"}],
         "rules": [{"action": "allow", "src": "10.10.0.0/16", "dst": "any", "proto": "any"}]},
        {"id": "isp", "type": "router", "name": "ISP-Router", "x": 680, "y": 160,
         "interfaces": [{"name": "Gi0/0", "ip": "198.51.100.1/30"}, {"name": "Gi0/1", "ip": "203.0.113.1/30"}],
         "routes": [{"prefix": "0.0.0.0/0", "next_hop": "203.0.113.2"}]},
        {"id": "net", "type": "cloud", "name": "Internet", "x": 860, "y": 160, "interfaces": [{"name": "uplink", "ip": "203.0.113.2/30"}],
         "gateway": "203.0.113.1", "networks": ["8.8.8.8/32", "1.1.1.1/32"]},
    ]
    links = [
        {"id": "l1", "a": {"node": "pc1", "iface": "eth0"}, "b": {"node": "sw1", "iface": "Fa0/1"}, "up": True},
        {"id": "l2", "a": {"node": "pc2", "iface": "eth0"}, "b": {"node": "sw1", "iface": "Fa0/4"}, "up": True},
        {"id": "l3", "a": {"node": "srv1", "iface": "eth0"}, "b": {"node": "sw1", "iface": "Fa0/5"}, "up": True},
        {"id": "l4", "a": {"node": "sw1", "iface": "Gi0/1"}, "b": {"node": "core", "iface": "Gi1/0/1"}, "up": True},
        {"id": "l5", "a": {"node": "core", "iface": "Gi1/0/2"}, "b": {"node": "fw", "iface": "inside"}, "up": True},
        {"id": "l6", "a": {"node": "fw", "iface": "outside"}, "b": {"node": "isp", "iface": "Gi0/0"}, "up": True},
        {"id": "l7", "a": {"node": "isp", "iface": "Gi0/1"}, "b": {"node": "net", "iface": "uplink"}, "up": True},
    ]
    # NAT is not modelled, so the ISP router gets a route back to the private ranges via the firewall.
    # Delete this route in the editor to see the "one-way only: the reply fails" diagnosis.
    nodes[6]["routes"].append({"prefix": "10.10.0.0/16", "next_hop": "198.51.100.2"})
    return {"nodes": nodes, "links": links}
