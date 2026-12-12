"""Bridge discovery entries (no network: services are added by hand)."""

from robot_pi.gui.discovery import SERVICE_TYPE, Discovery, port_from_service


def test_port_prefers_ipv4():
    p = port_from_service(
        f"wall-e.{SERVICE_TYPE}", ["fe80::1", "192.168.1.50"], 5555, "wall-e.local."
    )
    assert p.device == "tcp://192.168.1.50:5555"
    assert p.label == "Wi-Fi: wall-e (192.168.1.50:5555)"


def test_port_falls_back_to_ipv6_and_name():
    assert port_from_service("x", ["fe80::1"], 1, None).device == "tcp://[fe80::1]:1"
    assert port_from_service("x", [], 1, "wall-e.local.").device == "tcp://wall-e.local:1"


def test_discovery_list():
    d = Discovery()
    assert not d.available
    d.add(f"b.{SERVICE_TYPE}", ["10.0.0.2"], 5555)
    d.add(f"a.{SERVICE_TYPE}", ["10.0.0.1"], 5555)
    assert [p.device for p in d.ports()] == ["tcp://10.0.0.1:5555", "tcp://10.0.0.2:5555"]
