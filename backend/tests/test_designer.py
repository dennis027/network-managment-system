"""Network designer: packet-walk simulation, diagnostics, validation and API."""
import copy

import pytest

from apps.designer import engine
from apps.designer.samples import sample_design

from .conftest import client_for, make_member

S = sample_design


def node(d, nid):
    return next(n for n in d["nodes"] if n["id"] == nid)


def sim(d, src, dst, proto="icmp", port=None):
    return engine.simulate(d, src, dst, proto, port)


def test_intervlan_routing_through_l3_switch_and_trunk():
    r = sim(S(), "pc1", "pc2")
    assert r["ok"] and r["forward"]["hops"] == 2
    # VLAN 10 up the trunk to the core, routed, then VLAN 20 back down through the same access switch
    assert [s["node"] for s in r["forward"]["steps"] if s["action"] == "switch"] == ["sw1", "sw1"]
    assert {"l1", "l4", "l2"} <= set(r["forward"]["links"])


def test_internet_via_firewall_and_isp():
    r = sim(S(), "pc1", "8.8.8.8")
    assert r["ok"] and r["dst"]["node"] == "net"
    assert any("permitted by rule 1" in s["detail"] for s in r["forward"]["steps"])
    assert any("stateful" in s["detail"] for s in r["reply"]["steps"])


def test_firewall_blocks_new_inbound_but_allows_replies():
    r = sim(S(), "net", "pc1")
    assert not r["ok"] and "Edge-FW" in r["summary"] and "default deny" in r["summary"]


def test_service_port_check():
    assert sim(S(), "pc2", "srv1", "tcp", 445)["ok"]
    r = sim(S(), "pc2", "srv1", "tcp", 80)
    assert not r["ok"] and "nothing listens on TCP 80" in r["summary"]


def test_cable_down_breaks_path():
    d = S()
    next(l for l in d["links"] if l["id"] == "l4")["up"] = False
    r = sim(d, "pc1", "pc2")
    assert not r["ok"] and "ARP for 10.10.10.1" in r["summary"]


def test_disabled_interface():
    d = S()
    node(d, "pc2")["interfaces"][0]["enabled"] = False
    with pytest.raises(engine.DesignError):
        sim(d, "pc2", "pc1")  # no usable IP left on the source


def test_vlan_not_allowed_on_trunk():
    d = S()
    next(i for i in node(d, "sw1")["interfaces"] if i["name"] == "Gi0/1")["allowed_vlans"] = [10]
    r = sim(d, "pc2", "srv1")  # same VLAN 20 on the access switch still works
    assert r["ok"]
    r = sim(d, "pc2", "pc1")
    assert not r["ok"] and "VLAN 20 not allowed on trunk" in r["summary"]


def test_wrong_access_vlan():
    d = S()
    next(i for i in node(d, "sw1")["interfaces"] if i["name"] == "Fa0/4")["vlan"] = 10  # Sales PC in the Finance VLAN
    r = sim(d, "pc2", "srv1")  # same subnet, so it ARPs for the server directly
    assert not r["ok"] and "ARP for 10.10.20.50" in r["summary"]


def test_missing_gateway_and_gateway_off_subnet():
    d = S()
    node(d, "pc1").pop("gateway")
    assert "no default gateway" in sim(d, "pc1", "pc2")["summary"]
    node(d, "pc1")["gateway"] = "10.10.20.1"
    assert "not on any connected subnet" in sim(d, "pc1", "pc2")["summary"]


def test_no_route_and_one_way_reply():
    d = S()
    node(d, "core")["routes"] = []
    assert "Core-L3: no route to 8.8.8.8" in sim(d, "pc1", "8.8.8.8")["summary"]
    d = S()
    node(d, "isp")["routes"] = [r for r in node(d, "isp")["routes"] if r["prefix"] != "10.10.0.0/16"]
    r = sim(d, "pc1", "8.8.8.8")
    assert not r["ok"] and r["forward"]["ok"] and r["summary"].startswith("One-way only")


def test_routing_loop_detected():
    d = S()
    node(d, "fw")["routes"] = [{"prefix": "0.0.0.0/0", "next_hop": "10.99.0.2"}, {"prefix": "10.10.0.0/16", "next_hop": "10.99.0.2"}]
    r = sim(d, "pc1", "8.8.8.8")
    assert not r["ok"] and ("loop" in r["summary"] or "TTL" in r["summary"])


def test_router_acl_is_stateless_and_firewall_stateful():
    d = S()
    node(d, "isp")["rules"] = [{"action": "allow", "src": "10.10.0.0/16", "dst": "any", "proto": "icmp"},
                               {"action": "deny", "src": "any", "dst": "any", "proto": "any"}]
    r = sim(d, "pc1", "8.8.8.8")
    assert not r["ok"] and r["summary"].startswith("One-way only") and "ISP-Router" in r["summary"]  # reply hits the deny


