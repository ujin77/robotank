"""Find robot-tank-bridge on the local network over mDNS / DNS-SD (Qt-free).

The Pi announces `_wall-e._tcp` through avahi (ansible role robot_pi). Browsing needs the
optional `zeroconf` package; without it the GUI simply lists no network entries and the
address can still be typed by hand (wall-e.local, 192.168.1.50:5555, tcp://...).
"""

from __future__ import annotations

import ipaddress
import logging
import threading
from typing import Any

from .commands import PortInfo

SERVICE_TYPE = "_wall-e._tcp.local."

log = logging.getLogger(__name__)


def port_from_service(name: str, addresses: list[str], port: int, server: str | None) -> PortInfo:
    """PortInfo for one resolved service: prefer an IPv4 address, fall back to the mDNS name."""
    instance = name.removesuffix("." + SERVICE_TYPE)
    v4 = [a for a in addresses if ipaddress.ip_address(a).version == 4]
    if v4:
        host = v4[0]
    elif addresses:
        host = f"[{addresses[0]}]"
    else:
        host = (server or instance).rstrip(".")
    device = f"tcp://{host}:{port}"
    return PortInfo(device, f"Wi-Fi: {instance} ({host}:{port})", True)


class Discovery:
    """Background DNS-SD browser; ports() is safe to call from the GUI thread."""

    def __init__(self) -> None:
        self._found: dict[str, PortInfo] = {}
        self._lock = threading.Lock()
        self._zc: Any = None
        self._browser: Any = None

    @property
    def available(self) -> bool:
        return self._zc is not None

    def start(self) -> bool:
        try:
            from zeroconf import ServiceBrowser, Zeroconf
        except ImportError:
            log.info("zeroconf is not installed: no bridge discovery")
            return False
        try:
            self._zc = Zeroconf()
            self._browser = ServiceBrowser(self._zc, SERVICE_TYPE, handlers=[self._on_change])
        except Exception as e:  # no network, multicast not permitted, ...
            log.warning("mDNS browsing failed: %s", e)
            self.close()
            return False
        return True

    def close(self) -> None:
        zc, self._zc, self._browser = self._zc, None, None
        if zc is not None:
            try:
                zc.close()
            except Exception:
                pass

    def ports(self) -> list[PortInfo]:
        with self._lock:
            return sorted(self._found.values(), key=lambda p: p.label)

    # called from the zeroconf thread
    def _on_change(self, zeroconf: Any, service_type: str, name: str, state_change: Any) -> None:
        if state_change.name == "Removed":
            with self._lock:
                self._found.pop(name, None)
            return
        info = zeroconf.get_service_info(service_type, name, timeout=2000)
        if info is None or not info.port:
            return
        self.add(name, info.parsed_addresses(), info.port, info.server)

    def add(self, name: str, addresses: list[str], port: int, server: str | None = None) -> None:
        p = port_from_service(name, addresses, port, server)
        with self._lock:
            self._found[name] = p
