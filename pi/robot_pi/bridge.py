"""TCP <-> UART bridge: lets a remote host (the desktop GUI on a Mac) drive the tank over Wi-Fi.

Runs on the Pi as `robot-tank-bridge` (systemd unit wall-e-bridge, see the ansible role).
Bytes are passed through unchanged, so any client that speaks docs/protocol.md works:
the GUI or `robot-tank --port tcp://wall-e.local`.

Rules:
* One client at a time. A new connection takes over from the old one: after a Wi-Fi drop
  the old TCP session may stay half-open for minutes, and the user must be able to reconnect.
* The serial port is opened only while a client is connected, so `robot-tank` can use it
  locally on the Pi when nobody is connected remotely.
* When a client goes away the bridge sends S (smooth stop). A silently dead link is caught
  by the firmware failsafe (T, 500 ms by default) because the keepalives stop arriving.
"""

from __future__ import annotations

import argparse
import logging
import os
import selectors
import signal
import socket
import sys
import time
from collections.abc import Callable
from typing import Protocol

from .tank import DEFAULT_BAUD, DEFAULT_TCP_PORT

log = logging.getLogger("robot_pi.bridge")

SEND_TIMEOUT = 2.0  # a client that does not take our data for this long is dropped
STOP_SETTLE = 0.1  # time for the reply to S before the input is flushed


class SerialLike(Protocol):
    """What the bridge needs from pyserial's Serial (POSIX: fileno() for select)."""

    in_waiting: int

    def fileno(self) -> int: ...
    def read(self, size: int = 1) -> bytes: ...
    def write(self, data: bytes) -> int | None: ...
    def reset_input_buffer(self) -> None: ...
    def close(self) -> None: ...


SerialOpener = Callable[[], SerialLike]


def _set_keepalive(sock: socket.socket) -> None:
    """Detect a dead peer in ~15 s instead of hours (Linux option names; ignored elsewhere)."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for name, value in (("TCP_KEEPIDLE", 5), ("TCP_KEEPINTVL", 2), ("TCP_KEEPCNT", 5)):
        opt = getattr(socket, name, None)
        if opt is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, opt, value)
            except OSError:
                pass


class Bridge:
    def __init__(
        self,
        open_serial: SerialOpener,
        host: str = "0.0.0.0",
        port: int = DEFAULT_TCP_PORT,
    ):
        self._open_serial = open_serial
        self._sel = selectors.DefaultSelector()
        self._server = socket.create_server((host, port), reuse_port=False)
        self._server.setblocking(False)
        self._sel.register(self._server, selectors.EVENT_READ, "accept")
        self._client: socket.socket | None = None
        self._peer = ""
        self._ser: SerialLike | None = None
        self._ser_fd = -1
        self._quit = False

    @property
    def address(self) -> tuple[str, int]:
        return self._server.getsockname()[:2]

    @property
    def client_connected(self) -> bool:
        return self._client is not None

    def shutdown(self) -> None:
        """Ask serve_forever() to return (safe from a signal handler or another thread)."""
        self._quit = True

    def close(self) -> None:
        self._drop_client("bridge stopped")
        self._sel.unregister(self._server)
        self._server.close()
        self._sel.close()

    # -- main loop -----------------------------------------------------------

    def serve_forever(self, poll: float = 0.5) -> None:
        log.info("listening on %s:%d", *self.address)
        try:
            while not self._quit:
                self.serve_once(poll)
        finally:
            self.close()

    def serve_once(self, timeout: float) -> None:
        for key, _ in self._sel.select(timeout):
            if key.data == "accept":
                self._accept()
            elif key.data == "client":
                self._from_client()
            elif key.data == "serial":
                self._from_serial()

    def _accept(self) -> None:
        try:
            sock, addr = self._server.accept()
        except BlockingIOError:
            return
        peer = f"{addr[0]}:{addr[1]}"
        if self._client is not None:
            self._drop_client(f"taken over by {peer}")
        try:
            ser = self._open_serial()
            ser.reset_input_buffer()
        except Exception as e:  # serial.SerialException, OSError
            log.error("%s: cannot open the serial port: %s", peer, e)
            sock.close()
            return
        sock.setblocking(True)
        sock.settimeout(SEND_TIMEOUT)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        _set_keepalive(sock)
        self._client, self._peer, self._ser, self._ser_fd = sock, peer, ser, ser.fileno()
        self._sel.register(sock, selectors.EVENT_READ, "client")
        self._sel.register(self._ser_fd, selectors.EVENT_READ, "serial")
        log.info("%s connected", peer)

    def _from_client(self) -> None:
        assert self._client is not None and self._ser is not None
        try:
            data = self._client.recv(4096)
        except OSError as e:  # ECONNRESET, keepalive timeout, ...
            self._drop_client(f"connection lost: {e}")
            return
        if not data:
            self._drop_client("disconnected")
            return
        try:
            self._ser.write(data)
        except Exception as e:
            self._drop_client(f"serial write failed: {e}")

    def _from_serial(self) -> None:
        assert self._client is not None and self._ser is not None
        try:
            data = self._ser.read(self._ser.in_waiting or 1)
        except Exception as e:  # USB adapter pulled out
            self._drop_client(f"serial read failed: {e}")
            return
        if not data:
            return
        try:
            self._client.sendall(data)
        except OSError as e:  # includes socket.timeout: the client stopped reading
            self._drop_client(f"send failed: {e}")

    def _drop_client(self, reason: str) -> None:
        if self._client is None:
            return
        client, ser = self._client, self._ser
        self._client = self._ser = None
        for obj in (client, self._ser_fd):
            try:
                self._sel.unregister(obj)
            except (KeyError, ValueError):
                pass
        self._ser_fd = -1
        try:
            client.close()
        except OSError:
            pass
        if ser is not None:
            try:
                # newline ends a line the client may have left half-sent, then a smooth stop
                ser.write(b"\nS\n")
                time.sleep(STOP_SETTLE)
                ser.reset_input_buffer()
            except Exception as e:
                log.warning("could not send S after the client left: %s", e)
            try:
                ser.close()
            except Exception:
                pass
        log.info("%s: %s, tank stopped", self._peer, reason)


def serial_opener(port: str, baud: int) -> SerialOpener:
    def opener() -> SerialLike:
        import serial

        return serial.Serial(port, baud, timeout=0)

    return opener


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="robot-tank-bridge", description=__doc__.splitlines()[0])
    p.add_argument(
        "--serial",
        default=os.environ.get("ROBOT_TANK_PORT", "/dev/ttyTank"),
        help="controller UART (default /dev/ttyTank or $ROBOT_TANK_PORT)",
    )
    p.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    p.add_argument("--host", default="0.0.0.0", help="address to listen on (default all)")
    p.add_argument("--port", type=int, default=DEFAULT_TCP_PORT, help="TCP port")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",  # journald adds the time
    )
    try:
        bridge = Bridge(serial_opener(args.serial, args.baud), args.host, args.port)
    except OSError as e:
        log.error("cannot listen on %s:%d: %s", args.host, args.port, e)
        return 1
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: bridge.shutdown())
    bridge.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