def test_router_on_a_stick_subinterfaces():
    d = {"nodes": [
        {"id": "a", "type": "pc", "name": "A", "interfaces": [{"name": "eth0", "ip": "192.168.10.10/24"}], "gateway": "192.168.10.1"},
        {"id": "b", "type": "pc", "name": "B", "interfaces": [{"name": "eth0", "ip": "192.168.20.10/24"}], "gateway": "192.168.20.1"},
        {"id": "sw", "type": "switch", "name": "SW", "interfaces": [
            {"name": "p1", "mode": "access", "vlan": 10}, {"name": "p2", "mode": "access", "vlan": 20},
            {"name": "up", "mode": "trunk", "allowed_vlans": "all", "native_vlan": 1}]},
        {"id": "r", "type": "router", "name": "R", "interfaces": [
            {"name": "g0"}, {"name": "g0.10", "parent": "g0", "vlan": 10, "ip": "192.168.10.1/24"},
            {"name": "g0.20", "parent": "g0", "vlan": 20, "ip": "192.168.20.1/24"}]},
    ], "links": [
        {"id": "1", "a": {"node": "a", "iface": "eth0"}, "b": {"node": "sw", "iface": "p1"}},
        {"id": "2", "a": {"node": "b", "iface": "eth0"}, "b": {"node": "sw", "iface": "p2"}},
        {"id": "3", "a": {"node": "sw", "iface": "up"}, "b": {"node": "r", "iface": "g0"}},
    ]}
    assert sim(d, "a", "b")["ok"]
    d["nodes"][2]["interfaces"][2]["mode"] = "access"  # trunk misconfigured as access
    r = sim(d, "a", "b")
    assert not r["ok"] and "ARP" in r["summary"]


def test_validate_flags_common_mistakes():
    d = S()
    node(d, "pc2")["interfaces"][0]["ip"] = "10.10.10.11/24"  # duplicate of pc1
    node(d, "srv1")["gateway"] = "10.10.99.1"
    node(d, "fw")["rules"] = []
    next(i for i in node(d, "sw1")["interfaces"] if i["name"] == "Gi0/1")["native_vlan"] = 5
    msgs = " | ".join(i["message"] for i in engine.validate(d))
    assert "duplicate IP 10.10.10.11" in msgs
    assert "gateway 10.10.99.1 is outside" in msgs
    assert "default deny" in msgs
    assert "native VLAN mismatch" in msgs
    assert engine.validate(S()) == []


def test_matrix():
    m = engine.matrix(S())
    assert m["pairs"] == 12 and m["reachable"] == 9  # only the internet → inside pairs fail (firewall)


def test_resolve_by_ip_and_bad_refs():
    assert sim(S(), "pc1", "10.10.20.50")["dst"]["node"] == "srv1"
    with pytest.raises(engine.DesignError):
        sim(S(), "nope", "pc1")
    with pytest.raises(engine.DesignError):
        sim(S(), "pc1", "pc2", "tcp", None)


# ---- API -------------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_design_api_crud_simulate_unsaved_and_tenancy(api, org, other_org, other_owner):
    r = api.post("/api/designs/", {"name": "HQ", "data": {"nodes": [], "links": []}, "template": "sample"}, format="json")
    assert r.status_code == 201 and r.data["node_count"] == 8
    did = r.data["id"]
    assert api.post(f"/api/designs/{did}/simulate/", {"src": "pc1", "dst": "pc2"}, format="json").data["ok"]
    # unsaved edits are simulated without saving
    d = copy.deepcopy(r.data["data"])
    next(l for l in d["links"] if l["id"] == "l4")["up"] = False
    assert not api.post(f"/api/designs/{did}/simulate/", {"src": "pc1", "dst": "pc2", "data": d}, format="json").data["ok"]
    assert api.post(f"/api/designs/{did}/matrix/", {}, format="json").data["reachable"] == 9
    assert api.post(f"/api/designs/{did}/check/", {}, format="json").data["issues"] == []
    assert api.post(f"/api/designs/{did}/simulate/", {"src": "ghost", "dst": "pc2"}, format="json").status_code == 400
    bad = api.patch(f"/api/designs/{did}/", {"data": {"nodes": [{"id": "x", "type": "toaster"}], "links": []}}, format="json")
    assert bad.status_code == 400
    assert client_for(other_owner, other_org).get(f"/api/designs/{did}/").status_code == 404
    from apps.organizations.models import Role

    viewer = client_for(make_member(org, Role.VIEWER, email="v@d.test"), org)
    assert viewer.post(f"/api/designs/{did}/simulate/", {"src": "pc1", "dst": "pc2"}, format="json").status_code == 200
    assert viewer.patch(f"/api/designs/{did}/", {"name": "x"}, format="json").status_code == 403
